import json
from datetime import datetime
from strategy.agent_fill_replay import Quote,backtest

def frames(records,underlying,quantity):
    """All eligible quotes, including held contracts after candidate changes.
    Repeated exchange timestamps are not new executable liquidity.
    Missing quotes remain missing; never synthesize a fill.
    """
    previous=None
    last=None
    watermark=None
    seen=set()
    for record in records:
        report=record["report"]
        if report.get("underlying")!=underlying or not report.get("snapshot"):
            continue
        now=datetime.fromisoformat(report["timestamp"])
        if now.tzinfo is None or (last is not None and now<=last):
            raise ValueError("Nonchronological observations")
        last=now
        batch=[]
        for q in report["snapshot"]["quotes"]:
            ts=datetime.fromisoformat(q["timestamp"])
            if ts.tzinfo is None or not 0<=(now-ts).total_seconds()<=30 or q["lot_size"]!=quantity:
                continue
            batch.append((ts,q))
        for ts,q in sorted(batch,key=lambda item:(item[0],item[1]["symbol"])):
            if watermark is not None and ts<watermark:
                continue
            if ts!=watermark:
                seen.clear()
                watermark=ts
            if q["symbol"] in seen:
                continue
            seen.add(q["symbol"])
            candidate=previous if not report.get("holding_only") and previous and q["symbol"]==previous.get("contract") else None
            yield Quote(ts,q["symbol"],q["bid"],q["ask"],q["bid_qty"],q["ask_qty"]),candidate
        if not report.get("holding_only"):
            previous=report

def load(path):
    with open(path,encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)
