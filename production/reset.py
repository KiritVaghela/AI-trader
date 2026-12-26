"""Run as a one-off job with the live worker stopped. No order API calls."""
import os
import sys
from datetime import datetime
from pathlib import Path

from .service import IST, Journal, reset_flat


def main(confirmation):
    from kiteconnect import KiteConnect
    if os.getenv("LIVE_MODE") != "observe":
        raise RuntimeError("Reset requires observe mode")
    kite = KiteConnect(api_key=Path("/run/secrets/kite_key").read_text().strip(), timeout=5)
    kite.set_access_token(Path("/run/secrets/kite_token").read_text().strip())
    journal = Journal("/state/live.db", os.environ["KITE_USER_ID"])
    try:
        reset_flat(journal, kite, datetime.now(IST).date().isoformat(), confirmation)
    finally:
        journal.close()


if __name__ == "__main__":
    main(sys.argv[1])
