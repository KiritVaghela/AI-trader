from datetime import datetime,date
from strategy.agent_coordinator import IST
from strategy.defined_risk_spread import credit_vertical
from strategy.spread_monitor import fetch_legs

def select(provider,decision):
    spot=float(decision["spot"])
    expiry=date.fromisoformat(decision["expiry"])
    underlying=decision["underlying"]
    master=[i for i in provider.instruments("NFO") if i["name"]==underlying and i["expiry"]==expiry]
    candidates=[]
    for side in ("CE","PE"):
        rows=sorted([i for i in master if i["instrument_type"]==side and (i["strike"]>spot if side=="CE" else i["strike"]<spot)],key=lambda i:abs(i["strike"]-spot))
        if len(rows)<2:
            continue
        try:
            short,long=fetch_legs(provider,["NFO:"+i["tradingsymbol"] for i in rows[:2]])
            preview=credit_vertical(short,long,1,datetime.now(IST))
            candidates.append((preview["credit"]/preview["max_loss_before_costs"],short,long))
        except (ValueError,KeyError,IndexError,TypeError):
            continue
    if not candidates:
        return None
    _,short,long=max(candidates,key=lambda c:c[0])
    return short,long
