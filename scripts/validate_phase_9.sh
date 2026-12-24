#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# No broker credentials or connected deployment required.
export ENABLE_CONNECTED_PAPER_ENTRY=0
export ENABLE_AGENT_PAPER_ENTRY=0
export ENABLE_AGENT_SPREAD_ENTRY=0
export ENABLE_AGENT_OBSERVATION=0
export ENABLE_AGENT_STREAM=0
docker compose -f compose.yaml config --quiet
# Supply dummy credentials only to render the override, never start it.
KITE_API_KEY=validation-only KITE_ACCESS_TOKEN=validation-only \
  docker compose -f compose.yaml -f compose.paper.yaml config --format json | python3 -c '
import json,sys
c=json.load(sys.stdin)
vols=c["services"]["db"]["volumes"]
assert any(v.get("source")=="connected_paper_db_data" and v.get("target")=="/var/lib/postgresql/data" for v in vols)
assert not any(v.get("source")=="db_data" for v in vols)
assert c["services"]["backend"]["environment"]["ENABLE_CONNECTED_PAPER_ENTRY"]=="0"
print("Connected configuration isolation: PASS")
'
docker compose -f compose.yaml build backend dashboard
printf 'FROM ai-trader-backend\nRUN python -m pip install pytest\n' | docker build -t ai-trader-phase9-test -
docker run --rm --network none --entrypoint sh \
  -e OFFLINE_SANDBOX=1 -e TRADE_MODE=paper -e CONNECTED_PAPER_ONLY=0 \
  ai-trader-phase9-test -c 'python -m pytest tests/test_execution_safety.py tests/test_kite_market_data.py tests/test_paper_recovery.py tests/test_connected_paper_api.py tests/test_session_calendar.py tests/test_market_agents.py tests/test_agent_pipeline.py tests/test_agent_extensions.py tests/test_snapshot_coverage.py tests/test_stream_cache.py tests/test_spread_lifecycle.py tests/test_spread_e2e.py tests/test_kite_reconnect.py -v'
