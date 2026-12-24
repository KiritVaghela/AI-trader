"""Illustrative INR charges, not a broker contract note or verified current tariff."""
from decimal import Decimal, ROUND_HALF_UP

def estimate_cost(entry, exit, quantity):
    buy = Decimal(str(entry))*quantity
    sell = Decimal(str(exit))*quantity
    turnover = buy+sell
    brokerage = Decimal("40")  # two executed orders at assumed INR 20 each
    exchange = turnover*Decimal("0.0003503")
    sebi = turnover*Decimal("0.000001")
    stt = sell*Decimal("0.0015")
    stamp = buy*Decimal("0.00003")
    gst = (brokerage+exchange+sebi)*Decimal("0.18")
    return float((brokerage+exchange+sebi+stt+stamp+gst).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
