#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker run --rm --init --ipc=host \
  -e NEXT_TELEMETRY_DISABLED=1 \
  -v "$PWD/dashboard:/source:ro" \
  mcr.microsoft.com/playwright:v1.58.2-noble \
  bash -ec '
    mkdir -p /tmp/dashboard
    cd /source
    tar --exclude=node_modules --exclude=.next --exclude=test-results --exclude=playwright-report --exclude=".env*" -cf - . | tar -xf - -C /tmp/dashboard
    cd /tmp/dashboard
    npm ci
    npm install --no-save --package-lock=false @playwright/test@1.58.2
    npx playwright test
  '
