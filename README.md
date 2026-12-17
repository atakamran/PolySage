# PolySage V2 paper research

Use Python 3.11+ in the repository root. The paper CLI uses public read-only
requests, including POST /books for batch market data. The requests library
(already in requirements.txt) reuses TLS connections across polling cycles.
It ignores .env and disables live execution.

To start all four coins in PowerShell:

```powershell
cd C:\Users\Kamran\Documents\GitHub\PolySage
python -u run.py paper --strategy oracle_fusion --assets btc,eth,sol,xrp
```

Leave that terminal open. Stop with **Ctrl+C**. No background process is
required. Run these checks from another terminal in the same directory:

```powershell
python run.py paper --status
python run.py paper --probe --assets btc,eth,sol,xrp
python -W error -m unittest discover -q
```

`--status` reads the saved account. `--probe` checks current market metadata,
verified fees and both executable books for each coin without trading or
opening the account. The tests also check each coin's UP and DOWN paper fill,
fee accounting, restart and official-settlement handling with controlled data.
Live market conditions can still fail a probe: read the per-coin error instead
of assuming that all four passed. `WAIT` for insufficient estimated edge or
official resolution is an expected strategy state. Each coin can hold its own
position while the others independently seek eligible entries. Up to four
positions share the same $100 initial account: exactly five shares per buy,
one unsettled position or intent per coin, and $20 aggregate exposure, daily
worst-case loss and drawdown caps. Pending settlement and reserved cash count
against those limits. No coin is bought merely because another one was bought.
Stopping preserves all positions; restarting resumes settlement checks.
Preserve `data/paper_v2/account.db`; an existing account is never reset to $100.

## Start a fresh $100 paper test

The default runner uses Oracle Fusion. The updated runner logs the 90% market
favorite in shadow mode. These signals do not spend the persistent balance.
Restart the runner after updating the code to load the new logic.

For a fresh one-hour test of the 90% favorite across all four coins, run

```powershell
python tools/forward_check.py --strategy favorite_90 --seconds 3600
```

The test starts with its own $100 in a timestamped folder under `data/forward_*`.
It saves a report at the end and leaves the ongoing account alone. Any positions
still awaiting settlement at the deadline remain unresolved. The persistent
runner also offers `--strategy confirmed_favorite`, a different rule requiring
agreement with the proxy. Switching strategies on that runner keeps its ledger.

To start a new **persistent** experiment, first let pending positions settle.
You can pause new entries by placing an empty `STOP` file in `data/paper_v2`.
Check `python run.py paper --status` for zero open positions and zero reserved
cash. Stop the runner with Ctrl+C. Rename the entire `data/paper_v2` folder
to a unique archive name, keeping all files together. Starting
`python -u run.py paper` then creates a fresh $100 Oracle Fusion experiment
with a new ID and separate history. The archived STOP file stays with the old
account. Never delete just the database. The V1 reset command is disabled.

## Console output

Console logs keep the existing `HH:MM | status | message` layout, colors and
per-cycle frequency. Messages use the coin name instead of the full market slug,
and omit repeated reference/model explanations. Prices, estimated edge and the
primary wait reason stay visible. Full snapshot/prediction metadata, including
uncalibrated proxy probabilities, stays in the ledger.
See [the favorite strategy comparison](docs/favorite-study.md) for the shadow signals, isolated forward commands and five-share order checks.
The account prints at startup and every 30 seconds, including when unchanged
or when the trading loop is blocked on network I/O. A separate read-only SQLite
connection handles reporting and stops with the runner. `--once` does not start
the periodic reporter. Colors remain disabled for redirected output/NO_COLOR.
W/L counts and percentages use only officially settled wins and losses.
The display reads `rates pending` until the first result. JSON status includes
`win_rate` and `loss_rate` as fractions and `win_pct` and `loss_pct` as percentages.

```text
22:20 |      wait | BTC | 240s | DOWN 0.16 | edge +0.001 | edge too low
22:20 |      wait | ETH | 240s | UP 0.62 | edge +0.010 | edge too low
22:20 |      wait | XRP | awaiting official settlement
22:20 |   account | cash $95.74 | held $4.26 | reserved $0.00 | pending $0.00 | open 1/4 | P&L $+0.00 | fees $0.0064 | W/L 0/0 (rates pending)
```

### Paper versus future live execution

This V2 runner is paper-only. It ignores `.env`, `run.py` routes `trade` and
`run` to paper, and the legacy `Executor` explicitly rejects live mode pending
fill reconciliation. Changing `MODE=live` does not enable this runner.

Books, published opening references and fee schedules are real public data.
The probability is a Binance-based experimental proxy. Five-share fills are
local all-or-none simulations at observed asks after a minimum 500 ms delay:
there is no signed order, exchange acknowledgement, real liquidity reservation,
partial fill, failed onchain settlement or actual redemption. Official market
outcomes trigger virtual payouts, and pending exposure is carried at cost.
These checks test accounting/execution logic, not live fill rates or profits.

Future live integration needs an execution adapter for this same strategy/risk
path, a current supported SDK/protocol and market identifiers, a funded eligible
account with signer/authentication/approvals, and an explicit FOK/FAK policy.
It must persist order intent before submission, reconcile order/trade IDs,
actual quantities/prices/fees and confirmed/failed settlement, recover after
timeouts/restarts without duplicate orders, and verify real balances, exposure,
redemption and account loss limits. Measure actual latency/slippage and calibrate
the strategy on independent outcomes before treating paper expectancy as real.

Official references: [Trading setup](https://docs.polymarket.com/trading/overview),
[FOK/FAK execution](https://docs.polymarket.com/trading/place-orders),
[trade reconciliation](https://docs.polymarket.com/trading/realtime-order-updates),
and [geographic eligibility](https://docs.polymarket.com/api-reference/geoblock).
The latter currently lists Iran as completely blocked; successful public-data
reads do not establish eligibility to place real orders.

    python run.py paper --once
    python run.py paper --probe
    python run.py paper --strategy oracle_fusion
    python run.py paper --strategy momentum
    python run.py paper --assets btc,eth,sol,xrp
    python run.py paper --status
    python run.py paper --history
    python -m unittest discover

The default, trade and run commands share data/paper_v2/account.db, initialized
once with $100 virtual cash. Preserve the directory. Missing DB inside it halts
the runner. Ctrl+C stops it. Keep legacy balances and simulations separate.

BTC, ETH, SOL and XRP five-minute markets are monitored by default. Use
`--assets btc` (or another comma-separated subset) to limit the selection.
All four share the existing account, up to four open positions and account-wide risk
limits. An empty or unavailable book for one coin does not stop the others.

`oracle_fusion` is the new default experimental paper strategy. It is inspired
by the legacy strategy, with a model for the current 60-second Chainlink TWAP
market rules rather than a discovery-time spot reference.

| Entry setting | oracle_fusion (default) | momentum (previous filter) |
| --- | --- | --- |
| Time remaining | 20–240 seconds | 30–90 seconds |
| Ask range | 0.12–0.88 | 0.65–0.85 |
| Signal | Estimated model edge >= 0.04 after entry fee; no separate win-probability floor | Best bid support >= twice best ask depth |
| Observed ask depth | At least 5 shares | At least 10 shares |

Fusion fetches the published opening price from Polymarket's website API and
verifies the market's asset, five-minute duration, 60-second TWAP configuration
and Chainlink resolution source. The website endpoint is undocumented and can
change; missing/invalid references prevent entry. The predictor uses closed
Binance one-second candles, with an opening-window basis adjustment, at least
120 observed returns for volatility, and no future candles. Its Gaussian
forecast models the average over the final 60 seconds, including the known
part when less than 60 seconds remain. It assumes zero drift and a constant
exchange/oracle basis within each market. These assumptions and probabilities
are uncalibrated. Binance data is a predictor proxy, never an official oracle
observation or a settlement fallback. The actual authenticated Chainlink feed
is not connected. No strategy is proven best or profitable by this change.
The paper strategy can sample low-probability outcomes when their ask is low
enough to meet the estimated-edge requirement. This increases outcome variance;
the edge is an unvalidated model estimate, not a measured trading advantage.
Predictions, model version, reference and source are stored with decision events.
The runner warms the window reference first, validates market metadata, finishes
the predictor, then fetches both books in one public batch request. Slow
predictor work cannot age the books while they wait. Predictor age must remain
within five seconds and book age within two seconds. Clock recovery reacquires
the prediction and books together and can proceed in the same cycle.
The predictor requests the latest available candles, excludes the final bar
because it may still be forming, and applies a conservative response-time cutoff.

Both books are required. Positions are held for official settlement; legacy
managed exits are not enabled in this implementation. Recheck depth
after a modeled minimum 500 ms delay. A post-arrival snapshot can be acquired
within an additional two seconds plus the conservative clock uncertainty;
the snapshot must still be at or after simulated arrival and at most two
seconds old. A late or unavailable snapshot cancels the intent without a fill.
The runner never chases an ask above the original limit; cancellations report
the original and observed prices. Five shares per buy, one position per coin,
$20 aggregate exposure/daily worst-case loss/drawdown limits including all
unresolved positions and reserved/proposed exposure. Explicit market fee metadata
is required: BTC uses rate 0.05 and ETH/SOL/XRP use 0.01, with exponent 1,
as documented at https://docs.polymarket.com/trading/fees. Unknown schedules
skip entry. Official binary payouts only. Final closed V2 oracle resolutions
and legacy UMA resolutions are supported; active/disputed or fractional payout
states remain pending.
Pending exposure is carried at cost. Reserved cash stays zero for synchronous
all-or-none virtual fills once their intents complete; concurrent pending
intents reserve their worst-case limit cost. REST snapshots cannot prove
execution or live P&L. FAK remains disabled because it can fill fewer than five
shares; its offline depth model is not a persistent trading policy.

Research observations continue for held coins in the 60–90 second sample band.
A separate worker checks official outcomes for previously observed markets
every minute, including abstentions. Training and calibration require at least
90 and 30 distinct five-minute windows after outcome-availability purging;
four coins in the same window do not count as four independent windows.

```powershell
python -m pip install -r requirements-research.txt
python -m polysage.research --check-ml
python -m polysage.research
python tools/ws_check.py --seconds 30
python tools/forward_check.py --seconds 600
```

The ML check uses synthetic runtime fixtures to exercise fitting, calibration,
prediction and training sensitivity for all three estimators. It is not a
performance evaluation. The forward check creates a separate $100 paper
account under `data/forward_*` and saves a report. It stops after the requested
observation duration plus in-flight request/shutdown and label-collection time.
The WebSocket check requires fresh real book pairs before and after a forced
resubscription. It exits unsuccessfully if the actual exchange cannot be checked.
See [upgrade evidence and operating controls](docs/upgrade-evidence.md) for the latest verification,
research commands and restrictions. The [previous report](docs/readiness-2026-12-17.md)
describes an earlier build.

Public requests identify themselves as PolySage and request JSON. Continuous
workers allow five seconds for connection/TLS setup, then two seconds for
clock/book reads or eight seconds for metadata/predictor reads. A failed pooled
connection is discarded before one retry after 150 ms. Diagnostic requests
retain their 15-second socket timeout and one-second retry delay. Transient 500/502/503/504 responses can retry once unless Retry-After applies.
Continuous workers cool down together on 403 and 429. Access denials, certificate
failures and invalid JSON never retry within the request. TLS verification stays enabled.
`NO TRADE market data ...` identifies the failing host and endpoint: a persistent
403 means public API access is still denied; a timeout means the connection did
not complete. Check local network/proxy connectivity for persistent failures.
The loop skips failed cycles and keeps the same account. It retries on the next
cycle when internet returns; a connection failure does not stop the runner or
reset its account. WebSocket subscriptions reconnect with bounded backoff,
discard old depth and resubscribe. Empty bids/asks are liquidity skips and are
checked again on subsequent cycles; reconnecting cannot create missing liquidity.
Delayed or stale books still fail the existing freshness checks. Restart once
to load code changes (subsequent internet recovery needs no restart):

    python run.py paper

Use --probe to fetch both books without opening the account. The runner uses
the public batch order-book endpoint for both outcomes. Stale depth reacquires
the prediction and both books once without unnecessary clock requests; future
timestamps and other clock errors still trigger clock recovery. It still rejects
stale data and wrong tokens.
The clock samples use a conservative upper time bound. They aim for 900 ms
precision and accept bounds up to two seconds when the public endpoint's
whole-second timestamps and network latency prevent tighter calibration.
This does not extend the book freshness limit: uncertainty makes quotes age
more conservatively. Each worker backs off failed calibration for 15 seconds;
the countdown is an expected `WAIT`, while the underlying connection failure
is still reported. HTTP and WebSocket connections use independent worker state.

Arrival checks can use a complete matching WebSocket book received at or after
simulated arrival, including its own tick/minimum-order metadata, with the same
depth, price and two-second age checks. Missing order metadata, invalid or
missing WS depth falls back to REST. Arrival REST attempts and retries
share the existing acquisition deadline; the runner also rejects any response
received after it. Socket-stage timeouts are not a strict wall-clock cap on DNS
or a slow streaming response, so the final deadline check remains mandatory.

If the error still says the book timestamp is ahead of the local clock, synchronize
Windows time. A stopped Windows Time service requires an Administrator
PowerShell to run:

    Start-Service W32Time
    w32tm /resync /rediscover

Then restart the runner. Token mismatches, snapshots older than two seconds,
and snapshots from before simulated order arrival have separate error messages;
these checks remain enforced.

During a run, `WAIT` explains which entry conditions are unmet, `HOLD` shows
an open position, and `PAPER BUY` / `SETTLED` report simulated account activity.
The previous timestamped color logger is restored: yellow waits/skips, red
data failures, green paper buys, and cyan account/settlement/clock messages.
An empty side or positive spread above 0.02 is a yellow liquidity skip with
the measured values; a crossed book remains an invalid-data failure.
Account totals print at startup and when their values change. `NO TRADE`
identifies data failures separately, including the outcome and whether depth
is empty or contains an invalid price, tick, or size. Empty books cannot fill.
An unchanged $100 balance means no simulated order has filled; it does not
indicate that the feed is idle. The experimental filter can skip whole markets.
Plain-text logs are saved in `data/logs/paper_*.log`. Redirected output and
`NO_COLOR` disable ANSI colors. `--status`, `--history`, and `--probe` retain
their uncolored data output; `--probe` checks every selected coin without
opening or modifying the account. The probe checks books and fee metadata,
not the Fusion predictor. Use `--once --strategy oracle_fusion` for one full
paper decision cycle (it may record a simulated fill in the existing account).

## Superseded V1 reference

<details><summary>Archived instructions and unverified legacy results</summary>

# PolySage — Polymarket 5-Minute Crypto Bot (+ honest edge-measurement harness)

A standalone **Python** research bot for Polymarket's 5-minute crypto **Up/Down**
markets (BTC, ETH, SOL, XRP). It watches the leading CEX (Binance) spot price,
prices each market with a probability model, and trades the gap between what the
model thinks and what the order book is charging.

What makes this repo different from the dozens of "Polymarket money printer" bots:
**it ships a calibration harness that scores the strategy against the *real*
on-chain oracle outcome** — so you can measure whether an edge actually exists
*before* risking a cent, instead of trusting a self-flattering backtest.

> ### ⚠️ Read this first
> This is a **research and educational tool, not a money machine.** On a normal
> home internet connection (where Binance's real-time feed is geo-blocked or
> slow), the measured win rate on these markets is **~50% — a coin flip — and
> after fees it loses money.** The edge is real in theory but **infrastructure-
> bound** (see [§2](#2-the-edge-and-the-honest-result)). Do not run it live
> expecting profit. **Not financial advice.** You can lose your entire balance.

---

## Quickstart

```bash
git clone https://github.com/<your-user>/PolySage.git
cd PolySage
python -m venv .venv
# Windows:  .\.venv\Scripts\Activate.ps1     Linux/macOS:  source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env

python run.py sim             # 1) instant synthetic demo (no network, no keys)
python run.py watch           # 2) live signals, no trading
python run.py calibrate record --minutes 180   # 3) record REAL outcomes
python run.py calibrate analyze                #    measure real expectancy
python run.py trade           # 4) paper trading (MODE=paper, virtual money)
```

The safe progression is always **sim → watch → calibrate → paper → live**, and
you should not skip the `calibrate` step.

---

## Table of contents

1. [What it is](#1-what-it-is)
2. [The edge, and the honest result](#2-the-edge-and-the-honest-result)
3. [The calibration harness ⭐ (the important part)](#3-the-calibration-harness--the-important-part)
4. [Strategies](#4-strategies)
5. [Realistic paper trading](#5-realistic-paper-trading)
6. [How the math works](#6-how-the-math-works)
7. [Running it](#7-running-it)
8. [Going live (what the bot does to your money)](#8-going-live-what-the-bot-does-to-your-money)
9. [Configuration (`.env`)](#9-configuration-env)
10. [Project layout](#10-project-layout)
11. [Honest caveats](#11-honest-caveats)
12. [License](#12-license)

---

## 1. What it is

Polymarket's 5-minute crypto markets ask one question: **will the price be higher
or lower than it was at the start of this 5-minute window?** They resolve on a
**Chainlink / UMA oracle** price.

The bot runs in two modes:

- **`paper`** — simulates fills from the **live** order book with **realistic
  costs** (spread, slippage, the real 7% taker fee). No keys, no money, safe.
- **`live`** — signs and posts real Fill-And-Kill (FAK) orders with real funds
  through Polymarket's CLOB.

Both modes share the exact same signal → strategy → sizing → risk code; only the
fill differs.

---

## 2. The edge, and the honest result

**The theory.** The settling oracle and the Polymarket book both *lag* Binance
spot by tens to hundreds of milliseconds. Right after a real Binance move, the
"obviously winning" side on Polymarket is briefly still cheap. If you see Binance
first, you can buy the under-priced side before the book reprices. That's the
entire edge: **information latency.**

**The measured reality.** This repo includes a harness that recorded hundreds of
real windows and scored them against the **actual oracle resolution**. The
finding, on a normal connection with a lagged price feed:

- The probability model is **well-calibrated but blind** — ~82% of windows land
  at `P(up)` between 0.4 and 0.6, i.e. the model almost never has real conviction,
  because by the time a slow feed sees the CEX move, the book has already
  repriced.
- Every bundled strategy came out at a **46–50% win rate** — a coin flip — which
  **loses money after fees and spread.**
- A separate finding: paper mode that grades its own outcome from the *same*
  price feed it traded on showed an inflated **~78% "win rate"**, while the real
  oracle agreed with that feed only **~55%** of the time. **Self-graded backtests
  lie. This is why the calibration harness exists.**

**Conclusion:** the binding constraint is **feed latency**, not the strategy. To
have any chance of a real edge you need a **low-latency Binance feed** (the bot
already prefers Binance's WebSocket when reachable — `feeds.py`), which in
practice means running from a region/VPS where Binance is not geo-blocked. Even
then the edge is small, competitive, and not guaranteed. Measure it with the
harness; don't assume it.

---

## 3. The calibration harness ⭐ (the important part)

`python run.py calibrate` is the honest core of this project. It is **read-only —
no keys, no orders.** It observes live windows, snapshots the full signal at a
fixed decision time, then labels each window with the **true Gamma oracle
outcome** (not the bot's own feed) and measures real expectancy.

```bash
# 1) Record. Leave it running for hours (overnight is ideal); append-only dataset.
python run.py calibrate record --minutes 180

# 2) Analyze the pooled history at any time.
python run.py calibrate analyze --strategy oracle_fusion --bankroll 50
```

`analyze` prints four things that replace guesswork with measurement:

1. **Paper self-grading bias** — how often the spot-close label (what paper mode
   scores with) matches the independent oracle. Quantifies how optimistic paper is.
2. **Model calibration** — bucketed `P(up)` vs the realized UP rate. Is the model
   honest? Does it ever have conviction?
3. **Strategy expectancy** — real win rate, **$/trade, $/hour, and an honest
   bankroll projection** that *refuses to project growth when expectancy ≤ 0.*
4. **Threshold frontier** — sweeps the entry gates so you can see whether *any*
   setting is positive (and whether it's real or just small-sample noise).

Dataset: `data/calibration/windows.jsonl` (append-only, survives restarts).

> If the harness says expectancy is negative on your data, **that is the harness
> doing its job** — it just saved you the money you'd have lost live.

---

## 4. Strategies

Select with `STRATEGY=` in `.env` or `--strategy` on the CLI. All are built on the
same signal core ([`signals.py`](polysage/signals.py)) and risk/sizing plumbing
([`sizing.py`](polysage/sizing.py), [`risk.py`](polysage/risk.py)); they differ
only in entry/exit rules ([`strategies.py`](polysage/strategies.py)).

| Strategy | Idea | Exit style |
|---|---|---|
| `oracle_quant` | Cost- & volatility-aware latency edge; fires only when net edge survives costs | hold to settlement |
| `oracle_fusion` | Net-edge + conviction entry; "best-sell" trailing-lock / salvage exit | managed exit |
| `oracle_lag` | Pure oracle-latency snipe, near-mid entries | hold to expiry |
| `oracle_lag_pro` | Tight 50¢ zone + model conviction | managed exit |
| `four_minute_rule` | Ride a real CEX lead late in the window | hold to expiry |
| `dip_snipe` | Buy a cheap side (≤15¢) on a confirmed spike, ~$1 stake | hold to settlement |
| `penny_dip` | Buy a 1¢ longshot on a *huge* confirmed spike, ~$1 stake | hold to settlement |
| `spike_x20` | $1 snipe of a ≤5¢ side, bank ~20x or settle | hold to settlement |

**Two exit principles worth understanding** (they cost real money to learn):

- **Don't sell into the spread.** You buy at the ask; a fresh position is marked
  on the *bid*, so it instantly shows ~−spread% — a tight stop-loss will dump it
  for a guaranteed loss. `oracle_fusion`'s exit was rewritten to never stop on
  that small negative: it holds to settlement by default, rides winners with a
  trailing lock, and only cuts a clearly-collapsing loser.
- **High win rate ≠ profit.** Buying the 90¢ favorite wins ~90% of the time but is
  still negative-EV after fees. What matters is **edge** (paying less than true
  odds), which is what the calibration harness measures.

> ⚠️ The synthetic `sim` returns are **favourable by construction** and are *not*
> a performance promise. Use `sim` to understand behaviour; use `calibrate` to
> measure reality.

---

## 5. Realistic paper trading

Paper mode runs every fill through the same cost model a live order faces
([`costs.py`](polysage/costs.py)):

| Cost | How it's modeled |
|---|---|
| **Bid/ask spread** | Buy at the **ask**, sell at the **bid** — never the mid. |
| **Slippage** | A FAK order **walks the real CLOB `/book` depth** for the true average fill; falls back to a modeled impact only if the book is unavailable. |
| **Taker fee** | Polymarket's real formula `shares × FEE_RATE × p × (1−p)`, crypto `FEE_RATE = 0.07`. [Source.](https://docs.polymarket.com/trading/fees) |
| **Settlement** | Winning shares pay $1.00, losers $0.00 (no spread/fee). Outcome read from the real on-chain resolution, with a spot-vs-PTB fallback. |
| **Mark-to-market** | Open positions valued at the **bid**. |

Everything is logged: console `[PAPER]` lines, a `data/paper_trades_*.csv` with
`fee_usd`/`slippage_usd` columns, a persistent `data/paper_account.json`, and a
live `data/equity_*.html` chart. Set `REALISTIC_FILLS=false` for the old
optimistic fills.

> **Caveat:** paper grades the outcome with the same feed it trades on, so it is
> **optimistic vs live** (see [§2](#2-the-edge-and-the-honest-result)). Trust the
> calibration harness over the paper equity curve.

---

## 6. How the math works

Each market, each tick ([`signals.py`](polysage/signals.py)):

```
oracle_delta = (spot_now − price_to_beat) / price_to_beat   # signed CEX move since window open
σ            = live per-asset EWMA volatility (vol.py)       # how volatile this asset is right now
z            = oracle_delta / (σ · √(time_left / 300))       # normalize the move by time + vol
P_up         = Φ(z)                                          # model probability UP wins (normal CDF)
gross_edge   = P_up − ask_price                              # how under-priced the side is
net_edge     = gross_edge − (½·spread + slippage + fee)      # ...after the cost of trading it
```

A strategy enters only when all its conditions hold (net edge, conviction,
direction, price zone, time-left, liquidity). Sizing is **fractional Kelly on the
net edge**, capped, with Polymarket's minimum-order and decimal-truncation rules
([`sizing.py`](polysage/sizing.py)). Global gates ([`risk.py`](polysage/risk.py)):
daily loss limit, concurrent-position cap, per-market cooldown, stale-feed pause.

---

## 7. Running it

`python` below means your venv interpreter.

| Command | What it does |
|---|---|
| `python run.py sim` | Synthetic demo on the real code path. **Not a backtest.** |
| `python run.py watch` | Print live signals per market; place no orders. |
| `python run.py calibrate record [--minutes N]` | Record real windows + true oracle outcomes (read-only). |
| `python run.py calibrate analyze [...]` | Measure calibration, bias, expectancy, frontier. |
| `python run.py trade` | Trade (paper or live per `MODE`). |
| `python run.py reset [--bankroll N]` | V1 only. Disabled in V2. See [fresh paper tests](#start-a-fresh-100-paper-test). |
| `python run.py auth / approve / balance` | Live pre-flight (see [§8](#8-going-live-what-the-bot-does-to-your-money)). |

CLI flags override `.env` on any command: `--strategy`, `--bankroll`,
`--notional`, `--assets`, `--mode`.

> **Feed note:** the edge needs Binance's leading price. Run from a region where
> Binance is reachable and set `SPOT_SOURCE=binance`. Otherwise it falls back to
> CoinGecko/CryptoCompare (fine for paper, **too slow for a live edge**).

---

## 8. Going live (what the bot does to your money)

> Do this **only** after paper looks right *and* the calibration harness shows
> positive expectancy across hundreds of trades. Start with the minimum size.

**Accounts.** Polymarket separates *who signs* from *who holds money*:
- **Signer** (`POLY_PRIVATE_KEY`) — your EOA key; signs every order, holds nothing.
- **Funder** (`POLY_FUNDER`) — the address holding your collateral + shares. For
  email/Magic logins this is your **deposit/proxy** address (not the signer); for
  MetaMask it's the same as the signer.
- **`POLY_SIGNATURE_TYPE`** — `0` MetaMask EOA · `1` Gmail/email (Magic proxy) ·
  `2` Gnosis Safe.

> ⚠️ The #1 live failure is **signer ≠ funder**. With a Gmail login your money is
> in the deposit wallet, so `POLY_FUNDER` must be that deposit address while the
> private key signs. Pointing it at the signer fails with "not enough balance".

**Lifecycle of a live trade** ([`executor.py`](polysage/executor.py)): authenticate
(derive + cache L2 creds) → discover an open window → decide & size → post a
**Fill-And-Kill** order (fills now or cancels; auto-retries up to 3× re-pricing
on rejection; parses partial fills) → manage/exit → at resolution, **winning
shares redeem for $1 on-chain** (Polymarket auto-redeems resolved positions).

**Pre-flight (no orders):**
```bash
python run.py auth      # derive + cache L2 API creds from your key
python run.py approve   # set the USDC allowance so orders can fill
python run.py balance   # confirm your live collateral is visible
```
Then set `MODE=live` in `.env`, start with the smallest size, and **verify a
single minimum order fills** before trusting anything larger.

**What it cannot do:** withdraw to an external address, change wallet settings, or
trade anything other than the configured 5-minute crypto markets.

> 🔒 Your private key controls your funds. Keep it only in the local `.env`
> (git-ignored). Never paste it into chat, never commit it, never share it.

---

## 9. Configuration (`.env`)

Copy `.env.example` to `.env`. Key settings (all have defaults):

| Var | Default | Meaning |
|---|---|---|
| `MODE` | `paper` | `paper` or `live` |
| `STRATEGY` | `oracle_quant` | see [§4](#4-strategies) |
| `ASSETS` | `btc,eth,sol,xrp` | assets to trade |
| `PAPER_BANKROLL` | `100` | starting virtual balance |
| `SPOT_SOURCE` | `auto` | `auto` \| `binance` \| `cryptocompare` |
| `NOTIONAL_PER_TRADE` | `5` | target USD per trade / Kelly anchor |
| `MAX_NOTIONAL` | `5` | hard cap per trade |
| `MIN_TRADE_USD` | `5` | minimum USD per trade |
| `DAILY_LOSS_LIMIT` | `-5` | halt new entries at this daily PnL |
| `MAX_CONCURRENT_POSITIONS` | `4` | simultaneous open positions |
| `REALISTIC_FILLS` | `true` | walk the real book + pay real fee |
| `FEE_RATE` | `0.07` | Polymarket crypto taker fee rate |
| `POLY_PRIVATE_KEY` / `POLY_FUNDER` / `POLY_SIGNATURE_TYPE` | — | **live only** (see [§8](#8-going-live-what-the-bot-does-to-your-money)) |
| `CHAIN_ID` | `137` | Polygon mainnet |

---

## 10. Project layout

```
PolySage/
├─ run.py                 # entrypoint: sim | watch | calibrate | trade | reset | auth | approve | balance
├─ selftest.py            # offline end-to-end logic test (no network)
├─ requirements.txt
├─ .env.example           # copy to .env
└─ polysage/
   ├─ config.py           # env loading + validation
   ├─ feeds.py            # spot feed (+vol), Gamma discovery, CLOB book, oracle resolution
   ├─ vol.py              # live per-asset EWMA volatility estimator
   ├─ signals.py          # Gaussian fair-value core (σ-aware, net-edge)
   ├─ costs.py            # spread / slippage / fee fill-realism model
   ├─ strategies.py       # the 8 selectable rule sets
   ├─ sizing.py           # fractional Kelly + minimum-order + truncation
   ├─ risk.py             # daily stop, position cap, cooldown, stale-feed pause
   ├─ executor.py         # paper (cost-realistic) + live (FAK) order placement
   ├─ ledger.py           # paper account: cash, equity, W/L, PnL, fees, slippage
   ├─ chart.py            # dependency-free live equity-curve HTML chart
   ├─ calibrate.py        # ⭐ real-outcome calibration & backtest harness
   ├─ auth.py / auth_v2.py / proxy.py   # LIVE auth + wallet derivation
   ├─ sim.py              # synthetic-market simulator (same code path + costs)
   └─ bot.py              # the orchestrating loop
```

Install: `pip install -r requirements.txt`. `py-clob-client` is only needed for
**live** mode; paper and calibrate work without it.

---

## 11. Honest caveats

- **The measured edge on a normal connection is ~50% — i.e. negative after fees.**
  See [§2](#2-the-edge-and-the-honest-result). The fix is infrastructure (a fast,
  non-geo-blocked Binance feed), not strategy tuning.
- **Synthetic `sim` numbers are not a backtest.** Favourable by construction.
- **Paper is optimistic vs live** (it grades with its own feed). Trust the
  calibration harness, and require positive expectancy over *hundreds* of trades
  before going live.
- **Small bankrolls churn fast.** The exchange minimum order (~5 shares ≈ $2.50)
  is a large fraction of a small account; the spread eats it quickly.
- **The edge is competitive and infrastructure-bound.** Other bots race you; your
  live fills will be worse than paper.
- **Verify current Polymarket contract addresses & signature-type semantics**
  against the official docs before going live — these change.
- **This is not financial advice. You can lose money.** Always go
  **sim → watch → calibrate → paper → live**.

---

## 12. License

[MIT](LICENSE). Provided for research and educational purposes only, with no
warranty and no representation of profitability. See the LICENSE file.

Contributions welcome — open an issue or PR.

</details>
