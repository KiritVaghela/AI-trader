"""Connected paper entry preparation. No execution or client price trust."""
from datetime import datetime
from zoneinfo import ZoneInfo
import math
from broker.session_calendar import entry_open

IST = ZoneInfo("Asia/Kolkata")


def prepare_entry(provider, symbol, lots, capital, risk_fraction, now=None):
    fixed_clock = now is not None
    now = now or datetime.now(IST)
    if not entry_open(now):
        raise ValueError("Outside normal market session")
    if type(lots) is not int or lots <= 0:
        raise ValueError("Positive integer lots required")
    if not math.isfinite(capital) or capital <= 0 or not 0 < risk_fraction <= 1:
        raise ValueError("Invalid risk configuration")
    token = provider.resolve_token(symbol, now)
    matches = [i for i in provider.instruments("NFO")
               if i["instrument_token"] == token and i["instrument_type"] in ("CE", "PE")
               and i["expiry"] >= now.date()]
    if len(matches) != 1:
        raise ValueError("Active option not uniquely resolved")
    instrument = matches[0]
    lot_size = int(instrument["lot_size"])
    if lot_size <= 0:
        raise ValueError("Invalid instrument lot size")
    quantity = lots * lot_size
    key = "NFO:" + instrument["tradingsymbol"]
    quote = provider.quotes([key]).get(key, {})
    stamp = quote.get("timestamp")
    if not isinstance(stamp, datetime):
        raise ValueError("Missing quote timestamp")
    stamp = stamp.replace(tzinfo=IST) if stamp.tzinfo is None else stamp.astimezone(IST)
    received_at = now if fixed_clock else datetime.now(IST)
    if not 0 <= (received_at - stamp).total_seconds() <= 30:
        raise ValueError("Stale quote")
    depth = quote.get("depth") or {}
    asks, bids = depth.get("sell") or [], depth.get("buy") or []
    if not asks or not bids:
        raise ValueError("Two-sided quote required")
    ask, bid = float(asks[0]["price"]), float(bids[0]["price"])
    if not all(math.isfinite(x) for x in (ask, bid)) or not 0 < bid <= ask:
        raise ValueError("Invalid quote")
    if asks[0]["quantity"] < quantity:
        raise ValueError("Insufficient displayed ask quantity")
    sl = round(ask * 0.85, 2)
    target = round(ask * 1.5, 2)
    if not 0 < sl < ask < target:
        raise ValueError("Invalid stop or target")
    if ask * quantity > capital or (ask - sl) * quantity > capital * risk_fraction:
        raise ValueError("Capital or planned stop-loss budget exceeded")
    return {"symbol": key, "direction": "CALL" if instrument["instrument_type"] == "CE" else "PUT",
            "strategy": "MANUAL", "quantity": quantity, "lot_size": lot_size,
            "entry_premium": ask, "sl_price": sl, "target_price": target,
            "quote_timestamp": stamp.isoformat()}
