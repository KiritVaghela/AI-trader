from datetime import datetime,date,timedelta
from unittest.mock import patch
import pytest
from strategy.agent_coordinator import IST,AgentReport
from strategy.agent_pipeline import run_cycle,execute_candidate
from strategy.spread_monitor import monitor
from test_paper_recovery import setup

NOW=datetime(2026,12,23,11,tzinfo=IST)
EXPIRY=date(2026,12,29)

class SyntheticProvider:
    def __init__(self):
        self.prices={"NFO:A":(20,21),"NFO:B":(9,10)}
        self.timestamp=NOW
        self.depth=65
    def instruments(self,exchange):
        assert exchange=="NFO"
        return [dict(name="NIFTY",tradingsymbol=s,expiry=EXPIRY,strike=k,instrument_type="CE",lot_size=65) for s,k in [("A",100),("B",150)]]
    def quotes(self,symbols):
        return {s:dict(timestamp=self.timestamp,depth=dict(buy=[dict(price=self.prices[s][0],quantity=self.depth)],sell=[dict(price=self.prices[s][1],quantity=self.depth)])) for s in symbols}

@pytest.fixture
def e2e(setup,monkeypatch):
    m,store=setup
    from backend import app as backend
    monkeypatch.setattr(backend,"order_manager",m)
    provider=SyntheticProvider()
    monkeypatch.setattr("data.market_data_provider.create_market_data_provider",lambda name:provider)
    monkeypatch.setenv("OFFLINE_SANDBOX","0")
    for flag in ("ENABLE_CONNECTED_PAPER_ENTRY","ENABLE_AGENT_PAPER_ENTRY","ENABLE_AGENT_SPREAD_ENTRY","ENABLE_AGENT_OBSERVATION"):
        monkeypatch.setenv(flag,"1")
    monkeypatch.setenv("RISK_PER_TRADE","0.1")
    with patch("strategy.agent_pipeline.datetime",wraps=datetime) as p, patch("strategy.spread_selection.datetime",wraps=datetime) as s, patch("strategy.spread_lifecycle.datetime",wraps=datetime) as l, patch("backend.app.datetime",wraps=datetime) as b:
        for clock in (p,s,l,b):
            clock.now.return_value=NOW
        reports=[AgentReport(agent=a,underlying="NIFTY",timestamp=NOW,direction="SIDEWAYS",confidence=.8,evidence=("synthetic",)) for a in ("sentiment","levels","option_chain","regime")]
        decision=run_cycle("NIFTY",reports,NOW)
        assert decision["candidate"]=="CREDIT_SPREAD"
        decision.update(spot=90,expiry=EXPIRY.isoformat())
        yield m,provider,backend.app.test_client(),decision

def enter(e2e):
    m,p,client,d=e2e
    result=execute_candidate(p,m,d)
    assert result["action"]=="executed",result
    return result["order_id"]

def test_pipeline_http_exit_and_history(e2e):
    m,p,client,d=e2e
    oid=enter(e2e)
    status=client.get("/api/broker/paper/status").get_json()
    assert status["open_spreads"][0]["order_id"]==oid
    assert len(status["open_spreads"][0]["legs"])==2
    response=client.post("/api/broker/exit",json={"order_id":oid})
    assert response.get_json()["action"]=="executed",response.get_json()
    status=client.get("/api/broker/paper/status").get_json()
    assert not status["open_spreads"]
    g=status["closed_spreads"][0]
    assert g["gross"]==-130
    assert g["net"]==pytest.approx(g["gross"]-g["cost"])
    assert status["daily_estimated_net_pnl"]==pytest.approx(g["net"],abs=.01)

@pytest.mark.parametrize("reason,prices",[("STOP_LOSS",(30,31)),("TARGET",(12,13)),("KILL_SWITCH",(20,21))])
def test_monitor_exit(e2e,reason,prices):
    m,p,client,d=e2e
    enter(e2e)
    p.prices["NFO:A"]=prices
    if reason=="KILL_SWITCH":
        m.kill_switch()
    result=monitor(p,m,m.open_spreads[0],NOW)
    assert result["action"]=="executed",result
    assert m.to_dict()["closed_spreads"][0]["exit_reason"]==reason

@pytest.mark.parametrize("invalid",["stale","depth"])
def test_invalid_exit_retains_group(e2e,invalid):
    m,p,client,d=e2e
    oid=enter(e2e)
    if invalid=="stale":
        p.timestamp=NOW-timedelta(seconds=31)
    else:
        p.depth=0
    result=client.post("/api/broker/exit",json={"order_id":oid}).get_json()
    assert result.get("action")=="rejected" or "error" in result
    assert len(m.open_spreads)==1
    assert not m.to_dict()["closed_spreads"]
