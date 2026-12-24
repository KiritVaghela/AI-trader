#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export DB_PASSWORD=disposable-validation-only
project="ai-trader-spread-recovery-$$"
dc=(docker compose -p "$project" -f compose.yaml)
override=$(mktemp)
cat > "$override" <<'YAML'
services:
  backend:
    environment:
      CONNECTED_PAPER_ONLY: "1"
      OFFLINE_SANDBOX: "1"
      ENABLE_CONNECTED_PAPER_ENTRY: "0"
      ENABLE_AGENT_PAPER_ENTRY: "0"
      ENABLE_AGENT_SPREAD_ENTRY: "0"
      ENABLE_AGENT_OBSERVATION: "0"
      ENABLE_AGENT_STREAM: "0"
YAML
dc+=(-f "$override")
cleanup() { "${dc[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; rm -f "$override"; }
trap cleanup EXIT
"${dc[@]}" up -d --wait db
# Seed via the actual manager and store, using a synthetic clock and no network market data.
"${dc[@]}" run --rm --no-deps --entrypoint python backend -c '
from unittest.mock import patch
from datetime import datetime,date
from broker.order_manager import OrderManager
from strategy.agent_coordinator import IST
from strategy.defined_risk_spread import Leg
now=datetime(2026,12,23,11,tzinfo=IST)
with patch("broker.order_manager.datetime", wraps=datetime) as clock, patch("strategy.spread_lifecycle.datetime", wraps=datetime) as spread_clock, patch.dict("os.environ", {"ENABLE_CONNECTED_PAPER_ENTRY":"1","ENABLE_AGENT_PAPER_ENTRY":"1","ENABLE_AGENT_SPREAD_ENTRY":"1","RISK_PER_TRADE":"0.1"}):
    clock.now.side_effect=lambda tz=None: now.replace(tzinfo=tz)
    spread_clock.now.return_value=now
    manager=OrderManager()
    manager.initialize_persistence()
    manager.connect()
    short=Leg("NFO:RECOVERYSHORTCE","NIFTY",date(2026,12,29),"CE",100,65,20,21,65,65,now)
    long=Leg("NFO:RECOVERYLONGCE","NIFTY",date(2026,12,29),"CE",150,65,9,10,65,65,now)
    result=manager.enter_spread(short,long,1,"spread-recovery-test")
    assert result["action"]=="executed",result
'
"${dc[@]}" up -d --wait backend
check() {
  "${dc[@]}" exec -T backend python -c '
import json,urllib.request
s=json.load(urllib.request.urlopen("http://127.0.0.1:5050/api/broker/status",timeout=10))
assert s["halted"] and s["persistence_ready"],s
assert s["trade_count"]==1 and not s["open_positions"] and len(s["open_spreads"])==1,s
p=s["open_spreads"][0]
assert p["quantity"]==65 and p["credit"]==650,p
assert [(l["symbol"],l["side"],l["price"]) for l in p["legs"]]==[("NFO:RECOVERYSHORTCE","SELL",20),("NFO:RECOVERYLONGCE","BUY",10)],p
print(json.dumps(p,sort_keys=True))
'
}
first=$(check)
"${dc[@]}" restart backend
"${dc[@]}" up -d --wait backend
second=$(check)
test "$first" = "$second"
echo "PASS: full backend restart restores identical synthetic spread group and recovery halt"
