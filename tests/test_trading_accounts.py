import hashlib

from models import (
    db,
    User,
    Trade,
    TradingAccount,
    MT5ConnectorToken,
    MT5ImportedPosition,
)


def create_logged_in_user(client, email):

    from flask_login import login_user

    with client.application.test_request_context():

        user = User(
            name="Test User",
            email=email,
            is_verified=True,
        )

        user.set_password("StrongPassword123!")

        db.session.add(user)
        db.session.commit()

        user_id = user.id

        login_user(user)

    return user_id


def register_account(
    client,
    login="12345678",
    server="Exness-MT5Trial",
):

    return client.post(
        "/api/trading-accounts",
        json={
            "broker": "Exness",
            "account_login": login,
            "server": server,
            "account_name": "Test Account",
        },
    )


def test_trading_accounts_requires_login(client):

    response = client.get("/api/trading-accounts")

    assert response.status_code == 302


def test_register_and_list_trading_account(client):

    create_logged_in_user(client, "account1@example.com")

    response = register_account(client)

    assert response.status_code == 201
    assert response.json["success"] is True
    assert response.json["account"]["connection_status"] == "disconnected"

    response = client.get("/api/trading-accounts")

    assert response.status_code == 200
    assert len(response.json["accounts"]) == 1
    assert response.json["accounts"][0]["account_login"] == "12345678"


def test_user_can_register_multiple_accounts(client):

    create_logged_in_user(client, "account2@example.com")

    first = register_account(client, "11111111")
    second = register_account(client, "22222222")

    assert first.status_code == 201
    assert second.status_code == 201

    response = client.get("/api/trading-accounts")

    assert len(response.json["accounts"]) == 2


def test_duplicate_account_is_rejected(client):

    create_logged_in_user(client, "account3@example.com")

    first = register_account(client)
    second = register_account(client)

    assert first.status_code == 201
    assert second.status_code == 409


def test_invalid_account_data_is_rejected(client):

    create_logged_in_user(client, "account4@example.com")

    response = client.post(
        "/api/trading-accounts",
        json={
            "broker": "Exness",
            "account_login": "",
            "server": "Exness-MT5Trial",
        },
    )

    assert response.status_code == 400


def test_user_can_disconnect_own_account(client):

    create_logged_in_user(client, "account5@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    response = client.post(f"/api/trading-accounts/{account_id}/disconnect")

    assert response.status_code == 200
    assert response.json["account"]["connection_status"] == "disconnected"


def test_user_can_delete_own_account(client):

    create_logged_in_user(client, "account6@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    response = client.delete(f"/api/trading-accounts/{account_id}")

    assert response.status_code == 200

    response = client.get("/api/trading-accounts")

    assert response.json["accounts"] == []


def test_users_cannot_access_each_others_accounts(client):

    create_logged_in_user(client, "owner@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    other_client = client.application.test_client()

    create_logged_in_user(
        other_client,
        "other@example.com",
    )

    with other_client:

        response = other_client.post(f"/api/trading-accounts/{account_id}/disconnect")

        assert response.status_code == 404


def test_user_can_generate_connector_token(client):

    create_logged_in_user(client, "connector@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    assert response.status_code == 200
    assert response.json["success"] is True

    raw_token = response.json["token"]

    with client.application.app_context():

        token_record = MT5ConnectorToken.query.filter_by(
            trading_account_id=account_id
        ).first()

        assert token_record is not None

        assert (
            token_record.token_hash
            == hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        )

        assert token_record.token_hash != raw_token


def test_disconnect_revokes_connector_token(client):

    create_logged_in_user(client, "disconnect_token@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    assert token_response.status_code == 200

    response = client.post(f"/api/trading-accounts/{account_id}/disconnect")

    assert response.status_code == 200
    assert response.json["account"]["connection_status"] == "disconnected"

    with client.application.app_context():

        token_record = MT5ConnectorToken.query.filter_by(
            trading_account_id=account_id
        ).first()

        assert token_record is not None
        assert token_record.revoked_at is not None


def test_another_user_cannot_revoke_connector_token(client):

    create_logged_in_user(client, "token_owner@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    assert token_response.status_code == 200

    other_client = client.application.test_client()

    create_logged_in_user(
        other_client,
        "token_other@example.com",
    )

    response = other_client.post(f"/api/trading-accounts/{account_id}/disconnect")

    assert response.status_code == 404

    with client.application.app_context():

        token_record = MT5ConnectorToken.query.filter_by(
            trading_account_id=account_id
        ).first()

        assert token_record is not None
        assert token_record.revoked_at is None


def test_regenerating_connector_token_replaces_previous_token(client):

    create_logged_in_user(client, "replace_token@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    first_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    second_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    first_token = first_response.json["token"]
    second_token = second_response.json["token"]

    assert first_token != second_token

    with client.application.app_context():

        token_record = MT5ConnectorToken.query.filter_by(
            trading_account_id=account_id
        ).first()

        second_token_hash = hashlib.sha256(second_token.encode("utf-8")).hexdigest()

        first_token_hash = hashlib.sha256(first_token.encode("utf-8")).hexdigest()

        assert token_record.token_hash == second_token_hash
        assert token_record.token_hash != first_token_hash
        assert token_record.revoked_at is None


def test_deleting_account_also_deletes_connector_token(client):

    create_logged_in_user(client, "delete_token@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    assert token_response.status_code == 200

    response = client.delete(f"/api/trading-accounts/{account_id}")

    assert response.status_code == 200

    with client.application.app_context():

        token_record = MT5ConnectorToken.query.filter_by(
            trading_account_id=account_id
        ).first()

        account = db.session.get(
            TradingAccount,
            account_id,
        )

        assert token_record is None
        assert account is None


def test_valid_connector_token_identifies_account(client):

    create_logged_in_user(client, "verify_token@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    assert token_response.status_code == 200

    token = token_response.json["token"]

    response = client.get(
        "/api/trading-accounts/connector/verify",
        headers={
            "Authorization": f"Bearer {token}",
        },
    )

    assert response.status_code == 200
    assert response.json["success"] is True
    assert response.json["account"]["id"] == account_id
    assert response.json["account"]["account_login"] == "12345678"


def test_connector_verification_rejects_invalid_token(client):

    response = client.get(
        "/api/trading-accounts/connector/verify",
        headers={
            "Authorization": "Bearer invalid-token",
        },
    )

    assert response.status_code == 401


def test_connector_verification_rejects_revoked_token(client):

    create_logged_in_user(client, "revoked_verify@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    assert token_response.status_code == 200

    token = token_response.json["token"]

    # Disconnecting the account revokes its token.
    client.post(f"/api/trading-accounts/{account_id}/disconnect")

    response = client.get(
        "/api/trading-accounts/connector/verify",
        headers={
            "Authorization": f"Bearer {token}",
        },
    )

    assert response.status_code == 401


def test_user_can_revoke_own_connector_token(client):

    create_logged_in_user(client, "revoke_own@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    token = token_response.json["token"]

    response = client.post(f"/api/trading-accounts/{account_id}/connector-token/revoke")

    assert response.status_code == 200

    verification = client.get(
        "/api/trading-accounts/connector/verify",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert verification.status_code == 401


def test_another_user_cannot_disconnect_account_with_connector_token(client):

    create_logged_in_user(client, "revoke_owner@example.com")

    response = register_account(client)
    account_id = response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")

    token = token_response.json["token"]

    other_client = client.application.test_client()

    create_logged_in_user(
        other_client,
        "revoke_other@example.com",
    )

    response = other_client.post(
        f"/api/trading-accounts/{account_id}/connector-token/revoke"
    )

    assert response.status_code == 404

    verification = client.get(
        "/api/trading-accounts/connector/verify",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert verification.status_code == 200


def test_mt5_import_registry_prevents_duplicate_positions(client):

    user_id = create_logged_in_user(
        client,
        "mt5_duplicate@example.com",
    )

    with client.application.app_context():

        trade = Trade(
            id="mt5testtrade001",
            user_id=user_id,
            trade_data={"Pair": "XAUUSDm"},
        )

        first_record = MT5ImportedPosition(
            user_id=user_id,
            account_key="a" * 64,
            position_id="3575877761",
            trade_id=trade.id,
        )

        db.session.add(trade)
        db.session.add(first_record)
        db.session.commit()

        duplicate = MT5ImportedPosition(
            user_id=user_id,
            account_key="a" * 64,
            position_id="3575877761",
            trade_id="mt5testtrade002",
        )

        second_trade = Trade(
            id="mt5testtrade002",
            user_id=user_id,
            trade_data={"Pair": "XAUUSDm"},
        )

        db.session.add(second_trade)
        db.session.add(duplicate)

        from sqlalchemy.exc import IntegrityError

        try:
            db.session.commit()
            assert False, "Duplicate MT5 position was accepted."

        except IntegrityError:
            db.session.rollback()

        saved_records = MT5ImportedPosition.query.filter_by(
            user_id=user_id,
            account_key="a" * 64,
            position_id="3575877761",
        ).all()

        assert len(saved_records) == 1


def create_connector(client, email):
    create_logged_in_user(client, email)

    account_response = register_account(client)
    assert account_response.status_code == 201

    account_id = account_response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")
    assert token_response.status_code == 200

    return account_id, token_response.json["token"]


def sample_mt5_position(position_id="3575877761"):
    return {
        "position_id": position_id,
        "symbol": "XAUUSDm",
        "direction": "BUY",
        "opened_at": "2026-12-20T08:00:00+00:00",
        "closed_at": "2026-12-20T09:00:00+00:00",
        "entry_price": 3621.844,
        "exit_price": 3605.253,
        "volume": 0.05,
        "profit": -82.95,
        "commission": 0.0,
        "swap": 0.0,
        "fee": 0.0,
        "contract_size": 100.0,
        "digits": 3,
    }


def test_connector_imports_completed_mt5_position(client):

    user_id = create_logged_in_user(
        client,
        "mt5_import@example.com",
    )

    account_response = register_account(client)
    account_id = account_response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")
    token = token_response.json["token"]

    response = client.post(
        "/api/trading-accounts/connector/import",
        headers={"Authorization": f"Bearer {token}"},
        json={"positions": [sample_mt5_position()]},
    )

    assert response.status_code == 200
    assert response.json["success"] is True
    assert response.json["imported"] == 1
    assert response.json["skipped"] == 0

    with client.application.app_context():

        trades = Trade.query.filter_by(user_id=user_id).all()

        assert len(trades) == 1

        trade = trades[0]
        assert trade.trade_data["Import Source"] == "MT5"
        assert trade.trade_data["Pair"] == "XAUUSDM"
        assert trade.trade_data["Direction"] == "BUY"
        assert trade.trade_data["Profit/Loss"] == -82.95
        assert trade.trade_data["Results"] == "Loss"
        assert trade.trade_data["Stop loss"] is None

        registry = MT5ImportedPosition.query.filter_by(
            user_id=user_id,
        ).all()

        assert len(registry) == 1
        assert registry[0].position_id == "3575877761"


def test_connector_import_skips_previously_imported_position(client):

    user_id = create_logged_in_user(
        client,
        "mt5_import_duplicate@example.com",
    )

    account_response = register_account(client)
    account_id = account_response.json["account"]["id"]

    token_response = client.post(f"/api/trading-accounts/{account_id}/connector-token")
    token = token_response.json["token"]

    payload = {"positions": [sample_mt5_position()]}

    first = client.post(
        "/api/trading-accounts/connector/import",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
    )

    second = client.post(
        "/api/trading-accounts/connector/import",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
    )

    assert first.status_code == 200
    assert first.json["imported"] == 1

    assert second.status_code == 200
    assert second.json["imported"] == 0
    assert second.json["skipped"] == 1

    with client.application.app_context():

        assert Trade.query.filter_by(user_id=user_id).count() == 1

        assert (
            MT5ImportedPosition.query.filter_by(
                user_id=user_id,
            ).count()
            == 1
        )


def test_connector_import_rejects_invalid_token(client):

    response = client.post(
        "/api/trading-accounts/connector/import",
        headers={"Authorization": "Bearer invalid-token"},
        json={"positions": [sample_mt5_position()]},
    )

    assert response.status_code == 401


def test_connector_import_rejects_invalid_position_data(client):

    _, token = create_connector(
        client,
        "mt5_import_invalid@example.com",
    )

    position = sample_mt5_position()
    position["volume"] = -0.05

    response = client.post(
        "/api/trading-accounts/connector/import",
        headers={"Authorization": f"Bearer {token}"},
        json={"positions": [position]},
    )

    assert response.status_code == 400
