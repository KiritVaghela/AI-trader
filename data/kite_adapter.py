"""Kite read-only data adapter. No order execution methods are exposed."""
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
from kiteconnect import KiteConnect

IST = ZoneInfo("Asia/Kolkata")
INTERVALS = {"1min": "minute", "3min": "3minute", "5min": "5minute",
             "15min": "15minute", "30min": "30minute", "60min": "60minute",
             "eod": "day"}


def _ist(value):
    return value.replace(tzinfo=IST) if value.tzinfo is None else value.astimezone(IST)


class KiteMarketDataAdapter:
    def __init__(self, client=None):
        if os.getenv("OFFLINE_SANDBOX") == "1":
            raise RuntimeError("Kite data disabled in offline sandbox")
        if client is None:
            key = os.getenv("KITE_API_KEY")
            token = os.getenv("KITE_ACCESS_TOKEN")
            if not key or not token:
                raise ValueError("Kite market data credentials missing")
            client = KiteConnect(api_key=key)
            client.set_access_token(token)
        self._client = client
        self._instruments = {}

    def authenticate(self) -> bool:
        self._client.profile()
        return True

    def instruments(self, exchange="NFO"):
        if exchange not in self._instruments:
            self._instruments[exchange] = self._client.instruments(exchange)
        return list(self._instruments[exchange])

    def quotes(self, symbols):
        return self._client.quote(list(symbols))

    def resolve_token(self, symbol, as_of):
        if symbol == "NIFTY-I":
            # Only current front-month futures; never silently substitute spot
            # or pretend current contracts cover historical roll periods.
            today = datetime.now(IST).date()
            if _ist(as_of).date() != today:
                raise ValueError("Historical continuous futures require explicit contract mapping")
            futures = [i for i in self.instruments("NFO")
                       if i["name"] == "NIFTY" and i["instrument_type"] == "FUT"
                       and i["expiry"] >= today]
            if not futures:
                raise LookupError("No active NIFTY futures contract")
            return min(futures, key=lambda i: i["expiry"])["instrument_token"]
        exchange, sep, ticker = symbol.partition(":")
        if not sep or exchange not in ("NSE", "NFO"):
            raise ValueError("Use explicit NSE: or NFO: instrument symbol")
        matches = [i for i in self.instruments(exchange) if i["tradingsymbol"] == ticker]
        if len(matches) != 1:
            raise LookupError("Instrument not uniquely resolved")
        return matches[0]["instrument_token"]

    def fetch_historical_bars(self, symbol, start, end, interval="1min"):
        if interval not in INTERVALS:
            raise ValueError("Unsupported Kite candle interval")
        start, end = _ist(start), _ist(end)
        if start > end:
            raise ValueError("Invalid candle date range")
        if symbol == "NIFTY-I" and start.date() != end.date():
            raise ValueError("Continuous futures roll mapping not implemented")
        token = self.resolve_token(symbol, start)
        rows = []
        cursor = start
        while cursor <= end:
            stop = min(cursor + timedelta(days=30), end)
            rows.extend(self._client.historical_data(
                token, cursor, stop, INTERVALS[interval], oi=True))
            if stop == end:
                break
            cursor = stop
        if not rows:
            return pd.DataFrame(columns=["timestamp", "symbol", "open", "high", "low", "close", "volume", "oi"])
        frame = pd.DataFrame(rows).rename(columns={"date": "timestamp"})
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True).dt.tz_convert(IST).dt.tz_localize(None)
        frame["symbol"] = symbol
        return frame.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)
