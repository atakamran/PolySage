"""The orchestrating bot loop.

Wires feeds -> signal core -> active strategy -> sizing/risk -> executor, and
manages open positions until they exit. Runs identically in paper and live; the
only difference is the executor and whether a live ClobClient was built.
"""
from __future__ import annotations

import os
import signal
import threading
import time
from datetime import datetime, timezone
from typing import Dict

from .chart import render_equity_html
from .config import Config
from .costs import CostModel, price_impact
from .executor import Executor, Position
from .feeds import (BinanceFeed, Market, discover_markets, fetch_resolution,
                    refresh_book)
from .ledger import Ledger, Trade
from .risk import RiskManager
from .signals import compute_signal
from .sizing import MIN_ORDER_USD, size_order, tiered_notional
from .strategies import get_strategy

# Brief window to catch a fast on-chain resolution before settling on the
# captured close price. Kept short because these 5-min markets' UMA resolution
# typically lags far beyond any useful wait; the close-price outcome (captured
# AT t_end) is accurate regardless, so we don't stall the position.
RESOLUTION_GRACE = 20.0


class Bot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.strategy = get_strategy(cfg.strategy)
        self.feed = BinanceFeed(cfg.assets)
        self.markets: Dict[str, Market] = {}
        self.positions: Dict[str, Position] = {}
        # When we first saw a held window pass its end, to bound the wait for the
        # real on-chain resolution before falling back to a spot-derived outcome.
        self._await_resolution: Dict[str, float] = {}
        self._data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
        self._state_path = os.path.join(self._data_dir, "paper_account.json")
        self._live_state_path = os.path.join(self._data_dir, "live_account.json")
        # Persistent LIVE trade stats, cumulative across runs (paper uses self.ledger).
        self._live_realized = 0.0
        self._live_wins = 0
        self._live_losses = 0
        self._live_fees = 0.0
        self._live_slippage = 0.0
        if cfg.is_live:
            self._load_live_account()
            self.ledger = Ledger(starting_cash=cfg.paper_bankroll)  # unused in live
        else:
            # Continue the saved paper account across runs (reset via `run.py reset`),
            # BUT honor a changed PAPER_BANKROLL: if the saved account was anchored to
            # a different starting bankroll, re-anchor to the configured one so a plain
            # `python run.py` always reflects the bankroll set in .env (no stale $100).
            self.ledger = Ledger.load(self._state_path, cfg.paper_bankroll)
            if abs(self.ledger.starting_cash - cfg.paper_bankroll) > 0.005:
                print(f"[paper] bankroll changed ${self.ledger.starting_cash:.2f} "
                      f"-> ${cfg.paper_bankroll:.2f}: re-anchoring the paper account "
                      f"to ${cfg.paper_bankroll:.2f}.")
                self.ledger = Ledger(starting_cash=cfg.paper_bankroll)
                try:
                    self.ledger.save(self._state_path)
                except Exception as exc:
                    print("[state] save error:", exc)
        self._last_report = 0.0
        self._equity_points: list = []
        # Log every trade + chart equity in BOTH modes (live -> live_trades_*.csv,
        # paper -> paper_trades_*.csv).
        self._trade_log = self._init_trade_log()
        self._equity_chart = (self._trade_log
                              .replace("paper_trades_", "equity_")
                              .replace("live_trades_", "equity_")
                              .replace(".csv", ".html"))
        # Equity reference for the account-level stops: where this account stands
        # right now. For live it's overwritten with the real balance once read.
        start_equity = cfg.paper_bankroll if cfg.is_live else self.ledger.cash
        self.risk = RiskManager(
            daily_loss_limit=cfg.daily_loss_limit,
            max_concurrent_positions=min(cfg.max_concurrent_positions,
                                         self.strategy.risk.max_positions),
            cooldown_secs=self.strategy.risk.cooldown_secs,
            starting_equity=start_equity,
            profit_target=cfg.profit_target,
            trailing_arm_pct=cfg.trailing_arm_pct,
            trailing_giveback_pct=cfg.trailing_giveback_pct,
            hard_floor=cfg.hard_floor,
        )
        # Set True by the first Ctrl+C (or an account-level stop): stop opening
        # new trades, let any open ones run to their exit/settlement, then quit.
        self._shutdown = False

        client = None
        if cfg.is_live and cfg.is_v2:
            # Polymarket V2 deposit-wallet flow (signature_type 3 / POLY_1271,
            # pUSD). Deposit wallet derived from the key; it must already be
            # deployed, funded and approved (done via the Polymarket UI / Bullpen).
            from .auth_v2 import build_live_client_v2
            client, _deposit_wallet = build_live_client_v2(cfg)
        elif cfg.is_live:
            from .auth import build_live_client, ensure_allowances
            client = build_live_client(cfg)
            # Make sure the exchange can pull USDC; a missing allowance silently
            # rejects every live order. Idempotent — safe to run each start.
            ensure_allowances(client, cfg)
        self.cost_model = CostModel.from_env()
        self.executor = Executor(cfg.mode, client, cost_model=self.cost_model,
                                 realistic=cfg.realistic_fills,
                                 signature_type=cfg.signature_type, v2=cfg.is_v2)
        # Last known good LIVE collateral balance (USDC). Seeds the live stops'
        # equity reference and is refreshed every loop; survives a transient read
        # failure so a bad API read can't spuriously trip a stop.
        self._live_cash = None
        if cfg.is_live:
            bal = self.executor.live_collateral_usd()
            if bal is not None:
                self._live_cash = bal
                self.risk.starting_equity = bal
                self.risk.peak_equity = bal
                print(f"[live] starting USDC balance: ${bal:.2f} "
                      f"(stops reference this real balance)")
                if bal <= 0:
                    print("[live] WARNING: real collateral is $0.00 on Polygon. No "
                          "live orders can fill until USDC.e is in your deposit "
                          "wallet. Verify with `python tools/live_check.py` "
                          "(sections [4]/[5]). The bot will run but place no trades.")
            else:
                print("[live] WARNING: could not read starting balance; "
                      "account-level stops will use the first good read instead.")

    def _init_trade_log(self) -> str:
        data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
        os.makedirs(data_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        prefix = "live_trades_" if self.cfg.is_live else "paper_trades_"
        path = os.path.join(data_dir, f"{prefix}{stamp}.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("utc_time,slug,asset,side,shares,entry,exit,pnl_usd,"
                    "fee_usd,slippage_usd,reason,equity,cash,realized_pnl,"
                    "wins,losses\n")
        print(f"[log] {'live' if self.cfg.is_live else 'paper'} trades -> {path}")
        return path

    def _account_snapshot(self):
        """(equity, cash, realized, wins, losses) for whichever account is active,
        without forcing a network read (uses the cached live balance)."""
        if self.cfg.is_live:
            cash = self._live_cash if self._live_cash is not None else 0.0
            open_val = sum(p.shares * p.last_mark for p in self.positions.values())
            return (cash + open_val, cash, self._live_realized,
                    self._live_wins, self._live_losses)
        return (self.ledger.equity(self.positions.values()), self.ledger.cash,
                self.ledger.realized_pnl, self.ledger.wins, self.ledger.losses)

    def _append_trade_log(self, trade: Trade) -> None:
        if not self._trade_log:
            return
        eq, cash, realized, wins, losses = self._account_snapshot()
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with open(self._trade_log, "a", encoding="utf-8") as f:
                f.write(f"{ts},{trade.slug},{trade.asset},{trade.side},{trade.shares},"
                        f"{trade.entry:.4f},{trade.exit:.4f},{trade.pnl:.2f},"
                        f"{trade.fee:.4f},{trade.slippage:.4f},"
                        f"{trade.reason},{eq:.2f},{cash:.2f},"
                        f"{realized:.2f},{wins},{losses}\n")
        except Exception as exc:
            print("[log] trade log write error:", exc)

    def _record_equity(self) -> None:
        """Snapshot current equity, persist the account, refresh the HTML chart.
        Works in BOTH modes: paper -> paper_account.json, live -> live_account.json."""
        if not self._equity_chart:
            return
        eq, _cash, _r, _w, _l = self._account_snapshot()
        self._equity_points.append((time.time(), eq))
        try:
            if self.cfg.is_live:
                self._save_live_account()
                starting = self.risk.starting_equity or eq
            else:
                self.ledger.save(self._state_path)
                starting = self.ledger.starting_cash
        except Exception as exc:
            print("[state] save error:", exc)
            starting = eq
        try:
            render_equity_html(self._equity_points, self._equity_chart,
                               starting=starting, strategy=self.strategy.name)
        except Exception as exc:
            print("[chart] render error:", exc)

    # --- persistent LIVE account stats (cumulative across runs) ----------- #
    def _load_live_account(self) -> None:
        import json
        try:
            with open(self._live_state_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            self._live_realized = float(d.get("realized_pnl", 0.0))
            self._live_wins = int(d.get("wins", 0))
            self._live_losses = int(d.get("losses", 0))
            self._live_fees = float(d.get("total_fees", 0.0))
            self._live_slippage = float(d.get("total_slippage", 0.0))
        except (FileNotFoundError, ValueError, KeyError):
            pass  # first live run — counters stay at zero.

    def _save_live_account(self) -> None:
        import json
        os.makedirs(os.path.dirname(self._live_state_path), exist_ok=True)
        tmp = self._live_state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({
                "realized_pnl": round(self._live_realized, 4),
                "wins": self._live_wins,
                "losses": self._live_losses,
                "total_fees": round(self._live_fees, 4),
                "total_slippage": round(self._live_slippage, 4),
                "last_balance": round(self._live_cash, 4) if self._live_cash is not None else None,
                "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }, f, indent=2)
        os.replace(tmp, self._live_state_path)

    # ------------------------------------------------------------------ #
    def start(self) -> None:
        banner = "LIVE — REAL MONEY" if self.cfg.is_live else "PAPER (simulated)"
        print("=" * 64)
        print(f" PolySage bot  |  mode={banner}")
        print(f" strategy={self.strategy.name}  assets={','.join(self.cfg.assets)}")
        if not self.cfg.is_live:
            print(f" paper account: ${self.ledger.cash:.2f} "
                  f"(start ${self.ledger.starting_cash:.2f}, "
                  f"realized ${self.ledger.realized_pnl:+.2f}, "
                  f"W/L {self.ledger.wins}/{self.ledger.losses})")
            print(" (continuing saved account - use `run.py reset` to start over)")
        else:
            print(f" live account (saved): cumulative realized "
                  f"${self._live_realized:+.2f}  "
                  f"W/L {self._live_wins}/{self._live_losses}  "
                  f"-> {self._live_state_path}")
        if self._equity_chart:
            print(f" equity chart: {self._equity_chart}")
        print("=" * 64)

        self._install_sigint_handler()
        self._record_equity()
        self.feed.start()
        threading.Thread(target=self._discovery_loop, daemon=True).start()
        time.sleep(3)  # let the first spot ticks + discovery land
        self._main_loop()

    def _install_sigint_handler(self) -> None:
        """Graceful Ctrl+C: first press stops opening new trades and lets any
        open ones settle, then exits; a second press force-quits immediately."""
        def _on_sigint(signum, frame):
            if self._shutdown:  # second Ctrl+C -> hard exit
                raise KeyboardInterrupt
            self._shutdown = True
            n = len(self.positions)
            if n == 0:
                print("\n[shutdown] Ctrl+C — no open trades, exiting now.")
            else:
                print(f"\n[shutdown] Ctrl+C — {n} open trade(s) will be held to "
                      f"their exit/settlement; no new trades will open. "
                      f"Press Ctrl+C again to force-quit.")
        try:
            signal.signal(signal.SIGINT, _on_sigint)
        except (ValueError, OSError):
            pass  # not on the main thread (e.g. under some test harnesses)

    def _discovery_loop(self) -> None:
        while True:
            discover_markets(self.cfg.assets, self.feed.spot, self.markets)
            self._prune_expired()
            time.sleep(10)

    def _prune_expired(self) -> None:
        now = time.time()
        for slug in list(self.markets):
            if self.markets[slug].t_end < now - 30 and slug not in self.positions:
                del self.markets[slug]

    # ------------------------------------------------------------------ #
    def _main_loop(self) -> None:
        while True:
            # Graceful shutdown: once flagged (Ctrl+C or an account stop) we open
            # no new trades and just manage the open ones; when the last position
            # settles we save and exit.
            if self._shutdown and not self.positions:
                print("[shutdown] all positions closed — exiting.")
                try:
                    if self.cfg.is_live:
                        self._save_live_account()
                    else:
                        self.ledger.save(self._state_path)
                except Exception as exc:
                    print("[state] save error:", exc)
                return

            feed_ok = (self.feed.last_tick_ts > 0
                       and not self.risk.feed_is_stale(self.feed.last_tick_ts))

            # Account-level (equity) stops. Paper tracks a virtual ledger; live
            # reads the REAL on-chain USDC balance + open position marks.
            eq = None
            if not self._shutdown:
                if not self.cfg.is_live:
                    eq = self.ledger.equity(self.positions.values())
                else:
                    eq = self._live_equity()
                    # Never act on a never-read balance (would look like $0 and
                    # falsely trip the floor). Skip until we get one good read.
                    if self._live_cash is None:
                        eq = None
            if eq is not None and not self._shutdown:
                stop = self.risk.equity_stop(eq)
                if stop:
                    self._shutdown = True
                    is_floor = stop.startswith("hard-floor")
                    if is_floor and self.positions:
                        # Capital preservation: get OUT now, don't wait to settle.
                        print(f"[risk] {stop} at equity ${eq:.2f} — closing all "
                              f"open trades NOW and halting (no new trades).")
                        self._force_close_all(f"hard-floor-exit (${eq:.2f})")
                    else:
                        print(f"[risk] {stop} at equity ${eq:.2f} — stopping. Open "
                              f"trades will settle, then the bot exits.")

            if self.risk.daily_stop_hit() and not self._shutdown:
                print(f"[risk] daily stop hit (pnl {self.risk.day_pnl:.2f}); pausing.")
                time.sleep(30)
                continue

            allow_entries = (feed_ok and not self._shutdown
                             and not self.risk.daily_stop_hit())
            for slug in list(self.markets):
                market = self.markets.get(slug)  # may be pruned by the discovery
                if market is None:               # thread between snapshot and read
                    continue
                refresh_book(market)
                self._manage(slug, market)
                if (allow_entries and slug not in self.positions
                        and time.time() < market.t_end):
                    self._maybe_enter(slug, market)

            self._heartbeat(feed_ok)
            time.sleep(1.0)

    def _live_equity(self) -> float:
        """Live account equity = real USDC balance + marked value of open
        positions. Refreshes the cached balance; on a failed read it keeps the
        last known good value so a transient API error can't trip a stop."""
        bal = self.executor.live_collateral_usd()
        if bal is not None:
            self._live_cash = bal
        cash = self._live_cash if self._live_cash is not None else 0.0
        open_val = sum(p.shares * p.last_mark for p in self.positions.values())
        return cash + open_val

    def _account_equity_cash(self):
        """Return (equity, free_cash) for sizing, unified across modes.

        paper -> virtual ledger. live -> real USDC balance (+ open marks for
        equity). In live, a failed balance read returns (None, None) so the
        caller falls back to a safe flat notional instead of trusting a guess.
        """
        if not self.cfg.is_live:
            return (self.ledger.equity(self.positions.values()), self.ledger.cash)
        eq = self._live_equity()
        if self._live_cash is None:
            return (None, None)
        return (eq, self._live_cash)

    def _force_close_all(self, reason: str) -> None:
        """Immediately flatten every open position (used when a hard stop fires
        and we want OUT now rather than waiting for settlement)."""
        for slug in list(self.positions):
            pos = self.positions.get(slug)
            market = self.markets.get(slug)
            if pos is None or market is None:
                continue
            refresh_book(market)
            mark = market.yes_bid if pos.side == "UP" else market.no_bid
            bids = market.up_bids if pos.side == "UP" else market.no_bids
            self._exit(slug, pos, market, mark, reason, settlement=False, bids=bids)

    def _heartbeat(self, feed_ok: bool) -> None:
        """Every ~30s print account equity + a feed/market status line."""
        now = time.time()
        if now - self._last_report < 30:
            return
        self._last_report = now
        if not self.cfg.is_live:
            self._record_equity()
            print(self.ledger.summary(self.positions.values()))
        else:
            eq, cash = self._account_equity_cash()
            if eq is not None:
                ref = self.risk.starting_equity
                ret = (eq - ref) / ref * 100 if ref else 0.0
                print(f"[account] LIVE equity ${eq:.2f} | USDC ${cash:.2f} | "
                      f"open {len(self.positions)} | start ${ref:.2f} "
                      f"({ret:+.1f}%) | peak ${self.risk.peak_equity:.2f} | "
                      f"day PnL ${self.risk.day_pnl:+.2f}")
            else:
                print("[account] LIVE balance unreadable this cycle "
                      "(using last known value for stops).")
            # Periodically snapshot the live equity chart + persist live_account.json.
            self._record_equity()
        feed_state = "ok" if feed_ok else "STALE/waiting"
        sig = {k: round(v, 4) for k, v in self.feed.vol.snapshot().items()}
        print(f"[status] markets tracked={len(self.markets)} "
              f"open positions={len(self.positions)} feed={feed_state} "
              f"spot={ {k: round(v, 2) for k, v in self.feed.spot.items()} } "
              f"sigma={sig}")

    # ------------------------------------------------------------------ #
    def _entry_cost_estimate(self, market: Market) -> float:
        """Per-share cost an entry would pay right now: half-spread + slippage.

        Used to expose the *net* edge to cost-aware strategies. A hold-to-expiry
        trade pays this once on entry (settlement crosses no book), so we model
        the single entry leg here rather than a full round trip.
        """
        half_spread = max(market.yes_spread / 2.0, self.cost_model.spread_floor)
        impact = price_impact(self.cfg.notional_per_trade, market.liquidity,
                              self.cost_model)
        # Polymarket taker fee per share at the entry price: rate * p * (1-p).
        p = market.yes_price
        fee = self.cost_model.fee_rate * p * (1.0 - p)
        return half_spread + impact + fee

    def _build_signal(self, market: Market):
        spot = self.feed.spot.get(market.asset)
        if spot is None:
            return None
        return compute_signal(
            asset=market.asset,
            spot_now=spot,
            ptb=market.ptb,
            yes_price=market.yes_price,
            no_price=market.no_price,
            time_left=market.t_end - time.time(),
            liquidity=market.liquidity,
            sigma=self.feed.vol.sigma(market.asset),
            cost=self._entry_cost_estimate(market),
        )

    def _maybe_enter(self, slug: str, market: Market) -> None:
        if not self.risk.can_open(slug):
            return
        s = self._build_signal(market)
        if s is None:
            return
        entry = self.strategy.entry(s)
        if entry is None:
            return

        # Size on the NET (cost-adjusted) edge so Kelly stakes don't over-bet an
        # edge that frictions will eat. Fall back to the strategy's edge_estimate
        # when the model edge is thin but a pure-delta rule fired.
        edge = s.net_edge_up if entry.side == "UP" else s.net_edge_no
        edge = max(edge, self.strategy.sizing.edge_estimate)

        # Position sizing — IDENTICAL logic for paper and live; only the source
        # of "equity" and "free cash" differs:
        #   - paper: virtual ledger (cash + marked open positions).
        #   - live : REAL on-chain USDC balance + marked open positions.
        # The equity-tiered ladder risks RISK_PER_TRADE_PCT of equity, clamped to
        # [$1, MAX_NOTIONAL] (bigger wallet -> bigger trade, never past the cap;
        # set the pct to 0 to fall back to the flat NOTIONAL_PER_TRADE). We then
        # spread free cash across the still-open slots so concurrent trades can't
        # overspend the account, and a final affordability guard keeps cash >= 0.
        equity, cash = self._account_equity_cash()
        fixed = self.strategy.sizing.fixed_notional

        if fixed > 0:
            # Fixed-stake strategies (dip_snipe): spend a flat ~$1 per trade,
            # bypassing the equity ladder AND the MIN_TRADE_USD floor so the
            # snipe stays small. Still never stake more free cash than we hold.
            min_trade = max(MIN_ORDER_USD, fixed)
            if cash is not None and cash < min_trade:
                return  # not enough free cash for even one snipe
            notional = fixed
            sizing_min_usd = fixed
        elif equity is None or cash is None:
            # Live balance unreadable: fall back to the flat capped notional and
            # skip the cash-budget math (we can't trust a number we don't have).
            notional = min(self.cfg.notional_per_trade, self.cfg.max_notional)
            sizing_min_usd = self.cfg.min_trade_usd
        else:
            if self.cfg.risk_per_trade_pct > 0:
                notional = tiered_notional(equity, self.cfg.risk_per_trade_pct,
                                           self.cfg.max_notional)
            else:
                notional = min(self.cfg.notional_per_trade, self.cfg.max_notional)

            min_trade = max(MIN_ORDER_USD, self.cfg.min_trade_usd)
            slots = max(1, self.risk.max_concurrent_positions)
            affordable_slots = max(1, int(equity // min_trade))
            slots = min(slots, affordable_slots)
            slots_left = max(1, slots - len(self.positions))
            budget = cash / slots_left
            notional = min(notional, budget)
            if budget < min_trade:
                return  # not enough free cash to place a full minimum trade
            sizing_min_usd = self.cfg.min_trade_usd

        sized = size_order(
            edge=edge,
            price=entry.price,
            kelly_fraction=self.strategy.sizing.kelly_fraction,
            notional=notional,
            small_stake_mode=self.cfg.small_stake_mode,
            min_shares=market.min_size,
            min_usd=sizing_min_usd,
        )
        if sized is None:
            return  # below the market minimum and configured to skip

        # Hard affordability guard: collateral + the fees/slippage the fill will
        # pay must fit inside current free cash, so the account never goes
        # negative. Applies to both modes whenever we have a cash figure.
        if cash is not None:
            est_cost = sized.usd + self._entry_cost_estimate(market) * sized.shares
            if est_cost > cash:
                return

        token_id = market.token_up if entry.token_key == "up" else market.token_dn
        asks = market.up_asks if entry.token_key == "up" else market.no_asks
        pos = self.executor.open(slug=slug, asset=market.asset, side=entry.side,
                                 token_id=token_id, sized=sized,
                                 liquidity=market.liquidity, asks=asks)
        if pos is not None:
            self.positions[slug] = pos
            self.risk.on_open(slug)
            if not self.cfg.is_live:
                self.ledger.on_open(pos.usd)

    def _manage(self, slug: str, market: Market) -> None:
        pos = self.positions.get(slug)
        if pos is None:
            return

        # Settlement: once the window has ended, decide the outcome the way the
        # market actually does — the CLOSE price vs the price-to-beat. We capture
        # the spot at the instant the window closes (the first tick at/after
        # t_end) so the outcome uses the *close* price, not a later one. We also
        # opportunistically check the REAL Polymarket on-chain resolution via the
        # Gamma API and prefer it when it's posted (it's authoritative but, for
        # these 5-min markets, usually lags far beyond a useful wait — so the
        # close-price outcome is what settles in practice).
        if time.time() >= market.t_end:
            st = self._await_resolution.get(slug)
            if st is None:
                st = {"t": time.time(), "close_spot": self.feed.spot.get(market.asset)}
                self._await_resolution[slug] = st

            outcome = fetch_resolution(slug)
            if outcome is not None:
                won = (outcome == pos.side)
                src = "resolved"
            elif time.time() - st["t"] < RESOLUTION_GRACE:
                return  # brief check for a fast on-chain resolution, then settle
            else:
                close_spot = st["close_spot"]
                if close_spot is None:
                    close_spot = self.feed.spot.get(market.asset)
                if close_spot is not None:
                    won = ((close_spot > market.ptb) if pos.side == "UP"
                           else (close_spot < market.ptb))
                else:  # no spot at all — last resort, use the final book mark
                    last = market.yes_price if pos.side == "UP" else market.no_price
                    won = last >= 0.5
                src = "spot-close"
            self._await_resolution.pop(slug, None)
            self._exit(slug, pos, market, 1.0 if won else 0.0,
                       f"{'win' if won else 'loss'}-{src}", settlement=True)
            return

        s = self._build_signal(market)
        if s is None:
            return
        # Mark-to-market on the BID — what you'd actually receive if you sold now.
        mark = market.yes_bid if pos.side == "UP" else market.no_bid
        pnl_pct = pos.mark_pnl_pct(mark)
        reason = self.strategy.should_exit(pnl_pct, pos.peak_pnl_pct, s)
        if reason:
            bids = market.up_bids if pos.side == "UP" else market.no_bids
            self._exit(slug, pos, market, mark, reason, settlement=False, bids=bids)

    def _exit(self, slug: str, pos: Position, market: Market, exit_price: float,
              reason: str, *, settlement: bool, bids=None) -> None:
        res = self.executor.close(pos, exit_price, reason,
                                  liquidity=market.liquidity, settlement=settlement,
                                  bids=bids)
        if not res.closed:
            # LIVE early-exit didn't fill (no bids). Keep the position so it rides
            # to settlement / a later exit instead of being silently dropped.
            return
        self.risk.record_realized(res.realized_usd)
        self.risk.on_close()
        self.positions.pop(slug, None)
        trade = Trade(slug=slug, asset=pos.asset, side=pos.side,
                      shares=pos.shares, entry=pos.entry, exit=res.exit_price,
                      pnl=res.realized_usd, reason=reason,
                      fee=pos.entry_fee + res.fee_usd,
                      slippage=pos.entry_slippage + res.slippage_usd)
        if not self.cfg.is_live:
            self.ledger.on_close(trade, res.proceeds_usd)
            self._append_trade_log(trade)
            self._record_equity()
            print(self.ledger.summary(self.positions.values()))
        else:
            # LIVE: keep cumulative stats + write the trade to live_trades_*.csv and
            # persist live_account.json so live history is saved like paper.
            self._live_realized += res.realized_usd
            self._live_fees += trade.fee
            self._live_slippage += trade.slippage
            if res.realized_usd >= 0:
                self._live_wins += 1
            else:
                self._live_losses += 1
            self._append_trade_log(trade)
            self._record_equity()
            print(f"[pnl] day total: {self.risk.day_pnl:+.2f} USD | "
                  f"live realized ${self._live_realized:+.2f} "
                  f"W/L {self._live_wins}/{self._live_losses}")
