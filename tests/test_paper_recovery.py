import copy
import pytest
from broker.order_manager import OrderManager


class MemoryStore:
    def __init__(self):
        self.revision = 0
        self.payload = None
        self.fail = False

    def initialize(self):
        pass

    def load(self):
        return self.revision, copy.deepcopy(self.payload)

    def save(self, revision, payload):
        if self.fail or revision != self.revision:
            raise RuntimeError("write failure")
        self.revision += 1
        self.payload = copy.deepcopy(payload)
        return self.revision


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setenv("TRADE_MODE", "paper")
    monkeypatch.setenv("CONNECTED_PAPER_ONLY", "1")
    monkeypatch.setenv("INITIAL_CAPITAL", "50000")
    monkeypatch.setenv("RISK_PER_TRADE", "0.01")
    monkeypatch.setenv("MAX_DAILY_LOSS", "-5000")
    monkeypatch.setenv("MAX_TRADES_PER_DAY", "5")
    monkeypatch.setenv("MAX_CONCURRENT_POSITIONS", "1")
    store = MemoryStore()
    manager = OrderManager()
    manager.initialize_persistence(store)
    manager.connect()
    return manager, store


def signal():
    return {"symbol": "NFO:TESTCE", "direction": "CALL", "quantity": 65,
            "entry_premium": 20, "sl_price": 17, "target_price": 30}


def test_restart_restores_holding_and_counter(setup):
    manager, store = setup
    assert manager.enter_connected_paper(signal())["action"] == "executed"
    restored = OrderManager()
    restored.initialize_persistence(store)
    restored.connect()
    assert restored.trade_count == 1
    assert restored.is_halted
    assert len(restored.open_positions) == 1
    assert restored.adapter.get_positions()[0].quantity == 65
    assert not restored.adapter.get_orders_today()


def test_write_failure_halts(setup):
    manager, store = setup
    store.fail = True
    assert manager.enter_connected_paper(signal())["action"] == "uncertain"
    assert manager.is_halted
    assert manager.resume()["halted"]
    assert manager.enter_connected_paper(signal())["action"] == "rejected"


def test_emergency_survives_restart(setup):
    manager, store = setup
    manager.enter_connected_paper(signal())
    manager.kill_switch()
    restored = OrderManager()
    restored.initialize_persistence(store)
    restored.connect()
    assert restored.resume()["halted"]
    restored.check_sl_target("NFO:TESTCE", 19)
    assert not restored.open_positions
    assert restored.daily_pnl == -65
