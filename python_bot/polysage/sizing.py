"""Quarter-Kelly position sizing with the Polymarket $1 minimum-order rule.

Polymarket requires every order to be >= $1.00 and truncates collateral to 2dp
and shares to 4dp. We target ~$1.03 so the truncation can't shave a sized order
back under the minimum.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

# Polymarket order constraints.
MIN_ORDER_USD = 1.00
MIN_ORDER_TARGET = 1.03  # aim slightly above so truncation stays >= $1.00


def trunc(value: float, decimals: int) -> float:
    """Truncate (never round up) — Polymarket rejects over-precise amounts."""
    factor = 10 ** decimals
    return math.floor(value * factor) / factor


@dataclass
class Sized:
    usd: float       # collateral spent (2dp)
    shares: float    # shares bought (4dp)
    price: float     # the per-share price we sized at


def quarter_kelly_usd(*, edge: float, price: float, kelly_fraction: float,
                      bankroll: float) -> float:
    """Fractional-Kelly stake in USD, hard-capped at 2% of bankroll."""
    f = edge / max(1e-6, 1.0 - price)
    stake = kelly_fraction * f * bankroll
    return max(0.0, min(stake, 0.02 * bankroll))


def size_order(*, edge: float, price: float, kelly_fraction: float,
               notional: float, small_stake_mode: str) -> Optional[Sized]:
    """Turn an edge + price into a concrete (usd, shares) order, or None to skip.

    `notional` anchors the Kelly bankroll: bankroll = notional / 0.02 so the 2%
    cap lands on `notional` itself. Returns None when the sized stake is below
    the $1 minimum and small_stake_mode == "skip".
    """
    bankroll = notional / 0.02
    usd = quarter_kelly_usd(edge=edge, price=price,
                            kelly_fraction=kelly_fraction, bankroll=bankroll)

    if usd < MIN_ORDER_USD:
        if small_stake_mode == "skip":
            return None
        usd = MIN_ORDER_TARGET  # "floor" — accept the overbet up to ~$1.03

    # BUY: collateral = trunc(usd, 2); shares = trunc(collateral / price, 4).
    usd = trunc(usd, 2)
    shares = trunc(usd / price, 4)

    # Final guard: make sure rounding didn't drop us under the minimum.
    if shares * price < MIN_ORDER_USD:
        if small_stake_mode == "skip":
            return None
        shares = trunc(MIN_ORDER_TARGET / price, 4)
        usd = trunc(shares * price, 2)

    return Sized(usd=trunc(shares * price, 2), shares=shares, price=price)
