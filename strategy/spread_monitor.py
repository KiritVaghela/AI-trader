from datetime import datetime,date
from strategy.agent_coordinator import IST
from strategy.defined_risk_spread import Leg,credit_vertical
from strategy.kite_agents import stamp
from broker.session_calendar import exit_due

def fetch_legs(provider,symbols):
    master={"NFO:"+i["tradingsymbol"]:i for i in provider.instruments("NFO")}
    quotes=provider.quotes(symbols)
    result=[]
    for s in symbols:
        i,q=master[s],quotes[s]
        b,a=q["depth"]["buy"][0],q["depth"]["sell"][0]
        result.append(Leg(s,i["name"],i["expiry"],i["instrument_type"],float(i["strike"]),int(i["lot_size"]),float(b["price"]),float(a["price"]),int(b["quantity"]),int(a["quantity"]),stamp(q["timestamp"])))
    return result

def monitor(provider,manager,group,now):
    short,long=fetch_legs(provider,[l["symbol"] for l in group["legs"]])
    debit=(short.ask-long.bid)*group["quantity"]
    reason=None
    if manager._emergency:
        reason="KILL_SWITCH"
    elif group["entry_time"][:10]!=now.date().isoformat() or exit_due(now):
        reason="SESSION_EXIT"
    elif debit>=group["credit"]*2:
        reason="STOP_LOSS"
    elif debit<=group["credit"]*.5:
        reason="TARGET"
    if reason:
        return manager.exit_spread(group["order_id"],short,long,reason)
    return {"action":"hold"}
