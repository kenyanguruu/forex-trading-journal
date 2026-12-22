import argparse
import os
import sys
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import MetaTrader5 as mt5
import requests
from dotenv import load_dotenv

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

JOURNAL_API_URL = os.getenv("JOURNAL_API_URL", "").strip().rstrip("/")
CONNECTOR_TOKEN = os.getenv("MT5_CONNECTOR_TOKEN", "").strip()

MT5_TERMINAL_PATH = os.getenv(
    "MT5_TERMINAL_PATH",
    r"C:\Program Files\MetaTrader 5\terminal64.exe",
).strip()

# First import: 1 January 2026 through the current date.
HISTORY_START = datetime(2026, 1, 1, tzinfo=timezone.utc)

BATCH_SIZE = 500


def validate_configuration():

    if not JOURNAL_API_URL:
        raise ValueError("JOURNAL_API_URL is missing from .env.")

    if not CONNECTOR_TOKEN:
        raise ValueError("MT5_CONNECTOR_TOKEN is missing from .env.")

    parsed_url = urlparse(JOURNAL_API_URL)

    if not parsed_url.hostname:
        raise ValueError("The journal API URL is invalid.")

    is_local = parsed_url.hostname in ("localhost", "127.0.0.1")

    if parsed_url.scheme != "https" and not (is_local and parsed_url.scheme == "http"):
        raise ValueError("The journal URL must use HTTPS.")

    if not Path(MT5_TERMINAL_PATH).is_file():
        raise FileNotFoundError(f"MT5 terminal was not found: {MT5_TERMINAL_PATH}")


# --------------------------------------------------
# JOURNAL AUTHENTICATION
# --------------------------------------------------


def verify_connector():

    url = f"{JOURNAL_API_URL}/api/trading-accounts/connector/verify"

    response = requests.get(
        url,
        headers={
            "Authorization": f"Bearer {CONNECTOR_TOKEN}",
            "Accept": "application/json",
        },
        timeout=(5, 20),
    )

    if response.status_code == 401:
        raise PermissionError(
            "Connector authentication failed. Check the connector token."
        )

    response.raise_for_status()

    data = response.json()

    if not data.get("success") or not data.get("account"):
        raise RuntimeError("The journal returned invalid account information.")

    return data["account"]


# --------------------------------------------------
# MT5 CONNECTION AND ACCOUNT VERIFICATION
# --------------------------------------------------


def connect_to_mt5():

    if not mt5.initialize(path=MT5_TERMINAL_PATH):
        raise RuntimeError(f"MT5 initialization failed: {mt5.last_error()}")

    account_info = mt5.account_info()

    if account_info is None:
        raise RuntimeError(f"Unable to read MT5 account: {mt5.last_error()}")

    return account_info


def verify_account_match(account_info, registered_account):

    if str(account_info.login) != str(registered_account["account_login"]):
        raise PermissionError(
            "The logged-in MT5 account does not match the registered account."
        )

    if str(account_info.server) != str(registered_account["server"]):
        raise PermissionError(
            "The logged-in MT5 server does not match the registered account."
        )

    print("\nAccount verification successful.")
    print(f"MT5 Login: {account_info.login}")
    print(f"MT5 Server: {account_info.server}")
    print(f"Broker: {account_info.company}")
    print(f"Account Currency: {account_info.currency}")


# --------------------------------------------------
# READ AND GROUP HISTORICAL DEALS
# --------------------------------------------------


def read_historical_deals():

    end_time = datetime.now(timezone.utc)

    print("\nReading MT5 history...")
    print(f"From: {HISTORY_START.isoformat()}")
    print(f"To:   {end_time.isoformat()}")

    deals = mt5.history_deals_get(
        HISTORY_START,
        end_time,
    )

    if deals is None:
        raise RuntimeError(f"Unable to retrieve MT5 history: {mt5.last_error()}")

    print(f"Raw MT5 deal records: {len(deals)}")

    grouped = defaultdict(list)

    ignored_account_operations = 0

    for deal in deals:

        # Only BUY and SELL trading deals are relevant.
        if deal.type not in (
            mt5.DEAL_TYPE_BUY,
            mt5.DEAL_TYPE_SELL,
        ):
            ignored_account_operations += 1
            continue

        position_id = int(deal.position_id or 0)

        if position_id <= 0:
            ignored_account_operations += 1
            continue

        grouped[position_id].append(deal)

    print(f"Position groups found: {len(grouped)}")
    print(f"Non-trading/account records ignored: {ignored_account_operations}")

    return grouped


# --------------------------------------------------
# CONVERT COMPLETED POSITIONS INTO JOURNAL RECORDS
# --------------------------------------------------


def build_completed_positions(grouped):

    completed = []
    skipped_open = 0
    skipped_unsupported = 0
    skipped_invalid = 0

    for position_id, position_deals in grouped.items():

        position_deals = sorted(
            position_deals,
            key=lambda deal: (deal.time, deal.ticket),
        )

        # INOUT and OUT_BY require special lifecycle handling.
        # Do not import them inaccurately.
        if any(
            deal.entry
            in (
                mt5.DEAL_ENTRY_INOUT,
                mt5.DEAL_ENTRY_OUT_BY,
            )
            for deal in position_deals
        ):
            skipped_unsupported += 1
            continue

        entry_deals = [
            deal for deal in position_deals if deal.entry == mt5.DEAL_ENTRY_IN
        ]

        exit_deals = [
            deal for deal in position_deals if deal.entry == mt5.DEAL_ENTRY_OUT
        ]

        if not entry_deals:
            skipped_invalid += 1
            continue

        if not exit_deals:
            skipped_open += 1
            continue

        symbols = {deal.symbol for deal in position_deals}

        entry_directions = {deal.type for deal in entry_deals}

        if len(symbols) != 1 or len(entry_directions) != 1:
            skipped_invalid += 1
            continue

        symbol = next(iter(symbols))
        entry_direction = next(iter(entry_directions))

        if entry_direction == mt5.DEAL_TYPE_BUY:
            direction = "BUY"
        elif entry_direction == mt5.DEAL_TYPE_SELL:
            direction = "SELL"
        else:
            skipped_invalid += 1
            continue

        entry_volume = sum(float(deal.volume) for deal in entry_deals)
        exit_volume = sum(float(deal.volume) for deal in exit_deals)

        # Only import fully closed positions.
        # This also supports positions closed in several partial exits.
        if not math.isclose(
            entry_volume,
            exit_volume,
            rel_tol=1e-8,
            abs_tol=1e-8,
        ):
            skipped_open += 1
            continue

        if entry_volume <= 0:
            skipped_invalid += 1
            continue

        entry_price = (
            sum(float(deal.price) * float(deal.volume) for deal in entry_deals)
            / entry_volume
        )

        exit_price = (
            sum(float(deal.price) * float(deal.volume) for deal in exit_deals)
            / exit_volume
        )

        if entry_price <= 0 or exit_price <= 0:
            skipped_invalid += 1
            continue

        opened_at = datetime.fromtimestamp(
            min(deal.time for deal in entry_deals),
            timezone.utc,
        )

        closed_at = datetime.fromtimestamp(
            max(deal.time for deal in exit_deals),
            timezone.utc,
        )

        # Include all deal-level realized charges and results,
        # including entry commissions and partial exit charges.
        profit = sum(float(deal.profit) for deal in position_deals)
        commission = sum(float(deal.commission) for deal in position_deals)
        swap = sum(float(deal.swap) for deal in position_deals)
        fee = sum(float(getattr(deal, "fee", 0.0)) for deal in position_deals)

        symbol_info = mt5.symbol_info(symbol)

        contract_size = (
            float(symbol_info.trade_contract_size) if symbol_info is not None else None
        )

        digits = int(symbol_info.digits) if symbol_info is not None else None

        completed.append(
            {
                "position_id": str(position_id),
                "symbol": symbol,
                "direction": direction,
                "opened_at": opened_at.isoformat(),
                "closed_at": closed_at.isoformat(),
                "entry_price": entry_price,
                "exit_price": exit_price,
                "volume": entry_volume,
                "profit": profit,
                "commission": commission,
                "swap": swap,
                "fee": fee,
                "contract_size": contract_size,
                "digits": digits,
            }
        )

    print("\nPosition processing results:")
    print(f"Completed positions ready: {len(completed)}")
    print(f"Open/incomplete positions skipped: {skipped_open}")
    print(f"Unsupported position types skipped: {skipped_unsupported}")
    print(f"Invalid position groups skipped: {skipped_invalid}")

    return completed


# --------------------------------------------------
# DRY-RUN SUMMARY
# --------------------------------------------------


def show_preview(positions):

    total_net = sum(
        item["profit"] + item["commission"] + item["swap"] + item["fee"]
        for item in positions
    )

    print("\nIMPORT PREVIEW")
    print("------------------------------")
    print(f"Completed positions: {len(positions)}")
    print(f"Combined realized P/L: {total_net:.2f}")
    print("\nMost recent five positions:")

    for item in positions[-5:]:

        net = item["profit"] + item["commission"] + item["swap"] + item["fee"]

        print(
            f"ID: {item['position_id']} | "
            f"{item['symbol']} | "
            f"{item['direction']} | "
            f"Volume: {item['volume']} | "
            f"Net P/L: {net:.2f}"
        )


# --------------------------------------------------
# UPLOAD COMPLETED POSITIONS
# --------------------------------------------------


def upload_positions(positions):

    url = f"{JOURNAL_API_URL}/api/trading-accounts/connector/import"

    headers = {
        "Authorization": f"Bearer {CONNECTOR_TOKEN}",
        "Accept": "application/json",
    }

    total_imported = 0
    total_skipped = 0

    for start in range(0, len(positions), BATCH_SIZE):

        batch = positions[start : start + BATCH_SIZE]

        response = requests.post(
            url,
            headers=headers,
            json={"positions": batch},
            timeout=(10, 120),
        )

        if response.status_code == 401:
            raise PermissionError(
                "Import rejected. The connector token may have been revoked."
            )

        response.raise_for_status()

        result = response.json()

        if not result.get("success"):
            raise RuntimeError(f"Journal import failed: {result}")

        imported = int(result.get("imported", 0))
        skipped = int(result.get("skipped", 0))

        total_imported += imported
        total_skipped += skipped

        print(f"Batch complete: imported {imported}, skipped {skipped}.")

    print("\nSYNCHRONIZATION COMPLETE")
    print("------------------------------")
    print(f"New positions imported: {total_imported}")
    print(f"Previously imported positions skipped: {total_skipped}")


# --------------------------------------------------
# MAIN
# --------------------------------------------------


def main():

    parser = argparse.ArgumentParser(
        description="Read and synchronize MT5 history with the trading journal."
    )

    parser.add_argument(
        "--sync",
        action="store_true",
        help="Upload completed MT5 positions to the journal.",
    )

    args = parser.parse_args()

    try:

        validate_configuration()

        print("Verifying journal connector credentials...")

        registered_account = verify_connector()

        print("Journal authentication successful.")

        print("\nConnecting to MetaTrader 5...")

        account_info = connect_to_mt5()

        verify_account_match(
            account_info,
            registered_account,
        )

        grouped = read_historical_deals()

        positions = build_completed_positions(grouped)

        show_preview(positions)

        if not args.sync:
            print("\nDRY RUN ONLY: Nothing has been uploaded.")
            print("Review the results before running with --sync.")
            return 0

        if not positions:
            print("\nNo completed positions are available to import.")
            return 0

        print("\nUploading completed positions to the journal...")

        upload_positions(positions)

        return 0

    except requests.RequestException as error:

        print(f"\nJournal communication error: {error}")
        return 1

    except (
        ValueError,
        FileNotFoundError,
        PermissionError,
        RuntimeError,
    ) as error:

        print(f"\nERROR: {error}")
        return 1

    except Exception as error:

        print(f"\nUnexpected error: {error}")
        return 1

    finally:
        mt5.shutdown()


if __name__ == "__main__":
    sys.exit(main())
