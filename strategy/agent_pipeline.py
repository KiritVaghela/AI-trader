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
        decision["reason"]="Sideways bias; defined-risk spread requires explicit opt-in"
        if os.getenv("ENABLE_AGENT_SPREAD_ENTRY")=="1":
            decision["candidate"]="CREDIT_SPREAD"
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
    from strategy.portfolio_risk import Reservation,reserve
    return reserve([],Reservation(entry*q+estimate_cost(entry,sl,q),loss),capital=capital,risk_fraction=risk_fraction,daily_net=net,daily_limit=limit,trade_count=0,max_trades=1,max_concurrent=1)

def run_cycle(underlying,reports,now):
    """Safe default: produce auditable candidate only, never send orders."""
    result=select_strategy(underlying,reports,now)
    result["timestamp"]=now.isoformat()
    result["reports"]=[{"agent":r.agent,"direction":r.direction,"confidence":r.confidence,
                        "timestamp":r.timestamp.isoformat(),"evidence":list(r.evidence)} for r in reports]
    return result

def execute_candidate(provider=None,manager=None,decision=None):
    """Opt-in internal paper execution, never a broker order call."""
    blocked=lambda reason: {"action":"NO_TRADE","reason":reason,"execution_enabled":False}
    if (os.getenv("ENABLE_AGENT_PAPER_ENTRY")!="1" or os.getenv("ENABLE_CONNECTED_PAPER_ENTRY")!="1"
        or os.getenv("CONNECTED_PAPER_ONLY")!="1" or os.getenv("OFFLINE_SANDBOX")=="1"
        or os.getenv("TRADE_MODE")!="paper"):
        return blocked("Autonomous paper entry disabled")
    if not provider or not manager or not decision:
        return blocked("Missing internal decision")
    try:
        now=datetime.now(IST)
        ts=datetime.fromisoformat(decision["timestamp"])
        if ts.tzinfo is None or not 0<=(now-ts).total_seconds()<=30:
            return blocked("Stale decision")
        if decision["candidate"]=="CREDIT_SPREAD":
            if os.getenv("ENABLE_AGENT_SPREAD_ENTRY")!="1":
                return blocked("Spread entry disabled")
            from strategy.spread_selection import select
            pair=select(provider,decision)
            if pair is None:
                return blocked("No eligible defined-risk spread")
            key=f"agent-{now.date()}-{decision['underlying']}-{now.hour:02d}-{now.minute//5:02d}"
            return manager.enter_spread(*pair,1,key)
        side={"BUY_CALL":"CALL","BUY_PUT":"PUT"}.get(decision["candidate"])
        symbol=decision.get("contract")
        if not side or not symbol or not symbol.startswith("NFO:"):
            return blocked("No executable candidate")
        # One attempt per underlying per five-minute bucket; durable manager dedup.
        key=f"agent-{now.date()}-{decision['underlying']}-{now.hour:02d}-{now.minute//5:02d}"
        capital=float(os.getenv("INITIAL_CAPITAL","50000"))
        risk=float(os.getenv("RISK_PER_TRADE","0.01"))
        signal=prepare_entry(provider,symbol,1,capital,risk)
        if signal["direction"]!=side:
            return blocked("Contract direction mismatch")
        signal["strategy"]="AGENT"
        signal["api_intent"]={"symbol":symbol,"lots":1}
        return manager.enter_connected_paper(signal,request_id=key)
    except (ValueError,KeyError,TypeError,LookupError,OverflowError):
        return blocked("Candidate preparation failed")

def position_review(status):
    """Read-only oversight; existing manager owns actual exits."""
    positions=status.get("open_positions",[])
    return {"open_count":len(positions),"halted":bool(status.get("halted")),
            "requires_review":bool(positions and (status.get("halted") or not status.get("persistence_ready"))),
            "positions":[{"order_id":p.get("order_id"),"symbol":p.get("symbol"),"quote_time":p.get("quote_time"),"sl_price":p.get("sl_price"),"target_price":p.get("target_price")} for p in positions]}
