# Good morning — here's what happened while you slept

## TL;DR
- ✅ **The bot's live setup is correct and fully verified** (auth, balance-read, and order-signing all work).
- ✅ **New `dip_snipe` strategy added, tested, and running in paper mode** (it's been running all night — see "Paper run" below).
- ✅ Cleaned up the repo and **secured your secrets** (your private-key screenshot is now git-ignored).
- ⚠️ **One thing I can't fix in code: your $15.48 is not actually on Polygon yet.** That's the real reason it "won't trade live." Details below.

## The money situation (please read this)
Your Polymarket setup is the **standard Gmail/Magic** one, and your `.env` is already correct:
- `POLY_SIGNATURE_TYPE=1` (POLY_PROXY) ✓
- `POLY_FUNDER=0x3006C0EA7751eeaF82DbfC7bf61e571bBddE09eA` (your deposit/proxy wallet) ✓
- Your private key correctly controls the signer EOA `0x9F64…10B2`, which owns that proxy ✓

**There is no "signature type 3."** The Polymarket signing library only accepts 0/1/2, and your account is type 1. The address `0x50c8…` you kept pointing me to is your **Builder** address (Settings → Builders tab) — it literally says *"Do not send funds to this address. For API use only."* It is **not** where your money is and not something to trade with. Do **not** send funds there.

I verified your real balance three independent ways — **all show $0 on Polygon**:
1. Polymarket's CLOB `get_balance_allowance` (every signature type) → **$0**
2. Direct on-chain read of USDC.e + native USDC at `0x3006` → **$0**
3. Polymarket's own data-API → **$0**

The "$15.48" you saw was on the **Deposit** screen with **Chains: Ethereum** selected. That means your funds are still **on Ethereum (L1) / mid-bridge — not yet bridged to Polygon as USDC.e**, which is the only thing the trading engine can use. The bot reads the balance correctly; there's just nothing on Polygon to read yet.

**To make live trading actually work:** get USDC onto **Polygon** in wallet `0x3006`. Easiest path: Polymarket Deposit screen → choose **Polygon** as the chain (or use their bridge from Ethereum) and let it land as USDC.e. The moment it does, run the check below — it'll show your balance, and the bot will trade it.

## Verify your live setup any time (read-only, safe — spends nothing)
```
.\.venv\Scripts\python.exe tools\live_check.py
```
Right now it prints `$0` everywhere with order-signing **OK**. When your USDC lands on Polygon, section [2]/[4] will show the real number, and you're ready for `MODE=live`.

## The new strategy: `dip_snipe`
Buys a **cheap** side (≤ $0.15) **only** when the oracle confirms a spike **and** the model is highly confident (p ≥ 0.80), stakes a flat **~$1**, and **holds to settlement** for up to ~**20×** (an entry near $0.05 settling at $1.00). It's intentionally **selective** — most of the time it sits and waits; that's the nature of a longshot sniper. Tune it in `polysage/strategies.py` (`DipSnipe`): lower `PRICE_MAX` / raise `P_CONF` = rarer but bigger multiples.

Run it yourself:
```
.\.venv\Scripts\python.exe run.py trade --strategy dip_snipe          # paper
.\.venv\Scripts\python.exe run.py watch --strategy dip_snipe          # just watch signals
```

## Paper run (overnight)
I reset the paper account to **$100 play-money** and started `dip_snipe` in paper mode. Live log:
```
data\dipsnipe_run.log
```
I also **fixed the price feed**: your CryptoCompare key now returns 401 (expired/blocked) and Binance's WebSocket is geo-blocked here, which had silently starved the feed. It now falls through **Binance REST → CoinGecko → CryptoCompare**, so the bot actually receives prices and can trade.

## What I changed (all committed-ready, nothing pushed)
- `polysage/strategies.py` — new `DipSnipe` strategy + `SizingParams.fixed_notional`
- `polysage/bot.py` — honor `fixed_notional` (flat ~$1 snipes)
- `polysage/config.py` — register `dip_snipe`
- `polysage/feeds.py` — resilient multi-provider REST price feed
- `selftest.py` — coverage for `dip_snipe` (all tests pass)
- `tools/live_check.py` — one read-only command to verify the whole live pipeline
- `README.md`, `run.py`, `polysage/auth.py` — corrected the wrong "type 3 / Gmail" wording
- `.gitignore` — now excludes `polymarket gmail/` (your key screenshot) and cached creds

Nothing was pushed and no real money was touched.
