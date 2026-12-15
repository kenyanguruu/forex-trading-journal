import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# Load the private Neon connection settings before importing the app.
load_dotenv(".env.neon")

from app import app
from models import db, User, Trade
from sqlalchemy import text

SOURCE_DB = Path("instance/trading_journal.db")


def parse_datetime(value):
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)

    return result


def migrate():
    if not SOURCE_DB.exists():
        raise FileNotFoundError(f"Local database not found: {SOURCE_DB}")

    # Read the local SQLite database without modifying it.
    source = sqlite3.connect(f"file:{SOURCE_DB.as_posix()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row

    users = source.execute(
        "SELECT id, name, email, google_id, password_hash, "
        "is_verified, created_at FROM users"
    ).fetchall()

    trades = source.execute("SELECT id, user_id, trade_data FROM trades").fetchall()

    source.close()

    print(f"Local users: {len(users)}")
    print(f"Local trades: {len(trades)}")

    with app.app_context():
        # Create the database tables if they do not exist.
        db.create_all()

        # Never overwrite or mix with existing Neon data.
        remote_users = db.session.query(User).count()
        remote_trades = db.session.query(Trade).count()

        print(f"Neon users before migration: {remote_users}")
        print(f"Neon trades before migration: {remote_trades}")

        if remote_users != 0 or remote_trades != 0:
            raise RuntimeError(
                "Neon already contains users or trades. "
                "Migration stopped to protect existing data."
            )

        try:
            for row in users:
                db.session.add(
                    User(
                        id=row["id"],
                        name=row["name"],
                        email=row["email"],
                        google_id=row["google_id"],
                        password_hash=row["password_hash"],
                        is_verified=bool(row["is_verified"]),
                        created_at=parse_datetime(row["created_at"]),
                    )
                )

            db.session.flush()

            for row in trades:
                db.session.add(
                    Trade(
                        id=row["id"],
                        user_id=row["user_id"],
                        trade_data=json.loads(row["trade_data"]),
                    )
                )

            # Reset the PostgreSQL user ID sequence.
            db.session.execute(text("""
                    SELECT setval(
                        pg_get_serial_sequence('users', 'id'),
                        COALESCE(MAX(id), 1),
                        COUNT(*) > 0
                    )
                    FROM users
                """))

            db.session.commit()

        except Exception:
            db.session.rollback()
            raise

        print("\nMigration completed.")
        print(f"Neon users: {db.session.query(User).count()}")
        print(f"Neon trades: {db.session.query(Trade).count()}")


if __name__ == "__main__":
    migrate()
