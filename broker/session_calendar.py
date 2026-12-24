"""Explicit reviewed session dates; unknown dates never authorize connected entries."""
import json
import os
from datetime import time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def session(now):
    if now.tzinfo is None:
        return None
    now = now.astimezone(IST)
    if os.getenv("OFFLINE_SANDBOX") == "1":
        return (time(9, 15), time(15, 15), time(15, 30)) if now.weekday() < 5 else None
    try:
        with open(os.getenv("NSE_SESSION_FILE", "/app/config/nse_sessions.json"), encoding="utf-8") as f:
            row = json.load(f)["sessions"].get(now.date().isoformat())
        if not row:
            return None
        start, cutoff, close = (time.fromisoformat(row[k]) for k in ("open", "entry_cutoff", "close"))
        if not start < cutoff < close or any(t.tzinfo is not None for t in (start, cutoff, close)):
            return None
        return start, cutoff, close
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def entry_open(now):
    bounds = session(now)
    return bool(bounds and bounds[0] <= now.astimezone(IST).time() < bounds[1])


def market_open(now):
    bounds = session(now)
    return bool(bounds and bounds[0] <= now.astimezone(IST).time() < bounds[2])


def exit_due(now):
    bounds = session(now)
    return bool(bounds and now.astimezone(IST).time() >= bounds[1])
