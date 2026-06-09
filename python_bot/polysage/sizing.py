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


def tiered_notional(equity: float, pct: float, cap: float) -> float:
    """Equity-tiered ('ladder') per-trade notional.

    Risk `pct` of current equity, then clamp to [MIN_ORDER_USD, cap]. This is
    the scaling rule "bigger wallet -> bigger trade, but never past the cap":
        $15 -> 3% = $0.45 -> floored to $1.00
        $100 -> 3% = $3.00
        $200 -> 3% = $6.00 -> capped to $5.00
    When pct <= 0 the ladder is disabled and the caller's flat notional is used.
    """
    if pct <= 0:
        return cap
    raw = equity * pct
    return max(MIN_ORDER_USD, min(raw, cap))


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
               notional: float, small_stake_mode: str,
               min_shares: float = 0.0) -> Optional[Sized]:
    """Turn an edge + price into a concrete (usd, shares) order, or None to skip.

    `notional` anchors the Kelly bankroll: bankroll = notional / 0.02 so the 2%
    cap lands on `notional` itself.

    `min_shares` is the market's minimum order SIZE in shares (Polymarket's
    `orderMinSize`, e.g. 5 on the 5-min up/down markets). Polymarket rejects any
    order below it ("Invalid order inputs"), so we bump the order up to it — which
    means the real minimum trade on those markets is ~min_shares*price dollars
    (e.g. 5 * $0.50 = $2.50), NOT $1. In "skip" mode we instead return None.

    Returns None when the order can't meet the minimums and mode == "skip".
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

    # Enforce the market's minimum SHARE size (orderMinSize). Bump up to it in
    # floor mode; skip the trade otherwise. This is what was rejecting live $1
    # orders: ~2 shares < the 5-share market minimum.
    if min_shares and shares < min_shares:
        if small_stake_mode == "skip":
            return None
        shares = min_shares
        usd = trunc(shares * price, 2)

    # Final guard: make sure rounding didn't drop us under the $1 minimum.
    if shares * price < MIN_ORDER_USD:
        if small_stake_mode == "skip":
            return None
        floor_shares = max(min_shares, trunc(MIN_ORDER_TARGET / price, 4))
        shares = floor_shares
        usd = trunc(shares * price, 2)

    return Sized(usd=trunc(shares * price, 2), shares=shares, price=price)
