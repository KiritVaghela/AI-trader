"""Read-only production readiness checks; never submits broker orders."""
from datetime import datetime, timezone

def snapshot(kite, expected_user_id):
    if not isinstance(expected_user_id, str) or not expected_user_id.strip():
        raise ValueError("Expected account identity required")
    profile = kite.profile()
    if profile.get("user_id") != expected_user_id:
        raise RuntimeError("Broker account mismatch")
    orders = kite.orders()
    trades = kite.trades()
    positions = kite.positions()
    margins = kite.margins()
    if not isinstance(orders, list) or not isinstance(trades, list):
        raise RuntimeError("Invalid broker order or trade response")
    if not isinstance(positions, dict) or not isinstance(positions.get("net"), list):
        raise RuntimeError("Invalid broker positions response")
    if not isinstance(margins, dict) or not margins:
        raise RuntimeError("Invalid broker margin response")
    return {"observed_at": datetime.now(timezone.utc).isoformat(),
            "orders": orders, "trades": trades, "positions": positions["net"],
            "margins": margins, "live_execution_enabled": False}
