# Five-minute favorite study, 17 December 2026

## Decision

Run the 90% market favorite as a shadow comparison. Keep the persistent account on its existing baseline until there is independent evidence of net performance. A high percentage of correct predictions can coexist with a losing strategy. For example, an entry at 0.95 pays at most $0.25 on five shares before fees and loses $4.75 before fees if wrong.

The [five-minute rules](https://polymarket.com/event/btc-updown-5m-1797521700) settle by Chainlink 60-second TWAP. Binance is only a proxy. A [study of five-minute crypto pricing](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6863546) finds roughly calibrated probabilities with substantial uncertainty. [Broader Polymarket research](https://arxiv.org/abs/2609.12878) shows how conclusions depend on grouping, while [order book research](https://arxiv.org/abs/2604.24366) documents declining depth near expiry. These findings motivate testing a market-based rule with actual depth. They do not establish profitability in these four markets.

## Descriptive audit

At approximately 15:21 UTC, the existing paper ledger contained 83 eligible, officially labeled samples from 27 five-minute windows. Use only the first valid paired prediction and snapshot per asset per window with 60–90 seconds remaining. Count the simultaneous assets together when resampling windows. The final third is a chronological diagnostic. All of this history was available during design.

| Rule | Correct / signals | Last third | Mean fee-inclusive break-even rate at ask | Signals with recorded arrival |
| --- | --- | --- | --- | --- |
| Market direction | 67 / 83 | 20 / 23 | 84.56% | 7 |
| Fusion direction | 62 / 83 | 19 / 23 | 83.21% | 7 |
| Market favorite at 90% | 37 / 38 | 13 / 13 | 97.08% | 2 |
| Fusion entry filter | 10 / 28 | 2 / 7 | 33.32% | 4 |
| Momentum | 3 / 7 | 0 / 2 | 76.31% | 0 |
| Confirmed favorite | 1 / 1 | 0 / 0 | 86.60% | 0 |

The 90% threshold produced 97.37% directional accuracy over 22 windows, with 45 abstentions. Its window-bootstrap 95% interval was 90.91–100%, spanning the break-even rate. The market midpoint Brier score was 0.1286 versus 0.1448 for the proxy. A single correct confirmed-favorite call does not support ranking that rule first.

Seven of the 83 samples had usable arrival pairs. At a 500 ms simulated delay floor the 90% comparator had two simulated fills (BTC, SOL), both correct, net +$0.40968 after $0.01532 fees. Fusion had two fills from four attempts and net +$1.37984. The remaining observations lack the executable evidence needed to assert a fill. Selection, dependence and missing depth preclude an estimate of live expectancy.

## Implementation and verification

- The standard paper runner records both candidates at the first eligible research observation for each asset. Neither shadow signal reserves money. Run `python -m polysage.research` for descriptive and separately logged prospective cohorts. The latter requires an exact decision timestamp and a pre-arrival signal.
- Use `python tools/forward_check.py --strategy favorite_90 --seconds 600` for isolated four-asset five-share FOK simulation. The UP midpoint must be at least 0.90 or at most 0.10. Entry requires the indicated side's ask at least 0.90 and at least five shares available. Unlike the fixed sample study, the runner may retry rejected attempts in the window. This comparator is restricted to research and isolated forward testing.
- The optional `confirmed_favorite` paper strategy requires a bid of at least 0.80, ask at most 0.95, spread at most 0.01, ten displayed shares, a fresh proxy probability of at least 0.90 and estimated edge of at least 0.04 per share after [fees](https://docs.polymarket.com/trading/fees). These are exploratory thresholds. A ten-share depth buffer still results in a five-share order.
- The production paper path and disabled live preview use the same order builder. The [FOK order type](https://docs.polymarket.com/trading/place-orders) requires all five shares. The offline reconciliation check deduplicates receipts and checks quantity, price, cost and balance changes against [confirmed fills](https://docs.polymarket.com/trading/realtime-order-updates). There is no live submission, private balance sync, real-money validation or guarantee of identical fills.
- All 140 unit tests and the synthetic self-test passed. Isolated forward checks of 60 seconds for the 90% favorite and 45 seconds for the confirmed favorite encountered 16 and 12 outbound socket denials respectively. Neither produced any trades. A separate earlier process continued running the prior paper strategy during this audit. Loading the new runner requires a restart.
