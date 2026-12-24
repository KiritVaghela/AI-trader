from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from strategy.snapshot_replay import frames
from strategy.agent_fill_replay import backtest

NOW=datetime(2026,12,23,10,0,tzinfo=ZoneInfo("Asia/Kolkata"))

def record(t,contract,bid):
    return {"report":{"underlying":"NIFTY","timestamp":t.isoformat(),
        "candidate":"BUY_CALL" if contract=="A" else "BUY_PUT","contract":contract,
        "snapshot":{"quotes":[{"symbol":s,"timestamp":t.isoformat(),"lot_size":65,
            "bid":b,"ask":b+1,"bid_qty":65,"ask_qty":65} for s,b in (("A",bid),("B",19))]}}}

def test_holding_coverage_after_candidate_change(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX","1")
    records=[record(NOW,"A",19),record(NOW+timedelta(seconds=10),"B",19),
             record(NOW+timedelta(seconds=20),"B",16)]
    result=backtest(frames(records,"NIFTY",65),65)
    assert len(result["trades"])==1
    assert result["trades"][0]["symbol"]=="A"
    assert result["trades"][0]["reason"]=="SL"
    assert result["unresolved"] is None
