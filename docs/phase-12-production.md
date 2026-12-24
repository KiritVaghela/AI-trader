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
