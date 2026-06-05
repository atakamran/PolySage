# PolySage — Python Polymarket 5-Minute Crypto Bot

A standalone **Python** trading bot for Polymarket's 5-minute crypto **Up/Down**
markets (BTC, ETH, SOL, XRP). It runs in two modes:

- **`paper`** — simulates fills from the live order book. **No keys, no money, safe.**
- **`live`** — signs and posts real Fill-And-Kill (FAK) orders with real USDC.e.

It implements **four selectable strategies** behind one `STRATEGY` env switch:

| Strategy | Idea | Exit style |
|---|---|---|
| `four_minute_rule` | Skip the noise, ride a real CEX lead late in the window | hold to expiry |
| `oracle_lag` | Pure oracle-latency snipe, near-mid entries | hold to expiry |
| `oracle_lag_pro` | Research-grounded profile (tight 50¢ zone + model conviction) | managed exit |
| `oracle_fusion` | Delta **and** model agree; scalp the repricing with a profit-lock | managed exit |

---

## 🟢 Real paper trading — the one you want

This trades the **real Polymarket 5-minute markets** (live Gamma `/events`
discovery + live CLOB `/price`), with a **$100 virtual bankroll**, simulating
the fills. **One position per 5-minute window** (not per second — the 1s loop is
just how often it checks the book). It runs continuously until you press
**Ctrl+C**.

```powershell
cd "C:\Users\Kamran\Documents\GitHub\PolySage\python_bot"
.\.venv\Scripts\python.exe run.py trade      # MODE=paper in .env
```

What you'll see:
- `[discover] live window btc-updown-5m-… PTB=… tleft=297s` — a real window opening
- `[PAPER] BUY UP btc-updown-5m-… 10.0@0.500 ($5.00)` — a simulated entry on a real market
- `… EXIT … resolved-win +X.XX` — settled at $1.00/share (win) or $0.00 (loss) when the 5-min window resolves
- `[account] equity $… | cash $… | realized $… | W/L …` — your $100 account, updated live

Every closed trade is appended to `data/paper_trades_<timestamp>.csv`, and a
**live equity-curve chart** is written to `data/equity_<timestamp>.html`. Open
that file in your browser — it auto-refreshes every 10 seconds and shows your
$100 account curve, current value and % return while the bot runs.

### Your account value is saved between runs

The paper account persists to `data/paper_account.json`. Each time you start
`run.py trade`, it **continues from where you left off** (cash, realized PnL,
win/loss), so you can stop and resume without losing your progress. The banner
shows the carried-over balance on startup.

To start fresh:

```powershell
.\.venv\Scripts\python.exe run.py reset              # back to $100
.\.venv\Scripts\python.exe run.py reset --bankroll 500   # start over at $500
```

### Switch strategy / bankroll without editing `.env`

Any command accepts these flags (they override `.env`):

```powershell
.\.venv\Scripts\python.exe run.py trade --strategy oracle_fusion --bankroll 250
.\.venv\Scripts\python.exe run.py trade --strategy four_minute_rule --assets btc,eth
```

| Flag | Example | Meaning |
|---|---|---|
| `--strategy` | `--strategy oracle_lag` | `four_minute_rule` \| `oracle_lag` \| `oracle_lag_pro` \| `oracle_fusion` |
| `--bankroll` | `--bankroll 250` | starting paper balance |
| `--notional` | `--notional 5` | target USD per trade |
| `--assets` | `--assets btc,eth` | which assets to trade |
| `--mode` | `--mode live` | `paper` or `live` |

> **VPN note:** the edge needs Binance's leading price. Turn your VPN on (region
> where Binance is allowed) and set `SPOT_SOURCE=binance` in `.env` for the
> cleanest signals. Without it, it falls back to CryptoCompare (works, but
> higher latency / noisier).

> **Pace:** real 5-min windows mean trades are spaced out — expect a handful per
> hour depending on how often the signal fires, not a stream. Leave it running.

---

## ⚡ `sim` is NOT real — it's a fast synthetic visualizer

`run.py sim` does **NOT** touch the Polymarket API. It generates **synthetic**
markets and fast-forwards them (that's why you saw "a trade per second" — each
5-min window is compressed to milliseconds). Use it only to *understand how a
strategy behaves* over many windows quickly. For anything you care about, use
**real paper trading** above.

### See the synthetic visualizer (optional, 60 seconds)

Already installed and tested on this machine. To watch the **$100 paper account**
trade on simulated markets:

```powershell
cd "C:\Users\Kamran\Documents\GitHub\PolySage\python_bot"
.\.venv\Scripts\python.exe run.py sim
```

You'll see a live stream of `ENTER` / `EXIT WIN/LOSS` lines and the equity
ticking up and down from $100, then a summary (return, trade count, win rate,
best/worst trade). Options:

```powershell
.\.venv\Scripts\python.exe run.py sim --windows 120 --seed 7 --speed 100000   # instant 120-window run
.\.venv\Scripts\python.exe run.py sim --windows 40  --speed 60                 # slower, more watchable
```

**What `sim` is:** it runs the *exact* production code path
(`compute_signal → strategy → quarter-Kelly sizing → $100 ledger`) against
**synthetic** 5-minute markets where the order book lags a random-walk spot —
the same oracle-latency edge the real bot trades. Across seeds, `oracle_lag_pro`
settles around a **~59% win rate**, matching the ~61% the public research
reports.

> ⚠️ **`sim` is a visualiser, NOT a backtest and NOT a live-performance
> promise.** The synthetic data is favourable by construction; real markets have
> competition, slippage and partial fills. Use `sim` to understand *how the
> strategy behaves*, then validate on real data.

### Tested status on this machine

| Check | Result |
|---|---|
| Python 3.12 + deps installed | ✅ (in `.venv`) |
| `selftest.py` (signal/sizing/ledger/auth-guard) | ✅ all pass |
| `sim` $100 paper run | ✅ streams trades + equity, ~59% WR (`oracle_lag_pro`) |
| Polymarket Gamma/CLOB reachable | ✅ |
| Binance feed | ⚠️ **geo-blocked here (HTTP 451)** → auto-falls back to CryptoCompare |
| Live 5m window discovery | ⚠️ no open window retrievable from this location at test time (see caveats) |

### The edge (in one paragraph)

Polymarket 5m markets resolve on a **Chainlink oracle**, which lags **Binance
spot** by tens to hundreds of milliseconds. After a real CEX move the
under-priced side stays cheap until the book reprices. The bot models fair value
with a Gaussian: `z = oracle_delta / (σ·√(time_left/300))`, `P_up = Φ(z)`,
`σ = 0.0028`, and enters when the model edge, the CEX drift, the entry zone and
the time-left window **all** line up. Public oracle-lag bots have reported ~61%
win rate over 5,000+ trades — **but this is competitive and not guaranteed.**
Read the [Honest caveats](#honest-caveats) before risking money.

---

## 1. What you need to provide me / set up

### For PAPER mode (recommended first) — **nothing**

No account, no key, no money. It connects to public Binance + Polymarket data
and simulates trades. Just install and run.

### For LIVE mode — a funded Polymarket account + 3 values

To trade real money you must give the bot three things in a `.env` file:

| Value | Env var | Where to get it |
|---|---|---|
| **Your wallet private key** | `POLY_PRIVATE_KEY` | Export from your Polymarket-linked wallet (see below). 64 hex chars. **Signs every order.** |
| **Your funder/collateral address** | `POLY_FUNDER` | The address that holds your USDC.e — for email/Gmail logins this is your **Deposit address**, *not* your signer wallet. |
| **Your signature type** | `POLY_SIGNATURE_TYPE` | Depends on how you log in (table below). |

**Signature type — pick the row that matches your Polymarket login:**

| How you log in | `POLY_SIGNATURE_TYPE` | `POLY_FUNDER` should be |
|---|---|---|
| MetaMask / raw wallet | `0` | your wallet (EOA) address |
| **Gmail / email (Magic)** — most common | `3` | your **Polymarket deposit/proxy address** |
| Older browser proxy / contract wallet | `1` | the proxy contract address |
| Gnosis Safe | `2` | the Safe proxy address |

> ⚠️ **The #1 live failure** is signer ≠ funder. If you log in with Gmail/email,
> your USDC.e lives in a **deposit (proxy) wallet**, so `POLY_FUNDER` must be
> that deposit address while your private key signs. Using your signer address
> as the funder will fail with "not enough balance/allowance" even on a funded
> account.

**Where to find these in Polymarket:**
- Log in → wallet menu → **Deposit** shows your deposit address (that's your `POLY_FUNDER` for email logins).
- Export private key: wallet menu → **Settings / Export Private Key** (email/Magic logins expose this), or export from MetaMask if you use MetaMask.
- Fund the account: deposit **USDC.e on Polygon** (fund **~$15–30+**, see caveats — tiny balances fall below the $1 minimum order and the bot won't trade).

> 🔒 **Security:** your private key controls your funds. Keep it only in the
> local `.env` (already git-ignored here). Never paste it into chat, never
> commit it, never share it. I do **not** need your key to build or explain the
> bot — you only put it in your own `.env` when *you* decide to go live.

### About the Exa.ai API key you shared

The `EXA_API_KEY` (`bf41ad3f-…`) is for Exa's **web-search** API and is **not
used by this trading bot** — none of the four strategies need web search. You
can ignore it here. (And since it was shared in plaintext, consider rotating it
at <https://dashboard.exa.ai> to be safe.)

---

## 2. Install

This machine does **not** currently have Python installed, so step 1 is required.

### Step 1 — Install Python 3.10+

Download from <https://www.python.org/downloads/> and during install **check
"Add python.exe to PATH"**. Then open a **new** PowerShell window and verify:

```powershell
python --version      # should print Python 3.10 or newer
```

(Alternatively: `winget install Python.Python.3.12`.)

### Step 2 — Install dependencies

```powershell
cd "C:\Users\Kamran\Documents\GitHub\PolySage\python_bot"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> `py-clob-client` is only needed for **live** mode. Paper mode works even if it
> fails to install — but installing everything up front is simplest.

### Step 3 — Create your config

```powershell
copy .env.example .env
```

Open `.env` and set at least `MODE` and `STRATEGY`. Leave the LIVE credentials
blank until you're ready to trade real money.

---

## 3. Run

The safe progression is **sim → watch → paper → live**. (In the commands below
`python` means the venv interpreter, `.\.venv\Scripts\python.exe`.)

### Simulation — see the $100 account trade now

```powershell
.\.venv\Scripts\python.exe run.py sim
```

No network or keys needed (see [See it work right now](#-see-it-work-right-now-60-seconds)).

### Watch mode (no trading) — see the signals live

```powershell
python run.py watch
```

Prints, per active market: time left, oracle delta (CEX move vs window open),
`P_up`, the YES price, and the model edge — plus an `<== ENTER` flag when the
active strategy would fire. Great for sanity-checking before you trade.

### Paper mode — simulate the full strategy

In `.env`: `MODE=paper`, then:

```powershell
python run.py trade
```

You'll see `[PAPER] BUY …` / `[PAPER] EXIT …` lines and a running daily PnL.
**Let this run for hours/days and confirm it behaves** before going live.

### Live mode — real orders, real money

Only after paper looks right. In `.env`: set `MODE=live` and fill
`POLY_PRIVATE_KEY`, `POLY_FUNDER`, `POLY_SIGNATURE_TYPE`. Then:

```powershell
python run.py trade
```

Start with a small `NOTIONAL_PER_TRADE` (e.g. `1`–`5`) and a tight
`DAILY_LOSS_LIMIT`.

---

## 4. Configuration reference (`.env`)

| Var | Default | Meaning |
|---|---|---|
| `MODE` | `paper` | `paper` (simulate) or `live` (real orders) |
| `STRATEGY` | `oracle_lag_pro` | `four_minute_rule` \| `oracle_lag` \| `oracle_lag_pro` \| `oracle_fusion` |
| `ASSETS` | `btc,eth,sol,xrp` | comma-separated assets to trade |
| `PAPER_BANKROLL` | `100` | starting virtual balance for paper mode + simulator |
| `SPOT_SOURCE` | `auto` | `auto` \| `binance` \| `cryptocompare` (use `cryptocompare` where Binance is geo-blocked) |
| `CRYPTOCOMPARE_API_KEY` | — | optional, raises the free CryptoCompare rate limit |
| `POLY_PRIVATE_KEY` | — | EOA private key (**live only**) |
| `POLY_FUNDER` | — | collateral-holding address (**live only**) |
| `POLY_SIGNATURE_TYPE` | `3` | `0`=MetaMask, `3`=Gmail/email, `1`=proxy, `2`=Safe |
| `CHAIN_ID` | `137` | Polygon mainnet |
| `NOTIONAL_PER_TRADE` | `5` | target USD per trade / Kelly bankroll anchor |
| `DAILY_LOSS_LIMIT` | `-5` | halt new entries once daily PnL drops to this |
| `MAX_CONCURRENT_POSITIONS` | `4` | cap on simultaneous open positions |
| `SMALL_STAKE_MODE` | `floor` | `floor` = bump tiny stakes to ~$1.03; `skip` = don't trade them |

---

## 5. Project layout

```
python_bot/
├─ run.py                 # entrypoint: `sim`, `watch`, `trade` commands
├─ selftest.py            # offline end-to-end logic test (no network)
├─ requirements.txt
├─ .env.example           # copy to .env and fill in
└─ polysage/
   ├─ config.py           # env loading + validation
   ├─ auth.py             # LIVE: build & authenticate the CLOB client (Layer A + B)
   ├─ feeds.py            # Binance WS, Gamma market discovery, CLOB book
   ├─ signals.py          # Gaussian fair-value core (oracle_delta, P_up, edges)
   ├─ strategies.py       # the four selectable rule sets
   ├─ sizing.py           # quarter-Kelly + $1 min + 2dp/4dp truncation
   ├─ risk.py             # daily stop, position cap, cooldown, stale-feed pause
   ├─ executor.py         # paper (simulated) + live (FAK) order placement
   ├─ ledger.py           # $100 paper account: cash, equity, W/L, PnL
   ├─ chart.py            # dependency-free live equity-curve HTML chart
   ├─ sim.py              # simulation engine (synthetic markets)
   └─ bot.py              # the orchestrating loop
```

---

## 6. Honest caveats

Read these — they are the difference between a fun experiment and losing money.

- **Binance may be geo-blocked at your location** (HTTP 451 "restricted
  location") — it is on this machine. The bot auto-falls back to a CryptoCompare
  REST feed (`SPOT_SOURCE=auto`), which is fine for paper/sim but **higher
  latency than the live edge needs**. For serious live trading, run from a region
  where Binance is reachable (or via a compliant VPS) and use `SPOT_SOURCE=binance`.
- **Live 5m-window discovery depends on Polymarket serving an open window.**
  These markets are created continuously under the Gamma `/events` endpoint
  (`<asset>-updown-5m-<end_ts>`); the bot registers one only while it is open
  (`0 < t_end-now ≤ 310s`). If none is open/returned, `watch`/`trade` simply
  wait. Use `sim` to see behaviour independent of live availability.
- **The edge is real but competitive and infrastructure-bound.** A VPS near
  Binance helps; the REST `/price` poll in `feeds.py` is fine for paper
  but **too slow for serious live fills** — swap in the CLOB order-book
  WebSocket (best ask, not mid) before relying on live.
- **Paper fills are optimistic.** Live has competition, partial fills and
  slippage; real results will be worse than paper.
- **Small bankrolls won't trade.** Polymarket has a **$1.00 minimum order**.
  Quarter-Kelly stakes on a tiny balance fall under it — fund **~$15–30+**, or
  accept fixed-$1 overbet sizing (`SMALL_STAKE_MODE=floor`).
- **Type-3 (Gmail/Magic deposit) live signing may not work out-of-the-box.**
  These POLY_1271 deposit wallets need ERC-1271/ERC-7739-wrapped signatures that
  the stock `py-clob-client` may not produce. **Verify a single $1 order
  actually fills** before trusting larger live trades. Paper mode is unaffected.
- **The live path is intentionally minimal.** Before scaling live, harden the
  `PRODUCTION TODO`s in `executor.py`: fill reconciliation (FAK can
  over/under-fill vs your on-chain token balance), the opposing-side exit, and
  auto-redeeming winning tokens after resolution.
- **Verify the current Polymarket contract address and `signature_type`
  semantics against the official docs before going live** — these change.
- **This is not financial advice.** You can lose money. Validate every strategy
  in paper first. The safe order is always **watch → paper → live**.
