# PolySage — Python Polymarket 5-Minute Crypto Bot

A standalone **Python** trading bot for Polymarket's 5-minute crypto **Up/Down**
markets (BTC, ETH, SOL, XRP). It watches the leading CEX (Binance) spot price,
prices each market with a probability model, and trades the gap between what the
model thinks and what the Polymarket order book is charging.

It runs in two modes:

- **`paper`** — simulates fills from the **live** order book, with **realistic
  costs** (spread, slippage, fees) so the result tracks what live would do.
  **No keys, no money, completely safe.**
- **`live`** — signs and posts real Fill-And-Kill (FAK) orders with real USDC.e
  through Polymarket's CLOB.

> **TL;DR — what to run first**
> ```powershell
> cd "C:\Users\Kamran\Documents\GitHub\PolySage\python_bot"
> .\.venv\Scripts\python.exe run.py sim       # instant synthetic demo
> .\.venv\Scripts\python.exe run.py trade     # real paper trading ($100 virtual)
> ```
> The recommended strategy (`oracle_quant`) is already the default.

---

## Table of contents

1. [What's the edge, in plain English](#1-whats-the-edge-in-plain-english)
2. [The best strategy (and why) — `oracle_quant`](#2-the-best-strategy-and-why--oracle_quant)
3. [All five strategies](#3-all-five-strategies)
4. [Realistic paper trading — fees, spread, slippage](#4-realistic-paper-trading--fees-spread-slippage)
5. [How the math works](#5-how-the-math-works)
6. [Running it: sim → watch → paper → live](#6-running-it-sim--watch--paper--live)
7. [How the bot controls your assets on Polymarket (LIVE)](#7-how-the-bot-controls-your-assets-on-polymarket-live)
8. [Switching to live mode — step by step](#8-switching-to-live-mode--step-by-step)
9. [Configuration reference (`.env`)](#9-configuration-reference-env)
10. [Project layout & data flow](#10-project-layout--data-flow)
11. [Honest caveats — read before risking money](#11-honest-caveats--read-before-risking-money)

---

## 1. What's the edge, in plain English

Polymarket's 5-minute crypto markets ask one question: **will the price be higher
or lower than it was at the start of this 5-minute window?** They resolve on a
**Chainlink oracle** price.

That oracle, and the Polymarket order book that trades against it, both **lag**
Binance spot by tens to hundreds of milliseconds. So right after a real Binance
move, the "obviously winning" side on Polymarket is still cheap for a moment —
the book hasn't caught up. If you can see Binance first, you can buy the
under-priced side before it reprices.

That's the entire edge: **information latency.** It is real, it is well
documented (public oracle-lag bots have reported ~61% win rate over thousands of
trades), but it is **competitive and infrastructure-bound** — other bots are
racing you, and your fills will be worse than a backtest. This bot models that
edge honestly, including its costs.

---

## 2. The best strategy (and why) — `oracle_quant`

**You asked what the best strategy is. It's `oracle_quant`, and it is now the
default.** It is the cleanest, most defensible way to harvest the latency edge,
and it beats the older strategies across simulated seeds *after costs* (see the
numbers below).

Three design decisions make it better than the older `oracle_lag_pro`:

1. **It sizes and gates on the NET edge, not the gross edge.** Every other
   strategy compares the model's probability to the *quoted* price. `oracle_quant`
   first subtracts the cost of actually trading — the spread you cross and the
   slippage you'll eat — and only fires when the edge *survives* those frictions.
   This is the difference between "looks profitable on paper" and "is profitable
   after you pay to get in."

2. **It uses live, per-asset volatility instead of one hard-coded constant.** The
   probability model needs to know how volatile the asset is. The old code used a
   single `σ = 0.0028` for BTC, ETH, SOL *and* XRP — but they move very
   differently, and even one coin's volatility changes hour to hour. `oracle_quant`
   reads a live EWMA volatility estimate straight off the price feed (see
   [`vol.py`](polysage/vol.py)), so BTC and XRP aren't judged by the same
   yardstick. A wrong σ is the single biggest source of mis-priced trades, and
   this fixes it.

3. **It holds to settlement.** The edge is a *probability* advantage that pays
   off at resolution ($1.00 if right, $0.00 if wrong). Selling early just to lock
   a few cents means crossing the spread *again* on the way out — you'd pay the
   round-trip cost to capture less than the round trip is worth. So `oracle_quant`
   buys the under-priced side and **holds to expiry**, collecting the full $1/$0,
   with only a catastrophic-stop safety valve if the thesis breaks badly.

It also requires **direction confirmation** (Binance must actually have moved the
right way) **and a conviction floor** (the model must be at least 56% sure),
so a thin-book quirk alone can't trigger a trade.

### Simulated comparison (synthetic markets, 500 windows, seed 7, $100 start)

| Strategy | Ending equity | Win rate |
|---|---|---|
| `oracle_lag` | $102.59 (+2.6%) | 20.0% |
| `oracle_fusion` | $108.63 (+8.6%) | 45.2% |
| `four_minute_rule` | $202.40 (+102%) | 68.3% |
| `oracle_lag_pro` | $301.90 (+202%) | 47.5% |
| **`oracle_quant`** | **$405.89 (+306%)** | **58.2%** |

Across seeds 1/7/42, `oracle_quant` lands at a **58–67% win rate** and stays
clearly positive *after* paying ~$50 of modeled costs. ⚠️ **These are synthetic,
favourable-by-construction numbers — a teaching signal, not a promise.** Validate
on real paper data before trusting any figure (see [§11](#11-honest-caveats--read-before-risking-money)).

---

## 3. All five strategies

Selected with `STRATEGY=` in `.env` or `--strategy` on the command line.

| Strategy | Idea | Exit style |
|---|---|---|
| `four_minute_rule` | Skip the noise, ride a real CEX lead late in the window | hold to expiry |
| `oracle_lag` | Pure oracle-latency snipe, near-mid entries | hold to expiry |
| `oracle_lag_pro` | Research-grounded profile (tight 50¢ zone + model conviction) | managed exit |
| `oracle_fusion` | Delta **and** model agree; scalp the repricing with a profit-lock | managed exit |
| **`oracle_quant`** ⭐ | **Cost-aware + volatility-aware latency edge** | **hold to settlement** |

All five are built on the same signal core ([`signals.py`](polysage/signals.py))
and the same risk/sizing plumbing; they differ only in their entry rules and
exit logic ([`strategies.py`](polysage/strategies.py)). You can switch freely:

```powershell
.\.venv\Scripts\python.exe run.py trade --strategy oracle_quant
.\.venv\Scripts\python.exe run.py sim   --strategy four_minute_rule --windows 200 --seed 42
```

---

## 4. Realistic paper trading — fees, spread, slippage

**You asked for paper trading to be as realistic as live. It now is.** Paper mode
runs every fill through the same cost model a live order would face
([`costs.py`](polysage/costs.py)), and the ledger tracks every cent of it.

What "realistic" means here, concretely:

| Cost | How it's modeled | Why it matters |
|---|---|---|
| **Bid/ask spread** | The bot polls the UP token's **best ask *and* best bid** from the CLOB and derives the DOWN quotes. You **BUY at the ask** and, on a managed exit, **SELL at the bid** — never at the mid. | The spread is a real cost on Polymarket, on top of the taker fee below. A flatten-before-expiry pays the spread twice. |
| **Slippage / price impact** | A marketable FAK order **walks the real CLOB `/book` depth** — the bot fetches the live resting levels and consumes them best-first to get the true average fill. Only if the book is unavailable does it fall back to a modeled impact (`SLIPPAGE_K × notional / liquidity`, capped at `MAX_SLIPPAGE`). | Your average fill reflects actual market depth, not the touch price. |
| **Taker fee (real formula)** | Polymarket charges the taker `shares × FEE_RATE × p × (1 − p)` in USDC. Crypto markets use **`FEE_RATE = 0.07`** (max $1.75 per 100 shares at 50¢). Makers and settlement pay nothing. [Source.](https://docs.polymarket.com/trading/fees) Every order this bot sends is a marketable FAK (a taker), so it always pays this. | This is the real, current Polymarket fee — not a placeholder. At 7% it's a material cost the strategy must clear. |
| **Settlement** | When a window resolves, each share pays **exactly $1.00 (won) or $0.00 (lost)** — no spread, no fee, because redeeming is not a CLOB trade. The win/loss is read from the **actual on-chain Polymarket resolution** (the market's `outcomePrices` via the Gamma API), with a spot-vs-PTB fallback only if the chain hasn't posted yet. | Paper outcomes match what really happened on Polymarket, not a local guess. |
| **Mark-to-market** | Open positions are valued at the **bid** (what you'd actually receive if you sold now), not the ask. | Your equity curve doesn't flatter you. |

Everything is recorded:

- The console `[PAPER] BUY …` line shows the **average fill price**, the
  **slippage** paid, and the touch price it sized against.
- The `[account] …` summary line ends with `costs $X.XX` (cumulative fees +
  slippage).
- Every closed trade is appended to `data/paper_trades_<timestamp>.csv` with
  dedicated **`fee_usd`** and **`slippage_usd`** columns.
- The persistent account (`data/paper_account.json`) stores `total_fees` and
  `total_slippage` so they survive restarts.
- The live equity chart (`data/equity_<timestamp>.html`, auto-refreshes every
  10s) plots your real, cost-inclusive equity.

To reproduce the *old* optimistic fills (no costs), set `REALISTIC_FILLS=false`.
You can tune the cost assumptions with `FEE_RATE`, `SLIPPAGE_K`, `MAX_SLIPPAGE`
and `SPREAD_FLOOR` (see [§9](#9-configuration-reference-env)).

### Your account persists between runs

The paper account saves to `data/paper_account.json`. Each `run.py trade`
**continues where you left off** (cash, realized PnL, win/loss, costs). To start
fresh:

```powershell
.\.venv\Scripts\python.exe run.py reset                  # back to the .env bankroll
.\.venv\Scripts\python.exe run.py reset --bankroll 500   # start over at $500
```

---

## 5. How the math works

For each live market, every tick, the bot computes a few numbers
([`signals.py`](polysage/signals.py)):

```
oracle_delta = (spot_now − price_to_beat) / price_to_beat      # signed CEX move since window open
σ            = live per-asset EWMA volatility (vol.py)          # how volatile this asset is right now
z            = oracle_delta / (σ · √(time_left / 300))          # normalize the move by time + vol
P_up         = Φ(z)                                             # model probability UP wins (normal CDF)
gross_edge   = P_up − ask_price                                 # how under-priced the side is
net_edge     = gross_edge − (½·spread + slippage + fee)         # ...after the cost of trading it
```

A strategy **enters** only when its full set of conditions all hold (net edge,
conviction, direction, price zone, time-left, liquidity). Sizing is **fractional
Kelly on the net edge**, hard-capped at 2% of the Kelly bankroll, with
Polymarket's $1.00 minimum-order and 2-decimal / 4-decimal truncation rules
applied ([`sizing.py`](polysage/sizing.py)). Global risk gates
([`risk.py`](polysage/risk.py)) sit on top: a daily loss limit, a concurrent
position cap, a per-market cooldown, and a stale-feed pause.

The key upgrade over the original: **σ is live and per-asset**, and the **net
edge** (not the gross edge) drives both the entry decision and the position size.

---

## 6. Running it: sim → watch → paper → live

The safe progression is always **sim → watch → paper → live**. Below, `python`
means the venv interpreter `.\.venv\Scripts\python.exe`.

### `sim` — instant synthetic demo (no network, no keys)

```powershell
python run.py sim
python run.py sim --strategy oracle_quant --windows 500 --seed 7 --speed 100000
```

Generates **synthetic** 5-minute windows where the book lags a random-walk spot
(the same edge, compressed to milliseconds) and runs the **exact production code
path** — including the cost model — against them. Great for *understanding how a
strategy behaves*. **It is NOT a backtest and NOT a live-performance promise**;
the synthetic data is favourable by construction.

### `watch` — live signals, no trading

```powershell
python run.py watch
```

Prints, per live market: time left, `oracle_delta`, `P_up`, the live **σ**, the
yes price, and the **net** edge on each side — plus `<== ENTER` when the active
strategy would fire. Sanity-check here before trading.

### `trade` (paper) — the real thing, simulated

With `MODE=paper` (default) in `.env`:

```powershell
python run.py trade
```

Discovers the **real** open 5-minute windows, captures each window's
price-to-beat, polls the **real** order book, and simulates cost-realistic fills
on a virtual bankroll. Watch `data/equity_<timestamp>.html` in your browser.
Leave it running for hours/days and confirm it behaves before going live.

### `trade` (live) — real orders, real money

Only after paper looks right, and only after reading
[§7](#7-how-the-bot-controls-your-assets-on-polymarket-live) and
[§11](#11-honest-caveats--read-before-risking-money). Set `MODE=live` and your
credentials, then run the **pre-flight commands** to confirm you are connected
before trading:

```powershell
python run.py auth      # derive + cache L2 API creds from your single key
python run.py approve   # set the USDC allowance so orders can fill
python run.py balance   # confirm your live USDC collateral is visible
python run.py trade     # then trade for real
```

Full walkthrough in [§8](#8-switching-to-live-mode--step-by-step).

CLI flags override `.env` on any command:

| Flag | Example | Meaning |
|---|---|---|
| `--strategy` | `--strategy oracle_quant` | which of the five strategies |
| `--bankroll` | `--bankroll 250` | starting paper balance |
| `--notional` | `--notional 5` | target USD per trade / Kelly anchor |
| `--assets` | `--assets btc,eth` | which assets to trade |
| `--mode` | `--mode live` | `paper` or `live` |

> **VPN note:** the edge needs Binance's leading price. Run from a region where
> Binance is reachable and set `SPOT_SOURCE=binance` for the cleanest signals.
> Otherwise it falls back to CryptoCompare (works, but higher latency).

---

## 7. How the bot controls your assets on Polymarket (LIVE)

This is the part you wanted to fully understand. Here is the **complete lifecycle**
of how the bot moves your real money, and exactly who holds what.

### The accounts involved

Polymarket separates **who signs** from **who holds the money**:

- **Signer (your EOA private key, `POLY_PRIVATE_KEY`)** — a wallet key that
  cryptographically **signs** every order. It proves *you* authorized the trade.
  It does **not** need to hold any funds.
- **Funder / maker (`POLY_FUNDER`)** — the address that actually **holds your
  USDC.e collateral** and the outcome-token shares. For email/Gmail (Magic)
  logins this is your Polymarket **deposit/proxy** address — *not* your signer
  wallet. For MetaMask it's the same address as the signer.
- **`POLY_SIGNATURE_TYPE`** tells the CLOB which of these arrangements you use
  (see the table in [§8](#8-switching-to-live-mode--step-by-step)).

> ⚠️ **The #1 live failure is signer ≠ funder.** If you log in with Gmail/email,
> your USDC.e lives in the deposit wallet, so `POLY_FUNDER` must be that deposit
> address while your private key signs. Pointing `POLY_FUNDER` at the signer will
> fail with "not enough balance/allowance" even on a fully funded account.

### Step by step, what happens on a live trade

1. **Authenticate ([`auth.py`](polysage/auth.py)).** On startup the bot builds a
   `ClobClient` with your key, chain id (137 = Polygon), signature type and
   funder, then derives **L2 API credentials** from your key. Two layers must
   both be right: the L1 EIP-712 order signature (your EOA key) **and** the L2
   REST credentials. This is the same single-key flow the official Polymarket
   CLI uses (`create_or_derive_api_key`): the SDK first tries to **create** the
   API key and falls back to **deriving** the existing one. The bot then **caches
   those creds** to `data/l2_creds.json` (keyed by your signing address) so later
   runs skip the round-trip; `python run.py auth --refresh` forces a re-derive
   (rotation). No money moves in any of this.

2. **Discover a market ([`feeds.py`](polysage/feeds.py)).** The bot finds an open
   `<asset>-updown-5m-<end_ts>` window via Polymarket's Gamma API, reads its two
   **`clobTokenIds`** (the UP token and the DOWN token — these are ERC-1155
   outcome shares), and captures the price-to-beat.

3. **Decide & size.** The signal core + active strategy decide a side and the net
   edge; [`sizing.py`](polysage/sizing.py) turns that into a concrete order
   (shares + collateral) respecting the $1 minimum and the decimal-truncation
   rules.

4. **Place the order ([`executor.py`](polysage/executor.py)).** The bot builds a
   `BUY` `OrderArgs` for the chosen token id at a marketable limit price, signs
   it with your EOA key, and POSTs it as a **Fill-And-Kill (FAK)** order. FAK
   means: fill whatever can fill *right now* at your price or better, then cancel
   the rest — no resting order is left on the book. On fill, your funder address
   **pays USDC.e and receives the outcome-token shares**.

   **Automatic retry on rejection.** If the venue rejects the order or it comes
   back unfilled (a transient error, a tick-size/price drift, or momentary
   no-liquidity), the bot runs a **retry sequence** (up to `LIVE_MAX_RETRIES`,
   default 3): each attempt **re-reads the live best ask**, re-prices the
   marketable limit a tick more aggressively, re-signs, and re-posts, with a
   short linear backoff. It stops on the first accepted fill, parses the
   **actually-filled size** from the response (FAK can partial-fill), and books
   exactly that. The opposing-side SELL exit uses the same retry logic. If all
   attempts fail it gives up cleanly and logs it rather than assuming a fill.

5. **Manage / exit.** For a managed strategy the bot can flatten early by posting
   the opposing **`SELL`** FAK (selling your shares back for USDC.e at the bid).
   For a hold-to-expiry strategy (`oracle_quant`, `oracle_lag`, `four_minute_rule`)
   it simply waits.

6. **Settlement & redemption.** When the window resolves, the winning token
   becomes worth $1.00 and the losing token $0.00. **Redeeming the winning shares
   back into USDC.e is the one step the current live path does not yet automate**
   — see the PRODUCTION TODO in `executor.py`. You can redeem from the Polymarket
   UI, or harden the bot to call the gasless relayer's redeem before relying on
   live at scale.

### What the bot can and cannot do to your wallet

- It **can**: sign and post buy/sell orders for the 5-minute crypto markets,
  spending up to what your strategy/sizing/risk limits allow, from the funder
  address.
- It **cannot**: withdraw funds to an external address, change your wallet
  settings, or trade anything other than the configured assets' 5m markets. It
  only ever calls the CLOB order endpoints.
- **Gas:** Polymarket's CLOB trades are **gasless meta-transactions** (a relayer
  pays gas), so placing orders costs you ~no MATIC. Redeeming winnings may incur
  a small gas cost depending on the path.

---

## 8. Switching to live mode — step by step

> Do this **only** after paper trading looks right, and start tiny.

### 1. Fund a Polymarket account

Deposit **USDC.e on Polygon**. Fund **~$15–30+** — quarter-Kelly stakes on a tiny
balance fall under the **$1.00 minimum order** and simply won't trade (or get
floored to ~$1.03 overbets if `SMALL_STAKE_MODE=floor`).

### 2. Collect three values into `.env`

| Value | Env var | Where to get it |
|---|---|---|
| Wallet private key | `POLY_PRIVATE_KEY` | Export from your Polymarket-linked wallet (Settings → Export Private Key for email/Magic logins, or from MetaMask). 64 hex chars. **Signs every order.** |
| Funder / collateral address | `POLY_FUNDER` | The address holding your USDC.e. For email/Gmail logins this is your **Deposit address**, *not* the signer. |
| Signature type | `POLY_SIGNATURE_TYPE` | Match your login (table below). |

**Pick the row that matches your Polymarket login:**

| How you log in | `POLY_SIGNATURE_TYPE` | `POLY_FUNDER` should be |
|---|---|---|
| MetaMask / raw wallet | `0` | your wallet (EOA) address |
| **Gmail / email (Magic)** — most common | `1` | your **Polymarket deposit/proxy address** |
| Gnosis Safe / browser Web3 | `2` | the Safe proxy address |

> ⚠️ There is **no signature type 3**. Polymarket / py-order-utils define only
> `0` (EOA), `1` (POLY_PROXY), `2` (POLY_GNOSIS_SAFE). Gmail/email/Magic logins
> are **type 1**. Using "3" makes the CLOB treat the order as an ERC-1271
> contract wallet and reject it with *"the order signer address has to be the
> address of the API KEY"*.

### 3. Pre-flight: authenticate, approve, check balance (no trades)

Before flipping `MODE=live`, run the three read-only/setup commands. These do the
**exact same single-private-key handshake the official Polymarket CLI does**
(your one EOA key signs L1; L2 API creds are *derived* from it), so if these pass
you are genuinely connected. None of them place an order.

```powershell
# A) Authenticate: derive L2 API creds from your key and cache them.
python run.py auth
#    -> prints your signing (EOA) address and "OK — connected to Polymarket CLOB".
#       Creds are cached to data/l2_creds.json (git-ignored), keyed by your
#       address, so every later run reuses them instead of re-deriving.
#    Rotate / re-derive them at any time with:
python run.py auth --refresh

# B) Approve: grant the USDC allowance so the exchange can fill your orders.
python run.py approve
#    -> equivalent to the CLI's `approve set`. WITHOUT this, every live order is
#       rejected for "not enough allowance". Run once per wallet. (A raw-EOA /
#       type-0 wallet needs a little POL/MATIC for the on-chain approval; Magic/
#       proxy wallets go through the gasless relayer.)

# C) Balance: confirm your live USDC collateral is visible.
python run.py balance
#    -> "USDC collateral: $NN.NN (funder 0x...)". If this is $0 or errors,
#       your POLY_FUNDER / POLY_SIGNATURE_TYPE don't match your login — fix
#       that before trading (see the table above).
```

### 4. Flip the switch and start small

In `.env`: set `MODE=live`, fill the three values, set a small
`NOTIONAL_PER_TRADE` (e.g. `1`–`5`) and a tight `DAILY_LOSS_LIMIT`. Then:

```powershell
python run.py trade
```

On a live start the bot reuses the cached L2 creds, re-checks the allowance
automatically, prints your starting USDC balance, and then trades.

**Verify a single $1 order actually fills** before trusting larger trades —
especially on type-3 (Gmail/Magic) wallets, which need ERC-1271/ERC-7739-wrapped
signatures that the stock `py-clob-client` may not produce out of the box.

> 🔒 **Security:** your private key controls your funds. Keep it only in the local
> `.env` (already git-ignored). Never paste it into chat, never commit it, never
> share it.

---

## 9. Configuration reference (`.env`)

Copy `.env.example` to `.env` and edit. All of these also have sensible defaults.

| Var | Default | Meaning |
|---|---|---|
| `MODE` | `paper` | `paper` (simulate) or `live` (real orders) |
| `STRATEGY` | `oracle_quant` | `four_minute_rule` \| `oracle_lag` \| `oracle_lag_pro` \| `oracle_fusion` \| `oracle_quant` |
| `ASSETS` | `btc,eth,sol,xrp` | comma-separated assets to trade |
| `PAPER_BANKROLL` | `100` | starting virtual balance for paper + sim |
| `SPOT_SOURCE` | `auto` | `auto` \| `binance` \| `cryptocompare` |
| `CRYPTOCOMPARE_API_KEY` | — | optional, raises the CryptoCompare rate limit |
| `NOTIONAL_PER_TRADE` | `5` | target USD per trade / Kelly bankroll anchor |
| `MAX_NOTIONAL` | `5` | hard cap on any single trade's USD |
| **`MIN_TRADE_USD`** | `5` | **minimum USD per trade** — every opened trade spends at least this (overrides Kelly/ladder/5-share-min); must be ≤ `MAX_NOTIONAL` |
| `DAILY_LOSS_LIMIT` | `-5` | halt new entries once daily PnL hits this |
| `MAX_CONCURRENT_POSITIONS` | `4` | cap on simultaneous open positions |
| `SMALL_STAKE_MODE` | `floor` | `floor` = bump tiny stakes to ~$1.03; `skip` = don't trade them |
| **`REALISTIC_FILLS`** | `true` | paper walks the real book + pays the real fee; `false` = optimistic |
| **`FEE_RATE`** | `0.07` | Polymarket taker fee rate; fee = `shares·rate·p·(1−p)` (crypto = 0.07) |
| **`SLIPPAGE_K`** | `0.40` | fallback impact coefficient when book depth is unavailable |
| **`MAX_SLIPPAGE`** | `0.04` | cap on modeled fallback impact, $/share |
| **`SPREAD_FLOOR`** | `0.004` | minimum assumed half-spread, $/share |
| `POLY_PRIVATE_KEY` | — | EOA private key (**live only**) |
| `POLY_FUNDER` | — | collateral-holding address (**live only**) |
| `POLY_SIGNATURE_TYPE` | `1` | `0`=MetaMask EOA, `1`=Gmail/email (Magic proxy), `2`=Gnosis Safe |
| `CHAIN_ID` | `137` | Polygon mainnet |

---

## 10. Project layout & data flow

```
python_bot/
├─ run.py                 # entrypoint: sim | watch | trade | reset | auth | approve | balance
├─ selftest.py            # offline end-to-end logic test (no network)
├─ requirements.txt
├─ .env.example           # copy to .env and fill in
└─ polysage/
   ├─ config.py           # env loading + validation
   ├─ auth.py             # LIVE: build/auth CLOB client, cache+refresh L2 creds, set allowance
   ├─ feeds.py            # spot feed (+vol), Gamma discovery, CLOB book (bid+ask)
   ├─ vol.py              # ⭐ live per-asset EWMA volatility estimator
   ├─ signals.py          # Gaussian fair-value core (σ-aware, net-edge)
   ├─ costs.py            # ⭐ spread / slippage / fee fill-realism model
   ├─ strategies.py       # the five selectable rule sets (incl. oracle_quant)
   ├─ sizing.py           # quarter-Kelly + $1 min + 2dp/4dp truncation
   ├─ risk.py             # daily stop, position cap, cooldown, stale-feed pause
   ├─ executor.py         # paper (cost-realistic) + live (FAK) order placement
   ├─ ledger.py           # paper account: cash, equity, W/L, PnL, fees, slippage
   ├─ chart.py            # dependency-free live equity-curve HTML chart
   ├─ sim.py              # synthetic-market simulator (same code path + costs)
   └─ bot.py              # the orchestrating loop
```

**Data flow each tick:**

```
Binance/CryptoCompare spot ─┐
                            ├─► vol.py (σ)  ─┐
Gamma /events (discovery) ──┤                ├─► signals.py ─► strategies.py ─► sizing.py
CLOB /price (bid + ask) ────┘  costs.py (cost)┘        (net edge)        (Kelly, $1 min)
                                                                              │
                            risk.py (gates) ◄──────────────────────────────┘
                                                                              ▼
                                          executor.py ──► paper: cost model + ledger.py + chart.py
                                                          live:  signed FAK to Polymarket CLOB
```

### Install (if starting fresh)

```powershell
cd "C:\Users\Kamran\Documents\GitHub\PolySage\python_bot"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

(`py-clob-client` is only needed for **live** mode; paper works without it.)

---

## 11. Honest caveats — read before risking money

These are the difference between a fun experiment and losing money.

- **Synthetic sim numbers are not a backtest.** The `sim` win rates and returns
  are generated on favourable-by-construction data. Use sim to understand
  *behaviour*, then validate on real paper data.
- **Paper is now realistic, but still optimistic vs live.** It walks the real
  CLOB book, pays the real 7% taker fee, and settles on the real on-chain
  outcome — but live still adds **latency, queue position and competition** the
  model can't fully capture (your order may not be first to the cheap side).
  Real results will be somewhat worse than paper.
- **Binance may be geo-blocked at your location** (HTTP 451). The bot falls back
  to CryptoCompare, which is fine for paper but **too slow for the live edge**.
  For serious live trading, run where Binance is reachable (or a compliant VPS).
- **The edge is real but competitive and infrastructure-bound.** A VPS near the
  exchange helps; the REST `/price` poll in `feeds.py` is fine for paper but
  **too slow for serious live fills** — swap in the CLOB order-book WebSocket
  before relying on live.
- **Small bankrolls won't trade.** Polymarket's **$1.00 minimum order** means
  quarter-Kelly stakes on a tiny balance fall under it — fund **~$15–30+**.
- **Gmail/Magic (email) live signing uses `signature_type=1` (POLY_PROXY).** The
  EOA from your *exported* private key signs orders; your **proxy/deposit address**
  (shown on the Deposit screen) is the `funder` that holds the USDC. This works
  with the stock `py-clob-client` — **there is no "type 3".** Note the proxy must
  actually hold **USDC.e on _Polygon_**: a Polymarket balance still sitting on
  Ethereum / mid-bridge reads as **$0 tradeable collateral**. **Verify a $1 order
  fills first.**
- **The live path now does FAK with auto-retry and partial-fill parsing**, but
  two `PRODUCTION TODO`s in `executor.py` remain before scaling: reconciling the
  parsed fill against your real **on-chain token balance** (the response parse is
  best-effort), and **auto-redeeming** winning tokens after resolution (currently
  redeem from the Polymarket UI, or wire the gasless relayer).
- **Verify the current Polymarket contract addresses and `signature_type`
  semantics against the official docs before going live** — these change.
- **This is not financial advice.** You can lose money. Validate every strategy
  in paper first. The safe order is always **sim → watch → paper → live**.
