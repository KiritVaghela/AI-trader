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

INDEX_SPOTS={"NIFTY":"NSE:NIFTY 50","BANKNIFTY":"NSE:NIFTY BANK","FINNIFTY":"NSE:NIFTY FIN SERVICE","MIDCPNIFTY":"NSE:NIFTY MID SELECT","NIFTYNXT50":"NSE:NIFTY NEXT 50"}

def observe(provider,clock=lambda:datetime.now(IST),underlying="NIFTY",stream_quotes=None):
    if not underlying.isascii() or not underlying.isalnum():
        raise ValueError("Invalid underlying")
    now=clock()
    if not entry_open(now) or (now.hour,now.minute)<(9,45):
        return run_cycle(underlying,[],now)
    spotkey=INDEX_SPOTS.get(underlying,"NSE:"+underlying)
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
    instruments=[i for i in provider.instruments("NFO") if i["name"]==underlying and i["instrument_type"] in ("CE","PE") and i["expiry"]>=now.date()]
    expiry=min(i["expiry"] for i in instruments)
    instruments=[i for i in instruments if i["expiry"]==expiry]
    strikes=sorted({i["strike"] for i in instruments})
    atm=min(range(len(strikes)),key=lambda j:abs(strikes[j]-spot))
    selected=set(strikes[max(0,atm-3):atm+4])
    instruments=[i for i in instruments if i["strike"] in selected]
    keys=["NFO:"+i["tradingsymbol"] for i in instruments]
    quotes=provider.quotes(keys) if stream_quotes is None else stream_quotes(keys)
    rows=[]
    for i,key in zip(instruments,keys):
        q=quotes[key]
        rows.append(OptionRow(underlying,expiry,float(i["strike"]),i["instrument_type"],q["oi"],stamp(q["timestamp"]),float(q["depth"]["buy"][0]["price"]),float(q["depth"]["sell"][0]["price"]),q["volume"]))
    now=clock()
    if not fresh(stamp(spotquote["timestamp"]),now,30):
        raise ValueError("Spot expired during acquisition")
    reports=[sentiment_agent(underlying,bars,now,float(spotquote["ohlc"]["close"])),levels_agent(underlying,bars,now),chain_agent(underlying,rows,now,spot),regime_agent(underlying,bars,now)]
    result=run_cycle(underlying,reports,now)
    side={"BUY_CALL":"CE","BUY_PUT":"PE"}.get(result["candidate"])
    if side:
        choices=[i for i in instruments if i["instrument_type"]==side and i["strike"]==strikes[atm]]
        if len(choices)==1:
            result["contract"]="NFO:"+choices[0]["tradingsymbol"]
    result["snapshot"]={"spot_timestamp":stamp(spotquote["timestamp"]).isoformat(),"previous_close":float(spotquote["ohlc"]["close"]),"candles":[{"timestamp":b.timestamp.isoformat(),"open":b.open,"high":b.high,"low":b.low,"close":b.close} for b in bars],"quotes":[{"symbol":key,"timestamp":stamp(quotes[key]["timestamp"]).isoformat(),"bid":float(quotes[key]["depth"]["buy"][0]["price"]),"ask":float(quotes[key]["depth"]["sell"][0]["price"]),"bid_qty":int(quotes[key]["depth"]["buy"][0]["quantity"]),"ask_qty":int(quotes[key]["depth"]["sell"][0]["quantity"]),"oi":quotes[key]["oi"],"volume":quotes[key]["volume"],"strike":float(i["strike"]),"side":i["instrument_type"],"lot_size":int(i["lot_size"])} for i,key in zip(instruments,keys)]}
    result["spot"]=spot
    result["expiry"]=expiry.isoformat()
    return result
