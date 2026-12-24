# Connected Kite paper runtime (experimental)

The default compose.yaml is offline. The explicit compose.paper.yaml override
allows backend internet egress, injects only Kite data credentials, and forces
paper/manual execution. It is not a live trading configuration. Kite tokens
are not intrinsically read-only; the application must enforce execution isolation.

Use the existing .env with KITE_API_KEY and KITE_ACCESS_TOKEN populated.
Never commit credentials or print expanded compose configuration.

```sh
docker compose -f compose.yaml -f compose.paper.yaml config --quiet
docker compose -f compose.yaml -f compose.paper.yaml up -d --build
docker compose -f compose.yaml -f compose.paper.yaml ps
curl -fsS http://localhost:5050/api/broker/status
```

The scanner is observation-only. The collector, database timestamps, cache,
manual routes, risk guards and paper lifecycle require end-to-end validation.
The connected backend has general outbound network access, not an API allowlist.

Return to offline mode without deleting volumes:

```sh
docker compose -f compose.yaml up -d --force-recreate backend
```

Do not use down -v. Do not enable live trading.
