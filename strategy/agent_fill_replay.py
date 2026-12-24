"""Offline single-position fill replay from recorded executable depth snapshots.
No interpolation, candle-close fills or synthetic spread assumptions.
"""
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from broker.session_calendar import entry_open,market_open,exit_due
from broker.paper_costs import estimate_cost

@dataclass(frozen=True)
class Quote:
    timestamp: datetime
    symbol: str
    bid: float
    ask: float
    bid_qty: int
    ask_qty: int

def backtest(frames,quantity,capital=50000,risk_fraction=.01):
    if type(quantity) is not int or quantity<=0 or not isfinite(capital) or capital<=0 or not 0<risk_fraction<=1:
        raise ValueError("Invalid replay configuration")
    holding=None
    trades=[]
    last=None
    net=0.
    for quote,candidate in frames:
        now=quote.timestamp
        if now.tzinfo is None or (last is not None and now<=last):
            raise ValueError("Invalid replay ordering")
        last=now
        if not all(isfinite(x) for x in (quote.bid,quote.ask)) or not 0<quote.bid<=quote.ask or type(quote.bid_qty) is not int or type(quote.ask_qty) is not int or min(quote.bid_qty,quote.ask_qty)<0:
            raise ValueError("Invalid quote")
        if holding:
            if quote.symbol!=holding["symbol"] or not market_open(now):
                continue
            reason="SESSION_EXIT" if exit_due(now) or now.date()!=holding["time"].date() else "SL" if quote.bid<=holding["sl"] else "TARGET" if quote.bid>=holding["target"] else None
            if reason and quote.bid_qty>=quantity:
                gross=(quote.bid-holding["entry"])*quantity
                cost=estimate_cost(holding["entry"],quote.bid,quantity)
                net+=gross-cost
                trades.append(dict(holding,exit=quote.bid,exit_time=now,reason=reason,gross=gross,cost=cost,net=gross-cost))
                holding=None
            continue
        if not candidate or not entry_open(now) or quote.ask_qty<quantity:
            continue
        ts=datetime.fromisoformat(candidate["timestamp"])
        if ts.tzinfo is None or not 0<(now-ts).total_seconds()<=30 or candidate.get("contract")!=quote.symbol or candidate.get("candidate") not in ("BUY_CALL","BUY_PUT"):
            continue
        sl=round(quote.ask*.85,2)
        target=round(quote.ask*1.5,2)
        cost=estimate_cost(quote.ask,sl,quantity)
        if 0<sl<quote.ask<target and quote.ask*quantity+cost<=capital+min(0,net) and (quote.ask-sl)*quantity+cost<=capital*risk_fraction:
            holding={"symbol":quote.symbol,"time":now,"entry":quote.ask,"sl":sl,"target":target}
    return {"trades":trades,"net_pnl":net,"unresolved":holding}
