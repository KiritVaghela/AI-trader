#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python -m unittest discover -s tests -p test_production.py -v
if [[ "${1:-}" == "--docker" ]]; then
  docker build -t ai-trader-phase12-check .
  docker run --rm --network none --entrypoint python ai-trader-phase12-check \
    -m unittest discover -s tests -p test_production.py -v
  docker run --rm --network none --entrypoint python ai-trader-phase12-check \
    -c 'import gunicorn, kiteconnect, production.service, data.kite_adapter'
fi
