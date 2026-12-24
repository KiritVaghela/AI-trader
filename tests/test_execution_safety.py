from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from broker.base_adapter import OrderStatus, OrderResponse
from broker.paper_adapter import PaperAdapter
from broker.order_manager import OrderManager


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setenv("TRADE_MODE", "paper")
    monkeypatch.setenv("ORDER_CONFIRMATION", "manual")
    monkeypatch.setenv("MAX_DAILY_LOSS", "-5000")
    monkeypatch.setenv("MAX_TRADES_PER_DAY", "1")
    monkeypatch.setenv("MAX_CONCURRENT_POSITIONS", "1")
    m = OrderManager()
    m.connect()
    return m


def signal():
    return {"symbol": "NIFTY26122925250CE", "direction": "CALL",
            "quantity": 65, "entry_premium": 100, "sl_price": 85,
            "target_price": 150}


def test_invalid_paper_orders():
    adapter = PaperAdapter()
    assert adapter.buy("X", 65, 100).status == OrderStatus.REJECTED
    adapter.authenticate()
    assert adapter.buy("X", 65, 0).status == OrderStatus.REJECTED
    assert adapter.buy("X", -1, 100).status == OrderStatus.REJECTED
    assert adapter.sell("X", 65, 100).status == OrderStatus.REJECTED
    assert adapter.buy("X", 65, 100).status == OrderStatus.COMPLETE
    assert adapter.sell("X", 66, 100).status == OrderStatus.REJECTED
    assert adapter.get_positions()[0].quantity == 65


def test_expired_confirmation(manager):
    assert manager.submit_signal(signal())["action"] == "queued"
    manager._pending_signals[0]["received_at"] = (
        datetime.now() - timedelta(seconds=61)).isoformat()
    assert manager.confirm_signal(0)["action"] == "rejected"
    assert not manager.open_positions


def test_open_order_not_a_fill(manager):
    manager._adapter.buy = Mock(return_value=OrderResponse(
        order_id="pending", status=OrderStatus.OPEN))
    manager.submit_signal(signal())
    assert manager.confirm_signal(0)["action"] != "executed"
    assert not manager.open_positions


def test_daily_limit_and_kill_switch(manager):
    manager.submit_signal(signal())
    assert manager.confirm_signal(0)["action"] == "executed"
    result = manager.kill_switch()
    assert result["positions_closed"] == 1
    assert result["positions_remaining"] == 0
    manager.resume()
    assert manager.submit_signal(signal())["action"] == "rejected"


def test_loss_limit_resume(manager):
    manager._daily_pnl = -5000
    manager._halted = True
    assert manager.resume()["halted"] is True


def test_live_initialization_blocked(monkeypatch):
    monkeypatch.setenv("TRADE_MODE", "zerodha")
    with pytest.raises(RuntimeError):
        OrderManager()
