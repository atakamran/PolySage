# Public paper upgrade, 17 December 2026

The existing four workers share five-share FOK cash reservations. No real-money route is enabled. The paper account, open positions and experimental history remain in the existing SQLite ledger. A running interpreter needs a normal restart to load these changes. Do not run a second persistent writer.

## Operation

- Start with `python run.py paper --assets btc,eth,sol,xrp`. The default remains uncalibrated Oracle Fusion. The heartbeat reports exposure, available and reserved cash, active strategy, latest prediction age, source status and remaining windows. For a bounded audit of an existing ledger use `python -m polysage.research --since START --until END` with UTC Unix seconds and an exclusive end.
- Create an empty file named `data/paper_v2/STOP` to block reservations and fills across restarts. Remove it only to resume entries. Monitoring and official settlement continue. Four consecutive losses trigger a portfolio entry pause until 30 minutes after the latest loss. Three data-error cycles trigger a 30-second pause for that worker. These are new safety choices, not optimized parameters. The latter pause is process-local. Existing $20 exposure, daily-loss and drawdown limits remain. All unsettled costs plus reservations count as correlated exposure at full loss. $10 caps apply only in a separate replay.
- HTTP attempt status separates successful latency from transport, TLS, local permission, HTTP and JSON errors. Older two-field observations lack outcome codes and are excluded from HTTP rate estimates. Recovery measures time from first recorded data error to the next usable snapshot cycle, including intervening waits. An outage still in progress has no recovery duration.
- Raw [market data](https://docs.polymarket.com/market-data/realtime-data) updates require a per-token epoch and contiguous seq. Apply absolute sizes atomically, delete zero sizes and check the advertised best prices. Unsequenced cache data cannot anchor deltas. Gaps discard depth and trigger resubscription. REST remains mandatory if a post-arrival update lacks order parameters. Keep the two-second freshness check. Empty and crossed markets cannot be repaired by retries.
- [BTC](https://polymarket.com/event/btc-updown-5m-1797521700), [ETH](https://polymarket.com/event/eth-updown-5m-1797561600), [SOL](https://polymarket.com/event/sol-updown-5m-1797486900) and [XRP](https://polymarket.com/event/xrp-updown-5m-1797563100) five-minute rules reference Chainlink 60-second TWAP. Validate each active market against its metadata. The [fee schedule](https://docs.polymarket.com/trading/fees) gives taker coefficients 0.05 for BTC five-minute and 0.01 for the other three, multiplied by shares and p(1-p). A schedule mismatch stops entry. Polymarket website openPrice is a separate, potentially unavailable opening reference. Binance candles and flow are predictors only. No entitled Chainlink stream was supplied. The price feed requires provider authorization and a verified matching TWAP product. Only closed, officially resolved mapped outcomes release virtual cash.

## Research

Use `python -m polysage.research` for scoring and `python -m polysage.research --check-ml` for a synthetic runtime test. Install the research requirements in a compatible Python environment. Never infer performance from fixture checks.

- Historical features require timestamped mapped books, fees, a fresh proxy prediction and an official label. A single eligible observation per market enters each window. Price movement, liquidity, volatility, opening basis, flow, freshness and lagged cross-asset dependence use information available by decision time. Old captures use missingness flags for absent candle features. No measured current oracle basis is available.
- Walk-forward reporting starts at 123 candidate windows and requires at least 90 training and 30 calibration windows after purging late labels. Time blocks group simultaneous coins. Data coverage, class balance and liquidity can raise the requirement. The descriptive scores use all eligible labeled observations. Reports compare fixed models, an equal-weight ML ensemble and a predeclared trending-versus-ranging rule. These comparisons are exploratory.
- Use `python -m polysage.registry train` to freeze challengers manually. This reserves 20 held-out windows after the two purges, requiring at least 142 windows. Optional `--archive PATH --sha256 HASH` accepts a trusted, closed PolySage SQLite capture with separately verified SHA-256, complete mapped official-label records, disjoint markets and historical timestamps. It never writes to the account. A checksum cannot establish the producer's honesty. No external archive was supplied.
- Native tree artifacts and numeric logistic/calibration parameters are saved before bootstrap refits, reloaded and compared. The manifest records hashes, package versions, partitions, data fingerprint and freeze time. Use `python -m polysage.registry review --bundle HASH --model ensemble` for later local windows only. The optional explicit `promote` action changes only the offline research designation. Both holdout and subsequent forward cohorts require at least 20 paired windows, a negative upper bound on paired Brier difference versus Fusion, positive lower bounds on mean net P&L and better simulated net P&L in both latency scenarios. These gates are minimum safeguards. Model selection and repeated reviews still require independent replication. Use `status` or `rollback` to inspect or revert the research designation to Fusion. No registry change controls paper or live trading.
- Compare 0.5 and 1.5 second simulated delay floors on the same subset with both observed arrival pairs. A missing pair is excluded from the fill denominator. This conditional replay cannot measure private order latency, queue priority, venue rejection or unobserved market impact. The bootstrap resamples whole windows and suppresses intervals below 20 windows.

## Live boundary

The retired clients used legacy SDKs, disk-cached credentials, FAK retries and incomplete fill assumptions. Authentication, approvals and legacy submission methods now refuse calls. The offline reconciliation boundary checks confirmed taker receipts, trade identity, executed quantities, actual prices, fees and balance changes. Missing, partial or ambiguous evidence remains blocked. It cannot sign or post.

Before a separately authorized integration, follow the [unified SDK migration](https://docs.polymarket.com/migrate/clob-sdk-to-unified-sdk) and [user stream](https://docs.polymarket.com/trading/realtime-order-updates). Still required are verified account and geographic eligibility, secure signing and credential storage, an idempotent durable submission journal, timeout reconciliation without blind repeats, user-stream recovery, actual fee and balance reconciliation, official redemption and tested emergency shutdown. No wallet access or live latency measurements were attempted.

## Verification snapshot

Base a9e2072. Python 3.14.5 used the existing environment's pure-Python packages via PYTHONPATH because its Python 3.12 interpreter is missing. The existing persistent runner remained active and was never restarted. The reports below describe different runs.

| Check | Result |
| --- | --- |
| python -W error -m unittest discover -v | 133 passed, including 16 new cases |
| python selftest.py | Passed with dotenv disabled, synthetic fixtures only |
| python -m pip check | Failed. The installed wheels for bitarray, charset-normalizer, ckzg, cytoolz, pydantic_core and regex target an incompatible Python. |
| python -m polysage.research --check-ml | Blocked at missing sklearn. No native estimator fit or artifact roundtrip verified on this machine. PyPI connections denied. |
| python -m polysage.research | Read the original experiment. 73 observations, 23 independent windows, 6 with paired arrival depth. No valid folds or promotion. |
| python run.py paper --probe --assets btc,eth,sol,xrp | Local outbound socket denial on all four. |
| python run.py paper --status | Original account summary below. |
| python tools/ws_check.py --seconds 30 | All four denied during discovery, before subscription. Live sequence behavior remains unverified. |
| python tools/forward_check.py --seconds 600 | 600.01 seconds. During development the isolated process recorded 38 denied requests and 76 cooldown cycles per asset. No successful requests, predictions, intents, fills or settlements. Its separate $100 remained intact. Later code changes were tested offline. |

### Concurrent existing paper runner

17 December 2026, 14:48:23–14:58:23 UTC. Reproduce with `python -m polysage.research --since 1797518903 --until 1797519503`. The old runner saw actual public data. It had 115 snapshots and predictions in 309 cycles, 23 data errors, four additional research errors and six official labels. All seven intents reached arrival checks. Four BTC asks moved above the limit. The three new five-share paper fills were SOL DOWN at 0.21, BTC DOWN at 0.17 and XRP DOWN at 0.14. They cost $2.64960 including $0.04960 in fees and were unresolved at cutoff. A $5 official virtual payout was for an earlier XRP position. These observations do not validate the modified build.

| Asset | Errors / cycles | Older book p50 / p95 ms | Median recovery to snapshot cycle | Median intent to arrival ms |
| --- | --- | --- | --- | --- |
| BTC | 7 / 72 | 649 / 1223 | 11.77 s | 1532 |
| ETH | 6 / 73 | 606 / 1145 | 10.81 s | unavailable |
| SOL | 4 / 82 | 646 / 1458 | 18.37 s | 1411 |
| XRP | 6 / 82 | 595 / 1438 | 30.36 s | 1055 |

At 14:58 UTC the original $100 account had $124.04340 available, $0 reserved, $1.59130 active cost and $1.05830 awaiting official resolution. Realized P&L was +$26.693 over 28 wins and 25 losses, with $1.0066 total fees including open orders. Maximum realized drawdown was $19.04886. The mixed-version record has 56 simulated fills from 125 closed intents, 44.8%. Only 45 fills have comparable recorded decision prices. Their aggregate execution cost was $4.875 below decision prices. This is conditional paper price improvement, not live slippage. The experiment predates this upgrade.

### Historical comparisons

| Predictor | Brier (window bootstrap 95% interval) | Log loss | Replay attempts / fills | Simulated net |
| --- | --- | --- | --- | --- |
| Market midpoint | 0.1453 (0.0988–0.1973) | 0.4315 | 0 / 0 | $0 |
| Proxy Fusion | 0.1631 (0.1113–0.2175) | 0.4726 | 4 / 2 | +$1.37984 |
| Momentum | No probability | unavailable | 0 / 0 | $0 |

These are descriptive results on the same 73 labeled observations. The market midpoint had lower observed losses. Only six were replayable, so two simulated fills provide no evidence of transferable profit. The $10 and $20 scenarios gave identical totals. No dual-delay sample or untouched ML comparison was available. At least 100 additional independent windows are needed for the first walk-forward fold and 119 for registry training, subject to label timing and class coverage.

### Changed files

- polysage/paper.py, public_http.py, stream.py, execution.py and fusion.py implement the transport, execution, feature and risk changes.
- polysage/research.py and registry.py handle data integrity, scoring, historical replay and offline model artifacts.
- polysage/live.py, auth.py, auth_v2.py and executor.py isolate real-money interfaces.
- test_upgrade.py adds regression coverage. README.md and this report document operation and evidence.
