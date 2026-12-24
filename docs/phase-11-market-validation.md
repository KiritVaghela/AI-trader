# Phase 11 market validation

Status: NOT RUN. Do not enable autonomous entry until integration gates pass.

## Before market session
- Run isolated regression suite and disposable PostgreSQL integration tests.
- Confirm live execution disabled and both paper entry flags zero.
- Confirm configured calendar and Kite credentials without logging secrets.
- Confirm dashboard builds and agent reports are fresh.

## During 09:15–15:30 IST
- Verify NIFTY and BANKNIFTY spot, completed candles and paired option depth against Kite.
- Verify no entry before 09:45 or after 15:15.
- Verify disconnect invalidates evidence; reconnect requires new quotes.
- Verify snapshot export contains actual timestamps and depth.
- Verify audit survives backend restart and correlate order IDs with durable state.
- Keep autonomous entry disabled until risk and recovery tests pass.

## Open blockers
- Full option-chain WebSocket cache and reconnect validation.
- Spread ledger is experimental: no exit lifecycle, shared portfolio lock or cost-inclusive risk.
- Snapshot replay currently selects prior candidate quotes only; holding quote coverage and replay cadence need validation.
- PostgreSQL tests cover audit records, not actual multi-underlying provider integration.
- Actual market session evidence not collected.
