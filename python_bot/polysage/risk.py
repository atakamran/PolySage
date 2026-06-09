"""Global risk gates that sit on top of whatever strategy is active.

Responsibilities:
  - track realized daily PnL and halt new entries at the daily loss limit,
  - cap concurrent open positions,
  - enforce a per-(strategy, market) cooldown after a trade,
  - pause new entries when the price feed goes stale (no Binance tick > 15s),
    while still allowing open positions to be managed.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, Optional

STALE_FEED_SECS = 15.0


@dataclass
class RiskManager:
    daily_loss_limit: float
    max_concurrent_positions: int
    cooldown_secs: int

    # Account-level (equity) stops. Defaults keep them disabled.
    starting_equity: float = 0.0
    profit_target: float = 0.0          # 0 = off
    trailing_arm_pct: float = 0.50      # arm trailing stop after +50%
    trailing_giveback_pct: float = 0.0  # 0 = off
    hard_floor: float = 0.0             # 0 = off

    day_pnl: float = 0.0
    open_positions: int = 0
    peak_equity: float = 0.0
    trailing_armed: bool = False
    _cooldowns: Dict[str, float] = field(default_factory=dict)  # slug -> ready_at ts

    def __post_init__(self) -> None:
        self.peak_equity = self.starting_equity

    def equity_stop(self, equity: float) -> Optional[str]:
        """Return a stop reason if any account-level limit is breached, else None.

        Checked every loop on live equity (cash + marked open positions). Order:
        profit target (win) -> hard floor (ruin) -> trailing give-back (protect a
        run). The trailing stop only arms after equity is +arm_pct above the
        session start, so a small early dip never triggers it ("don't trip the
        first time"); once armed, the peak only ratchets up.
        """
        if equity > self.peak_equity:
            self.peak_equity = equity
        if (not self.trailing_armed and self.starting_equity > 0
                and equity >= self.starting_equity * (1.0 + self.trailing_arm_pct)):
            self.trailing_armed = True

        if self.profit_target > 0 and equity >= self.profit_target:
            return f"profit-target ${self.profit_target:.2f} reached"
        if self.hard_floor > 0 and equity <= self.hard_floor:
            return f"hard-floor ${self.hard_floor:.2f} hit"
        if (self.trailing_armed and self.trailing_giveback_pct > 0
                and equity <= self.peak_equity * (1.0 - self.trailing_giveback_pct)):
            return (f"trailing-stop: gave back {self.trailing_giveback_pct * 100:.0f}% "
                    f"from peak ${self.peak_equity:.2f}")
        return None

    def record_realized(self, pnl: float) -> None:
        self.day_pnl += pnl

    def daily_stop_hit(self) -> bool:
        # A non-negative limit (e.g. 0) disables the daily stop entirely.
        if self.daily_loss_limit >= 0:
            return False
        return self.day_pnl <= self.daily_loss_limit

    def feed_is_stale(self, last_tick_ts: float) -> bool:
        return (time.time() - last_tick_ts) > STALE_FEED_SECS

    def can_open(self, slug: str) -> bool:
        if self.daily_stop_hit():
            return False
        if self.open_positions >= self.max_concurrent_positions:
            return False
        ready_at = self._cooldowns.get(slug, 0.0)
        return time.time() >= ready_at

    def on_open(self, slug: str) -> None:
        self.open_positions += 1
        self._cooldowns[slug] = time.time() + self.cooldown_secs

    def on_close(self) -> None:
        self.open_positions = max(0, self.open_positions - 1)
