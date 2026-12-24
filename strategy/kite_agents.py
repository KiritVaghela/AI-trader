"""Read-only Kite snapshot acquisition and deterministic contract selection."""
from datetime import datetime,timedelta
from math import isfinite
from strategy.agent_coordinator import IST
from strategy.market_agents import Candle,OptionRow,sentiment_agent,levels_agent,chain_agent,regime_agent,fresh
from strategy.agent_pipeline import run_cycle
from broker.session_calendar import entry_open

def stamp(value):
    if not isinstance(value,datetime):
        raise ValueError("Missing exchange timestamp")
    return value.replace(tzinfo=IST) if value.tzinfo is None else value.astimezone(IST)

def observe(provider,clock=lambda:datetime.now(IST)):
    now=clock()
    if not entry_open(now) or (now.hour,now.minute)<(9,45):
        return run_cycle("NIFTY",[],now)
    spotkey="NSE:NIFTY 50"
    spotquote=provider.quotes([spotkey])[spotkey]
    spot=float(spotquote["last_price"])
    if not isfinite(spot) or spot<=0 or not fresh(stamp(spotquote["timestamp"]),clock(),30):
        raise ValueError("Invalid spot")
    start=now.replace(hour=9,minute=15,second=0,microsecond=0)
    frame=provider.fetch_historical_bars(spotkey,start,now)
    bars=[]
    for row in frame.to_dict("records"):
        end=stamp(row["timestamp"])+timedelta(minutes=1)
        if end<=now:
            bars.append(Candle(end,*[float(row[k]) for k in ("open","high","low","close")]))
    instruments=[i for i in provider.instruments("NFO") if i["name"]=="NIFTY" and i["instrument_type"] in ("CE","PE") and i["expiry"]>=now.date()]
    expiry=min(i["expiry"] for i in instruments)
    instruments=[i for i in instruments if i["expiry"]==expiry]
    strikes=sorted({i["strike"] for i in instruments})
    atm=min(range(len(strikes)),key=lambda j:abs(strikes[j]-spot))
    selected=set(strikes[max(0,atm-3):atm+4])
    instruments=[i for i in instruments if i["strike"] in selected]
    keys=["NFO:"+i["tradingsymbol"] for i in instruments]
    quotes=provider.quotes(keys)
    rows=[]
    for i,key in zip(instruments,keys):
        q=quotes[key]
        rows.append(OptionRow("NIFTY",expiry,float(i["strike"]),i["instrument_type"],q["oi"],stamp(q["timestamp"]),float(q["depth"]["buy"][0]["price"]),float(q["depth"]["sell"][0]["price"]),q["volume"]))
    now=clock()
    if not fresh(stamp(spotquote["timestamp"]),now,30):
        raise ValueError("Spot expired during acquisition")
    reports=[sentiment_agent("NIFTY",bars,now,float(spotquote["ohlc"]["close"])),levels_agent("NIFTY",bars,now),chain_agent("NIFTY",rows,now,spot),regime_agent("NIFTY",bars,now)]
    result=run_cycle("NIFTY",reports,now)
    side={"BUY_CALL":"CE","BUY_PUT":"PE"}.get(result["candidate"])
    if side:
        choices=[i for i in instruments if i["instrument_type"]==side and i["strike"]==strikes[atm]]
        if len(choices)==1:
            result["contract"]="NFO:"+choices[0]["tradingsymbol"]
    result["spot"]=spot
    result["expiry"]=expiry.isoformat()
    return result
