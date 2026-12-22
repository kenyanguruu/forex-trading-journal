from datetime import datetime, timezone

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import UniqueConstraint
from werkzeug.security import generate_password_hash, check_password_hash
import hashlib
import hmac
from flask import current_app

# Database connection
db = SQLAlchemy()


class User(UserMixin, db.Model):

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(120), nullable=False)

    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    google_id = db.Column(
        db.String(255),
        unique=True,
        nullable=True,
        index=True,
    )

    password_hash = db.Column(db.String(256), nullable=False)
    is_verified = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def get_id(self):
        secret_key = current_app.config["SECRET_KEY"]

        if isinstance(secret_key, str):
            secret_key = secret_key.encode("utf-8")

        payload = f"{self.id}:{self.password_hash}".encode("utf-8")

        signature = hmac.new(
            secret_key,
            payload,
            hashlib.sha256,
        ).hexdigest()

        return f"{self.id}:{signature}"

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f"<User {self.email}>"


class Trade(db.Model):

    __tablename__ = "trades"

    id = db.Column(db.String(32), primary_key=True)

    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )

    trade_data = db.Column(db.JSON, nullable=False)


class TradingAccount(db.Model):

    __tablename__ = "trading_accounts"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "broker",
            "account_login",
            "server",
            name="unique_user_trading_account",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    broker = db.Column(db.String(100), nullable=False)

    account_login = db.Column(db.String(50), nullable=False)

    server = db.Column(db.String(150), nullable=False)

    account_name = db.Column(db.String(100), nullable=True)

    connection_status = db.Column(
        db.String(30),
        nullable=False,
        default="disconnected",
    )

    last_sync_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class MT5ConnectorToken(db.Model):

    __tablename__ = "mt5_connector_tokens"

    id = db.Column(db.Integer, primary_key=True)

    trading_account_id = db.Column(
        db.Integer,
        db.ForeignKey("trading_accounts.id"),
        nullable=False,
        unique=True,
        index=True,
    )

    token_hash = db.Column(
        db.String(64),
        nullable=False,
        unique=True,
        index=True,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    last_used_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )

    revoked_at = db.Column(
        db.DateTime(timezone=True),
        nullable=True,
    )


class OTPCode(db.Model):

    __tablename__ = "otp_codes"

    id = db.Column(db.Integer, primary_key=True)

    email = db.Column(db.String(255), nullable=False, index=True)

    purpose = db.Column(db.String(30), nullable=False, index=True)

    code_hash = db.Column(db.String(256), nullable=False)

    expires_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
    )

    attempts = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )

    is_used = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def set_code(self, code):
        self.code_hash = generate_password_hash(code)

    def check_code(self, code):
        return check_password_hash(self.code_hash, code)


class MT5ImportedPosition(db.Model):

    __tablename__ = "mt5_imported_positions"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "account_key",
            "position_id",
            name="unique_mt5_imported_position",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    account_key = db.Column(
        db.String(64),
        nullable=False,
    )

    position_id = db.Column(
        db.String(50),
        nullable=False,
    )

    trade_id = db.Column(
        db.String(32),
        db.ForeignKey("trades.id"),
        nullable=False,
        unique=True,
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
