"""Paper-trading account ledger.

Tracks a virtual cash balance (default $100), realized PnL, and equity
(cash + marked value of open positions) so you can watch the paper account
grow or shrink in real time. Live mode does not use this — your real on-chain
balance is the source of truth there.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List


@dataclass
class Trade:
    slug: str
    asset: str
    side: str
    shares: float
    entry: float
    exit: float
    pnl: float
    reason: str
    fee: float = 0.0          # total explicit fee paid on this round trip
    slippage: float = 0.0     # total spread+impact cost on this round trip


@dataclass
class Ledger:
    starting_cash: float
    cash: float = 0.0
    realized_pnl: float = 0.0
    wins: int = 0
    losses: int = 0
    total_fees: float = 0.0
    total_slippage: float = 0.0
    trades: List[Trade] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.cash = self.starting_cash

    # --- cash flows -------------------------------------------------------
    def on_open(self, cost_usd: float) -> None:
        self.cash -= cost_usd

    def on_close(self, trade: Trade, proceeds_usd: float) -> None:
        self.cash += proceeds_usd
        self.realized_pnl += trade.pnl
        self.total_fees += trade.fee
        self.total_slippage += trade.slippage
        self.trades.append(trade)
        if trade.pnl >= 0:
            self.wins += 1
        else:
            self.losses += 1

    # --- reporting --------------------------------------------------------
    def open_value(self, positions) -> float:
        """Marked value of currently open positions (shares * current mark)."""
        return sum(p.shares * p.last_mark for p in positions)

    def equity(self, positions) -> float:
        return self.cash + self.open_value(positions)

    @property
    def total(self) -> int:
        return self.wins + self.losses

    @property
    def win_rate(self) -> float:
        return (self.wins / self.total) if self.total else 0.0

    # --- persistence ------------------------------------------------------
    # We persist the REALIZED state only (cash derived as starting + realized),
    # so reloading is independent of any positions that were open at shutdown
    # (those are simply dropped — fine for paper).
    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({
                "starting_cash": self.starting_cash,
                "realized_pnl": round(self.realized_pnl, 4),
                "wins": self.wins,
                "losses": self.losses,
                "total_fees": round(self.total_fees, 4),
                "total_slippage": round(self.total_slippage, 4),
                "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }, f, indent=2)
        os.replace(tmp, path)  # atomic — never leaves a half-written file

    @classmethod
    def load(cls, path: str, fallback_starting: float) -> "Ledger":
        """Continue a saved account if present, else start fresh."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            led = cls(starting_cash=float(d["starting_cash"]))
            led.realized_pnl = float(d.get("realized_pnl", 0.0))
            led.wins = int(d.get("wins", 0))
            led.losses = int(d.get("losses", 0))
            led.total_fees = float(d.get("total_fees", 0.0))
            led.total_slippage = float(d.get("total_slippage", 0.0))
            led.cash = led.starting_cash + led.realized_pnl
            return led
        except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError):
            return cls(starting_cash=fallback_starting)

    def summary(self, positions) -> str:
        eq = self.equity(positions)
        ret = (eq - self.starting_cash) / self.starting_cash * 100 if self.starting_cash else 0.0
        costs = self.total_fees + self.total_slippage
        return (f"[account] equity ${eq:.2f} | cash ${self.cash:.2f} | "
                f"open {len(list(positions))} | realized ${self.realized_pnl:+.2f} "
                f"({ret:+.1f}%) | W/L {self.wins}/{self.losses} "
                f"(WR {self.win_rate * 100:.0f}%) | costs ${costs:.2f}")
