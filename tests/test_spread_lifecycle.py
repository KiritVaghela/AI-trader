from dataclasses import replace
from datetime import datetime,date,timedelta
from unittest.mock import patch
import pytest
from broker.order_manager import OrderManager
from strategy.agent_coordinator import IST
from strategy.defined_risk_spread import Leg
from test_paper_recovery import setup

@pytest.fixture
def spread(setup,monkeypatch):
    manager,store=setup
    monkeypatch.setenv("ENABLE_AGENT_PAPER_ENTRY","1")
    monkeypatch.setenv("ENABLE_CONNECTED_PAPER_ENTRY","1")
    monkeypatch.setenv("ENABLE_AGENT_SPREAD_ENTRY","1")
    monkeypatch.setenv("RISK_PER_TRADE","0.1")
    now=datetime(2026,12,23,11,tzinfo=IST)
    with patch("strategy.spread_lifecycle.datetime",wraps=datetime) as clock:
        clock.now.return_value=now
        short=Leg("NFO:A","NIFTY",date(2026,12,29),"CE",100,65,20,21,65,65,now)
        long=Leg("NFO:B","NIFTY",date(2026,12,29),"CE",150,65,9,10,65,65,now)
        yield manager,store,short,long

def test_atomic_entry_recovery_exit(spread):
    m,store,s,l=spread
    result=m.enter_spread(s,l,1,"spread-1")
    assert result["action"]=="executed"
    assert len(store.payload["spreads"][0]["legs"])==2
    restored=OrderManager()
    restored.initialize_persistence(store)
    restored.connect()
    assert len(restored.open_spreads)==1
    assert restored.is_halted
    assert restored.enter_spread(s,l,1,"spread-1")["action"]=="duplicate"
    assert restored.exit_spread(result["order_id"],s,replace(l,bid_qty=0))["action"]=="rejected"
    assert len(restored.open_spreads)==1
    assert restored.exit_spread(result["order_id"],s,l)["action"]=="executed"
    assert not restored.open_spreads
    assert store.payload["spreads"][0]["status"]=="CLOSED"

def test_failed_exit_keeps_both_legs(spread):
    m,store,s,l=spread
    result=m.enter_spread(s,l,1,"spread-2")
    assert result["action"]=="executed"
    store.fail=True
    assert m.exit_spread(result["order_id"],s,l)["action"]=="uncertain"
    assert len(m.open_spreads)==1
    assert store.payload["spreads"][0]["status"]=="OPEN"
    assert m.is_halted
