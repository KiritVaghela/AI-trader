#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export DB_PASSWORD=disposable-validation-only
project="ai-trader-recovery-$$"
dc=(docker compose -p "$project" -f compose.yaml)
override=$(mktemp)
cat > "$override" <<'YAML'
services:
  backend:
    environment:
      CONNECTED_PAPER_ONLY: "1"
      OFFLINE_SANDBOX: "1"
      ENABLE_CONNECTED_PAPER_ENTRY: "0"
YAML
dc+=(-f "$override")
cleanup() { "${dc[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; rm -f "$override"; }
trap cleanup EXIT
"${dc[@]}" up -d --wait db
# Seed via the actual manager and store, using a synthetic clock and no network market data.
"${dc[@]}" run --rm --no-deps --entrypoint python backend -c '
from unittest.mock import patch
from datetime import datetime
from broker.order_manager import OrderManager
with patch("broker.order_manager.datetime", wraps=datetime) as clock:
    clock.now.side_effect=lambda tz=None: datetime(2026,12,23,11,0,tzinfo=tz)
    manager=OrderManager()
    manager.initialize_persistence()
    manager.connect()
    result=manager.enter_connected_paper({"symbol":"NFO:RECOVERYTESTCE","direction":"CALL","quantity":65,"entry_premium":20,"sl_price":17,"target_price":30},request_id="recovery-test")
    assert result["action"]=="executed",result
'
"${dc[@]}" up -d --wait backend
check() {
  "${dc[@]}" exec -T backend python -c '
import json,urllib.request
s=json.load(urllib.request.urlopen("http://127.0.0.1:5050/api/broker/status",timeout=10))
assert s["halted"] and s["persistence_ready"],s
assert s["trade_count"]==1 and len(s["open_positions"])==1,s
p=s["open_positions"][0]
assert p["symbol"]=="NFO:RECOVERYTESTCE" and p["quantity"]==65 and p["entry_price"]==20,p
print(p["order_id"])
'
}
first=$(check)
"${dc[@]}" restart backend
"${dc[@]}" up -d --wait backend
second=$(check)
test "$first" = "$second"
echo "PASS: full backend restart restores identical synthetic holding and recovery halt"
