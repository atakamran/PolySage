# Four-coin Paper Monitor Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Restore BTC, ETH, SOL and XRP paper monitoring and previous terminal colors, and remove avoidable clock calibration failures.

**Architecture:** Parameterize the existing runner rather than restore the legacy execution path. Keep the existing SQLite account, single writer and one shared open position. Use bounded exchange clock estimates and the existing logger.

**Tech Stack:** Python standard library, SQLite, existing polysage.logx.

**Spec:** User request in this chat: restore the four previous coins, fix clock failures, add colors like before.

## Constraints

- Existing account remains unchanged; no database migration or reset.
- Two-second book freshness and official-only settlement remain enforced.
- Explicit market fee schedules: BTC .05, ETH/SOL/XRP .01, exponent 1.
- Empty liquidity skips that coin; other coins continue.
- Colors auto-disable for redirected output and NO_COLOR; wallet imports remain excluded.

## Tasks

- [x] Add failing tests for asset discovery, fee validation, isolation, shared exposure, bounded clock estimates and console colors.
- [x] Parameterize observe/snapshot/cycle, add default four-coin CLI selection, and preserve account-wide risk limits.
- [x] Retain conservative clock upper bounds when precision is within the two-second freshness budget; expose uncertainty and back off failed calibration.
- [x] Reuse logx formatting and plain-text file logs for the paper entrypoint.
- [x] Run unittest discovery, legacy selftest, and read-only probes of all four live markets; obtain independent review.

## Verification

- `python -W error -m unittest discover -q`: 41 tests passed.
- `python selftest.py`: all legacy smoke tests passed; synthetic outcomes are not performance evidence.
- `python run.py paper --probe`: BTC/ETH/SOL/XRP books and explicit fee metadata fetched successfully without opening the ledger.
- Explicit live clock calibration and an isolated temporary paper loop completed all four coins with exit 0; measured clock uncertainty was 0.650s for that run.
- Child terminal preview verified actual yellow/red/green/cyan ANSI output; production auto-color detection and NO_COLOR remain respected.
- Existing experiment and $100 balance verified unchanged; no real orders submitted.
- Independent review found no actionable P1/P2 issues and independently reran all 41 tests.

Ruling: reuse the existing development branch rather than create another worktree, because this is a direct continuation of its paper-runner fixes.

## Follow-up: simulated-arrival timing regression

The ETH intent in the user's log passed the strategy filters, but the arrival
retry used a one-second deadline against a clock upper bound whose uncertainty
could exceed one second. A deterministic reproduction with 1.397s uncertainty
failed before the correction.

Acquisition now has a monotonic allowance of two seconds plus clock uncertainty
after the minimum 500ms simulated delay. This does not relax the original limit,
the post-arrival timestamp requirement, two-second freshness, depth, expiry or
account risk checks. Responses completing after that allowance cancel safely;
the underlying transport retains its own existing socket timeout/retry behavior.
Cancellation logs include price changes or timing reasons. Wide positive spreads
are yellow liquidity skips; crossed books remain data errors.

`python -W error -m unittest discover -q`: 47 tests passed. New tests demonstrate
an eligible ETH five-share fill with its 0.01 fee schedule, persistence across
restart, safe cancellation without cash movement, no price chasing, and rejection
of a response after the acquisition deadline. These are deterministic correctness
tests, not observed trading performance. Independent review found no P1/P2 issue
and independently ran all 47 tests.

## Review Focus

- A failure or empty book for one coin must not stop the other three.
- No separate bankroll per coin or simultaneous correlated exposures.
- Missing/unsupported fees remain a no-trade condition.
- Clock calibration failure cannot repeatedly flood time requests or reuse an old book.
- JSON status/probe remain machine-readable; logs never require wallet configuration.
