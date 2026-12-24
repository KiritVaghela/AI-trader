#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export DB_PASSWORD=disposable-validation-only
export KITE_API_KEY=validation-only KITE_ACCESS_TOKEN=validation-only
export ENABLE_CONNECTED_PAPER_ENTRY=0
project="ai-trader-isolation-$$"
base=(docker compose -p "$project" -f compose.yaml)
paper=(docker compose -p "$project" -f compose.yaml -f compose.paper.yaml)
cleanup() { "${paper[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; "${base[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT
sql() { local mode="$1"; shift; if [ "$mode" = base ]; then "${base[@]}" exec -T db psql -v ON_ERROR_STOP=1 -Atc "$1"; else "${paper[@]}" exec -T db psql -v ON_ERROR_STOP=1 -Atc "$1"; fi; }
"${base[@]}" up -d --wait db
sql base "CREATE TABLE isolation_probe (value text); INSERT INTO isolation_probe VALUES ('offline');"
"${paper[@]}" up -d --wait db
test "$(sql paper "SELECT to_regclass('public.isolation_probe') IS NULL")" = t
sql paper "CREATE TABLE isolation_probe (value text); INSERT INTO isolation_probe VALUES ('connected');"
"${paper[@]}" restart db
"${paper[@]}" up -d --wait db
test "$(sql paper 'SELECT value FROM isolation_probe')" = connected
"${base[@]}" up -d --wait db
test "$(sql base 'SELECT value FROM isolation_probe')" = offline
echo "PASS: database volumes isolated; connected data survives restart; offline data preserved"
