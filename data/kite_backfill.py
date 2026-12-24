"""Current-session candle recovery; never synthesizes historical ticks."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
import pandas as pd

from data.market_data_provider import create_market_data_provider

IST = ZoneInfo("Asia/Kolkata")


def backfill_current_session(now=None, provider=None, writer=None):
    now = (now or datetime.now(IST)).astimezone(IST)
    start = datetime.combine(now.date(), time(9, 15), tzinfo=IST)
    # Exclude the still-forming candle.
    end = min(now.replace(second=0, microsecond=0) - timedelta(minutes=1),
              datetime.combine(now.date(), time(15, 29), tzinfo=IST))
    if now.weekday() >= 5 or end < start:
        return 0
    if provider is None:
        provider = create_market_data_provider("kite")
    if writer is None:
        from database.db import upsert_candles
        writer = upsert_candles
    if not provider.authenticate():
        return 0

    def persist(frame):
        if frame.empty:
            return 0
        frame = frame.copy()
        # Adapter contract is naive IST; DB column is TIMESTAMPTZ.
        frame["timestamp"] = pd.to_datetime(frame["timestamp"]).dt.tz_localize(IST)
        frame = frame[(frame["timestamp"] >= start) & (frame["timestamp"] <= end)]
        for col in ("vwap", "oi"):
            if col not in frame:
                frame[col] = 0
        return writer(frame[["timestamp", "symbol", "open", "high", "low",
                             "close", "volume", "vwap", "oi"]])

    futures = provider.fetch_historical_bars("NIFTY-I", start, end)
    count = persist(futures)
    if futures.empty:
        return count
    from config.settings import ATM_RANGE, STRIKE_GAP
    import time as clock
    for symbol in provider.option_symbols(float(futures.iloc[-1]["close"]),
                                          STRIKE_GAP.get("NIFTY", 50), ATM_RANGE):
        clock.sleep(0.4)
        count += persist(provider.fetch_historical_bars(symbol, start, end))
    return count
