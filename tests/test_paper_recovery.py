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
def setup(monkeypatch, request):
    import tempfile
    import json
    from pathlib import Path
    calendar_dir = tempfile.TemporaryDirectory()
    request.addfinalizer(calendar_dir.cleanup)
    calendar_path = Path(calendar_dir.name) / "sessions.json"
    calendar_path.write_text(json.dumps({"sessions": {"2026-12-23": {"open":"09:15","entry_cutoff":"15:15","close":"15:30"}}}))
    monkeypatch.setenv("NSE_SESSION_FILE", str(calendar_path))
    monkeypatch.setenv("OFFLINE_SANDBOX", "1")
    monkeypatch.setenv("TRADE_MODE", "paper")
    monkeypatch.setenv("CONNECTED_PAPER_ONLY", "1")
    monkeypatch.setenv("INITIAL_CAPITAL", "50000")
    monkeypatch.setenv("RISK_PER_TRADE", "0.01")
    monkeypatch.setenv("MAX_DAILY_LOSS", "-5000")
    monkeypatch.setenv("MAX_TRADES_PER_DAY", "5")
    monkeypatch.setenv("MAX_CONCURRENT_POSITIONS", "1")
    from unittest.mock import patch
    from datetime import datetime
    from zoneinfo import ZoneInfo
    clock = patch("broker.order_manager.datetime", wraps=datetime)
    mocked = clock.start()
    mocked.now.side_effect = lambda tz=None: datetime(2026, 12, 23, 11, 0, tzinfo=tz)
    request.addfinalizer(clock.stop)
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
    assert manager.enter_connected_paper(signal(), request_id="test-entry")["action"] == "executed"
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
    assert manager.enter_connected_paper(signal(), request_id="test-entry")["action"] == "uncertain"
    assert manager.is_halted
    assert manager.resume()["halted"]
    assert manager.enter_connected_paper(signal(), request_id="test-entry")["action"] == "uncertain"


def test_emergency_survives_restart(setup):
    manager, store = setup
    manager.enter_connected_paper(signal(), request_id="test-entry")
    manager.kill_switch()
    restored = OrderManager()
    restored.initialize_persistence(store)
    restored.connect()
    assert restored.resume()["halted"]
    restored.check_sl_target("NFO:TESTCE", 19)
    assert not restored.open_positions
    assert restored.daily_pnl == -65


def test_duplicate_request_survives_restart(setup):
    manager, store = setup
    first = manager.enter_connected_paper(signal(), request_id="unique")
    assert first["action"] == "executed"
    restored = OrderManager()
    restored.initialize_persistence(store)
    restored.connect()
    duplicate = restored.enter_connected_paper(signal(), request_id="unique")
    assert duplicate == {"action": "duplicate", "order_id": first["order_id"]}
    assert restored.trade_count == 1


def test_concurrent_duplicate_requests(setup):
    from concurrent.futures import ThreadPoolExecutor
    manager, store = setup
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: manager.enter_connected_paper(
            signal(), request_id="same-request"), range(4)))
    assert sum(r["action"] == "executed" for r in results) == 1
    assert sum(r["action"] == "duplicate" for r in results) == 3
    assert manager.trade_count == 1


def test_failed_commit_does_not_publish_holding(setup):
    manager, store = setup
    store.fail = True
    result = manager.enter_connected_paper(signal(), request_id="failed")
    assert result["action"] == "uncertain"
    assert manager.trade_count == 0
    assert not manager.open_positions
    assert not manager.adapter.get_positions()


def test_request_payload_conflict(setup):
    manager, store = setup
    assert manager.enter_connected_paper(signal(), request_id="key")["action"] == "executed"
    changed = dict(signal(), quantity=130)
    result = manager.enter_connected_paper(changed, request_id="key")
    assert result["action"] == "rejected"
    assert manager.trade_count == 1


def test_failed_exit_commit_preserves_holding(setup):
    manager, store = setup
    result = manager.enter_connected_paper(signal(), request_id="entry")
    store.fail = True
    assert manager.exit_position(result["order_id"], price=19)["action"] == "uncertain"
    assert len(manager.open_positions) == 1
    assert manager.daily_pnl == 0


def test_api_replay_without_quote_after_restart(setup):
    manager, store = setup
    intent = {"symbol": "NFO:TESTCE", "lots": 1}
    prepared = dict(signal(), api_intent=intent)
    assert manager.replay_connected_entry("api-key", **intent) is None
    result = manager.enter_connected_paper(prepared, request_id="api-key")
    assert result["action"] == "executed"
    restored = OrderManager()
    restored.initialize_persistence(store)
    restored.connect()
    assert restored.replay_connected_entry("api-key", **intent) == {
        "action": "duplicate", "order_id": result["order_id"]}
    assert restored.replay_connected_entry("api-key", "NFO:TESTCE", 2)["action"] == "rejected"
    assert restored.trade_count == 1


def test_api_replay_fails_closed_on_persistence_failure(setup):
    manager, store = setup
    store.fail = True
    prepared = dict(signal(), api_intent={"symbol": "NFO:TESTCE", "lots": 1})
    assert manager.enter_connected_paper(prepared, request_id="failed-api")["action"] == "uncertain"
    assert manager.replay_connected_entry("failed-api", "NFO:TESTCE", 1)["action"] == "uncertain"


@pytest.mark.parametrize("stamp", [None, "2026-12-23T10:59:29+05:30",
                                  "2026-12-23T11:00:01+05:30",
                                  "2026-12-23T11:00:00"])
def test_connected_entry_rejects_invalid_quote_timestamp(setup, monkeypatch, stamp):
    manager, store = setup
    monkeypatch.setenv("OFFLINE_SANDBOX", "0")
    result = manager.enter_connected_paper(dict(signal(), quote_timestamp=stamp),
                                           request_id="stale")
    assert result["action"] == "rejected"
    assert not manager.open_positions
    assert manager.trade_count == 0


def test_connected_entry_accepts_fresh_quote_timestamp(setup, monkeypatch):
    manager, store = setup
    monkeypatch.setenv("OFFLINE_SANDBOX", "0")
    result = manager.enter_connected_paper(
        dict(signal(), quote_timestamp="2026-12-23T10:59:50+05:30"),
        request_id="fresh")
    assert result["action"] == "executed"


@pytest.mark.parametrize("price,reason", [(16,"SL_HIT"),(30,"TARGET_HIT")])
def test_phase10_automatic_exit(setup,monkeypatch,price,reason):
    manager,store=setup
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    stamp="2026-12-23T11:00:00+05:30"
    assert manager.enter_connected_paper(dict(signal(),quote_timestamp=stamp),request_id="auto")["action"]=="executed"
    manager.check_sl_target("NFO:TESTCE",price,quote_timestamp=stamp)
    assert not manager.open_positions
    assert manager.closed_positions[0].exit_reason==reason
    assert manager.daily_pnl==(price-20)*65


def test_phase10_trailing_exit(setup,monkeypatch):
    manager,store=setup
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    stamp="2026-12-23T11:00:00+05:30"
    assert manager.enter_connected_paper(dict(signal(),quote_timestamp=stamp),request_id="trail")["action"]=="executed"
    manager.check_sl_target("NFO:TESTCE",24,quote_timestamp=stamp)
    assert manager.open_positions[0].sl_price==pytest.approx(22.8)
    manager.check_sl_target("NFO:TESTCE",22,quote_timestamp=stamp)
    assert not manager.open_positions
    assert manager.daily_pnl==130


@pytest.mark.parametrize("stamp",[None,"2026-12-23T10:59:29+05:30","2026-12-23T11:00:01+05:30","2026-12-23T11:00:00"])
def test_phase10_reject_invalid_exit_quote(setup,monkeypatch,stamp):
    manager,store=setup
    result=manager.enter_connected_paper(signal(),request_id="exit")
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    assert manager.exit_position(result["order_id"],price=16,quote_timestamp=stamp)["action"]=="rejected"
    manager.check_sl_target("NFO:TESTCE",16,quote_timestamp=stamp)
    assert len(manager.open_positions)==1
    assert manager.daily_pnl==0


@pytest.mark.parametrize("hour,minute,closed",[(15,15,True),(15,29,True),(15,30,False)])
def test_phase10_session_exit(setup,monkeypatch,hour,minute,closed):
    from datetime import datetime
    from unittest.mock import patch
    manager,store=setup
    assert manager.enter_connected_paper(signal(),request_id="session")["action"]=="executed"
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    with patch("broker.order_manager.datetime",wraps=datetime) as clock:
        clock.now.side_effect=lambda tz=None:datetime(2026,12,23,hour,minute,tzinfo=tz)
        stamp=f"2026-12-23T{hour:02d}:{minute:02d}:00+05:30"
        manager.check_sl_target("NFO:TESTCE",20,quote_timestamp=stamp)
    assert bool(manager.closed_positions)==closed
    if closed:
        assert manager.closed_positions[0].exit_reason=="SESSION_EXIT"
    else:
        assert len(manager.open_positions)==1


def test_phase10_cost_reporting(setup):
    from broker.paper_costs import estimate_cost
    manager,store=setup
    result=manager.enter_connected_paper(signal(),request_id="cost")
    assert manager.exit_position(result["order_id"],price=25)["action"]=="executed"
    row=manager.to_dict()["closed_positions"][0]
    assert row["pnl"]==325
    assert row["estimated_cost"]==estimate_cost(20,25,65)
    assert row["estimated_cost"]>40
    assert row["estimated_net_pnl"]==round(325-row["estimated_cost"],2)
