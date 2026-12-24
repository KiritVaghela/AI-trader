"""Pure observation agents; inputs must be sourced and normalized by caller.
Confidence is heuristic evidence strength, not probability of profit.
Candle timestamps represent completed one-minute bar END times.
"""
from dataclasses import dataclass
from datetime import datetime, date
from math import isfinite
from statistics import mean
from strategy.agent_coordinator import AgentReport, IST

@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float

@dataclass(frozen=True)
class OptionRow:
    underlying: str
    expiry: date
    strike: float
    side: str
    oi: int
    timestamp: datetime
    bid: float
    ask: float
    volume: int

def fresh(ts, now, seconds):
    return ts.tzinfo is not None and now.tzinfo is not None and 0 <= (now-ts).total_seconds() <= seconds

def report(agent, underlying, now, direction="UNKNOWN", confidence=0., *evidence):
    return AgentReport(agent, underlying, now, direction, confidence, tuple(evidence))

def valid_bars(bars, now):
    if len(bars)<30 or not fresh(bars[-1].timestamp,now,90):
        return False
    for b in bars:
        if b.timestamp.tzinfo is None or b.timestamp>now or b.timestamp.astimezone(IST).date()!=now.astimezone(IST).date():
            return False
        if not all(isfinite(v) and v>0 for v in (b.open,b.high,b.low,b.close)) or not b.low<=min(b.open,b.close)<=max(b.open,b.close)<=b.high:
            return False
    return all((b.timestamp-a.timestamp).total_seconds()==60 for a,b in zip(bars,bars[1:]))

def sentiment_agent(underlying,bars,now,previous_close):
    """Price-based sentiment; does not claim news or institutional sentiment."""
    if not valid_bars(bars,now) or not isfinite(previous_close) or previous_close<=0:
        return report("sentiment",underlying,now,"UNKNOWN",0.,"Missing valid price history")
    daily=bars[-1].close/previous_close-1
    recent=bars[-1].close/bars[-15].close-1
    direction="BULLISH" if daily>.002 and recent>.001 else "BEARISH" if daily<-.002 and recent<-.001 else "SIDEWAYS" if abs(daily)<.002 and abs(recent)<.001 else "UNKNOWN"
    return report("sentiment",underlying,now,direction,.75 if direction!="UNKNOWN" else 0.,f"daily_return={daily:.6f}",f"recent_return={recent:.6f}")

def levels_agent(underlying,bars,now):
    if not valid_bars(bars,now):
        return report("levels",underlying,now,"UNKNOWN",0.,"Invalid candle history")
    prior=bars[-30:-2]
    support=min(b.low for b in prior)
    resistance=max(b.high for b in prior)
    last,prev=bars[-1],bars[-2]
    direction="BULLISH" if min(last.close,prev.close)>resistance else "BEARISH" if max(last.close,prev.close)<support else "SIDEWAYS" if support<=last.close<=resistance and support<=prev.close<=resistance else "UNKNOWN"
    return report("levels",underlying,now,direction,.75 if direction!="UNKNOWN" else 0.,f"support={support}",f"resistance={resistance}","two completed closes required for breakout")

def chain_agent(underlying,rows,now,spot):
    """Single-expiry paired strike snapshot. OI concentration is not seller identity."""
    if not rows or not isfinite(spot) or spot<=0:
        return report("option_chain",underlying,now,"UNKNOWN",0.,"Missing chain")
    keys=set()
    expiries=set()
    for r in rows:
        key=(r.strike,r.side)
        if (r.underlying!=underlying or r.expiry<now.astimezone(IST).date() or key in keys or r.side not in ("CE","PE") or not fresh(r.timestamp,now,30)
            or not all(isfinite(v) and v>0 for v in (r.strike,r.bid,r.ask)) or r.ask<r.bid or type(r.oi) is not int or r.oi<0 or type(r.volume) is not int or r.volume<0):
            return report("option_chain",underlying,now,"UNKNOWN",0.,"Invalid chain row")
        keys.add(key)
        expiries.add(r.expiry)
    ce={r.strike:r for r in rows if r.side=="CE"}
    pe={r.strike:r for r in rows if r.side=="PE"}
    if len(expiries)!=1 or len(ce)<3 or ce.keys()!=pe.keys() or not min(ce)<spot<max(ce):
        return report("option_chain",underlying,now,"UNKNOWN",0.,"Incomplete paired strike coverage")
    calls=sum(r.oi for r in ce.values())
    puts=sum(r.oi for r in pe.values())
    if not calls or not puts:
        return report("option_chain",underlying,now,"UNKNOWN",0.,"Missing OI")
    pcr=puts/calls
    direction="BULLISH" if pcr>1.2 else "BEARISH" if pcr<.8 else "SIDEWAYS"
    return report("option_chain",underlying,now,direction,.7,f"local_pcr={pcr:.4f}",f"call_oi_peak={max(ce,key=lambda k:ce[k].oi)}",f"put_oi_peak={max(pe,key=lambda k:pe[k].oi)}","OI does not identify buyers or sellers")

def regime_agent(underlying,bars,now):
    if not valid_bars(bars,now):
        return report("regime",underlying,now,"UNKNOWN",0.,"Invalid candle history")
    opening=[b for b in bars if (9,15)<=(b.timestamp.astimezone(IST).hour,b.timestamp.astimezone(IST).minute)<=(9,45)]
    if len(opening)<30 or (now.astimezone(IST).hour,now.astimezone(IST).minute)<(9,45):
        return report("regime",underlying,now,"UNKNOWN",0.,"Opening range incomplete")
    high=max(b.high for b in opening)
    low=min(b.low for b in opening)
    after=[b for b in bars if b.timestamp>opening[-1].timestamp]
    last=bars[-1].close
    failed_up=any(b.close>high for b in after[:-1]) and last<=high
    failed_down=any(b.close<low for b in after[:-1]) and last>=low
    if failed_up or failed_down:
        return report("regime",underlying,now,"UNKNOWN",0.,"Possible failed opening-range breakout")
    fast=mean(b.close for b in bars[-5:])
    slow=mean(b.close for b in bars[-20:])
    diff=fast/slow-1
    direction="BULLISH" if diff>.001 else "BEARISH" if diff<-.001 else "SIDEWAYS"
    return report("regime",underlying,now,direction,.75,f"ma_spread={diff:.6f}",f"opening_high={high}",f"opening_low={low}")
