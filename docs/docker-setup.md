# Local Docker sandbox

This is an offline, credential-free sandbox, not a live market deployment.
The internal runtime network is intended to block external broker/data access;
verify isolation on the target Docker Desktop before relying on it.
No market data or trained models are bundled. Empty dashboard data is expected.
Do not add broker credentials or connect external networks.

From the repository root, create a separate environment file (do not overwrite native .env):
```sh
umask 077
test -e .env.docker || printf 'DOCKER_DB_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env.docker
docker compose --env-file .env.docker config --quiet
docker compose --env-file .env.docker up -d --build
docker compose --env-file .env.docker ps
bash scripts/docker-smoke-test.sh
```
Dashboard: http://localhost:3000. API: http://localhost:5050.
Use one backend process to retain the existing scanner startup behavior.
The image creates /app/.venv for existing subprocess paths.
PostgreSQL 17 with TimescaleDB is a candidate image; its tag is mutable and
must be verified on the target host. Schema initialization runs only on a fresh
database volume. Never delete a volume containing data to troubleshoot.
Direct dependencies are pinned; transitive dependencies and base images are not locked.
The Flask development server is for local use only.
Check logs with docker compose --env-file .env.docker logs --tail=100.
Stop with docker compose --env-file .env.docker down (volumes retained).
Runtime imports, database initialization, UI and isolation require local testing.
