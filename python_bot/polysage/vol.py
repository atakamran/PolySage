"""Per-asset realized-volatility estimation for the fair-value model.

The Gaussian fair-value core needs one number: SIGMA, the standard deviation of
an asset's *fractional* price move over a full 5-minute (300s) window. The old
code hard-coded a single SIGMA=0.0028 for every asset — but BTC, ETH, SOL and
XRP have very different volatilities, and even one asset's vol changes hour to
hour. A fixed constant therefore mis-prices P_up: too-high sigma makes the model
under-confident (it never sees an edge), too-low makes it over-confident (it
"sees" edges that aren't there and loses).

This module keeps a live, per-asset EWMA estimate of per-second return variance
straight from the spot feed and scales it to a 300s window:

    var_per_sec  = EWMA( logret^2 / dt )
    sigma_window = sqrt( var_per_sec * 300 )

It is clamped to a sane band and falls back to the static default until it has
seen enough ticks, so the model is always well-defined.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import Dict

from .config import SIGMA as DEFAULT_SIGMA

# EWMA decay: ~halflife of 90s of price action. Lower = more reactive/noisier.
_HALFLIFE_SECS = 90.0
_LAMBDA = 0.5 ** (1.0 / _HALFLIFE_SECS)

# Clamp the estimated window sigma into a plausible band so a glitchy tick or a
# dead-quiet patch can't push the model into nonsense.
_SIGMA_MIN = 0.0008
_SIGMA_MAX = 0.0200

# How many updates before we trust the estimate over the static default.
_WARMUP_TICKS = 30


@dataclass
class _AssetVol:
    last_price: float = 0.0
    last_ts: float = 0.0
    var_per_sec: float = 0.0
    ticks: int = 0


@dataclass
class VolEstimator:
    """Thread-safe EWMA realized-vol estimator, one slot per asset.

    `update(asset, price, ts)` is called by the spot feed on every tick;
    `sigma(asset)` returns the current 300s window sigma for the signal core.
    """

    _state: Dict[str, _AssetVol] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def update(self, asset: str, price: float, ts: float) -> None:
        if price <= 0:
            return
        with self._lock:
            st = self._state.get(asset)
            if st is None:
                self._state[asset] = _AssetVol(last_price=price, last_ts=ts)
                return
            dt = ts - st.last_ts
            if dt <= 0:
                st.last_price = price  # same instant; just refresh the price
                return
            # Cap dt so a long gap (feed stall) doesn't dominate the EWMA.
            dt = min(dt, 5.0)
            logret = math.log(price / st.last_price) if st.last_price > 0 else 0.0
            inst_var_per_sec = (logret * logret) / dt
            # Time-aware EWMA so irregular tick spacing is handled correctly.
            w = _LAMBDA ** dt
            st.var_per_sec = w * st.var_per_sec + (1.0 - w) * inst_var_per_sec
            st.last_price = price
            st.last_ts = ts
            st.ticks += 1

    def sigma(self, asset: str) -> float:
        """Current estimated full-window (300s) sigma, clamped; default if cold."""
        with self._lock:
            st = self._state.get(asset)
            if st is None or st.ticks < _WARMUP_TICKS or st.var_per_sec <= 0:
                return DEFAULT_SIGMA
            sig = math.sqrt(st.var_per_sec * 300.0)
        return max(_SIGMA_MIN, min(sig, _SIGMA_MAX))

    def snapshot(self) -> Dict[str, float]:
        """Per-asset current sigma, for logging/diagnostics."""
        return {a: self.sigma(a) for a in list(self._state)}
