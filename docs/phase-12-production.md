# Phase 12 — Production execution

Live execution remains locked. Reuse broker/zerodha_adapter.py and broker/order_manager.py; retire execution/ legacy paths after call-site audit.

## Findings
- Submission returns OPEN; manager requires COMPLETE and otherwise reports rejection.
- Legacy manager places both exits before fill confirmation.
- Kill switch retries ambiguous submissions and affects unrelated positions.
- Position query failure is indistinguishable from empty positions.
- Agent scanner and execution are paper-only.

## Acceptance gates (pending)
1. Verify all broker write call sites and isolate legacy paths.
2. Unify credentials and verify account identity; read-only reconciliation of orders, trades, positions and margins.
3. Durable intent ledger, unique correlation tags, unknown-outcome reconciliation, partial fills and restart recovery.
4. Independent risk limits, margin, quote freshness, session calendar and account-scoped exposure.
5. Hedge-first spreads and fill-aware exits; never assume atomic broker fills.
6. Agent observation and auditable proposals, separate execution authorization.
7. Dashboard status, scoped emergency controls, isolated production deployment.
8. Mocked contract tests, database restart tests, broker read-only acceptance, compliance and explicit operator authorization.

No real orders during development or CI. Phase 11 real-market acceptance is still pending. Do not remove the existing live lock until independently reviewed acceptance gates are satisfied.


## Isolated implementation and review status

The original paper manager remains locked. The standalone production service uses the Kite SDK directly for full order and trade evidence, the existing market adapter, session calendar and agents. Both legacy adapters now reject writes. Independent acceptance of the gates above is still pending. The draft contains a real order path. Keep it in observe mode until reviewed.

### Deployment boundaries

- One host, one persistent local Docker volume, one Gunicorn worker, one dedicated Kite account. Never run a second instance, use a different Compose project name, delete the volume, or trade separately on the account. File locking only protects processes sharing that volume. Back up the stopped volume and test restoration before use.
- Review the session file, broker permissions, permitted order types, registered outbound static IP, exchange rules, costs, session cutoffs and operator coverage before deployment. The service is loopback only. Do not publish the port or mount secrets inside the build context.
- Use a protected external directory containing separate files named kite_key, kite_token and operator. Use a current Kite access token and an independent random operator token of at least 32 ASCII characters. Keep these out of git, chat and logs. Renew the broker session outside the service. No API secret required.
- Configure LIVE_SECRET_DIR, KITE_USER_ID, LIVE_CAPITAL, LIVE_TRADE_LOSS, LIVE_DAY_LOSS, LIVE_COST_RESERVE (positive INR per group) and LIVE_MAX_WIDTH_PCT (maximum quoted width as percent of bid). No money defaults. Keep LIVE_SPREADS=0 unless approved. No other paper environment is used.
- Run bash scripts/validate_phase_12.sh --docker, Phase 9 regression, PostgreSQL and paper recovery, browser checks and live-market read-only acceptance separately. Docker validation runs with no external network at test time.

### Read-only commissioning

With the variables above exported, run from the repository root during a reviewed session after 09:45 IST.

```sh
LIVE_MODE=observe LIVE_APPROVAL='' docker compose -f compose.production.yaml up -d --build
docker compose -f compose.production.yaml ps
```

Open http://127.0.0.1:5051 and connect with the operator token. Check identity, limits, fresh broker check and preflight timestamps, agent evidence and zero exposure against Kite. Health checks indicate loop progress only. Never interpret stale data as flat. Observe mode reads real market data and broker state and never sends orders. A fresh same-ledger preflight is required within ten minutes before starting a flat agent worker.

### Real-money boundary

Only after independent approval, an operator can recreate the service with LIVE_MODE set to agent or exit and LIVE_APPROVAL set to REAL-<mode>-<Kite user ID>-<YYYY-MM-DD IST>. Agent mode can immediately place real orders without individual confirmation. Exit mode only manages known groups. Approval expires at day change. Restart in observe each session. No automatic restart or failover. Recreating with an open group in a write-enabled mode triggers recovery halt and attempts to flatten after reconciliation.

NIFTY intraday MIS only, one master lot, one group, at most three attempts per day and one per five-minute bucket. Price limits use best opposing depth and IOC. The worker records intent before submitting and never retries an unknown placement. Spread entry buys the hedge first. Exits cover shorts first. Directional stop at 25% premium loss, spread stop at one credit lost, targets at 50% of premium or credit earned. These are provisional strategy settings for review. The trade risk check also budgets the entire hedge premium or vertical maximum loss, whichever is larger, plus the configured reserve. P&L is gross fills less a reserve, not verified contract-note net. Stops are software monitored by REST polling. Outages, gaps, illiquidity, margin changes and failed exits can leave positions open or exceed limits.

### Incident response

Halt & exit persists a kill and requests closure. Exit group targets the displayed group ID. Neither action confirms execution. Verify fills, open orders and net positions independently in Kite. On any discrepancy, stale worker, incomplete exit or unknown order, supervise the account directly. Stop the worker before manual broker intervention to prevent competing exits. Preserve the ledger and broker statements. Unknown outcomes, external fills and prior-day open groups require independent reconciliation. Never clear these by wiping state.

For a reviewed halt with no unresolved groups, stop the worker and run the following with the actual account and IST date substituted. Reset reads the broker, rejects discrepancies, preserves daily usage, and invalidates preflight.

```sh
docker compose -f compose.production.yaml stop live
LIVE_MODE=observe LIVE_APPROVAL='' docker compose -f compose.production.yaml run --rm live python -m production.reset RESET-ACCOUNT-YYYY-MM-DD
```

Kite references: https://kite.trade/docs/connect/v3/orders/ and https://kite.trade/docs/connect/v3/margins/
