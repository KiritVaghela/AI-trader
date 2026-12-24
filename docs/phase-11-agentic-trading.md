# Phase 11 — Agentic trading

Baseline: PR #2 merged; 86 regression tests reported passed before the observation-only coordinator was added. Market-day checklist operator-reported complete, logs not independently audited.

## Scope

- 11.1 Coordinator and evidence contracts: initial observation-only implementation on main; tests pending.
- 11.2–11.5 Sentiment, technical levels, option chain and regime agents.
- 11.6 Strategy selection, including no trade and defined-risk spreads only after multi-leg execution support.
- 11.7 Independent risk gate.
- 11.8 Autonomous paper execution, explicitly opt-in.
- 11.9 Position management.
- 11.10 Agent dashboard and audit trail.
- 11.11 Historical replay and out-of-sample validation.
- 11.12 End-to-end paper validation.

## Safety gates

Keep live execution locked. Preserve manual paper controls and default-disabled automatic entry. Use verified calendar, 09:15–15:30 IST, entry cutoff 15:15. Opening observation until 09:45 is provisional. Missing or stale evidence, disagreement and invalid risk inputs must fail closed. Never use synthetic prices in connected mode. Validate costs and net-risk accounting before autonomous entry. Require deterministic tests, restart recovery and real-session evidence before declaring completion.
