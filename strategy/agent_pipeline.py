"""Observation-first agent pipeline. No live broker order interface."""
import os
from datetime import datetime
from math import isfinite
from strategy.agent_coordinator import evaluate, IST
from broker.paper_entry import prepare_entry
from broker.paper_costs import estimate_cost

def select_strategy(underlying,reports,now):
    decision=evaluate(underlying,reports,now)
    bias=decision["observed_bias"]
    decision["candidate"]={"BULLISH":"BUY_CALL","BEARISH":"BUY_PUT"}.get(bias,"NO_TRADE")
    if bias=="SIDEWAYS":
        decision["reason"]="Defined-risk multi-leg selling not supported"
    return decision

def risk_preflight(signal,status,capital,risk_fraction):
    """Conservative extra gate; manager must independently enforce atomic risk."""
    if not status.get("persistence_ready") or status.get("halted") or not status.get("connected"):
        return "Manager unavailable or halted"
    if status.get("open_positions"):
        return "Existing exposure"
    if not all(isfinite(v) for v in (capital,risk_fraction)) or capital<=0 or not 0<risk_fraction<=1:
        return "Invalid risk configuration"
    q=signal["quantity"]
    entry,sl=signal["entry_premium"],signal["sl_price"]
    if type(q) is not int or q<=0 or not all(isfinite(v) for v in (entry,sl)) or not 0<sl<entry:
        return "Invalid order"
    net=status.get("daily_estimated_net_pnl")
    limit=status.get("max_daily_loss")
    if not isinstance(net,(float,int)) or not isinstance(limit,(float,int)) or not isfinite(net) or not isfinite(limit) or limit>=0:
        return "Missing net risk evidence"
    loss=(entry-sl)*q+estimate_cost(entry,sl,q)
    if entry*q+estimate_cost(entry,sl,q)>capital+min(0,net) or loss>capital*risk_fraction or net-loss<=limit:
        return "Estimated risk budget exceeded"
    return None

def run_cycle(underlying,reports,now):
    """Safe default: produce auditable candidate only, never send orders."""
    result=select_strategy(underlying,reports,now)
    result["timestamp"]=now.isoformat()
    result["reports"]=[{"agent":r.agent,"direction":r.direction,"confidence":r.confidence,
                        "timestamp":r.timestamp.isoformat(),"evidence":list(r.evidence)} for r in reports]
    return result

def execute_candidate(*args,**kwargs):
    """Explicit locked boundary until atomic net-risk and data provenance gates exist."""
    return {"action":"NO_TRADE","reason":"Autonomous execution locked pending verified data and atomic net-risk enforcement","execution_enabled":False}

def position_review(status):
    """Read-only oversight; existing manager owns actual exits."""
    positions=status.get("open_positions",[])
    return {"open_count":len(positions),"halted":bool(status.get("halted")),
            "requires_review":bool(positions and (status.get("halted") or not status.get("persistence_ready"))),
            "positions":[{"order_id":p.get("order_id"),"symbol":p.get("symbol"),"quote_time":p.get("quote_time"),"sl_price":p.get("sl_price"),"target_price":p.get("target_price")} for p in positions]}
