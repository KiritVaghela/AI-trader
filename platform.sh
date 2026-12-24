#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
usage() {
  printf 'Usage: bash platform.sh {start|stop|restart|status|logs|test}\n'
}
action="${1:-}"
case "$action" in
  start|stop|restart|status|logs|test) ;;
  *) usage; exit 2 ;;
esac
if ! docker info >/dev/null 2>&1; then
  echo "Docker is unavailable. Start Docker Desktop and wait until it is ready." >&2
  exit 1
fi
if [[ ! -f .env.docker ]]; then
  echo "Missing .env.docker. Follow docs/docker-setup.md first." >&2
  exit 1
fi
dc=(docker compose --env-file .env.docker)
"${dc[@]}" config --quiet
start_platform() {
  "${dc[@]}" up -d
  "${dc[@]}" ps
  echo "Dashboard: http://localhost:3000"
  echo "Backend: http://localhost:5050"
  echo "Use TEST mode only. Paper isolation validation is pending."
}
case "$action" in
  start) start_platform ;;
  stop) "${dc[@]}" stop ;;
  restart) "${dc[@]}" stop; start_platform ;;
  status) "${dc[@]}" ps ;;
  logs) "${dc[@]}" logs --tail=100 -f ;;
  test) bash scripts/docker-smoke-test.sh ;;
esac
