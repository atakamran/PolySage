"""The orchestrating bot loop.

Wires feeds -> signal core -> active strategy -> sizing/risk -> executor, and
manages open positions until they exit. Runs identically in paper and live; the
only difference is the executor and whether a live ClobClient was built.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Dict

from .chart import render_equity_html
from .config import Config
from .executor import Executor, Position
from .feeds import BinanceFeed, Market, discover_markets, refresh_book
from .ledger import Ledger, Trade
from .risk import RiskManager
from .signals import compute_signal
from .sizing import size_order
from .strategies import get_strategy


class Bot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.strategy = get_strategy(cfg.strategy)
        self.feed = BinanceFeed(cfg.assets)
        self.markets: Dict[str, Market] = {}
        self.positions: Dict[str, Position] = {}
        self._data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
        self._state_path = os.path.join(self._data_dir, "paper_account.json")
        # Continue the saved paper account across runs (reset via `run.py reset`).
        self.ledger = (Ledger.load(self._state_path, cfg.paper_bankroll)
                       if not cfg.is_live else Ledger(starting_cash=cfg.paper_bankroll))
        self._last_report = 0.0
        self._equity_points: list = []
        self._trade_log = None
        self._equity_chart = None
        if not cfg.is_live:
            self._trade_log = self._init_trade_log()
            self._equity_chart = self._trade_log.replace(
                "paper_trades_", "equity_").replace(".csv", ".html")
        self.risk = RiskManager(
            daily_loss_limit=cfg.daily_loss_limit,
            max_concurrent_positions=min(cfg.max_concurrent_positions,
                                         self.strategy.risk.max_positions),
            cooldown_secs=self.strategy.risk.cooldown_secs,
        )

        client = None
        if cfg.is_live:
            from .auth import build_live_client
            client = build_live_client(cfg)
        self.executor = Executor(cfg.mode, client)

    def _init_trade_log(self) -> str:
        data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
        os.makedirs(data_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = os.path.join(data_dir, f"paper_trades_{stamp}.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("utc_time,slug,asset,side,shares,entry,exit,pnl_usd,"
                    "reason,equity,cash,realized_pnl,wins,losses\n")
        print(f"[log] paper trades -> {path}")
        return path

    def _append_trade_log(self, trade: Trade) -> None:
        if not self._trade_log:
            return
        eq = self.ledger.equity(self.positions.values())
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(self._trade_log, "a", encoding="utf-8") as f:
            f.write(f"{ts},{trade.slug},{trade.asset},{trade.side},{trade.shares},"
                    f"{trade.entry:.4f},{trade.exit:.4f},{trade.pnl:.2f},"
                    f"{trade.reason},{eq:.2f},{self.ledger.cash:.2f},"
                    f"{self.ledger.realized_pnl:.2f},{self.ledger.wins},"
                    f"{self.ledger.losses}\n")

    def _record_equity(self) -> None:
        """Snapshot current equity and refresh the live HTML chart."""
        if self.cfg.is_live or not self._equity_chart:
            return
        eq = self.ledger.equity(self.positions.values())
        self._equity_points.append((time.time(), eq))
        try:
            self.ledger.save(self._state_path)
        except Exception as exc:
            print("[state] save error:", exc)
        try:
            render_equity_html(self._equity_points, self._equity_chart,
                               starting=self.ledger.starting_cash,
                               strategy=self.strategy.name)
        except Exception as exc:
            print("[chart] render error:", exc)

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
            if self._equity_chart:
                print(f" live equity chart: {self._equity_chart}")
        print("=" * 64)

        self._record_equity()
        self.feed.start()
        threading.Thread(target=self._discovery_loop, daemon=True).start()
        time.sleep(3)  # let the first spot ticks + discovery land
        self._main_loop()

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
            feed_ok = (self.feed.last_tick_ts > 0
                       and not self.risk.feed_is_stale(self.feed.last_tick_ts))
            if self.risk.daily_stop_hit():
                print(f"[risk] daily stop hit (pnl {self.risk.day_pnl:.2f}); pausing.")
                time.sleep(30)
                continue

            for slug in list(self.markets):
                market = self.markets.get(slug)  # may be pruned by the discovery
                if market is None:               # thread between snapshot and read
                    continue
                refresh_book(market)
                self._manage(slug, market)
                if (feed_ok and slug not in self.positions
                        and time.time() < market.t_end):
                    self._maybe_enter(slug, market)

            self._heartbeat(feed_ok)
            time.sleep(1.0)

    def _heartbeat(self, feed_ok: bool) -> None:
        """Every ~30s print account equity + a feed/market status line."""
        now = time.time()
        if now - self._last_report < 30:
            return
        self._last_report = now
        if not self.cfg.is_live:
            self._record_equity()
            print(self.ledger.summary(self.positions.values()))
        feed_state = "ok" if feed_ok else "STALE/waiting"
        print(f"[status] markets tracked={len(self.markets)} "
              f"open positions={len(self.positions)} feed={feed_state} "
              f"spot={ {k: round(v, 2) for k, v in self.feed.spot.items()} }")

    # ------------------------------------------------------------------ #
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

        edge = s.gaussian_edge_up if entry.side == "UP" else s.gaussian_edge_no
        # Fall back to the strategy's edge_estimate when the model edge is thin
        # but a pure-delta rule fired (e.g. oracle_lag "strong").
        edge = max(edge, self.strategy.sizing.edge_estimate)

        sized = size_order(
            edge=edge,
            price=entry.price,
            kelly_fraction=self.strategy.sizing.kelly_fraction,
            notional=self.cfg.notional_per_trade,
            small_stake_mode=self.cfg.small_stake_mode,
        )
        if sized is None:
            return  # below $1 minimum and configured to skip

        token_id = market.token_up if entry.token_key == "up" else market.token_dn
        pos = self.executor.open(slug=slug, asset=market.asset, side=entry.side,
                                 token_id=token_id, sized=sized)
        if pos is not None:
            self.positions[slug] = pos
            self.risk.on_open(slug)
            if not self.cfg.is_live:
                self.ledger.on_open(pos.usd)

    def _manage(self, slug: str, market: Market) -> None:
        pos = self.positions.get(slug)
        if pos is None:
            return

        # Settlement: once the window has resolved, close at $1.00 (won) or
        # $0.00 (lost) based on the actual outcome (final spot vs PTB), rather
        # than a stale book mark. This is what makes paper PnL accurate.
        if time.time() >= market.t_end:
            spot = self.feed.spot.get(market.asset)
            if spot is not None:
                won = (spot > market.ptb) if pos.side == "UP" else (spot < market.ptb)
            else:  # no fresh spot — fall back to the last book mark
                last = market.yes_price if pos.side == "UP" else market.no_price
                won = last >= 0.5
            self._exit(slug, pos, 1.0 if won else 0.0,
                       "resolved-win" if won else "resolved-loss")
            return

        s = self._build_signal(market)
        if s is None:
            return
        mark = market.yes_price if pos.side == "UP" else market.no_price
        pnl_pct = pos.mark_pnl_pct(mark)
        reason = self.strategy.should_exit(pnl_pct, pos.peak_pnl_pct, s)
        if reason:
            self._exit(slug, pos, mark, reason)

    def _exit(self, slug: str, pos: Position, exit_price: float, reason: str) -> None:
        realized = self.executor.close(pos, exit_price, reason)
        self.risk.record_realized(realized)
        self.risk.on_close()
        self.positions.pop(slug, None)
        if not self.cfg.is_live:
            trade = Trade(slug=slug, asset=pos.asset, side=pos.side,
                          shares=pos.shares, entry=pos.entry, exit=exit_price,
                          pnl=realized, reason=reason)
            self.ledger.on_close(trade, pos.shares * exit_price)
            self._append_trade_log(trade)
            self._record_equity()
            print(self.ledger.summary(self.positions.values()))
        else:
            print(f"[pnl] day total: {self.risk.day_pnl:+.2f} USD")
