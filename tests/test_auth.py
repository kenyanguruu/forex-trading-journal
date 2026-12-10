import pytest
from datetime import datetime, timedelta, timezone

from models import User, OTPCode, db
from otp_service import verify_otp, MAX_OTP_ATTEMPTS
from flask import g


@pytest.fixture
def verified_user(client):
    with client.application.app_context():
        user = User(
            name="Samuel Mutisya",
            email="samuel@example.com",
            is_verified=True,
        )
        user.set_password("StrongPass123")
        db.session.add(user)
        db.session.commit()

        return user.id


def test_register_page_loads(client):
    response = client.get("/register")
    assert response.status_code == 200


def test_login_page_loads(client):
    response = client.get("/login")
    assert response.status_code == 200


def test_dashboard_requires_login(client):
    response = client.get("/dashboard")

    assert response.status_code == 302
    assert "/login" in response.location


def test_login_rejects_wrong_password(client, verified_user):
    response = client.post(
        "/login",
        data={
            "email": "samuel@example.com",
            "password": "WrongPassword123",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Invalid email or password." in response.data


def test_login_rejects_unknown_email(client):
    response = client.post(
        "/login",
        data={
            "email": "unknown@example.com",
            "password": "StrongPass123",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Invalid email or password." in response.data


def test_registration_success(client, monkeypatch):
    import app as app_module

    otp_calls = []

    def fake_send_otp(email, purpose):
        otp_calls.append((email, purpose))

    monkeypatch.setattr(
        app_module,
        "create_and_send_otp",
        fake_send_otp,
    )

    response = client.post(
        "/register",
        data={
            "name": "Samuel Mutisya",
            "email": "SAMUEL@example.com",
            "password": "StrongPass123",
            "confirm_password": "StrongPass123",
        },
    )

    assert response.status_code == 302
    assert response.location.endswith("/verify-email")
    assert otp_calls == [("samuel@example.com", "verification")]

    with app_module.app.app_context():
        user = db.session.execute(
            db.select(User).filter_by(email="samuel@example.com")
        ).scalar_one()

        assert user.name == "Samuel Mutisya"
        assert user.is_verified is False
        assert user.check_password("StrongPass123")


def test_registration_rejects_short_password(client):
    response = client.post(
        "/register",
        data={
            "name": "Samuel Mutisya",
            "email": "samuel@example.com",
            "password": "short",
            "confirm_password": "short",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Password must contain at least 12 characters." in response.data


def test_registration_rejects_password_mismatch(client):
    response = client.post(
        "/register",
        data={
            "name": "Samuel Mutisya",
            "email": "samuel@example.com",
            "password": "StrongPass123",
            "confirm_password": "DifferentPass123",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Passwords do not match." in response.data


def test_email_verification_success(client, monkeypatch):
    import app as app_module

    with app_module.app.app_context():
        user = User(
            name="Samuel Mutisya",
            email="samuel@example.com",
            is_verified=False,
        )
        user.set_password("StrongPass123")
        db.session.add(user)
        db.session.commit()

    monkeypatch.setattr(
        app_module,
        "verify_otp",
        lambda email, otp, purpose: (
            email == "samuel@example.com"
            and otp == "123456"
            and purpose == "verification"
        ),
    )

    with client.session_transaction() as session:
        session["pending_verification_email"] = "samuel@example.com"

    response = client.post(
        "/verify-email",
        data={"otp": "123456"},
    )

    assert response.status_code == 302
    assert response.location.endswith("/login")

    with app_module.app.app_context():
        user = db.session.execute(
            db.select(User).filter_by(email="samuel@example.com")
        ).scalar_one()

        assert user.is_verified is True

    with client.session_transaction() as session:
        assert "pending_verification_email" not in session


def test_unverified_user_cannot_login(client):
    import app as app_module

    with app_module.app.app_context():
        user = User(
            name="Samuel Mutisya",
            email="unverified@example.com",
            is_verified=False,
        )
        user.set_password("StrongPass123")
        db.session.add(user)
        db.session.commit()

    response = client.post(
        "/login",
        data={
            "email": "unverified@example.com",
            "password": "StrongPass123",
        },
    )

    assert response.status_code == 302
    assert response.location.endswith("/verify-email")

    with client.session_transaction() as session:
        assert session["pending_verification_email"] == "unverified@example.com"


def test_successful_login_with_otp(client, verified_user, monkeypatch):
    import app as app_module

    otp_calls = []

    monkeypatch.setattr(
        app_module,
        "create_and_send_otp",
        lambda email, purpose: otp_calls.append((email, purpose)),
    )

    response = client.post(
        "/login",
        data={
            "email": "samuel@example.com",
            "password": "StrongPass123",
        },
    )

    assert response.status_code == 302
    assert response.location.endswith("/verify-login")
    assert otp_calls == [("samuel@example.com", "login")]

    monkeypatch.setattr(
        app_module,
        "verify_otp",
        lambda email, otp, purpose: (
            email == "samuel@example.com" and otp == "123456" and purpose == "login"
        ),
    )

    response = client.post(
        "/verify-login",
        data={"otp": "123456"},
    )

    assert response.status_code == 302
    assert response.location.endswith("/")

    # Confirm the user can now access the protected dashboard.
    response = client.get("/dashboard")
    assert response.status_code == 200


def test_logout_ends_user_session(client, verified_user, monkeypatch):
    import app as app_module

    monkeypatch.setattr(
        app_module,
        "create_and_send_otp",
        lambda email, purpose: None,
    )

    monkeypatch.setattr(
        app_module,
        "verify_otp",
        lambda email, otp, purpose: True,
    )

    client.post(
        "/login",
        data={
            "email": "samuel@example.com",
            "password": "StrongPass123",
        },
    )

    client.post(
        "/verify-login",
        data={"otp": "123456"},
    )

    # Confirm the user is logged in.
    response = client.get("/dashboard")
    assert response.status_code == 200

    # Logout requires POST.
    response = client.post("/logout")

    assert response.status_code == 302

    # Confirm the session has ended.
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert "/login" in response.location


def test_verify_login_rejects_invalid_otp(client, verified_user, monkeypatch):
    import app as app_module

    monkeypatch.setattr(
        app_module,
        "verify_otp",
        lambda email, otp, purpose: False,
    )

    with client.session_transaction() as session:
        session["pending_login_email"] = "samuel@example.com"

    response = client.post(
        "/verify-login",
        data={"otp": "999999"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Invalid or expired login verification code." in response.data


def test_google_creates_new_verified_user(client, monkeypatch):
    import app as app_module

    monkeypatch.setattr(
        app_module.google,
        "authorize_access_token",
        lambda: {
            "userinfo": {
                "sub": "google-user-123",
                "email": "google@example.com",
                "email_verified": True,
                "name": "Google User",
            }
        },
    )

    response = client.get("/google/callback")

    assert response.status_code == 302

    with app_module.app.app_context():
        user = User.query.filter_by(email="google@example.com").first()

        assert user is not None
        assert user.name == "Google User"
        assert user.google_id == "google-user-123"
        assert user.is_verified is True

    assert client.get("/dashboard").status_code == 200


def test_google_links_existing_verified_user(client, verified_user, monkeypatch):
    import app as app_module

    monkeypatch.setattr(
        app_module.google,
        "authorize_access_token",
        lambda: {
            "userinfo": {
                "sub": "google-link-123",
                "email": "samuel@example.com",
                "email_verified": True,
                "name": "Samuel Mutisya",
            }
        },
    )

    response = client.get("/google/callback")

    assert response.status_code == 302

    with app_module.app.app_context():
        user = db.session.get(User, verified_user)

        assert user.google_id == "google-link-123"
        assert user.is_verified is True

    assert client.get("/dashboard").status_code == 200


def test_google_rejects_unverified_existing_user(client, monkeypatch):
    import app as app_module

    with app_module.app.app_context():
        user = User(
            name="Samuel Mutisya",
            email="samuel@example.com",
            is_verified=False,
        )
        user.set_password("StrongPass123")
        db.session.add(user)
        db.session.commit()

    monkeypatch.setattr(
        app_module.google,
        "authorize_access_token",
        lambda: {
            "userinfo": {
                "sub": "google-user-456",
                "email": "samuel@example.com",
                "email_verified": True,
                "name": "Samuel Mutisya",
            }
        },
    )

    response = client.get("/google/callback")

    assert response.status_code == 302
    assert response.location.endswith("/login")

    with app_module.app.app_context():
        user = User.query.filter_by(email="samuel@example.com").first()

        assert user.google_id is None
        assert user.is_verified is False


def test_google_rejects_unverified_google_email(client, monkeypatch):
    import app as app_module

    monkeypatch.setattr(
        app_module.google,
        "authorize_access_token",
        lambda: {
            "userinfo": {
                "sub": "google-user-789",
                "email": "google@example.com",
                "email_verified": False,
                "name": "Google User",
            }
        },
    )

    response = client.get(
        "/google/callback",
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Your Google account could not be verified." in response.data

    with app_module.app.app_context():
        user = User.query.filter_by(email="google@example.com").first()

        assert user is None


def create_test_otp():
    """Create a valid OTP record for testing."""
    record = OTPCode(
        email="samuel@example.com",
        purpose="login",
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
    )

    record.set_code("123456")

    db.session.add(record)
    db.session.commit()

    return record.id


def test_failed_otp_attempts_are_saved(client):
    with client.application.app_context():
        record_id = create_test_otp()

        for attempt in range(1, MAX_OTP_ATTEMPTS + 1):
            assert (
                verify_otp(
                    "samuel@example.com",
                    "999999",
                    "login",
                )
                is False
            )

            # Simulate a new request/session.
            db.session.remove()

            record = db.session.get(OTPCode, record_id)

            assert record.attempts == attempt

        assert record.is_used is True


def test_otp_is_blocked_after_five_failed_attempts(client):
    with client.application.app_context():
        record_id = create_test_otp()

        for _ in range(MAX_OTP_ATTEMPTS):
            verify_otp(
                "samuel@example.com",
                "999999",
                "login",
            )

        # Even the correct code must now be rejected.
        assert (
            verify_otp(
                "samuel@example.com",
                "123456",
                "login",
            )
            is False
        )

        record = db.session.get(OTPCode, record_id)

        assert record.attempts == MAX_OTP_ATTEMPTS
        assert record.is_used is True


def test_correct_otp_is_accepted_once(client):
    with client.application.app_context():
        record_id = create_test_otp()

        assert (
            verify_otp(
                "samuel@example.com",
                "123456",
                "login",
            )
            is True
        )

        record = db.session.get(OTPCode, record_id)

        assert record.is_used is True

        # The same code cannot be reused.
        assert (
            verify_otp(
                "samuel@example.com",
                "123456",
                "login",
            )
            is False
        )


def test_expired_otp_is_rejected(client):
    with client.application.app_context():
        record = OTPCode(
            email="samuel@example.com",
            purpose="login",
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )

        record.set_code("123456")

        db.session.add(record)
        db.session.commit()

        assert (
            verify_otp(
                "samuel@example.com",
                "123456",
                "login",
            )
            is False
        )

        db.session.refresh(record)

        assert record.is_used is True


def test_forgot_password_uses_generic_response_for_unknown_email(client):
    response = client.post(
        "/forgot-password",
        data={"email": "unknown@example.com"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"If an eligible account exists for that email" in response.data
    assert b"unknown@example.com" not in response.data


def test_forgot_password_sends_otp_only_to_verified_users(
    client, verified_user, monkeypatch
):
    import app as app_module

    otp_calls = []

    def fake_send_otp(email, purpose):
        otp_calls.append((email, purpose))

    monkeypatch.setattr(
        app_module,
        "create_and_send_otp",
        fake_send_otp,
    )

    response = client.post(
        "/forgot-password",
        data={"email": "samuel@example.com"},
    )

    assert response.status_code == 302
    assert otp_calls == [("samuel@example.com", "password_reset")]

    with client.session_transaction() as session:
        assert session["pending_password_reset_email"] == "samuel@example.com"


def test_forgot_password_does_not_send_otp_to_unverified_user(client, monkeypatch):
    import app as app_module

    with app_module.app.app_context():
        user = User(
            name="Unverified User",
            email="unverified@example.com",
            is_verified=False,
        )
        user.set_password("StrongPass123")
        db.session.add(user)
        db.session.commit()

    otp_calls = []

    monkeypatch.setattr(
        app_module,
        "create_and_send_otp",
        lambda email, purpose: otp_calls.append((email, purpose)),
    )

    response = client.post(
        "/forgot-password",
        data={"email": "unverified@example.com"},
    )

    assert response.status_code == 302
    assert otp_calls == []

    with client.session_transaction() as session:
        assert "pending_password_reset_email" not in session


def test_password_reset_rejects_short_password(client, verified_user):
    with client.session_transaction() as session:
        session["pending_password_reset_email"] = "samuel@example.com"

    response = client.post(
        "/reset-password",
        data={
            "otp": "123456",
            "password": "ShortPass1",
            "confirm_password": "ShortPass1",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Your new password must contain at least 12 characters." in response.data

    with client.application.app_context():
        user = db.session.get(User, verified_user)
        assert user.check_password("StrongPass123")


def test_password_reset_rejects_invalid_otp(client, verified_user, monkeypatch):
    import app as app_module

    monkeypatch.setattr(
        app_module,
        "verify_otp",
        lambda email, otp, purpose: False,
    )

    with client.session_transaction() as session:
        session["pending_password_reset_email"] = "samuel@example.com"

    response = client.post(
        "/reset-password",
        data={
            "otp": "999999",
            "password": "NewStrongPass123",
            "confirm_password": "NewStrongPass123",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"The recovery code is invalid, expired, or has been used." in response.data

    with app_module.app.app_context():
        user = db.session.get(User, verified_user)
        assert user.check_password("StrongPass123")


def test_password_reset_success(client, verified_user, monkeypatch):
    import app as app_module

    otp_calls = []

    def fake_verify_otp(email, otp, purpose):
        otp_calls.append((email, otp, purpose))
        return True

    monkeypatch.setattr(
        app_module,
        "verify_otp",
        fake_verify_otp,
    )

    with client.session_transaction() as session:
        session["pending_password_reset_email"] = "samuel@example.com"

    response = client.post(
        "/reset-password",
        data={
            "otp": "123456",
            "password": "NewStrongPass123",
            "confirm_password": "NewStrongPass123",
        },
    )

    assert response.status_code == 302
    assert response.location.endswith("/login")
    assert otp_calls == [("samuel@example.com", "123456", "password_reset")]

    with client.session_transaction() as session:
        assert "pending_password_reset_email" not in session

    with app_module.app.app_context():
        user = db.session.get(User, verified_user)
        assert user.check_password("NewStrongPass123")
        assert not user.check_password("StrongPass123")


def test_password_reset_invalidates_existing_login_sessions(
    client, verified_user, monkeypatch
):
    import app as app_module

    old_session_client = app_module.app.test_client()
    reset_client = app_module.app.test_client()
    new_session_client = app_module.app.test_client()

    # Create an authenticated session before the password reset.
    with app_module.app.app_context():
        user = db.session.get(User, verified_user)
        old_user_id = user.get_id()

    with old_session_client.session_transaction() as session:
        session["_user_id"] = str(old_user_id)
        session["_fresh"] = True

    # Confirm the old session works before the reset.
    g.pop("_login_user", None)
    response = old_session_client.get("/dashboard")
    assert response.status_code == 200

    # Simulate a valid password-reset OTP.
    monkeypatch.setattr(
        app_module,
        "verify_otp",
        lambda email, otp, purpose: True,
    )

    with reset_client.session_transaction() as session:
        session["pending_password_reset_email"] = "samuel@example.com"

    response = reset_client.post(
        "/reset-password",
        data={
            "otp": "123456",
            "password": "NewStrongPass123",
            "confirm_password": "NewStrongPass123",
        },
    )

    assert response.status_code == 302
    assert response.location.endswith("/login")

    # The password reset must generate a new signed user ID.
    with app_module.app.app_context():
        user = db.session.get(User, verified_user)
        new_user_id = user.get_id()

    assert old_user_id != new_user_id

    # The old authenticated session must now be rejected.
    g.pop("_login_user", None)
    response = old_session_client.get("/dashboard")
    assert response.status_code == 302
    assert "/login" in response.location

    # A new session using the updated identity must work.
    with new_session_client.session_transaction() as session:
        session["_user_id"] = str(new_user_id)
        session["_fresh"] = True

    g.pop("_login_user", None)
    response = new_session_client.get("/dashboard")
    assert response.status_code == 200
