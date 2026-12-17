# Paper bot readiness — 17 December 2026

The requested independent-entry behavior is implemented for the persistent public-data paper runner. A BTC purchase does not block ETH, SOL or XRP; each coin still needs its own eligible signal, fresh books and sufficient aggregate cash/risk budget. Purchases remain held for official resolution. This is not a proven profitable strategy or a live-ready execution system.

## Capital and execution

- One shared account initialized at $100; existing account identity, orders, cash and history are preserved.
- Exactly five shares per buy, FOK only, at most one unsettled position/reservation per coin and four total.
- Maximum $5 entry cost and $20 aggregate exposure, daily worst-case loss and drawdown limits. Pending settlements and every concurrent reservation count against the limits.
- Atomic reservation/fill checks; no spending future payouts or unresolved exposure. Same-asset stacking across windows is refused.
- All held assets remain managed after changing the watch list. Official payouts are idempotent. A portfolio mark is unknown if any unsettled position lacks a fresh executable mark.
- FAK remains disabled because partial fills can be below the user's five-share minimum. The existing offline FAK depth model is not used by the persistent runner.

## Evidence

- `python -W error -m unittest discover -q`: latest full-suite result is recorded in the implementation plan. Tests include real SQLite concurrency, all four simultaneous holdings at the strategy price ceiling, reservation recovery, independent settlement, replay timing, network disconnect/reconnect and the outcome-collector lock regression.
- `python selftest.py`: all legacy smoke checks passed. Synthetic smoke outcomes are not trading evidence.
- Public books and verified fee metadata were read for all four coins. Intermittent TLS timeouts and HTTP 403 responses also occurred; unrestricted continuous access is not established.
- `data/ws-check-final.json`: all four assets verified fresh full book pairs both before and after a forced production Feed resubscription. New connection timestamps differ from the first connection. No stale depth survives a reconnect request. Incremental updates still invalidate full snapshots and fall back to REST; they are not reconstructed as complete books.
- `data/ml-install.log`: installed sklearn 1.10.0, LightGBM 4.7.0, XGBoost 3.4.1, NumPy 2.5.5 and SciPy 1.18.1 on the default Python 3.14 runtime. Three install attempts were needed because downloads were interrupted.
- `data/ml-runtime-check.json`: all three actual estimators fitted/calibrated/predicted 30 observations each and produced 30 bootstrap sensitivity bands each. The check passed with warnings as errors after supporting sklearn's C-to-alpha API change. Fixtures are synthetic and used solely for runtime validation. `python -m pip check` found no broken dependencies.
- First isolated forward attempt: `data/forward_20261216T204333Z/report.json`, 622 seconds including shutdown, 309 data-error cycles, zero valid observations and no fills. Its account stayed at $100. This attempt did not validate strategy performance.
- Second isolated forward attempt: `data/forward_20261216T233205Z/report.json`, 363 seconds including shutdown, 221 cycles, 70 real snapshots/predictions, seven data-error cycles, four intents and four five-share FOK paper fills. SOL DOWN at .31, ETH DOWN at .44, BTC DOWN at .47 and XRP DOWN at .23 were held concurrently. Gross cost $7.25 plus $0.09416 fees, remaining cash $92.65584. The original report ended before those positions resolved; subsequent settlement evidence is recorded separately. This proves the multi-coin paper path ran against real public data, not live fill rates or profitable expectancy.
- `data/forward_20261216T233205Z/settlement-report.json`: bounded follow-up applied two official virtual payouts (ETH won, XRP lost). BTC and SOL remained unresolved at the deadline; their $3.97298 cost was preserved as awaiting settlement. Cash $97.65584, realized P&L +$1.62882 from the two settled trades only. These are incomplete paper outcomes from one correlated window, not a completed profitable trial. The isolated test process exited; its two pending positions remain in its saved account.
- `data/label_audit_20261217/report.json`: the earlier preserved-account audit snapshot had one eligible independently resolved research window. The later `data/research-current.json` report reached 11 eligible samples across four independent windows, with only one paired-depth sample usable for execution replay. Most older observations cannot be safely backfilled because they lack recorded token mappings. This remains far below the training/calibration requirement. No model has been promoted.

## Research operation

The continuous runner samples held coins in the 60–90 second band and checks official outcomes for observed markets in a separate worker every minute. The collector materializes its candidate read before network I/O, then rechecks labels under a SQLite write lock. It cannot hold a reader lock across a network wait and deadlock trading commits. Persistent attempt ordering rotates bounded batches so unresolved/failed markets cannot permanently starve newer official outcomes.

Research requires at least 90 training windows and 30 calibration windows **after** purging outcomes unavailable at each cutoff, plus subsequent untouched test/forward windows. Four simultaneous assets count as one contemporaneous window. Missing paired arrival depth excludes a sample from execution replay. Replay orders decisions, intent reservations, arrival fills/cancellations and actual observed settlements chronologically; a future favorable arrival price cannot make an unaffordable intent eligible. Market, Fusion and ML results remain research comparators; runtime checks are not training evidence.

```powershell
python run.py paper --strategy oracle_fusion --assets btc,eth,sol,xrp
python run.py paper --status
python -m polysage.research
python -m polysage.research --check-ml
python tools/ws_check.py --seconds 30
python tools/forward_check.py --seconds 600
```

Stop an already running old process with Ctrl+C before restarting it to load these changes. No existing process or account was reset by this work. A manual `--collect-labels` command refuses to acquire the writer lock while another runner owns the account; an audit copy was used instead.

Changes were developed on `codex/paper-http-recovery`; no deployment or real-order execution was performed. The final full suite passed 105 tests. Independent review's three important findings (collector locking, replay reservations and label starvation) were reproduced and fixed with regression tests; the full suite passed after the fixes.

## Follow-up: internet and liquidity recovery

The network-recovery update passes 117 tests with warnings as errors. Controlled regressions cover slow TLS setup, a six-second metadata read, arrival deadline exhaustion/restoration, stale-depth reacquisition without unnecessary clock calibration, cooldown WAIT logging, fresh WS arrival fills, invalid/pre-arrival WS fallback, tick changes and missing WS order metadata, empty depth followed by an internet outage and restored data on the same account, and reconnecting/resubscribing a failed WebSocket. WS execution requires its own tick/minimum-order fields; it cannot overwrite a new tick with the decision-time tick. Missing fields require REST. Account identity, cash and all price/depth/freshness guards are preserved.

Live `data/ws-network-recovery.json` verified all four assets with fresh book pairs on two connection generations. The contemporaneous REST probe verified SOL/XRP; BTC had empty bids and ETH returned an incomplete batch, which were rejected. Genuine empty liquidity and unavailable feeds remain skips/cancellations, not synthetic fills. Network outages do not terminate the monitor; it retries after connection recovery without resetting the ledger. One restart is required to load these code changes into an older process.

The subsequent isolated 60-second forward check (`data/forward_20261217T143642Z/report.json`) ended after 86.7 seconds including in-flight requests/shutdown: 12 timeout/data-error cycles, no valid observations or fills, $100 preserved. It does not establish uninterrupted HTTP access or recovered trading throughput. Physical WAN disconnection was not induced; interruption/recovery is covered by controlled regressions and separate real WS resubscription evidence. Independent review found no critical/important issues; the request-stage timeout limitation remains documented, and the final arrival deadline rejects late responses.

## Remaining live gates

Authorized Chainlink is not connected: no Chainlink key was present in the configuration inspection. Only presence booleans were reported; no secret values were exposed or used for authentication. Current [PolyBolt requirements](https://docs.polymarket.com/migrate/rtds-to-polybolt) require CLOB authentication and an entitled Chainlink API key. Binance proxy predictions remain explicitly uncalibrated and are never used as official settlement evidence.

Live execution remains disabled. The [current venue order protocol](https://docs.polymarket.com/trading/place-orders) requires a fresh supported-SDK integration, correct version-specific outcome identifiers, durable intent/order/trade IDs, confirmed quantity/fee/balance/settlement reconciliation, timeout/restart idempotency, redemption checks and a kill switch. Paper acknowledgements and simulated fills do not provide these.

Legacy credential caches contain plaintext storage code, and a cache file exists. Its contents were not read, copied into reports, rotated or used by paper/research. A future live implementation must replace that persistence with scoped secure storage and rotation, and review signer/account permissions before using credentials.

An attempted geographic API check returned HTTP 403 and did not establish account eligibility. [Polymarket's current restrictions](https://docs.polymarket.com/api-reference/geoblock) list Iran as completely blocked. Public-data connectivity does not establish permission to trade. No circumvention or real orders were attempted.

Sustained authorized access, substantially more independent outcomes, untouched forward evidence, entitled oracle access and a complete eligible live execution/reconciliation path remain prerequisites. The bot cannot honestly be certified as the "best" or finished for live capital from these tests.
