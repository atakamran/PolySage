"""Order execution — paper (simulated) and live (real CLOB FAK) paths.

Both modes share the exact same signal/sizing path; only the fill differs:
  - paper: assume the FAK fills at the quoted ask (optimistic) and book a
    simulated position + PnL ledger entry.
  - live : sign and POST a Fill-And-Kill order via py-clob-client, applying the
    2dp collateral / 4dp share truncation and the $1 minimum.

The live path is intentionally conservative and clearly marks the places that a
production deployment MUST harden (fill reconciliation, opposing-side exit,
auto-redeem). Validate in paper first.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from .sizing import Sized


@dataclass
class Position:
    slug: str
    asset: str
    side: str          # "UP" / "DOWN"
    token_id: str
    entry: float       # entry price per share
    shares: float
    usd: float         # collateral spent
    opened_at: float = field(default_factory=time.time)
    peak_pnl_pct: float = 0.0
    last_mark: float = 0.0  # latest mark price, for live equity tracking

    def __post_init__(self) -> None:
        if not self.last_mark:
            self.last_mark = self.entry

    def mark_pnl_pct(self, mark_price: float) -> float:
        """Mark-to-market PnL as a fraction of entry price; updates the peak."""
        self.last_mark = mark_price
        pnl_pct = (mark_price - self.entry) / self.entry if self.entry else 0.0
        self.peak_pnl_pct = max(self.peak_pnl_pct, pnl_pct)
        return pnl_pct

    def realized_usd(self, exit_price: float) -> float:
        return (exit_price - self.entry) * self.shares


class Executor:
    def __init__(self, mode: str, client=None):
        self.mode = mode
        self.client = client  # ClobClient in live mode, else None

    # ------------------------------------------------------------------ #
    def open(self, *, slug: str, asset: str, side: str, token_id: str,
             sized: Sized) -> Optional[Position]:
        if self.mode == "paper":
            print(f"[PAPER] BUY {side} {slug}  {sized.shares}@{sized.price:.3f} "
                  f"(${sized.usd:.2f})")
            return Position(slug=slug, asset=asset, side=side, token_id=token_id,
                            entry=sized.price, shares=sized.shares, usd=sized.usd)
        return self._open_live(slug, asset, side, token_id, sized)

    def close(self, pos: Position, exit_price: float, reason: str) -> float:
        realized = pos.realized_usd(exit_price)
        tag = "PAPER" if self.mode == "paper" else "LIVE"
        print(f"[{tag}] EXIT {pos.side} {pos.slug} @ {exit_price:.3f} "
              f"-> {realized:+.2f} USD  ({reason})")
        if self.mode == "live":
            self._close_live(pos, exit_price)
        return realized

    # ------------------------------------------------------------------ #
    # LIVE paths
    # ------------------------------------------------------------------ #
    def _open_live(self, slug, asset, side, token_id, sized) -> Optional[Position]:
        from py_clob_client.clob_types import OrderArgs, OrderType
        from py_clob_client.order_builder.constants import BUY

        # Cross the spread slightly to make the FAK marketable (cap at 0.99).
        limit_price = round(min(sized.price + 0.01, 0.99), 2)
        args = OrderArgs(token_id=token_id, price=limit_price,
                         size=sized.shares, side=BUY)
        try:
            signed = self.client.create_order(args)
            resp = self.client.post_order(signed, OrderType.FAK)
        except Exception as exc:
            print(f"[LIVE] order REJECTED for {slug}:", exc)
            return None

        print(f"[LIVE] BUY {side} {slug}: {resp}")
        # PRODUCTION TODO: reconcile the actual filled size from `resp` / the
        # on-chain token balance (FAK can partial/over-fill) before trusting
        # sized.shares here.
        return Position(slug=slug, asset=asset, side=side, token_id=token_id,
                        entry=sized.price, shares=sized.shares, usd=sized.usd)

    def _close_live(self, pos: Position, exit_price: float) -> None:
        from py_clob_client.clob_types import OrderArgs, OrderType
        from py_clob_client.order_builder.constants import SELL
        from .sizing import trunc

        # Post the opposing-side FAK to flatten. Truncate shares to 4dp.
        shares = trunc(pos.shares, 4)
        limit_price = round(max(exit_price - 0.01, 0.01), 2)
        args = OrderArgs(token_id=pos.token_id, price=limit_price,
                         size=shares, side=SELL)
        try:
            signed = self.client.create_order(args)
            resp = self.client.post_order(signed, OrderType.FAK)
            print(f"[LIVE] SELL {pos.slug}: {resp}")
        except Exception as exc:
            print(f"[LIVE] exit order failed for {pos.slug}:", exc)
        # PRODUCTION TODO: if the position is held to resolution instead of sold,
        # auto-redeem the winning tokens via the gasless relayer after settlement.
