"""Kite read-only data adapter. No order execution methods are exposed."""
import os
import re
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
        if symbol in ("NIFTY-I", "BANKNIFTY-I", "FINNIFTY-I"):
            # Only current front-month futures; never silently substitute spot
            # or pretend current contracts cover historical roll periods.
            today = datetime.now(IST).date()
            if _ist(as_of).date() != today:
                raise ValueError("Historical continuous futures require explicit contract mapping")
            futures = [i for i in self.instruments("NFO")
                       if i["name"] == symbol[:-2] and i["instrument_type"] == "FUT"
                       and i["expiry"] >= today]
            if not futures:
                raise LookupError("No active futures contract")
            return min(futures, key=lambda i: i["expiry"])["instrument_token"]
        # Legacy collector aliases encode the actual expiry, not Kite's
        # weekly/monthly naming convention. Resolve against instrument metadata.
        match = re.fullmatch(r"(BANKNIFTY|FINNIFTY|NIFTY)(\d{6})(\d+)(CE|PE)", symbol)
        if match:
            name, expiry_code, strike, side = match.groups()
            expiry = datetime.strptime(expiry_code, "%y%m%d").date()
            matches = [i for i in self.instruments("NFO")
                       if i["name"] == name and i["expiry"] == expiry
                       and i["strike"] == int(strike) and i["instrument_type"] == side]
            if len(matches) != 1:
                raise LookupError("Option alias not uniquely resolved")
            return matches[0]["instrument_token"]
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
        if symbol.endswith("-I") and start.date() != end.date():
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


    def stream(self, symbols, callback, on_reset=None):
        """Start a read-only stream for explicitly resolved instruments.

        Naive KiteTicker timestamps follow the process timezone; convert
        them to IST before handing them to the existing collector.
        """
        from kiteconnect import KiteTicker
        import threading
        if getattr(self, "_ticker", None) is not None:
            raise RuntimeError("Stream already started")
        if not symbols:
            raise ValueError("No instruments to subscribe")
        symbols = list(symbols)
        now = datetime.now(IST)
        mapping = {self.resolve_token(symbol, now): symbol for symbol in symbols}
        if len(mapping) != len(symbols):
            raise ValueError("Duplicate instrument subscriptions")
        key, token = os.getenv("KITE_API_KEY"), os.getenv("KITE_ACCESS_TOKEN")
        if not key or not token:
            raise ValueError("Kite streaming credentials missing")
        ticker = KiteTicker(key, token)
        self._stream_mapping = mapping
        ready = threading.Event()
        previous_volume = {}
        self._ws_connected = False

        def on_connect(ws, response):
            if on_reset is not None:
                on_reset()
            previous_volume.clear()
            tokens = list(mapping)
            ws.subscribe(tokens)
            ws.set_mode(ws.MODE_FULL, tokens)
            self._ws_connected = True
            ready.set()

        def on_close(ws, code, reason):
            self._ws_connected = False
            if on_reset is not None:
                on_reset()

        def on_ticks(ws, ticks):
            for tick in ticks:
                instrument = tick.get("instrument_token")
                if instrument not in mapping:
                    continue
                timestamp = tick.get("exchange_timestamp")
                price = tick.get("last_price")
                if timestamp is None or not price or price <= 0:
                    continue
                timestamp = timestamp.astimezone(IST).replace(tzinfo=None)
                total = tick.get("volume_traded")
                prior = previous_volume.get(instrument)
                volume = max(0, total - prior) if total is not None and prior is not None else 0
                if total is not None:
                    previous_volume[instrument] = total
                depth = tick.get("depth") or {}
                bid = (depth.get("buy") or [{}])[0]
                ask = (depth.get("sell") or [{}])[0]
                ohlc = tick.get("ohlc") or {}
                callback({
                    "symbol": mapping[instrument], "symbol_id": instrument,
                    "timestamp": timestamp, "price": price, "volume": volume,
                    "total_volume": total or 0, "oi": tick.get("oi", 0),
                    "atp": tick.get("average_traded_price", 0),
                    "open": ohlc.get("open", 0), "high": ohlc.get("high", 0),
                    "low": ohlc.get("low", 0), "prev_close": ohlc.get("close", 0),
                    "bid_price": bid.get("price", 0), "bid_qty": bid.get("quantity", 0),
                    "ask_price": ask.get("price", 0), "ask_qty": ask.get("quantity", 0),
                })

        ticker.on_connect = on_connect
        ticker.on_close = on_close
        ticker.on_ticks = on_ticks
        self._ticker = ticker
        try:
            ticker.connect(threaded=True)
            if not ready.wait(15):
                raise TimeoutError("Kite WebSocket connection timed out")
        except Exception:
            self.disconnect()
            raise

    def disconnect(self):
        ticker = getattr(self, "_ticker", None)
        if ticker is not None:
            try:
                ticker.close()
            finally:
                self._ticker = None
                self._ws_connected = False

    @property
    def is_ws_connected(self):
        return getattr(self, "_ws_connected", False)


    def fetch_last_n_bars(self, symbol, n=1, interval="1min"):
        now = datetime.now(IST)
        start = now.replace(hour=9, minute=15, second=0, microsecond=0)
        if now < start:
            return pd.DataFrame()
        return self.fetch_historical_bars(symbol, start, now, interval).tail(n)

    def option_symbols(self, index_price, gap=50, radius=3):
        today = datetime.now(IST).date()
        options = [i for i in self.instruments("NFO")
                   if i["name"] == "NIFTY" and i["instrument_type"] in ("CE", "PE")
                   and i["expiry"] >= today]
        if not options:
            raise LookupError("No active NIFTY options")
        expiry = min(i["expiry"] for i in options)
        atm = round(index_price / gap) * gap
        return [f"NIFTY{expiry:%y%m%d}{int(i['strike'])}{i['instrument_type']}"
                for i in sorted(options, key=lambda x: (x["strike"], x["instrument_type"]))
                if i["expiry"] == expiry and abs(i["strike"] - atm) <= radius * gap]

    def add_stream_symbols(self, symbols):
        if not self.is_ws_connected:
            raise RuntimeError("Kite stream disconnected")
        now = datetime.now(IST)
        additions = {self.resolve_token(s, now): s for s in symbols}
        for token, symbol in additions.items():
            if token in self._stream_mapping and self._stream_mapping[token] != symbol:
                raise ValueError("Conflicting instrument aliases")
        self._stream_mapping.update(additions)
        self._ticker.subscribe(list(additions))
        self._ticker.set_mode(self._ticker.MODE_FULL, list(additions))


    def exit_quote(self, symbol, max_age=30, quantity=1, with_timestamp=False):
        """Return a fresh executable-side bid, or None; never use stale LTP."""
        now = datetime.now(IST)
        token = self.resolve_token(symbol, now)
        exchange = "NSE" if symbol.startswith("NSE:") else "NFO"
        matches = [i for i in self.instruments(exchange) if i["instrument_token"] == token]
        if len(matches) != 1:
            return None
        key = f"{exchange}:{matches[0]['tradingsymbol']}"
        quote = self.quotes([key]).get(key, {})
        stamp = quote.get("timestamp")
        if not isinstance(stamp, datetime) or not 0 <= (datetime.now(IST) - _ist(stamp)).total_seconds() <= max_age:
            return None
        bids = (quote.get("depth") or {}).get("buy") or []
        if not bids or bids[0].get("quantity", 0) < quantity:
            return None
        price = float(bids[0].get("price", 0))
        return ({"price": price, "timestamp": _ist(stamp).isoformat()} if with_timestamp else price) if 0 < price < float("inf") else None
