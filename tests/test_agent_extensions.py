from datetime import datetime,date,timedelta
from zoneinfo import ZoneInfo
from dataclasses import replace
import pytest
from strategy.agent_stream import TickTrigger
from strategy.defined_risk_spread import Leg,credit_vertical
from strategy.agent_fill_replay import Quote,backtest

NOW=datetime(2026,12,23,10,0,tzinfo=ZoneInfo("Asia/Kolkata"))

def test_tick_trigger():
    clock=[0]
    trigger=TickTrigger(clock=lambda:clock[0])
    assert not trigger.consume()
    trigger.on_tick({"symbol":"NIFTY","timestamp":NOW})
    assert trigger.consume()
    trigger.on_tick({"symbol":"NIFTY","timestamp":NOW})
    assert not trigger.consume()
    clock[0]=60
    assert trigger.consume()
    assert not trigger.consume()

def legs():
    short=Leg("NFO:SHORT","NIFTY",date(2026,12,29),"CE",100,65,20,21,65,65,NOW)
    long=replace(short,symbol="NFO:LONG",strike=150,bid=9,ask=10)
    return short,long

def test_spread():
    short,long=legs()
    result=credit_vertical(short,long,1,NOW)
    assert result["credit"]==650
    assert result["max_loss_before_costs"]==2600
    assert not result["execution_enabled"]

@pytest.mark.parametrize("change",["expiry","depth","stale","strike"])
def test_invalid_spread(change):
    short,long=legs()
    long=replace(long,**{"expiry":{"expiry":date(2027,1,5)},"depth":{"ask_qty":1},"stale":{"timestamp":NOW-timedelta(seconds=31)},"strike":{"strike":90}}[change])
    with pytest.raises(ValueError):
        credit_vertical(short,long,1,NOW)

def test_replay_daily_trade_limit(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX","1")
    symbol="NFO:TEST"
    candidate=lambda t:{"timestamp":(t-timedelta(seconds=1)).isoformat(),"contract":symbol,"candidate":"BUY_CALL"}
    later=NOW+timedelta(minutes=2)
    result=backtest([(Quote(NOW,symbol,19,20,65,65),candidate(NOW)),
        (Quote(NOW+timedelta(minutes=1),symbol,30,31,65,65),None),
        (Quote(later,symbol,19,20,65,65),candidate(later))],65,max_trades=1)
    assert len(result["trades"])==1 and result["unresolved"] is None
