"""The four selectable strategies.

Each strategy exposes:
  - risk parameters (stop/take-profit/hold-to-expiry/...),
  - sizing parameters (kelly fraction, edge estimate),
  - entry(signal)  -> Optional[Entry]   (which side to buy, if any),
  - should_exit(position, signal) -> Optional[str] (reason) for managed exits.

A rule "fires" only when ALL its conditions hold; entry() ORs across the rules
of the active strategy and returns the first match. `price` = YES price,
`no_price` = DOWN price (mirrors map UP<->DOWN automatically).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .signals import Signal, taker_fee


@dataclass
class Entry:
    side: str          # "UP" or "DOWN"
    token_key: str     # "up" or "dn" — which token id to buy
    price: float       # the side's current ask we size against


@dataclass
class RiskParams:
    stop_loss: float
    take_profit: float
    hold_to_expiry: bool
    cooldown_secs: int
    max_positions: int
    # Optional profit-lock trailing (oracle_fusion).
    profit_lock: bool = False
    profit_lock_pct: float = 0.0    # arm once peak pnl% exceeds this
    profit_risk_pct: float = 0.0    # give back at most this from the peak


@dataclass
class SizingParams:
    kelly_fraction: float
    edge_estimate: float


class Strategy:
    name: str
    risk: RiskParams
    sizing: SizingParams

    def entry(self, s: Signal) -> Optional[Entry]:  # pragma: no cover - interface
        raise NotImplementedError

    def should_exit(self, pnl_pct: float, peak_pnl_pct: float, s: Signal) -> Optional[str]:
        """Default managed-exit logic shared by several strategies."""
        r = self.risk
        if pnl_pct >= r.take_profit:
            return f"take_profit (+{pnl_pct * 100:.0f}%)"
        if pnl_pct <= -r.stop_loss:
            return f"stop_loss ({pnl_pct * 100:.0f}%)"
        if r.profit_lock and peak_pnl_pct >= r.profit_lock_pct:
            if pnl_pct <= peak_pnl_pct - r.profit_risk_pct:
                return f"profit_lock (peak {peak_pnl_pct * 100:.0f}%)"
        if s.time_left < 8:
            return "time_exit (<8s)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY A — four_minute_rule
# --------------------------------------------------------------------------- #
class FourMinuteRule(Strategy):
    name = "four_minute_rule"
    risk = RiskParams(stop_loss=0.10, take_profit=0.95, hold_to_expiry=True,
                      cooldown_secs=10, max_positions=6)
    sizing = SizingParams(kelly_fraction=0.30, edge_estimate=0.15)

    def entry(self, s: Signal) -> Optional[Entry]:
        # UP — gaussian lead
        if (s.gaussian_edge_up > 0.05 and s.oracle_delta > 0.0015
                and 0.10 < s.yes_price < 0.94 and 8 < s.time_left < 180
                and s.liquidity > 50):
            return Entry("UP", "up", s.yes_price)
        # UP — strong lead
        if (s.gaussian_edge_up > 0.10 and s.oracle_delta > 0.003
                and 0.08 < s.yes_price < 0.95 and 8 < s.time_left < 200
                and s.liquidity > 30):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror
        if (s.gaussian_edge_no > 0.05 and s.oracle_delta < -0.0015
                and 0.10 < s.no_price < 0.94 and 8 < s.time_left < 180
                and s.liquidity > 50):
            return Entry("DOWN", "dn", s.no_price)
        if (s.gaussian_edge_no > 0.10 and s.oracle_delta < -0.003
                and 0.08 < s.no_price < 0.95 and 8 < s.time_left < 200
                and s.liquidity > 30):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        if pnl_pct > 0.80:
            return f"take_profit (+{pnl_pct * 100:.0f}%)"
        if pnl_pct < -0.50 and s.time_left > 60:
            return f"early_stop ({pnl_pct * 100:.0f}%)"
        if s.time_left < 5:
            return "flatten (<5s)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY B — oracle_lag  (latency sniper, hold to expiry)
# --------------------------------------------------------------------------- #
class OracleLag(Strategy):
    name = "oracle_lag"
    risk = RiskParams(stop_loss=0.06, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=5, max_positions=4)
    sizing = SizingParams(kelly_fraction=0.35, edge_estimate=0.18)

    def entry(self, s: Signal) -> Optional[Entry]:
        # UP — clear
        if (s.oracle_delta >= 0.0015 and 0.42 <= s.yes_price <= 0.60
                and 30 <= s.time_left <= 220 and s.liquidity >= 100):
            return Entry("UP", "up", s.yes_price)
        # UP — strong
        if (s.oracle_delta >= 0.004 and 0.36 <= s.yes_price <= 0.64
                and 20 <= s.time_left <= 220 and s.liquidity >= 50):
            return Entry("UP", "up", s.yes_price)
        # UP — continuation (delta + model agree)
        if (s.oracle_delta >= 0.0015 and s.gaussian_edge_up > 0
                and 0.42 <= s.yes_price <= 0.60
                and 30 <= s.time_left <= 220 and s.liquidity >= 100):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror
        if (s.oracle_delta <= -0.0015 and 0.42 <= s.no_price <= 0.60
                and 30 <= s.time_left <= 220 and s.liquidity >= 100):
            return Entry("DOWN", "dn", s.no_price)
        if (s.oracle_delta <= -0.004 and 0.36 <= s.no_price <= 0.64
                and 20 <= s.time_left <= 220 and s.liquidity >= 50):
            return Entry("DOWN", "dn", s.no_price)
        if (s.oracle_delta <= -0.0015 and s.gaussian_edge_no > 0
                and 0.42 <= s.no_price <= 0.60
                and 30 <= s.time_left <= 220 and s.liquidity >= 100):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # Hold to expiry: only the catastrophic stop or the final flatten fire.
        if pnl_pct <= -self.risk.stop_loss:
            return f"stop_loss ({pnl_pct * 100:.0f}%)"
        if s.time_left < 6:
            return "flatten (<6s)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY C — oracle_lag_pro  (research-grounded, OOS-validated profile)
# --------------------------------------------------------------------------- #
class OracleLagPro(Strategy):
    name = "oracle_lag_pro"
    risk = RiskParams(stop_loss=0.30, take_profit=0.85, hold_to_expiry=False,
                      cooldown_secs=15, max_positions=4)
    sizing = SizingParams(kelly_fraction=0.25, edge_estimate=0.08)

    def entry(self, s: Signal) -> Optional[Entry]:
        # UP — every condition must hold.
        if (s.gaussian_edge_up > 0.05 and s.p_up > 0.55 and s.oracle_delta > 0.0007
                and 0.38 <= s.yes_price <= 0.62 and 60 < s.time_left < 270
                and s.liquidity >= 200
                and (s.gaussian_edge_up - taker_fee(s.yes_price)) >= 0.02):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror.
        if (s.gaussian_edge_no > 0.05 and s.p_down > 0.55 and s.oracle_delta < -0.0007
                and 0.38 <= s.no_price <= 0.62 and 60 < s.time_left < 270
                and s.liquidity >= 200
                and (s.gaussian_edge_no - taker_fee(s.no_price)) >= 0.02):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        if pnl_pct > 0.70:
            return f"take_profit (+{pnl_pct * 100:.0f}%)"
        if pnl_pct < -0.35:
            return f"fast_stop ({pnl_pct * 100:.0f}%)"
        if s.time_left < 8:
            return "flatten (<8s)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY D — oracle_fusion  (delta AND model, scalp + profit-lock)
# --------------------------------------------------------------------------- #
class OracleFusion(Strategy):
    name = "oracle_fusion"
    risk = RiskParams(stop_loss=0.05, take_profit=0.15, hold_to_expiry=False,
                      cooldown_secs=15, max_positions=4,
                      profit_lock=True, profit_lock_pct=0.60, profit_risk_pct=0.20)
    sizing = SizingParams(kelly_fraction=0.25, edge_estimate=0.08)

    def entry(self, s: Signal) -> Optional[Entry]:
        # Shared gate: stay in the final 4 minutes, leave time to fill.
        if not (20 <= s.time_left <= 240):
            return None
        # UP — fusion (delta + model)
        if (s.oracle_delta > 0.0012 and s.gaussian_edge_up > 0.03
                and s.yes_price < 0.92 and s.time_left <= 200 and s.liquidity >= 50):
            return Entry("UP", "up", s.yes_price)
        # UP — strong (model optional)
        if (s.oracle_delta > 0.004 and s.yes_price < 0.88 and s.liquidity > 80):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror
        if (s.oracle_delta < -0.0012 and s.gaussian_edge_no > 0.03
                and s.no_price < 0.92 and s.time_left <= 200 and s.liquidity >= 50):
            return Entry("DOWN", "dn", s.no_price)
        if (s.oracle_delta < -0.004 and s.no_price < 0.88 and s.liquidity > 80):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        if pnl_pct >= 0.15:
            return f"take_profit (+{pnl_pct * 100:.0f}%)"
        if pnl_pct <= -0.05:
            return f"stop_loss ({pnl_pct * 100:.0f}%)"
        # Profit-lock trailing stop.
        if peak_pnl_pct >= 0.60 and pnl_pct <= peak_pnl_pct - 0.20:
            return f"profit_lock (peak +{peak_pnl_pct * 100:.0f}%)"
        if s.time_left < 20:
            return "time_exit (<20s)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY E — oracle_quant  (the recommended default)
# --------------------------------------------------------------------------- #
class OracleQuant(Strategy):
    """Cost- and volatility-aware oracle-lag, held to settlement.

    The honest edge in these markets is a *probability* advantage: when the CEX
    has already moved but the Polymarket book hasn't fully repriced, the model's
    P(win) exceeds the price you pay. The cleanest way to harvest that is to buy
    the under-priced side and HOLD TO EXPIRY, collecting $1.00/$0.00 at
    resolution — which crosses no exit spread and pays out exactly when the model
    is right on average.

    Three things make this stricter (and more realistic) than oracle_lag_pro:

      1. **Net edge, not gross.** It fires only when the model edge survives the
         entry cost (spread + slippage), via `signal.net_edge_*`.
      2. **Live volatility.** P_up is computed with the per-asset EWMA sigma
         (see vol.py), so BTC and XRP aren't judged by the same yardstick.
      3. **Direction confirmation + conviction.** The CEX must actually have
         moved the right way AND the model must clear a conviction floor, so a
         thin book quirk alone can't trigger a trade.
    """

    name = "oracle_quant"
    # Hold to expiry: only a catastrophic move exits early; settlement does the rest.
    risk = RiskParams(stop_loss=0.55, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=8, max_positions=4)
    sizing = SizingParams(kelly_fraction=0.30, edge_estimate=0.04)

    NET_EDGE_MIN = 0.025   # required edge AFTER costs
    P_CONVICTION = 0.56    # model must be at least this sure of our side
    PRICE_LO, PRICE_HI = 0.12, 0.88
    T_LO, T_HI = 20, 275
    LIQ_MIN = 120.0

    def entry(self, s: Signal) -> Optional[Entry]:
        if not (self.T_LO <= s.time_left <= self.T_HI and s.liquidity >= self.LIQ_MIN):
            return None
        # UP
        if (s.net_edge_up >= self.NET_EDGE_MIN and s.p_up >= self.P_CONVICTION
                and s.oracle_delta > 0.0 and self.PRICE_LO <= s.yes_price <= self.PRICE_HI):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror
        if (s.net_edge_no >= self.NET_EDGE_MIN and s.p_down >= self.P_CONVICTION
                and s.oracle_delta < 0.0 and self.PRICE_LO <= s.no_price <= self.PRICE_HI):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # Hold to settlement. Only bail on a catastrophic adverse move (thesis
        # broken with the position deeply underwater), or the final-second
        # safety flatten; otherwise let resolution pay $1/$0.
        if pnl_pct <= -self.risk.stop_loss:
            return f"catastrophic_stop ({pnl_pct * 100:.0f}%)"
        if s.time_left < 5:
            return "flatten (<5s)"
        return None


_REGISTRY = {
    s.name: s for s in (FourMinuteRule(), OracleLag(), OracleLagPro(),
                        OracleFusion(), OracleQuant())
}


def get_strategy(name: str) -> Strategy:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise ValueError(f"Unknown strategy {name!r}; choose from {list(_REGISTRY)}")
