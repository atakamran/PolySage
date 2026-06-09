"""Shared Gaussian signal core.

Every strategy is built on the same handful of numbers derived from the live
state of a 5m market. We compute them once per market per tick and pass the
result (a Signal) into the strategy rule sets.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist

from .config import SIGMA

_PHI = NormalDist().cdf  # standard normal CDF


@dataclass
class Signal:
    asset: str
    oracle_delta: float       # (spot_now - PTB) / PTB  — signed CEX move vs window open
    z: float                  # normalized move
    p_up: float               # Phi(z) — model probability the UP side wins
    p_down: float             # 1 - p_up
    yes_price: float          # current UP (YES) ask
    no_price: float           # current DOWN (NO) ask
    gaussian_edge_up: float   # p_up - yes_price (how underpriced UP is, gross)
    gaussian_edge_no: float   # p_down - no_price
    net_edge_up: float        # gaussian_edge_up - round-trip cost estimate
    net_edge_no: float        # gaussian_edge_no - round-trip cost estimate
    time_left: float          # seconds until window resolution
    liquidity: float          # book depth in USD
    sigma: float              # the per-window sigma actually used for this signal


def taker_fee(price: float) -> float:
    """Polymarket's real per-share taker fee for crypto markets: rate·p·(1-p).

    Crypto `rate = 0.07` (see costs.py / https://docs.polymarket.com/trading/fees).
    Used as an entry-gate proxy by the older strategies; the full fee + spread +
    real-book slippage that paper mode actually charges lives in `costs.py`.
    """
    return 0.07 * price * (1.0 - price)


def compute_signal(
    *,
    asset: str,
    spot_now: float,
    ptb: float,
    yes_price: float,
    no_price: float,
    time_left: float,
    liquidity: float,
    sigma: float | None = None,
    cost: float = 0.0,
) -> Signal:
    """Build the Gaussian signal for one market at the current instant.

    `sigma` overrides the static SIGMA with a live per-asset estimate (see
    `vol.py`); when None the static default is used. `cost` is a per-share
    round-trip cost estimate (fee + spread + slippage) used to expose the *net*
    edge, so cost-aware strategies only fire when the edge survives frictions.
    """
    oracle_delta = (spot_now - ptb) / ptb if ptb else 0.0

    sig = sigma if (sigma and sigma > 0) else SIGMA
    # Guard the sqrt: clamp time_left into the open part of the window.
    t = max(1.0, min(time_left, 300.0))
    denom = sig * math.sqrt(t / 300.0)
    z = oracle_delta / denom if denom else 0.0
    p_up = _PHI(z)
    p_down = 1.0 - p_up

    edge_up = p_up - yes_price
    edge_no = p_down - no_price
    return Signal(
        asset=asset,
        oracle_delta=oracle_delta,
        z=z,
        p_up=p_up,
        p_down=p_down,
        yes_price=yes_price,
        no_price=no_price,
        gaussian_edge_up=edge_up,
        gaussian_edge_no=edge_no,
        net_edge_up=edge_up - cost,
        net_edge_no=edge_no - cost,
        time_left=time_left,
        liquidity=liquidity,
        sigma=sig,
    )
