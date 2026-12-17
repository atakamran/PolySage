# Independent coin positions and readiness implementation plan

> Execute inline with superpowers:executing-plans, preserving the existing development branch and unfinished research work.

**Goal:** A held coin does not block evaluation or eligible purchases of other coins.

**Architecture:** Keep one shared persistent paper account and at most one unsettled position/reservation per asset. Serialize cash, pending exposure, reservations and loss checks in SQLite. After the user delegated the budget choice and specified five-share buys and $100 paper capital, select $20 aggregate exposure/daily worst-case loss/drawdown caps to allow four qualifying five-share entries. Hold each purchase for official settlement.

**Tech Stack:** Python, SQLite, public HTTPS/WebSocket, sklearn/LightGBM/XGBoost.

**Spec:** User request in this chat: independently pursue BTC/ETH/SOL/XRP opportunities, complete forward/recovery/ML/readiness checks, persistent partial accounting if FAK is enabled, authorized Chainlink and live reconciliation review.

## Constraints and review focus

- Preserve existing account identity, cash, orders, events and existing uncommitted changes. Reuse codex/paper-http-recovery.
- Expired unresolved costs and every reservation consume the aggregate loss budget.
- Same-asset duplicates, concurrent workers, restart recovery and incomplete marks must fail safely.
- FOK remains the only persistent policy to preserve the user's five-share minimum. FAK remains offline-only.
- No real orders or implicit use of legacy wallet caches. Authentication/eligibility and provider entitlements cannot be invented.
- Training requires independent real resolved windows; runtime smoke data is never performance evidence.

## Tasks

- [x] Write and run failing portfolio tests for multiple affordable coins, same-asset exclusion, race-safe reservations, aggregate risk, independent settlement and complete marks.
- [x] Implement additive reservation table, legacy intent recovery, per-asset holds and correct aggregate accounting. Preserve orders and experiment identity.
- [x] Keep persistent FOK only after the five-share clarification; reject partial matches in the ledger. No FAK rollout.
- [x] Make replay chronological across decision reservations, arrival fills/releases and official-observation settlements. Add regressions for favorable-price risk leakage and overlapping intents.
- [x] Verify WS invalidation and recovery with controlled disconnects and fresh real exchange books for all four assets across two subscription generations; evidence in data/ws-check-final.json.
- [x] Install all ML requirements and validate all real fit/calibrate/predict/bootstrap paths with warnings as errors. Report one eligible independent saved window; no performance promotion.
- [x] Run bounded public forward checks, update documentation, execute full tests/selftest and obtain independent review. Follow-up official settlement evidence is recorded in the readiness document.

## Progress

Baseline: 84 unittest tests passed with warnings as errors. All four public book probes passed. Existing ML packages absent; installation started. No relevant memory registry entry found.

Ruling: user delegated paper budget selection; use $20 caps with the shared $100 initial account and exactly five shares per buy. FAK is excluded by the minimum quantity requirement. Existing realized balances are preserved rather than reset.

Verification: 105 unittest tests pass with warnings as errors; legacy selftest passed; pip check passed; all three ML estimators passed the runtime check with 30 predictions and sensitivity bands each. Real WS recovery verified for BTC/ETH/SOL/XRP. First forward attempt was denied/timed out; second 363-second run recorded 70 real snapshots/predictions and four qualifying five-share paper fills held concurrently ($7.34416 including fees), plus seven data-error cycles. No real orders.

Independent review found the collector read-lock deadlock, replay intent reservation mismatch and label starvation. Each was reproduced before fixing; regression tests and the full suite passed afterward. Reviewer found no additional important online accounting, migration, settlement, WS, TLS or auth issue. Intentional offline FAK, disabled live trading, insufficient training/performance evidence and pending documentation were explicitly reviewed as limitations rather than code defects; documentation is now updated.

External requirements remain open: sustained unrestricted authorized access, sufficient independent training and untouched forward windows, entitled Chainlink credentials, supported live SDK/reconciliation/secure credentials and independent account/jurisdiction eligibility. These are not represented as completed by passing paper tests.

Follow-up settlement check exited normally: two official payouts applied (one win/one loss), two positions still pending official resolution with $3.97298 cost retained. Test account cash $97.65584; the isolated trial is not fully settled and cannot support a profitability claim. Latest main-account research report: 11 eligible samples across four independent windows, one paired-depth replay sample. No model promoted. Changes were developed in the preserved development branch.
