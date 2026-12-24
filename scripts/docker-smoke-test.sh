#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
dc=(docker compose --env-file .env)
"${dc[@]}" config --quiet
"${dc[@]}" exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "SELECT extversion FROM pg_extension WHERE extname='"'"'timescaledb'"'"';"'
"${dc[@]}" exec -T backend python -c 'import torch, numpy, pandas_ta, xgboost, lightgbm; assert torch.version.cuda is None; assert torch.from_numpy(numpy.ones(2)).sum().item()==2'
curl --fail --silent --show-error http://127.0.0.1:5050/api/broker/status
curl --fail --silent --show-error http://127.0.0.1:3000/api/broker/status
printf '\nSmoke checks passed; this is not proof of application-level paper isolation.\n'
