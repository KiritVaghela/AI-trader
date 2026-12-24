from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import pytest
from strategy.agent_coordinator import AgentReport,REQUIRED
from strategy.agent_pipeline import select_strategy,risk_preflight,execute_candidate,position_review
from strategy.agent_replay import replay

NOW=datetime(2026,12,23,10,0,tzinfo=ZoneInfo("Asia/Kolkata"))
def reports(bias):
    return [AgentReport(a,"NIFTY",NOW,bias,.75,("evidence",)) for a in REQUIRED]

@pytest.mark.parametrize("bias,candidate",[("BULLISH","BUY_CALL"),("BEARISH","BUY_PUT"),("SIDEWAYS","NO_TRADE")])
def test_strategy(monkeypatch,bias,candidate):
    monkeypatch.setenv("OFFLINE_SANDBOX","1")
    result=select_strategy("NIFTY",reports(bias),NOW)
    assert result["candidate"]==candidate
    assert result["action"]=="NO_TRADE"

def test_risk():
    signal={"quantity":65,"entry_premium":20,"sl_price":17}
    status={"connected":True,"persistence_ready":True,"daily_estimated_net_pnl":0,"max_daily_loss":-5000}
    assert risk_preflight(signal,status,50000,.01) is None
    assert risk_preflight(signal,dict(status,halted=True),50000,.01)
    assert risk_preflight(signal,dict(status,daily_estimated_net_pnl=-4900),50000,.01)
    assert risk_preflight(signal,status,50000,.001)

def test_execution_locked():
    assert execute_candidate()["action"]=="NO_TRADE"

def test_review():
    assert position_review({"halted":True,"open_positions":[{"order_id":"test"}]})["requires_review"]

def test_replay(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX","1")
    assert len(list(replay([("NIFTY",NOW,reports("BULLISH"))])))==1
    with pytest.raises(ValueError):
        list(replay([("NIFTY",NOW-timedelta(seconds=1),reports("BULLISH"))]))
    with pytest.raises(ValueError):
        list(replay([("NIFTY",NOW,[]),("NIFTY",NOW,[])]))
