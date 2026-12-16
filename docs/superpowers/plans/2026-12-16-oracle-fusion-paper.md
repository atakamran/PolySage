# Oracle Fusion Paper Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Restore an explicit experimental oracle_fusion strategy in the durable four-coin paper runner.

**Architecture:** Keep the ledger, public-only execution and risk controls. A separate pure standard-library module obtains Polymarket's published opening reference, verifies the actual 60-second TWAP market configuration, and uses closed Binance one-second candles as a clearly labeled exchange predictor. It estimates a terminal TWAP distribution rather than treating a current spot price as the settlement price. This is an uncalibrated research baseline, not the authenticated Chainlink live feed or a proven best strategy.

**Tech stack:** Existing Python standard library, public Polymarket website/Gamma and Binance market-data endpoints.

**Spec:** User requests a working strategy like oracle_fusion rather than the restrictive favorite-price filter.

## Constraints and calls

- Official-only payouts and the existing $100 account remain intact; no wallet or dotenv imports.
- Explicit strategy names oracle_fusion (new default) and momentum (previous filter).
- Oracle fusion: 20-240s remaining, price .12-.88, model side probability >=.58 and estimated edge >=.04 after the actual market entry fee. Five real observed shares required; no 2:1 top-depth gate or synthetic fills.
- Model current prices are Binance proxies, never called official oracle values. Constant exchange/oracle basis over each window and zero-drift Gaussian future increments are unvalidated modeling assumptions.
- Use the actual official opening reference and its 60s rule; require complete contiguous closed candles for the opening proxy and >=120 returns for volatility. Reject stale, missing and future data.
- The website opening-price endpoint is undocumented and may become unavailable; fail closed on invalid/unavailable values.
- Closed V2 oracle markets with final resolutionStatus=resolved and exact [0,1] payouts must settle, while preserving legacy UMA support. Expiry/market price alone cannot settle.

## Tasks

- [x] Write failing deterministic tests for references, missing/gapped/future candles, TWAP forecast math, fee/edge gates, both directions and settlement status.
- [x] Add polysage/fusion.py and wire explicit CLI strategy selection, decision metadata and acquisition revalidation into paper.py.
- [x] Keep existing momentum behavior available and all shared risk/accounting checks enforced.
- [x] Verify all tests, live public reference/predictor observations and independent code review; update README.
- [x] Commit and push the verified changes.

## Validation

- All 59 unit tests pass with warnings treated as errors. The legacy selftest also passes; its synthetic returns do not establish current strategy performance.
- Independent review reported no actionable correctness findings and reran all 59 tests.
- Public Gamma TWAP configuration, published opening references and closed Binance one-second candles were observed for all four coins. Completed V2 market metadata supplied final oracle resolution fields supported by the new settlement path.
- A bounded live run used an isolated temporary ledger and produced real predictor/price decisions, plus conservative stale-data and empty-book refusals. No live simulated fill was observed. Entry at 180 seconds remaining and durable/idempotent official payout were exercised deterministically.
- Live latency exposed a scheduling issue: predictions were aging during Gamma metadata retrieval. Reference warmup and metadata now finish before the predictor and both books start concurrently; a three-worker barrier regression verifies this ordering. A subsequent live check encountered mostly empty books.
- The existing experiment 77efbcfd-8295-4f71-96c8-f6d57e83f5d2 still has $100 cash and no open or filled positions. No account reset or wallet access occurred.

## Evidence boundaries

Historical local calibration contains 465 rows from June 16-17, 2026, with 453 legacy real_oracle labels. It predates current TWAP rules and lacks execution replay, so it cannot establish today's best strategy or profitability.
