#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
name="ai-trader-agent-test-$$"
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker network rm "$name" >/dev/null 2>&1 || true
}
docker network create --internal "$name" >/dev/null
trap cleanup EXIT
docker run -d --name "$name" --network "$name" -e POSTGRES_PASSWORD=test-only -e POSTGRES_DB=agent_test postgres:17 >/dev/null
for i in $(seq 1 60); do
  if docker exec "$name" pg_isready -U postgres -d agent_test >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec "$name" pg_isready -U postgres -d agent_test
docker run --rm --network "$name" --entrypoint sh \
  -e OFFLINE_SANDBOX=1 -e CONNECTED_PAPER_ONLY=0 -e ENABLE_AGENT_PAPER_ENTRY=0 \
  -e "AGENT_TEST_DATABASE_URL=postgresql+psycopg://postgres:test-only@$name/agent_test" \
  ai-trader-phase9-test -c 'python -m pytest tests/test_agent_postgres.py -v'
