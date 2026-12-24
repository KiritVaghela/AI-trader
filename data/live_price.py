from datetime import datetime
from zoneinfo import ZoneInfo
import math

IST = ZoneInfo("Asia/Kolkata")


def fresh_kite_cache(cache, now, max_age=30):
    result = {}
    for symbol, entry in cache.items():
        try:
            if entry.get("provider") != "kite":
                continue
            stamp = datetime.fromisoformat(entry["exchange_ts"])
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=IST)
            if not 0 <= (now - stamp).total_seconds() <= max_age:
                continue
            price = float(entry["price"])
            bid = float(entry.get("raw_bid", 0))
            if not math.isfinite(price) or price <= 0 or not math.isfinite(bid) or bid < 0:
                continue
            result[symbol] = entry
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return result
