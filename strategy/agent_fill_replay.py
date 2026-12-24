"""Offline single-position fill replay from recorded executable depth snapshots.
No interpolation, candle-close fills or synthetic spread assumptions.
"""
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from broker.session_calendar import entry_open,market_open,exit_due
from broker.paper_costs import estimate_cost
from strategy.agent_pipeline import risk_preflight

@dataclass(frozen=True)
class Quote:
    timestamp: datetime
    symbol: str
    bid: float
    ask: float
    bid_qty: int
    ask_qty: int

def backtest(frames,quantity,capital=50000,risk_fraction=.01,max_trades=5,max_daily_loss=-5000):
    if type(quantity) is not int or quantity<=0 or not isfinite(capital) or capital<=0 or not 0<risk_fraction<=1:
        raise ValueError("Invalid replay configuration")
    if type(max_trades) is not int or max_trades<=0 or not isfinite(max_daily_loss) or max_daily_loss>=0:
        raise ValueError("Invalid daily limits")
    day=None
    daily_net=0.
    count=0
    holding=None
    trades=[]
    last=None
    seen=set()
    last_exit=None
    net=0.
    for quote,candidate in frames:
        now=quote.timestamp
        if now.tzinfo is None or (last is not None and now<last):
            raise ValueError("Invalid replay ordering")
        if now!=last:
            seen.clear()
        if quote.symbol in seen:
            raise ValueError("Duplicate contract quote")
        seen.add(quote.symbol)
        last=now
        from strategy.agent_coordinator import IST
        local_day=now.astimezone(IST).date()
        if day!=local_day and holding is None:
            day=local_day
            daily_net=0.
            count=0
        if not all(isfinite(x) for x in (quote.bid,quote.ask)) or not 0<quote.bid<=quote.ask or type(quote.bid_qty) is not int or type(quote.ask_qty) is not int or min(quote.bid_qty,quote.ask_qty)<0:
            raise ValueError("Invalid quote")
        if holding:
            if quote.symbol!=holding["symbol"] or not market_open(now):
                continue
            holding["peak"]=max(holding["peak"],quote.bid)
            if holding["peak"]>=holding["entry"]*1.10:
                holding["sl"]=max(holding["sl"],round(holding["peak"]*.95,2))
            reason="SESSION_EXIT" if exit_due(now) or local_day!=holding["time"].astimezone(IST).date() else "SL" if quote.bid<=holding["sl"] else "TARGET" if quote.bid>=holding["target"] else None
            if reason and quote.bid_qty>=quantity:
                gross=(quote.bid-holding["entry"])*quantity
                cost=estimate_cost(holding["entry"],quote.bid,quantity)
                net+=gross-cost
                daily_net+=gross-cost
                trades.append(dict(holding,exit=quote.bid,exit_time=now,reason=reason,gross=gross,cost=cost,net=gross-cost))
                holding=None
                last_exit=now
            continue
        if now==last_exit or count>=max_trades or daily_net<=max_daily_loss or not candidate or not entry_open(now) or quote.ask_qty<quantity:
            continue
        ts=datetime.fromisoformat(candidate["timestamp"])
        if ts.tzinfo is None or not 0<(now-ts).total_seconds()<=30 or candidate.get("contract")!=quote.symbol or candidate.get("candidate") not in ("BUY_CALL","BUY_PUT"):
            continue
        sl=round(quote.ask*.85,2)
        target=round(quote.ask*1.5,2)
        signal={"quantity":quantity,"entry_premium":quote.ask,"sl_price":sl}
        status={"connected":True,"persistence_ready":True,"daily_estimated_net_pnl":daily_net,"max_daily_loss":max_daily_loss}
        if 0<sl<quote.ask<target and risk_preflight(signal,status,capital,risk_fraction) is None:
            holding={"symbol":quote.symbol,"time":now,"entry":quote.ask,"sl":sl,"target":target,"peak":quote.ask}
            count+=1
    return {"trades":trades,"net_pnl":net,"unresolved":holding}
