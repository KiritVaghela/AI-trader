"""Internal paper-only spread lifecycle. Caller holds manager lock.
No broker order calls. Exclusive exposure until mixed-position monitoring is validated.
"""
import copy
import os
import uuid
from datetime import datetime
from math import isfinite
from strategy.agent_coordinator import IST
from strategy.defined_risk_spread import credit_vertical
from strategy.market_agents import fresh
from strategy.portfolio_risk import Reservation,reserve
from broker.paper_costs import estimate_cost
from broker.session_calendar import entry_open,market_open

def reject(reason):
    return {"action":"rejected","reason":reason}

def validate_groups(groups):
    result=copy.deepcopy(groups)
    ids=set()
    for g in result:
        if g["order_id"] in ids or g["status"] not in ("OPEN","CLOSED") or type(g["quantity"]) is not int or g["quantity"]<=0:
            raise ValueError("Invalid spread recovery")
        ids.add(g["order_id"])
        if len(g["legs"])!=2 or [l["side"] for l in g["legs"]]!=["SELL","BUY"] or g["legs"][0]["symbol"]==g["legs"][1]["symbol"]:
            raise ValueError("Invalid spread legs")
        if not all(isfinite(l["price"]) and l["price"]>0 for l in g["legs"]) or not isfinite(g["reserved_loss"]) or g["reserved_loss"]<=0:
            raise ValueError("Invalid spread risk")
    return result

def enter(m,short,long,lots,key):
    now=datetime.now(IST)
    if m.mode!="paper" or os.getenv("CONNECTED_PAPER_ONLY")!="1" or os.getenv("ENABLE_AGENT_SPREAD_ENTRY")!="1" or os.getenv("ENABLE_AGENT_PAPER_ENTRY")!="1" or os.getenv("ENABLE_CONNECTED_PAPER_ENTRY")!="1":
        return reject("Spread execution disabled")
    if not isinstance(key,str) or not 1<=len(key)<=128 or not m._store or m._persistence_failed:
        return reject("Invalid request or persistence unavailable")
    intent=[short.symbol,long.symbol,lots]
    for g in m._spreads:
        if g["request_id"]==key:
            return {"action":"duplicate","order_id":g["order_id"]} if g["intent"]==intent else reject("Request conflict")
    if key in m._entry_requests or not entry_open(now):
        return reject("Request conflict or outside entry window")
    m.reset_daily()
    if m._persistence_failed or m._trading_day!=now.date().isoformat() or m.open_positions or m.open_spreads or not m._adapter.is_connected:
        return reject("Existing exposure or portfolio unavailable")
    try:
        g=credit_vertical(short,long,lots,now)
        q=g["quantity"]
        width=abs(short.strike-long.strike)
        # Conservative estimated round-trip cost at adverse spread settlement.
        costs=estimate_cost(short.bid,short.bid+width,q)+estimate_cost(long.ask,0,q)
        loss=g["max_loss_before_costs"]+costs
        reason=reserve([],Reservation(loss,loss),capital=float(os.getenv("INITIAL_CAPITAL","50000")),risk_fraction=float(os.getenv("RISK_PER_TRADE","0.01")),daily_net=m.to_dict()["daily_estimated_net_pnl"],daily_limit=m._max_daily_loss,trade_count=m._trade_count,max_trades=m._max_trades,max_concurrent=m._max_concurrent,halted=m._halted)
        if reason:
            return reject(reason)
    except (ValueError,TypeError,OverflowError):
        return reject("Invalid spread risk")
    g.update(order_id="SPREAD-"+uuid.uuid4().hex,request_id=key,intent=intent,status="OPEN",entry_time=now.isoformat(),underlying=short.underlying,expiry=short.expiry.isoformat(),option_side=short.side,strikes=[short.strike,long.strike],reserved_loss=loss,execution_enabled=False)
    candidate=m.snapshot()
    candidate["spreads"].append(g)
    candidate["trade_count"]+=1
    if not m._commit_candidate(candidate):
        return {"action":"uncertain","reason":"Reload durable state"}
    return {"action":"executed","order_id":g["order_id"]}

def close(m,order_id,short,long,reason):
    now=datetime.now(IST)
    if m.mode!="paper" or not m._store or m._persistence_failed or not market_open(now):
        return reject("Exit unavailable")
    candidate=m.snapshot()
    g=next((g for g in candidate["spreads"] if g["order_id"]==order_id),None)
    if g is None:
        return reject("Unknown spread")
    if g["status"]=="CLOSED":
        return {"action":"duplicate","order_id":order_id}
    q=g["quantity"]
    for i,leg in enumerate((short,long)):
        if leg.symbol!=g["legs"][i]["symbol"] or leg.underlying!=g["underlying"] or leg.expiry.isoformat()!=g["expiry"] or leg.side!=g["option_side"] or leg.strike!=g["strikes"][i] or not fresh(leg.timestamp,now,30) or not all(isfinite(v) for v in (leg.bid,leg.ask)) or not 0<leg.bid<=leg.ask:
            return reject("Invalid exit evidence")
    if short.ask_qty<q or long.bid_qty<q:
        return reject("Insufficient depth for both legs")
    gross=g["credit"]-(short.ask-long.bid)*q
    cost=estimate_cost(short.ask,g["legs"][0]["price"],q)+estimate_cost(g["legs"][1]["price"],long.bid,q)
    g.update(status="CLOSED",exit_time=now.isoformat(),exit_prices=[short.ask,long.bid],exit_reason=reason,gross=gross,cost=cost,net=gross-cost)
    candidate["daily_pnl"]+=gross
    if candidate["daily_pnl"]-cost<=m._max_daily_loss:
        candidate.update(halted=True,halt_reason="Daily loss limit")
    if not m._commit_candidate(candidate):
        return {"action":"uncertain","reason":"Reload durable state"}
    return {"action":"executed","order_id":order_id,"net":g["net"]}
