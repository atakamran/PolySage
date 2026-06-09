"""Simulation mode — watch the $100 paper bot work without any live feed.

This drives the EXACT same production code paths used in real trading:
    compute_signal()  ->  strategy.entry()/should_exit()  ->  size_order()
    ->  Ledger ($100 bankroll, equity, W/L)

...but instead of Binance + Polymarket it generates realistic synthetic
5-minute windows:

  * A "true" spot price does a random walk from the window's price-to-beat (PTB).
  * The Polymarket book price LAGS that move (the oracle-latency edge): early in
    the window the book under-reacts, so the Gaussian model sees a real edge;
    late in the window the book converges to fair value.
  * At resolution the Up side wins iff final spot > PTB. Positions still open at
    the end settle at $1.00 (won) or $0.00 (lost); managed strategies exit
    earlier at the marked book price.

It is a teaching/visualisation tool — NOT a backtest of real history and NOT a
promise of live performance. Use it to see how a strategy behaves on the $100
bankroll, then validate on real data (`run.py watch` / paper `trade`) from a
location where Binance is reachable.
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

from .config import Config
from .costs import CostModel, buy_fill, price_impact, sell_fill, settle_fill
from .executor import Position
from .ledger import Ledger, Trade
from .signals import compute_signal
from .risk import RiskManager
from .sizing import size_order, tiered_notional
from .strategies import get_strategy

# Rough starting prices just to make the logs look real; only % moves matter.
_BASE_PRICE = {"btc": 68000.0, "eth": 3500.0, "sol": 165.0,
               "xrp": 0.62, "doge": 0.16, "bnb": 600.0}
# Per-second volatility of the synthetic spot (fraction). Tuned so a window
# produces a healthy mix of winners, losers and no-trades, and a realistic
# win rate in the ~55-62% band the public research reports (rather than an
# over-optimistic number). _REVERT pulls spot back toward PTB (mean reversion,
# so a move is NOT a near-guaranteed win); _ORACLE_NOISE perturbs the final
# settlement so the oracle close can disagree with the spot at entry.
_STEP_VOL = 0.00055
_REVERT = 0.010
_ORACLE_NOISE = 0.0008
# Real Polymarket minimum order size on the 5-min up/down markets (orderMinSize).
# Mirrors the live constraint so paper can't pretend sub-5-share trades exist.
_MIN_ORDER_SHARES = 5.0


@dataclass
class _Window:
    asset: str
    slug: str
    ptb: float
    spot: float
    t_end: float
    yes: float
    no: float
    liquidity: float
    pos: Position | None = None


class Simulator:
    def __init__(self, cfg: Config, windows: int = 120, seed: int | None = None,
                 speed: float = 30.0):
        self.cfg = cfg
        self.strategy = get_strategy(cfg.strategy)
        self.ledger = Ledger(starting_cash=cfg.paper_bankroll)
        self.windows = windows
        self.speed = speed  # simulated seconds per real second
        self.rng = random.Random(seed)
        # Same cost model the real paper path uses, so sim PnL is also realistic.
        self.cost = CostModel.from_env()
        self.half_spread = max(self.cost.spread_floor, 0.004)
        # Same account-level stops as the live/paper bot, so the sim validates
        # the ladder + profit-target / trailing / hard-floor rules end to end.
        self.risk = RiskManager(
            daily_loss_limit=cfg.daily_loss_limit,
            max_concurrent_positions=cfg.max_concurrent_positions,
            cooldown_secs=0,
            starting_equity=cfg.paper_bankroll,
            profit_target=cfg.profit_target,
            trailing_arm_pct=cfg.trailing_arm_pct,
            trailing_giveback_pct=cfg.trailing_giveback_pct,
            hard_floor=cfg.hard_floor,
        )
        self._stopped: str | None = None

    # ------------------------------------------------------------------ #
    def run(self) -> None:
        print("=" * 68)
        print(" PolySage SIMULATION  (synthetic markets - not live data)")
        print(f" strategy={self.strategy.name}  bankroll=${self.cfg.paper_bankroll:.2f}"
              f"  windows={self.windows}")
        print("=" * 68)

        for i in range(1, self.windows + 1):
            # Account-level stops: once tripped, stop opening trades and end.
            stop = self.risk.equity_stop(self.ledger.equity([]))
            if stop:
                self._stopped = stop
                print(f"\n[risk] {stop} at equity ${self.ledger.equity([]):.2f} "
                      f"— stopping the run.")
                break
            self._run_window(i)
            if i % 10 == 0:
                eq = self.ledger.equity([])
                print(f"--- after {i} windows: equity ${eq:.2f} "
                      f"({(eq / self.cfg.paper_bankroll - 1) * 100:+.1f}%)  "
                      f"W/L {self.ledger.wins}/{self.ledger.losses}")

        self._final_report()

    # ------------------------------------------------------------------ #
    def _run_window(self, idx: int) -> None:
        asset = self.rng.choice(self.cfg.assets)
        base = _BASE_PRICE.get(asset, 100.0)
        ptb = base * (1 + self.rng.uniform(-0.05, 0.05))
        # Bias the drift so some windows trend (creating a real, tradeable edge)
        # and some chop. drift is per-second.
        drift = self.rng.gauss(0, 1) * _STEP_VOL * 0.35
        w = _Window(asset=asset, slug=f"{asset}-updown-5m-sim{idx}", ptb=ptb,
                    spot=ptb, t_end=300.0, yes=0.5, no=0.5,
                    liquidity=self.rng.uniform(150, 1200))

        # Step the window second-by-second (simulated time).
        t = 0
        sleep_per_step = 1.0 / self.speed
        while t < 300:
            t += 1
            time_left = 300 - t
            # True spot: random walk + mild drift + mean reversion toward PTB.
            shock = self.rng.gauss(0, 1) * _STEP_VOL
            revert = -_REVERT * math.log(w.spot / ptb)
            w.spot *= math.exp(drift + shock + revert)

            # Fair value from the Gaussian model at the CURRENT spot.
            s_fair = compute_signal(
                asset=asset, spot_now=w.spot, ptb=ptb, yes_price=w.yes,
                no_price=w.no, time_left=time_left, liquidity=w.liquidity,
            )
            # Book LAGS fair value: convergence speed grows as the window ages,
            # so early entries have edge and the book reprices over time.
            lag = min(1.0, 0.15 + (t / 300.0) * 0.9)
            target_yes = 0.5 + lag * (s_fair.p_up - 0.5)
            noise = self.rng.gauss(0, 0.004)
            w.yes = min(0.99, max(0.01, target_yes + noise))
            w.no = round(1.0 - w.yes, 4)

            # The signal the bot actually sees. Treat w.yes as the mid and quote
            # an ask (what you BUY at) plus a per-share cost so the cost-aware
            # strategies see a realistic NET edge — just like the live path.
            up_ask = min(0.999, w.yes + self.half_spread)
            dn_ask = min(0.999, (1.0 - w.yes) + self.half_spread)
            # Polymarket taker fee per share at the entry price: rate * p * (1-p).
            fee_ps = self.cost.fee_rate * up_ask * (1.0 - up_ask)
            cost = (self.half_spread
                    + price_impact(self.cfg.notional_per_trade, w.liquidity, self.cost)
                    + fee_ps)
            s = compute_signal(
                asset=asset, spot_now=w.spot, ptb=ptb, yes_price=up_ask,
                no_price=dn_ask, time_left=time_left, liquidity=w.liquidity,
                cost=cost,
            )

            if w.pos is None:
                self._try_enter(w, s)
            else:
                self._manage(w, s)

            if self.speed < 1000:
                time.sleep(sleep_per_step)

        # Resolution: settle any position still open at $1 / $0. The oracle
        # close is the spot plus independent noise, so it can disagree with a
        # razor-thin spot move (this is what makes coin-flip entries lose).
        if w.pos is not None:
            oracle_close = w.spot * math.exp(self.rng.gauss(0, _ORACLE_NOISE))
            won = (oracle_close > ptb) if w.pos.side == "UP" else (oracle_close < ptb)
            self._close(w, 1.0 if won else 0.0,
                        "resolved-win" if won else "resolved-loss", settlement=True)

    # ------------------------------------------------------------------ #
    def _try_enter(self, w: _Window, s) -> None:
        entry = self.strategy.entry(s)
        if entry is None:
            return
        edge = s.net_edge_up if entry.side == "UP" else s.net_edge_no
        edge = max(edge, self.strategy.sizing.edge_estimate)
        # Equity-tiered ladder (same rule as the live/paper bot): risk a % of
        # current equity, clamped to [$1, MAX_NOTIONAL]. 0 falls back to flat.
        if self.cfg.risk_per_trade_pct > 0:
            notional = tiered_notional(self.ledger.equity([]),
                                       self.cfg.risk_per_trade_pct,
                                       self.cfg.max_notional)
        else:
            notional = min(self.cfg.notional_per_trade, self.cfg.max_notional)
        sized = size_order(edge=edge, price=entry.price,
                           kelly_fraction=self.strategy.sizing.kelly_fraction,
                           notional=notional,
                           small_stake_mode=self.cfg.small_stake_mode,
                           min_shares=_MIN_ORDER_SHARES,
                           min_usd=self.cfg.min_trade_usd)
        if sized is None:
            return
        # Marketable BUY: cross to the ask (entry.price) and pay slippage.
        fill = buy_fill(quoted_ask=sized.price, shares=sized.shares,
                        liquidity=w.liquidity, model=self.cost)
        usd = fill.notional + fill.fee_usd
        if usd > self.ledger.cash:
            return
        token = w.slug + ("-up" if entry.token_key == "up" else "-dn")
        w.pos = Position(slug=w.slug, asset=w.asset, side=entry.side,
                         token_id=token, entry=fill.price, shares=fill.shares,
                         usd=usd, quoted_entry=sized.price,
                         entry_fee=fill.fee_usd, entry_slippage=fill.slippage_usd)
        self.ledger.on_open(usd)
        print(f"  ENTER {entry.side:4} {w.asset:>4} @ {fill.price:.3f} "
              f"({fill.shares:.2f}sh ${usd:.2f})  "
              f"delta={s.oracle_delta * 100:+.2f}% Pup={s.p_up:.2f} t={s.time_left:.0f}s")

    def _manage(self, w: _Window, s) -> None:
        pos = w.pos
        # Mark on the BID (what you'd receive if you sold now).
        bid = max(0.001, (w.yes if pos.side == "UP" else 1.0 - w.yes) - self.half_spread)
        pnl_pct = pos.mark_pnl_pct(bid)
        reason = self.strategy.should_exit(pnl_pct, pos.peak_pnl_pct, s)
        if reason:
            self._close(w, bid, reason, settlement=False)

    def _close(self, w: _Window, exit_price: float, reason: str, *,
               settlement: bool) -> None:
        pos = w.pos
        if settlement:
            fill = settle_fill(shares=pos.shares, won=exit_price >= 0.5, model=self.cost)
        else:
            fill = sell_fill(quoted_bid=exit_price, shares=pos.shares,
                             liquidity=w.liquidity, model=self.cost)
        proceeds = fill.notional - fill.fee_usd
        pnl = proceeds - pos.usd
        self.ledger.on_close(
            Trade(slug=pos.slug, asset=pos.asset, side=pos.side, shares=pos.shares,
                  entry=pos.entry, exit=fill.price, pnl=pnl, reason=reason,
                  fee=pos.entry_fee + fill.fee_usd,
                  slippage=pos.entry_slippage + fill.slippage_usd),
            proceeds,
        )
        tag = "WIN " if pnl >= 0 else "LOSS"
        print(f"    EXIT {pos.side:4} {pos.asset:>4} @ {fill.price:.3f}  "
              f"{tag} {pnl:+.2f}  ({reason})  -> equity ${self.ledger.equity([]):.2f}")
        w.pos = None

    # ------------------------------------------------------------------ #
    def _final_report(self) -> None:
        L = self.ledger
        eq = L.equity([])
        ret = (eq / L.starting_cash - 1) * 100
        print("\n" + "=" * 68)
        print(" SIMULATION COMPLETE")
        print("=" * 68)
        print(f" starting bankroll : ${L.starting_cash:.2f}")
        print(f" ending equity     : ${eq:.2f}  ({ret:+.1f}%)")
        print(f" realized PnL      : ${L.realized_pnl:+.2f}")
        print(f" costs paid        : ${L.total_fees + L.total_slippage:.2f} "
              f"(fees ${L.total_fees:.2f} + slippage/spread ${L.total_slippage:.2f})")
        print(f" trades            : {L.total}  (W {L.wins} / L {L.losses})")
        print(f" win rate          : {L.win_rate * 100:.1f}%")
        if self._stopped:
            print(f" stopped by        : {self._stopped}")
        if L.trades:
            best = max(L.trades, key=lambda t: t.pnl)
            worst = min(L.trades, key=lambda t: t.pnl)
            print(f" best trade        : {best.asset} {best.side} {best.pnl:+.2f} ({best.reason})")
            print(f" worst trade       : {worst.asset} {worst.side} {worst.pnl:+.2f} ({worst.reason})")
        print("=" * 68)
        print(" NOTE: synthetic data. Not a backtest, not a live-performance"
              " promise.\n Validate on real data before trusting any number.")
