from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import hashlib
import secrets
import math
import uuid

from flask import Blueprint, request, jsonify
from flask_login import login_required, current_user
from sqlalchemy.exc import IntegrityError

from models import (
    db,
    TradingAccount,
    MT5ConnectorToken,
    MT5ImportedPosition,
    Trade,
)

trading_accounts_bp = Blueprint(
    "trading_accounts",
    __name__,
    url_prefix="/api/trading-accounts",
)


def account_to_dict(account):
    return {
        "id": account.id,
        "broker": account.broker,
        "account_login": account.account_login,
        "server": account.server,
        "account_name": account.account_name,
        "connection_status": account.connection_status,
        "last_sync_at": (
            account.last_sync_at.isoformat() if account.last_sync_at else None
        ),
        "created_at": (account.created_at.isoformat() if account.created_at else None),
    }


@trading_accounts_bp.route("", methods=["GET"])
@login_required
def list_trading_accounts():

    accounts = (
        TradingAccount.query.filter_by(user_id=current_user.id)
        .order_by(TradingAccount.created_at.desc())
        .all()
    )

    return (
        jsonify(
            {
                "success": True,
                "accounts": [account_to_dict(account) for account in accounts],
            }
        ),
        200,
    )


@trading_accounts_bp.route("", methods=["POST"])
@login_required
def register_trading_account():

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return (
            jsonify(
                {
                    "success": False,
                    "message": "A valid JSON request is required.",
                }
            ),
            400,
        )

    broker = data.get("broker")
    account_login = data.get("account_login")
    server = data.get("server")
    account_name = data.get("account_name")

    if not all(
        isinstance(value, str) and value.strip()
        for value in (broker, account_login, server)
    ):
        return (
            jsonify(
                {
                    "success": False,
                    "message": ("Broker, account login and server are required."),
                }
            ),
            400,
        )

    broker = broker.strip()
    account_login = account_login.strip()
    server = server.strip()

    if len(broker) > 100 or len(account_login) > 50 or len(server) > 150:
        return (
            jsonify(
                {
                    "success": False,
                    "message": (
                        "One or more account fields exceed the allowed length."
                    ),
                }
            ),
            400,
        )

    if account_name is not None:

        if not isinstance(account_name, str):
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Account name must be text.",
                    }
                ),
                400,
            )

        account_name = account_name.strip() or None

        if account_name and len(account_name) > 100:
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Account name is too long.",
                    }
                ),
                400,
            )

    existing_account = TradingAccount.query.filter_by(
        user_id=current_user.id,
        broker=broker,
        account_login=account_login,
        server=server,
    ).first()

    if existing_account:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "This trading account is already registered.",
                }
            ),
            409,
        )

    account = TradingAccount(
        user_id=current_user.id,
        broker=broker,
        account_login=account_login,
        server=server,
        account_name=account_name,
        connection_status="disconnected",
    )

    try:
        db.session.add(account)
        db.session.commit()

    except IntegrityError:
        db.session.rollback()

        return (
            jsonify(
                {
                    "success": False,
                    "message": "This trading account is already registered.",
                }
            ),
            409,
        )

    return (
        jsonify(
            {
                "success": True,
                "message": "Trading account registered successfully.",
                "account": account_to_dict(account),
            }
        ),
        201,
    )


@trading_accounts_bp.route(
    "/<int:account_id>/disconnect",
    methods=["POST"],
)
@login_required
def disconnect_trading_account(account_id):

    account = TradingAccount.query.filter_by(
        id=account_id,
        user_id=current_user.id,
    ).first()

    if not account:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Trading account not found.",
                }
            ),
            404,
        )

    account.connection_status = "disconnected"

    # Revoke the connector token so it cannot be used again.
    token_record = MT5ConnectorToken.query.filter_by(
        trading_account_id=account.id
    ).first()

    if token_record is not None:
        token_record.revoked_at = datetime.now(timezone.utc)

    db.session.commit()

    return (
        jsonify(
            {
                "success": True,
                "message": "Trading account disconnected.",
                "account": account_to_dict(account),
            }
        ),
        200,
    )


@trading_accounts_bp.route(
    "/<int:account_id>",
    methods=["DELETE"],
)
@login_required
def delete_trading_account(account_id):

    account = TradingAccount.query.filter_by(
        id=account_id,
        user_id=current_user.id,
    ).first()

    if not account:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Trading account not found.",
                }
            ),
            404,
        )

    # Delete the token before deleting its trading account.
    token_record = MT5ConnectorToken.query.filter_by(
        trading_account_id=account.id
    ).first()

    if token_record is not None:
        db.session.delete(token_record)

    db.session.delete(account)
    db.session.commit()

    return (
        jsonify(
            {
                "success": True,
                "message": "Trading account permanently removed.",
            }
        ),
        200,
    )


@trading_accounts_bp.post("/<int:account_id>/connector-token")
@login_required
def generate_connector_token(account_id):

    account = TradingAccount.query.filter_by(
        id=account_id,
        user_id=current_user.id,
    ).first()

    if account is None:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Trading account not found.",
                }
            ),
            404,
        )

    # Generate a cryptographically secure token.
    raw_token = secrets.token_urlsafe(32)

    # Only the SHA-256 hash is stored in the database.
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    token_record = MT5ConnectorToken.query.filter_by(
        trading_account_id=account.id
    ).first()

    now = datetime.now(timezone.utc)

    if token_record is None:

        token_record = MT5ConnectorToken(
            trading_account_id=account.id,
            token_hash=token_hash,
            created_at=now,
        )

        db.session.add(token_record)

    else:

        # Replacing the hash invalidates the previous token.
        token_record.token_hash = token_hash
        token_record.created_at = now
        token_record.last_used_at = None
        token_record.revoked_at = None

    db.session.commit()

    # Return the original token only once.
    return (
        jsonify(
            {
                "success": True,
                "token": raw_token,
                "message": ("Save this token securely. It will not be shown again."),
            }
        ),
        200,
    )


@trading_accounts_bp.get("/connector/verify")
def verify_connector_token():

    authorization = request.headers.get("Authorization", "")

    scheme, separator, raw_token = authorization.partition(" ")

    if (
        not separator
        or scheme.lower() != "bearer"
        or not raw_token
        or raw_token != raw_token.strip()
    ):
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Invalid or revoked connector token.",
                }
            ),
            401,
        )

    # Hash the submitted token before searching the database.
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    token_record = MT5ConnectorToken.query.filter_by(token_hash=token_hash).first()

    if (
        token_record is None
        or token_record.revoked_at is not None
        or not secrets.compare_digest(
            token_record.token_hash,
            token_hash,
        )
    ):
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Invalid or revoked connector token.",
                }
            ),
            401,
        )

    account = db.session.get(
        TradingAccount,
        token_record.trading_account_id,
    )

    if account is None:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Invalid or revoked connector token.",
                }
            ),
            401,
        )

    return (
        jsonify(
            {
                "success": True,
                "account": {
                    "id": account.id,
                    "broker": account.broker,
                    "account_login": account.account_login,
                    "server": account.server,
                    "account_name": account.account_name,
                },
            }
        ),
        200,
    )


@trading_accounts_bp.post("/<int:account_id>/connector-token/revoke")
@login_required
def revoke_connector_token(account_id):

    account = TradingAccount.query.filter_by(
        id=account_id,
        user_id=current_user.id,
    ).first()

    if account is None:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Trading account not found.",
                }
            ),
            404,
        )

    token_record = MT5ConnectorToken.query.filter_by(
        trading_account_id=account.id
    ).first()

    if token_record is None or token_record.revoked_at is not None:
        return (
            jsonify(
                {
                    "success": True,
                    "message": "There is no active connector token.",
                }
            ),
            200,
        )

    token_record.revoked_at = datetime.now(timezone.utc)
    account.connection_status = "disconnected"

    db.session.commit()

    return (
        jsonify(
            {
                "success": True,
                "message": "Connector token revoked successfully.",
            }
        ),
        200,
    )


def get_connector_account():
    """Authenticate a connector and return its registered account."""

    authorization = request.headers.get("Authorization", "")
    scheme, separator, raw_token = authorization.partition(" ")

    if (
        not separator
        or scheme.lower() != "bearer"
        or not raw_token
        or raw_token != raw_token.strip()
    ):
        return None

    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    token_record = MT5ConnectorToken.query.filter_by(token_hash=token_hash).first()

    if (
        token_record is None
        or token_record.revoked_at is not None
        or not secrets.compare_digest(token_record.token_hash, token_hash)
    ):
        return None

    account = db.session.get(TradingAccount, token_record.trading_account_id)

    if account is None:
        return None

    return token_record, account


def valid_number(value):
    """Accept only finite numeric values, excluding booleans."""

    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


@trading_accounts_bp.post("/connector/import")
def import_mt5_positions():

    authenticated = get_connector_account()

    if authenticated is None:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Invalid or revoked connector token.",
                }
            ),
            401,
        )

    token_record, account = authenticated

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not isinstance(data.get("positions"), list):
        return (
            jsonify(
                {
                    "success": False,
                    "message": "A positions list is required.",
                }
            ),
            400,
        )

    positions = data["positions"]

    if len(positions) > 1000:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Maximum 1000 positions per import request.",
                }
            ),
            400,
        )

    # Account identity is calculated on the server.
    identity = "|".join(
        [
            account.broker.strip().lower(),
            account.account_login.strip(),
            account.server.strip().lower(),
        ]
    )
    account_key = hashlib.sha256(identity.encode("utf-8")).hexdigest()

    prepared = []
    seen_ids = set()

    required_text = ("position_id", "symbol", "direction", "opened_at", "closed_at")
    required_numbers = (
        "entry_price",
        "exit_price",
        "volume",
        "profit",
        "commission",
        "swap",
        "fee",
    )

    # Validate the complete batch before saving anything.
    for position in positions:

        if not isinstance(position, dict):
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Every position must be a JSON object.",
                    }
                ),
                400,
            )

        if any(
            not isinstance(position.get(field), str) or not position[field].strip()
            for field in required_text
        ):
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "A position is missing required text fields.",
                    }
                ),
                400,
            )

        position_id = position["position_id"].strip()

        if len(position_id) > 50 or position_id in seen_ids:
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Invalid or repeated position ID in import batch.",
                    }
                ),
                400,
            )

        seen_ids.add(position_id)

        if position["direction"].upper() not in ("BUY", "SELL"):
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Position direction must be BUY or SELL.",
                    }
                ),
                400,
            )

        if any(not valid_number(position.get(field)) for field in required_numbers):
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "A position contains invalid numeric values.",
                    }
                ),
                400,
            )

        if (
            position["entry_price"] <= 0
            or position["exit_price"] <= 0
            or position["volume"] <= 0
        ):
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Prices and volume must be greater than zero.",
                    }
                ),
                400,
            )

        try:
            opened_at = datetime.fromisoformat(
                position["opened_at"].replace("Z", "+00:00")
            )
            closed_at = datetime.fromisoformat(
                position["closed_at"].replace("Z", "+00:00")
            )
        except ValueError:
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Invalid position date or time.",
                    }
                ),
                400,
            )

        if opened_at.tzinfo is None or closed_at.tzinfo is None:
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Position dates must include a timezone.",
                    }
                ),
                400,
            )

        if closed_at < opened_at:
            return (
                jsonify(
                    {
                        "success": False,
                        "message": "Position close time cannot precede its open time.",
                    }
                ),
                400,
            )

        prepared.append((position, position_id, opened_at, closed_at))

    imported = 0
    skipped = 0

    try:
        for position, position_id, opened_at, closed_at in prepared:

            existing = MT5ImportedPosition.query.filter_by(
                user_id=account.user_id,
                account_key=account_key,
                position_id=position_id,
            ).first()

            if existing is not None:
                skipped += 1
                continue

            net_profit = (
                position["profit"]
                + position["commission"]
                + position["swap"]
                + position["fee"]
            )

            nairobi_tz = ZoneInfo("Africa/Nairobi")
            local_open = opened_at.astimezone(nairobi_tz)
            local_close = closed_at.astimezone(nairobi_tz)

            trade_data = {
                "Import Source": "MT5",
                "MT5 Position ID": position_id,
                "Broker": account.broker,
                "Account Type": "MT5",
                "Broker Entity": account.server,
                "Pair": position["symbol"].upper(),
                "Direction": position["direction"].upper(),
                "Entry Price": position["entry_price"],
                "Exit Price": position["exit_price"],
                "Lot Size": position["volume"],
                "Contract Size": position.get("contract_size"),
                "Price Decimals": position.get("digits"),
                "Stop loss": None,
                "Take profit": None,
                "Risk percentage": None,
                "Risk-to-Reward": None,
                "Quote-to-USD Conversion Rate": None,
                "Profit/Loss": net_profit,
                "Results": (
                    "Win"
                    if net_profit > 0
                    else "Loss" if net_profit < 0 else "Breakeven"
                ),
                "Trade Date": local_close.strftime("%Y-%m-%d"),
                "Trade Time": local_close.strftime("%H:%M:%S"),
                "MT5 Open Date": local_open.isoformat(),
                "MT5 Close Date": local_close.isoformat(),
                "MT5 Commission": position["commission"],
                "MT5 Swap": position["swap"],
                "MT5 Fee": position["fee"],
            }

            trade = Trade(
                id=uuid.uuid4().hex,
                user_id=account.user_id,
                trade_data=trade_data,
            )

            db.session.add(trade)
            db.session.flush()

            tracking = MT5ImportedPosition(
                user_id=account.user_id,
                account_key=account_key,
                position_id=position_id,
                trade_id=trade.id,
            )

            db.session.add(tracking)
            imported += 1

        now = datetime.now(timezone.utc)
        token_record.last_used_at = now
        account.last_sync_at = now
        account.connection_status = "connected"

        db.session.commit()

    except Exception:
        db.session.rollback()
        raise

    return (
        jsonify(
            {
                "success": True,
                "imported": imported,
                "skipped": skipped,
                "message": "MT5 import completed.",
            }
        ),
        200,
    )
