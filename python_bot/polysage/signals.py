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
    gaussian_edge_up: float   # p_up - yes_price (how underpriced UP is)
    gaussian_edge_no: float   # p_down - no_price
    time_left: float          # seconds until window resolution
    liquidity: float          # book depth in USD


def taker_fee(price: float) -> float:
    """Polymarket's p(1-p) taker fee model (2%)."""
    return 0.02 * price * (1.0 - price)


def compute_signal(
    *,
    asset: str,
    spot_now: float,
    ptb: float,
    yes_price: float,
    no_price: float,
    time_left: float,
    liquidity: float,
) -> Signal:
    """Build the Gaussian signal for one market at the current instant."""
    oracle_delta = (spot_now - ptb) / ptb if ptb else 0.0

    # Guard the sqrt: clamp time_left into the open part of the window.
    t = max(1.0, min(time_left, 300.0))
    denom = SIGMA * math.sqrt(t / 300.0)
    z = oracle_delta / denom if denom else 0.0
    p_up = _PHI(z)
    p_down = 1.0 - p_up

    return Signal(
        asset=asset,
        oracle_delta=oracle_delta,
        z=z,
        p_up=p_up,
        p_down=p_down,
        yes_price=yes_price,
        no_price=no_price,
        gaussian_edge_up=p_up - yes_price,
        gaussian_edge_no=p_down - no_price,
        time_left=time_left,
        liquidity=liquidity,
    )
