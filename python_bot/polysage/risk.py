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
from typing import Dict

STALE_FEED_SECS = 15.0


@dataclass
class RiskManager:
    daily_loss_limit: float
    max_concurrent_positions: int
    cooldown_secs: int

    day_pnl: float = 0.0
    open_positions: int = 0
    _cooldowns: Dict[str, float] = field(default_factory=dict)  # slug -> ready_at ts

    def record_realized(self, pnl: float) -> None:
        self.day_pnl += pnl

    def daily_stop_hit(self) -> bool:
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
