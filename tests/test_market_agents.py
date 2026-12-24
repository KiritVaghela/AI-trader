from datetime import datetime,timedelta,date
from dataclasses import replace
from zoneinfo import ZoneInfo
import pytest
from strategy.market_agents import Candle,OptionRow,sentiment_agent,levels_agent,chain_agent,regime_agent
from strategy.agent_coordinator import evaluate,AgentReport

NOW=datetime(2026,12,23,10,0,tzinfo=ZoneInfo("Asia/Kolkata"))
def bars():
    return [Candle(NOW-timedelta(minutes=44-i),100+i*.1,100.2+i*.1,99.8+i*.1,100+i*.1) for i in range(45)]

def chain():
    return [OptionRow("NIFTY",date(2026,12,29),strike,side,200 if side=="PE" else 100,NOW,10,11,50) for strike in (90,100,110) for side in ("CE","PE")]

def test_sentiment():
    assert sentiment_agent("NIFTY",bars(),NOW,100).direction=="BULLISH"

def test_stale_bars():
    assert levels_agent("NIFTY",bars(),NOW+timedelta(minutes=3)).direction=="UNKNOWN"

def test_gap():
    assert sentiment_agent("NIFTY",bars()[:10]+bars()[11:],NOW,100).direction=="UNKNOWN"

def test_levels():
    b=bars()
    b[-2]=replace(b[-2],high=110,close=109)
    b[-1]=replace(b[-1],high=111,close=110)
    assert levels_agent("NIFTY",b,NOW).direction=="BULLISH"

def test_chain():
    assert chain_agent("NIFTY",chain(),NOW,100).direction=="BULLISH"

@pytest.mark.parametrize("change",["missing","duplicate","stale","mixed_expiry"])
def test_chain_rejects(change):
    rows=chain()
    if change=="missing": rows.pop()
    elif change=="duplicate": rows.append(rows[0])
    elif change=="stale": rows[0]=replace(rows[0],timestamp=NOW-timedelta(seconds=31))
    else: rows[0]=replace(rows[0],expiry=date(2027,1,5))
    assert chain_agent("NIFTY",rows,NOW,100).direction=="UNKNOWN"

def test_regime():
    assert regime_agent("NIFTY",bars(),NOW).direction=="BULLISH"

def test_failed_breakout():
    b=bars()
    b[-1]=replace(b[-1],open=102,high=102.2,low=101.8,close=102)
    assert regime_agent("NIFTY",b,NOW).direction=="UNKNOWN"

def test_coordinator_never_executes(monkeypatch):
    monkeypatch.setenv("OFFLINE_SANDBOX","1")
    reports=[AgentReport(a,"NIFTY",NOW,"BULLISH",.75,("evidence",)) for a in ("sentiment","levels","option_chain","regime")]
    result=evaluate("NIFTY",reports,NOW)
    assert result["observed_bias"]=="BULLISH"
    assert result["action"]=="NO_TRADE" and not result["execution_enabled"]
    assert evaluate("NIFTY",reports[:-1],NOW)["observed_bias"]=="UNKNOWN"
    assert evaluate("NIFTY",reports,NOW+timedelta(seconds=61))["observed_bias"]=="UNKNOWN"
