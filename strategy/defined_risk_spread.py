"""Pure spread preview; no leg execution or naked short exposure."""
from dataclasses import dataclass
from datetime import date,datetime
from math import isfinite
from strategy.market_agents import fresh

@dataclass(frozen=True)
class Leg:
    symbol:str
    underlying:str
    expiry:date
    side:str
    strike:float
    lot_size:int
    bid:float
    ask:float
    bid_qty:int
    ask_qty:int
    timestamp:datetime

def credit_vertical(short,long,lots,now):
    if (type(lots) is not int or lots<=0 or short.symbol==long.symbol
        or short.underlying!=long.underlying or short.expiry!=long.expiry
        or short.expiry<now.date() or short.side!=long.side or short.side not in ("CE","PE")
        or type(short.lot_size) is not int or short.lot_size<=0 or short.lot_size!=long.lot_size):
        raise ValueError("Incompatible spread legs")
    for leg in (short,long):
        if not fresh(leg.timestamp,now,30) or not all(isfinite(v) and v>0 for v in (leg.strike,leg.bid,leg.ask)) or leg.bid>leg.ask:
            raise ValueError("Invalid leg quote")
    width=(long.strike-short.strike) if short.side=="CE" else (short.strike-long.strike)
    credit=short.bid-long.ask
    qty=lots*short.lot_size
    if not 0<credit<width or short.bid_qty<qty or long.ask_qty<qty:
        raise ValueError("Invalid credit or insufficient depth")
    return {"strategy":"BEAR_CALL_CREDIT" if short.side=="CE" else "BULL_PUT_CREDIT",
            "legs":[{"symbol":short.symbol,"side":"SELL","price":short.bid},{"symbol":long.symbol,"side":"BUY","price":long.ask}],
            "quantity":qty,"credit":credit*qty,"max_loss_before_costs":(width-credit)*qty,
            "execution_enabled":False}
