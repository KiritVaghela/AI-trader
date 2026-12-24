"""HTTP contract tests; all market data and execution calls are mocked."""
from unittest.mock import Mock
import pytest


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("TRADE_MODE", "paper")
    monkeypatch.setenv("ORDER_CONFIRMATION", "manual")
    monkeypatch.setenv("OFFLINE_SANDBOX", "1")
    from backend import app as backend
    monkeypatch.setattr(backend, "_paper_master_cache", None)
    monkeypatch.setattr(backend, "_broker_rate_buckets", {})
    monkeypatch.setenv("OFFLINE_SANDBOX", "0")
    monkeypatch.setenv("CONNECTED_PAPER_ONLY", "1")
    monkeypatch.setenv("ENABLE_CONNECTED_PAPER_ENTRY", "1")
    manager = Mock()
    manager.replay_connected_entry.return_value = None
    manager.enter_connected_paper.return_value = {
        "action": "executed", "order_id": "PAPER-test"}
    provider = Mock()
    factory = Mock(return_value=provider)
    prepare = Mock(return_value={"symbol": "NFO:TESTCE", "quantity": 65})
    monkeypatch.setattr(backend, "order_manager", manager)
    monkeypatch.setattr("data.market_data_provider.create_market_data_provider", factory)
    monkeypatch.setattr("broker.paper_entry.prepare_entry", prepare)
    return backend.app.test_client(), manager, factory, prepare


def post(api, body=None, key="request-1"):
    return api[0].post("/api/broker/paper/enter",
                       json={"symbol": "NFO:TESTCE", "lots": 1} if body is None else body,
                       headers={"Idempotency-Key": key})


@pytest.mark.parametrize("name,value", [
    ("OFFLINE_SANDBOX", "1"), ("CONNECTED_PAPER_ONLY", "0"),
    ("TRADE_MODE", "zerodha"), ("ORDER_CONFIRMATION", "auto"),
    ("ENABLE_CONNECTED_PAPER_ENTRY", "0")])
def test_safety_gates(api, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert post(api).status_code == 409
    api[2].assert_not_called()
    api[1].enter_connected_paper.assert_not_called()


@pytest.mark.parametrize("body", [
    [], {"symbol": "NFO:TESTCE", "lots": True},
    {"symbol": "NFO:TESTCE", "lots": 0},
    {"symbol": "NSE:TEST", "lots": 1},
    {"symbol": "NFO:TESTCE", "lots": 1, "price": 1}])
def test_invalid_body(api, body):
    assert post(api, body).status_code == 400
    api[2].assert_not_called()


def test_missing_key(api):
    assert post(api, key="").status_code == 400
    api[2].assert_not_called()


@pytest.mark.parametrize("action,status", [("duplicate", 200), ("rejected", 409), ("uncertain", 503)])
def test_replay_without_quote(api, action, status):
    api[1].replay_connected_entry.return_value = {"action": action}
    assert post(api).status_code == status
    api[2].assert_not_called()
    api[1].enter_connected_paper.assert_not_called()


def test_entry_uses_server_prepared_signal(api):
    assert post(api).status_code == 201
    api[2].assert_called_once_with("kite")
    api[1].enter_connected_paper.assert_called_once_with(
        {"symbol": "NFO:TESTCE", "quantity": 65,
         "api_intent": {"symbol": "NFO:TESTCE", "lots": 1}},
        request_id="request-1")


def test_invalid_quote(api):
    api[3].side_effect = ValueError("stale quote")
    assert post(api).status_code == 422
    api[1].enter_connected_paper.assert_not_called()


def test_provider_failure(api):
    api[2].side_effect = RuntimeError("unavailable")
    assert post(api).status_code == 503
    api[1].enter_connected_paper.assert_not_called()


@pytest.mark.parametrize("action,status", [("duplicate", 200), ("rejected", 409), ("uncertain", 503)])
def test_execution_status(api, action, status):
    api[1].enter_connected_paper.return_value = {"action": action}
    assert post(api).status_code == status


def test_exact_underlying_search(api):
    from datetime import date, timedelta
    expiry = date.today() + timedelta(days=30)
    def contract(name, strike, side):
        return {"name": name, "tradingsymbol": f"{name}TEST{strike}{side}",
                "expiry": expiry, "strike": strike, "instrument_type": side,
                "lot_size": 65}
    rows = [contract("BANKNIFTY", 50000, "CE"),
            contract("FINNIFTY", 25000, "PE")]
    rows += [contract("NIFTY", 20000 + 50 * n, "CE") for n in range(120)]
    api[2].return_value.instruments.return_value = rows
    response = api[0].get("/api/broker/paper/instruments?q=NIFTY")
    assert response.status_code == 200
    result = response.get_json()
    assert len(result["instruments"]) == 120
    assert result["truncated"] is False
    assert {i["underlying"] for i in result["instruments"]} == {"NIFTY"}
    api[1].enter_connected_paper.assert_not_called()


def test_instrument_search_offline_blocked(api, monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX", "1")
    assert api[0].get("/api/broker/paper/instruments?q=NIFTY").status_code == 409
    api[2].assert_not_called()


def test_read_only_quote_can_show_stale_price(api):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    symbol = "NFO:TESTCE"
    stamp = datetime.now(ZoneInfo("Asia/Kolkata")) - timedelta(hours=2)
    api[2].return_value.quotes.return_value = {symbol: {"last_price": 20.5, "timestamp": stamp}}
    response = api[0].get("/api/broker/paper/quote?symbol=" + symbol)
    assert response.status_code == 200
    result = response.get_json()
    assert result["last_price"] == 20.5
    assert result["fresh"] is False
    assert result["indicative_only"] is True
    api[1].enter_connected_paper.assert_not_called()


def test_preview_reports_known_validation_error(api):
    api[3].side_effect = ValueError("Outside normal market session")
    response = api[0].post("/api/broker/paper/preview", json={"symbol":"NFO:TESTCE","lots":1})
    assert response.status_code == 422
    assert response.get_json()["error"] == "Outside normal market session"
    api[1].enter_connected_paper.assert_not_called()


def test_preview_hides_unrecognized_exception_details(api):
    api[3].side_effect = ValueError("internal details")
    response = api[0].post("/api/broker/paper/preview", json={"symbol":"NFO:TESTCE","lots":1})
    assert response.status_code == 422
    assert response.get_json()["error"] == "Instrument, quote or risk validation failed"


def test_spot_quote(api):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    api[2].return_value.quotes.return_value = {
        "NSE:NIFTY 50": {"last_price": 25263.65, "timestamp": datetime.now(ZoneInfo("Asia/Kolkata"))}}
    response = api[0].get("/api/broker/paper/spot?underlying=NIFTY")
    assert response.status_code == 200
    assert response.get_json()["price"] == 25263.65
    assert response.get_json()["fresh"] is True
    api[1].enter_connected_paper.assert_not_called()


def test_unknown_spot_underlying(api):
    assert api[0].get("/api/broker/paper/spot?underlying=UNKNOWN").status_code == 400
    api[2].assert_not_called()


def test_discovery_master_cache(api):
    api[2].return_value.instruments.return_value = []
    for underlying in ("NIFTY", "BANKNIFTY"):
        assert api[0].get("/api/broker/paper/instruments?q=" + underlying).status_code == 200
    api[2].return_value.instruments.assert_called_once_with("NFO")


def test_untrusted_origin_blocked(api):
    response = api[0].post("/api/broker/paper/enter",
        json={"symbol":"NFO:TESTCE","lots":1},
        headers={"Origin":"https://untrusted.example","Idempotency-Key":"test"})
    assert response.status_code == 403
    api[2].assert_not_called()


def test_cross_site_request_blocked(api):
    response = api[0].get("/api/broker/paper/spot?underlying=NIFTY",
                          headers={"Sec-Fetch-Site":"cross-site"})
    assert response.status_code == 403
    api[2].assert_not_called()


def test_non_json_broker_post_blocked(api):
    response = api[0].post("/api/broker/paper/enter", data="symbol=NFO:TESTCE")
    assert response.status_code == 415
    api[2].assert_not_called()


def test_local_origin_allowed(api):
    response = api[0].post("/api/broker/paper/enter",
        json={"symbol":"NFO:TESTCE","lots":1},
        headers={"Origin":"http://localhost:3000","Idempotency-Key":"test"})
    assert response.status_code == 201


def test_instrument_request_budget(api):
    api[2].return_value.instruments.return_value = []
    for _ in range(12):
        assert api[0].get("/api/broker/paper/instruments?q=NIFTY").status_code == 200
    response = api[0].get("/api/broker/paper/instruments?q=NIFTY")
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "60"


@pytest.mark.parametrize("result,code,action", [
    (None, 200, "not_found"),
    ({"action":"duplicate","order_id":"PAPER-test"}, 200, "duplicate"),
    ({"action":"rejected"}, 409, "rejected"),
    ({"action":"uncertain"}, 503, "uncertain"),
])
def test_pending_status_never_executes(api, monkeypatch, result, code, action):
    monkeypatch.setenv("ENABLE_CONNECTED_PAPER_ENTRY", "0")
    api[1].replay_connected_entry.return_value = result
    response = api[0].post("/api/broker/paper/request-status",
        json={"symbol":"NFO:TESTCE","lots":1},
        headers={"Idempotency-Key":"pending-test"})
    assert response.status_code == code
    assert response.get_json()["action"] == action
    api[1].replay_connected_entry.assert_called_once_with("pending-test","NFO:TESTCE",1)
    api[2].assert_not_called()
    api[1].enter_connected_paper.assert_not_called()


@pytest.mark.parametrize("path,method", [
    ("/api/broker/auth/login_url","GET"),
    ("/api/broker/auth/callback","POST"),
    ("/api/broker/connect","POST"),
])
def test_connected_broker_configuration_locked(api,path,method):
    response = api[0].open(path,method=method,json={})
    assert response.status_code == 409
    api[1].connect.assert_not_called()


def test_exit_outside_session_retains_position(api,monkeypatch):
    monkeypatch.setattr("backend.app.market_open",lambda now:False)
    response=api[0].post("/api/broker/exit",json={"order_id":"PAPER-test"})
    assert response.status_code==409
    api[2].assert_not_called()
    api[1].exit_position.assert_not_called()


def test_exit_rejects_non_object(api):
    response=api[0].post("/api/broker/exit",json=["PAPER-test"])
    assert response.status_code==400
    api[1].exit_position.assert_not_called()
