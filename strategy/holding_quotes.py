"""Read-only holding snapshots, independent of strategy candidates."""
from datetime import datetime
from math import isfinite
from strategy.agent_coordinator import IST
from strategy.kite_agents import stamp
from strategy.market_agents import fresh

def capture(provider,positions,clock=lambda:datetime.now(IST)):
    symbols=sorted({p["symbol"] for p in positions if p["symbol"].startswith("NFO:")})
    if not symbols:
        return []
    master={ "NFO:"+i["tradingsymbol"]:i for i in provider.instruments("NFO") if "NFO:"+i["tradingsymbol"] in symbols}
    quotes=provider.quotes(symbols)
    now=clock()
    groups={}
    for symbol in symbols:
        try:
            i=master[symbol]
            q=quotes[symbol]
            ts=stamp(q["timestamp"])
            bid=q["depth"]["buy"][0]
            ask=q["depth"]["sell"][0]
            b,a=float(bid["price"]),float(ask["price"])
            bq,aq=int(bid["quantity"]),int(ask["quantity"])
            if not fresh(ts,now,30) or not all(isfinite(x) for x in (b,a)) or not 0<b<=a or min(bq,aq)<0:
                continue
            groups.setdefault(i["name"],[]).append({"symbol":symbol,"timestamp":ts.isoformat(),"bid":b,"ask":a,"bid_qty":bq,"ask_qty":aq,"lot_size":int(i["lot_size"])})
        except (KeyError,IndexError,ValueError,TypeError):
            continue
    return [{"underlying":name,"timestamp":now.isoformat(),"candidate":"NO_TRADE","holding_only":True,"snapshot":{"quotes":rows}} for name,rows in groups.items()]
