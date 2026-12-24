"""Pure portfolio reservation policy. Amounts include caller-validated costs.
Not an execution interface.
"""
from dataclasses import dataclass
from math import isfinite

@dataclass(frozen=True)
class Reservation:
    capital:float
    loss:float

def reserve(existing, proposed, *, capital, risk_fraction, daily_net, daily_limit, trade_count, max_trades, max_concurrent, halted=False):
    if halted:
        return "Risk halt"
    if any(type(v) is not int or v<0 for v in (trade_count,max_trades,max_concurrent)):
        return "Invalid limits"
    if not all(isfinite(v) for v in (capital,risk_fraction,daily_net,daily_limit)) or capital<=0 or not 0<risk_fraction<=1 or daily_limit>=0:
        return "Invalid risk configuration"
    existing=list(existing)
    if any(not isfinite(r.capital) or not isfinite(r.loss) or r.capital<=0 or r.loss<=0 for r in existing+[proposed]):
        return "Invalid reservation"
    if trade_count>=max_trades or len(existing)>=max_concurrent:
        return "Trade or position limit"
    available=capital+min(0,daily_net)
    if sum(r.capital for r in existing)+proposed.capital>available:
        return "Capital exposure limit"
    if proposed.loss>available*risk_fraction or daily_net-sum(r.loss for r in existing)-proposed.loss<=daily_limit:
        return "Planned loss budget exceeded"
    return None
