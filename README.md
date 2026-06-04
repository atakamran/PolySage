# PolySage

An AI-powered Polymarket trading desk. Copy top traders, generate news+odds signals with Claude, track everything in a live dashboard, and discover trending markets — with disciplined risk controls baked in.

Built with **Next.js 14 (App Router) · TypeScript · Tailwind CSS · Recharts**.

> ⚠ **Read this first.** Prediction-market trading is high risk. PolySage defaults to **paper mode** (no real money). The AI signal engine is a tool, not a guarantee — markets are competitive and no system reliably "beats" them. Start in paper mode, prove your win rate over weeks, then risk only money you can afford to lose.

---

## What it does

- **AI signal engine** — Claude estimates the true probability of each market plus a confidence score; trades only fire above **60% confidence** and a **5% edge**.
- **Three modes** — `paper` (default, simulated), `test` (dry-run / Bullpen preview), `live` (guarded — real execution intentionally disabled until you wire it up).
- **Kelly sizing** — stakes scale with your edge; **half-Kelly** by default for safety.
- **Risk gate** — per-trade cap (5%), stop-loss (−20%), max 3 open positions, no doubling up on a market.
- **Live dashboard** — balance, P&L, win rate, equity curve, live trade feed, open positions, trending markets, copy leaderboard.
- **Cron bot** — `npm run bot` runs the scan→signal→size→risk→execute loop on a schedule.
- **Works out of the box** — pulls **real live markets** from Polymarket's public Gamma API; runs the signal engine in mock mode until you add an API key.

---

## Quick start

```bash
npm install
cp .env.example .env        # Windows: copy .env.example .env
# (optional) open .env and add your ANTHROPIC_API_KEY for real AI signals
npm run dev                 # dashboard at http://localhost:3000
```

Then:
1. Open **http://localhost:3000**.
2. Make sure the mode toggle is on **Paper** (it is by default).
3. Click **Run Scan** — the AI engine scores live markets, sizes bets with Kelly, passes them through the risk gate, and books paper trades.
4. Watch the equity curve, trade feed, and open positions update. Use **Won / Lost** on a position to simulate settlement and see P&L + win rate move.
5. Click the reset icon any time to restore the starting bankroll.

### Run the bot on a schedule (optional)

In a second terminal, with the dashboard running:

```bash
npm run bot                 # scans every 15 min (configurable via BOT_CRON)
```

---

## What APIs / keys do I need?

| Key | Required? | What it's for | Where to get it |
|-----|-----------|---------------|-----------------|
| `ANTHROPIC_API_KEY` | **Recommended** | Real Claude signals. Without it the engine runs in **mock mode** (random-ish edges) so the app still works. | https://console.anthropic.com/settings/keys |
| `POLYMARKET_GAMMA_API` | No (default set) | Public Polymarket markets feed — **no key needed**. Already pointed at the live endpoint. | built in |
| `NEWS_API_KEY` | No | Feeds real news headlines into the signal engine. Falls back to no-news if blank. | https://newsapi.org |

Everything else in `.env.example` (bankroll, thresholds, Kelly fraction, risk caps, cron schedule) has safe defaults you can tune.

---

## The three modes

| Mode | What happens | Money at risk |
|------|--------------|---------------|
| **Paper** *(default)* | Fully simulated fills against live market prices. | None |
| **Test** | Same as paper but tagged for dry-run / Bullpen `--preview`. | None |
| **Live** | **Guarded.** Returns a safety message instead of trading. To enable real execution you must wire up the Polymarket CLOB or [Bullpen CLI](https://cli.bullpen.fi/) `--yes` flag in `lib/executor.ts`. | Real funds |

---

## Project structure

```
polysage/
├── app/
│   ├── page.tsx              # the dashboard (client UI)
│   ├── layout.tsx
│   ├── globals.css
│   └── api/                  # JSON API routes
│       ├── state/            # GET dashboard state + analytics
│       ├── scan/             # POST run the bot loop
│       ├── mode/             # POST switch paper/test/live
│       ├── trades/           # GET trade history
│       ├── positions/        # GET positions · POST resolve won/lost
│       ├── markets/          # GET trending markets
│       ├── leaderboard/      # GET top traders
│       └── reset/            # POST reset account
├── lib/
│   ├── config.ts             # all tunable settings + safety validation
│   ├── types.ts              # shared TypeScript types
│   ├── signals.ts            # Claude AI signal engine (the brain)
│   ├── kelly.ts              # Kelly Criterion position sizing
│   ├── risk.ts               # risk management gate
│   ├── executor.ts           # paper / test / live execution
│   ├── datasources.ts        # markets, news, leaderboard (live + mock fallback)
│   ├── bot.ts                # scan → signal → size → risk → execute loop
│   ├── store.ts              # JSON persistence + analytics
│   └── utils.ts              # formatting helpers
├── components/               # dashboard UI building blocks
├── scripts/bot-runner.mjs    # cron runner for `npm run bot`
└── data/                     # state.json + trades.json (gitignored, auto-created)
```

---

## How a trade is decided

1. **`datasources.fetchMarkets()`** pulls live markets from Polymarket.
2. **`signals.generateSignal()`** asks Claude for a calibrated true probability + confidence (or mock if no key).
3. **`kelly.kellyStake()`** sizes the bet from your edge, scaled to half-Kelly and capped.
4. **`risk.checkRisk()`** enforces min confidence, min edge, per-trade cap, max open positions.
5. **`executor.execute()`** books the position (paper/test) or refuses (live).
6. **`store`** persists everything and recomputes analytics for the dashboard.

---

## Extend it with Claude Code

Open this folder in Claude Code and ask for things like:

- "Wire up real position resolution from Polymarket so win/loss settles automatically."
- "Add a backtest mode that replays historical markets."
- "Build a settings page to change risk parameters from the dashboard."
- "Integrate the Bullpen skill so live trades route through natural language."

---

## Honest expectations

With a 55–60% win rate and disciplined sizing, a small bankroll grows slowly if at all after fees. The value here is a **repeatable, risk-controlled system** — not a money printer. **Paper trade first. Always.**
