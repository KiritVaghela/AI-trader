# AI Trader — Intel Mac local Docker runbook

## 1. Scope and verified environment

Verified on 24 December 2026 on an Intel MacBook Air (x86_64), macOS Monterey 12.7.6, Docker Desktop 4.41.2, Docker Engine 28.1.1 and Compose 2.36.0. Docker VM: 4 CPUs, approximately 3.82 GiB RAM. Approximately 28 GB free disk was reported before installation; check current capacity before building. This is an offline, credential-free paper sandbox, not a live market deployment. Do not enter broker credentials or select LIVE. Server-side paper-only enforcement is not yet verified.

Docker avoids native Intel macOS PyTorch/pandas-ta dependency conflicts. Native Homebrew PostgreSQL, Python virtual environments, Node and npm are not required to run this stack. Git, Docker Desktop with Compose, and openssl are required. Use a Docker Desktop release compatible with your macOS version; newer releases may not support Monterey. Keep SIP enabled.

## 2. Prerequisites and checks

Start Docker Desktop and wait for its engine to become ready. In Terminal:

```bash
sw_vers
uname -m
git --version
docker version
docker compose version
docker info --format 'CPUs={{.NCPU}} Memory={{.MemTotal}}'
df -h /System/Volumes/Data
```

## 3. Get the code

For a new checkout while PR #1 is open:

```bash
cd ~
git clone https://github.com/KiritVaghela/AI-trader.git
cd AI-trader
git fetch origin
git switch --track origin/feature/local-docker
```

For the existing checkout already on the PR branch:

```bash
cd ~/AI-trader
git status --short --branch
git pull --ff-only origin feature/local-docker
```

If on another branch, preserve local changes before switching. After the PR is merged, use the merged main branch instead (verify merge first).

## 4. Local configuration

Existing Docker users: migrate first using the instructions below; do not generate a new database password for an existing volume.

From the repository root:

```bash
umask 077
if [ ! -e .env ]; then
  sed "s/^DB_PASSWORD=$/DB_PASSWORD=$(openssl rand -hex 24)/" .env.example > .env
fi
chmod 600 .env
docker compose --env-file .env config --quiet
echo $?
```

Expected exit code 0. Do not print or commit the password. Keep the existing file when restarting: changing the password does not automatically change the database role in an existing volume. Native execution uses the same .env. Compose explicitly selects paper mode, manual confirmation and blank broker/data credentials.

## 5. First installation — database

```bash
docker compose --env-file .env pull db
docker compose --env-file .env up -d db
docker compose --env-file .env ps
docker compose --env-file .env logs --tail=100 db
```

Wait for healthy status. Initial shutdown/restart during TimescaleDB tuning is normal if the final log reports ready to accept connections.

```bash
docker compose --env-file .env exec -T db psql -U trader -d trading \
  -c "SELECT version();" \
  -c "SELECT extversion FROM pg_extension WHERE extname='timescaledb';" \
  -c "SELECT hypertable_name FROM timescaledb_information.hypertables;"
```

Verified PostgreSQL 17.12, TimescaleDB 2.32.3 and seven hypertables: tick_data, second_candles, minute_candles, five_minute_candles, option_chain, features_macro, features_micro. Schema initialization runs only on a fresh database volume.

## 6. Build and start backend and gateway

```bash
docker compose --env-file .env build backend
docker compose --env-file .env up -d backend gateway
docker compose --env-file .env ps
docker compose --env-file .env logs --tail=100 backend
curl --max-time 10 -i http://127.0.0.1:5050/api/broker/status
```

Initial backend build took 288 seconds on the tested Mac. The Dockerfile installs CPU-only PyTorch and XGBoost, runs pip check and verifies ML imports and the PyTorch/NumPy bridge. Expected API HTTP 200, broker Paper, mode paper, confirmation_mode manual. No credentials are needed for this smoke test.

## 7. Build and start dashboard

```bash
docker compose --env-file .env build dashboard
docker compose --env-file .env up -d dashboard
docker compose --env-file .env ps
docker compose --env-file .env logs --tail=100 dashboard
curl --max-time 10 -i http://127.0.0.1:3000/api/broker/status
open http://localhost:3000
```

Build services sequentially to limit memory pressure. Next.js 16.2.1 started successfully (ready in 289 ms). Dashboard rendering and proxied API HTTP 200 were verified. TEST should be selected. Empty charts, unknown regime and missing NIFTY price are expected without market data/backtests/models.

## 8. Architecture and endpoints

Mac localhost:3000 and :5050 -> Nginx gateway -> Next.js and Flask on the internal offline network. Flask connects to db:5432 on the same internal network. Only the gateway joins the additional host_access network; database ports are not published. Gateway image observed: nginx 1.31.11. The internal network flag was verified, but outbound blocking and application-level paper isolation are not yet proven.

- Dashboard: http://localhost:3000
- Backend: http://localhost:5050
- Direct broker status: http://localhost:5050/api/broker/status
- Proxied broker status: http://localhost:3000/api/broker/status
- SSE: http://localhost:5050/api/stream

## 9. Smoke tests and observed results

```bash
bash scripts/docker-smoke-test.sh
docker stats --no-stream
docker network inspect ai-trader_offline --format 'Internal={{.Internal}}'
docker compose --env-file .env exec -T backend ps -eo pid,ppid,args
```

Smoke checks passed on 24 December 2026: TimescaleDB extension, CPU ML imports and tensor conversion, both broker status endpoints. Internal=true. Screenshot confirmed dashboard rendering in TEST mode. Broker status: connected simulated Paper, manual confirmation, zero open positions/trades, daily P&L zero, maximum concurrent positions 1, maximum daily loss -5000 INR (existing application defaults, not a recommended risk policy).

| Service | Observed idle memory | Limit |
|---|---:|---:|
| Backend | 424.4 MiB | 2 GiB |
| Dashboard | 83 MiB | 768 MiB |
| Database | 44.32 MiB | 768 MiB |
| Gateway | 5.316 MiB | 64 MiB |

Total approximately 557 MiB; CPU readings summed to 0.11% at that instant. Not a load test.

## 10. Daily operation

Unified lifecycle commands (from repository root):

```bash
bash platform.sh start
bash platform.sh stop
bash platform.sh restart
bash platform.sh status
bash platform.sh logs
bash platform.sh test
```

The script checks Docker and Compose configuration, preserves volumes and prints endpoints on start. Run test after startup to verify readiness. Ctrl+C exits log following without stopping services. Equivalent manual commands follow.

```bash
cd ~/AI-trader
docker compose --env-file .env up -d
docker compose --env-file .env ps
open http://localhost:3000
```

Stop, restart or remove containers while retaining named volumes:

```bash
docker compose --env-file .env stop
# Alternatively restart running services:
docker compose --env-file .env restart
# Alternatively remove containers/network (retains named volumes):
docker compose --env-file .env down
```

After pulling code changes, rebuild affected images and recreate services:

```bash
git pull --ff-only
docker compose --env-file .env build backend
docker compose --env-file .env build dashboard
docker compose --env-file .env up -d
bash scripts/docker-smoke-test.sh
```

Never use down -v or prune volumes to troubleshoot unless intentional data deletion is authorized. Named volumes retain database, saved models and logs. Keep the environment file backed up securely.

## 11. Troubleshooting

- Docker daemon unavailable: start Docker Desktop and retry docker version.
- Native torch/pandas-ta installation fails: use the Docker Linux CPU environment instead.
- ModuleNotFoundError: psycopg: pull the SQLAlchemy driver fix (78f6b708); the URL explicitly uses postgresql+psycopg2 and the installed psycopg2-binary driver. Rebuild backend.
- Backend healthy but localhost connection refused: pull gateway fix (f31a792); start gateway and backend. Check docker compose ps and gateway logs. Do not remove internal network isolation.
- HTTP 502 from gateway: check upstream service startup and logs; dashboard must be running for port 3000.
- Port already in use: inspect with lsof -nP -iTCP:5050 -sTCP:LISTEN and similarly for 3000; do not kill unrelated processes blindly.
- Missing models or empty charts: expected in the offline sandbox; do not fabricate data.
- Low disk or memory: inspect df -h /System/Volumes/Data, docker system df and docker stats --no-stream. Build sequentially; avoid deleting persistent volumes.
- Database unhealthy: inspect db logs and schema initialization; do not reset volumes blindly.

## 12. Outstanding validation and limitations

Duplicate collector launches were observed at startup, followed by a defunct Python child process. Offline collector disabling, subprocess lifecycle fixes, server-side paper-only enforcement and paper isolation tests remain pending. The LIVE control is visible but must not be used in this sandbox. Real market data, trained models, backtests, actual paper order lifecycle, outbound network blocking and load performance have not been verified. Existing history log reported 11 closed test trades; provenance not established. Flask development server is local-only. Image tags are mutable and transitive dependencies are not fully locked; the observed versions are evidence, not reproducibility guarantees. PR #1 remains open pending remaining validation.

## 13. Expanded Docker configuration (pending validation)

Use the same root .env for Docker and native execution. See .env.example for supported settings. Keep the existing database password; do not overwrite the environment file. Trading parameters and log level are passed through Compose. Model and log directories are fixed to persistent mount paths; individual model paths can be overridden. MAX_DAILY_LOSS is a signed INR threshold (default -5000), not 0.05. Existing native configurations using a positive value must be corrected before startup.

KITE_* and TRUEDATA_* are reserved placeholders only; Compose deliberately passes empty credentials, including ZERODHA_* execution credentials. The existing collector uses TrueData, not Kite. Connected paper mode requires a separate data adapter, token generation and storage, restricted egress, and tests proving no broker order calls. Do not populate credentials yet. TRADE_MODE and ORDER_CONFIRMATION remain fixed to paper/manual in Compose. OFFLINE_SANDBOX disables automatic collector startup and rejects non-paper OrderManager initialization. Docker init handles orphaned children; this does not resolve all collector lifecycle races in connected mode.

After updating configuration, rebuild backend and recreate it using docker compose --env-file .env up -d --build backend. Run the smoke tests. These changes have not yet been validated on the Mac.

## 14. Migrate from the previous Docker environment file

Before starting this revision, preserve the existing .env.docker privately. If .env does not exist, create it from .env.example and copy the existing DOCKER_DB_PASSWORD value into DB_PASSWORD without printing it. If .env already exists, edit it in place; preserve any native credentials. Set DB_USER=trader and DB_NAME=trading for the existing Docker volume, and use its original password. Do not overwrite an existing .env or delete the old file until the smoke test succeeds. Keep both files ignored by Git during migration. Docker uses the shared database identity; changing it does not migrate an initialized PostgreSQL volume. Native database access requires a matching native database role and password. Offline Compose still explicitly blanks all market-data and execution credentials. 
