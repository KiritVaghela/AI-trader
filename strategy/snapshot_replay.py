import json
from datetime import datetime
from strategy.agent_fill_replay import Quote,backtest

def frames(records,underlying,quantity):
    """Use only a prior observation as a candidate; never same-snapshot fills."""
    previous=None
    last=None
    for record in records:
        report=record["report"]
        if report.get("underlying")!=underlying or not report.get("snapshot"):
            continue
        now=datetime.fromisoformat(report["timestamp"])
        if now.tzinfo is None or (last is not None and now<=last):
            raise ValueError("Nonchronological observations")
        last=now
        # Replay one contract at a time; other quotes cannot close that holding.
        for q in report["snapshot"]["quotes"]:
            ts=datetime.fromisoformat(q["timestamp"])
            if ts.tzinfo is None or not 0<=(now-ts).total_seconds()<=30:
                continue
            if previous and q["symbol"]==previous.get("contract") and q["lot_size"]==quantity:
                yield Quote(ts,q["symbol"],q["bid"],q["ask"],q["bid_qty"],q["ask_qty"]),previous
                break
        previous=report

def load(path):
    with open(path,encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)
