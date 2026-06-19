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
    # When > 0, every trade spends this flat USD notional instead of the
    # equity-ladder / Kelly result (used by dip_snipe's small fixed-$ snipes).
    # It bypasses MIN_TRADE_USD so a snipe stays tiny regardless of global sizing.
    fixed_notional: float = 0.0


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
    """Trade the FINAL FOUR MINUTES, where the move that has already happened is
    the best predictor of settlement.

    The old version almost never fired on real data: it demanded a big 0.15%+
    oracle move AND a 5c GROSS edge AND the last 3 minutes, all at once. Real
    Polymarket books reprice fast, so by the time such a move shows up the edge
    has collapsed — and because it gated on gross (not net) edge, the rare fills
    it did take were often -EV after spread+slippage+fee.

    The rebuilt rule keeps the "4-minute" identity but is cost-aware and fires at
    a healthy rate. Its one distinctive idea: confidence in the already-happened
    CEX move RISES as the clock runs out (less time for the oracle to reverse it),
    so the required net edge / conviction RELAX late in the window and TIGHTEN
    early. Every entry must clear a NET edge (after costs), a conviction floor,
    and a same-direction CEX confirmation; positions are then HELD TO SETTLEMENT
    (these binaries pay $1/$0, so an early sell just pays the spread twice), with
    a trailing lock to bank a big run and only a catastrophic early stop.
    """

    name = "four_minute_rule"
    # Hold to settlement; trailing profit-lock banks a winner near its peak.
    risk = RiskParams(stop_loss=0.55, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=8, max_positions=6,
                      profit_lock=True, profit_lock_pct=0.45, profit_risk_pct=0.12)
    sizing = SizingParams(kelly_fraction=0.30, edge_estimate=0.05)

    PRICE_LO, PRICE_HI = 0.12, 0.90
    LIQ_MIN = 100.0
    T_LO, T_HI = 12, 240          # the final four minutes (12s..4min left)
    T_LOCKED = 90                 # last 90s: the move is all but locked
    # (net_edge_min, p_conviction, |oracle_delta| min) per regime.
    LATE = (0.015, 0.54, 0.0)     # <=90s left: relax — little time to reverse
    EARLY = (0.030, 0.57, 0.0008)  # 90-240s left: demand a clearer confirmed lead

    def entry(self, s: Signal) -> Optional[Entry]:
        if not (self.T_LO <= s.time_left <= self.T_HI and s.liquidity >= self.LIQ_MIN):
            return None
        need_edge, need_p, need_delta = self.LATE if s.time_left <= self.T_LOCKED else self.EARLY
        # UP — same-direction CEX lead, model conviction, net edge after cost.
        if (s.oracle_delta >= need_delta and s.p_up >= need_p
                and s.net_edge_up >= need_edge
                and self.PRICE_LO <= s.yes_price <= self.PRICE_HI):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror.
        if (s.oracle_delta <= -need_delta and s.p_down >= need_p
                and s.net_edge_no >= need_edge
                and self.PRICE_LO <= s.no_price <= self.PRICE_HI):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # Hold to settlement: no exit spread is crossed and winners collect the
        # full $1.00/share. Three managed cases, in priority order:
        # 1) ride a winner, sell near its peak once it gives a little back;
        if (self.risk.profit_lock and peak_pnl_pct >= self.risk.profit_lock_pct
                and pnl_pct <= peak_pnl_pct - self.risk.profit_risk_pct):
            return f"lock_win (peak +{peak_pnl_pct * 100:.0f}%, now {pnl_pct * 100:+.0f}%)"
        # 2) cut only a CATASTROPHIC adverse move (thesis broken, deeply underwater) —
        #    never the small negative a fresh fill shows from the bid-ask spread;
        if pnl_pct <= -self.risk.stop_loss:
            return f"catastrophic_stop ({pnl_pct * 100:.0f}%)"
        # 3) otherwise hold; flatten at the buzzer.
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
    # Hold these 5-minute binaries to settlement by DEFAULT: they pay $1/$0 in
    # minutes, so selling early into the bid-ask spread just pays the spread
    # twice. The "best sell" exit below only sells (a) to bank a win near its
    # peak bid, or (b) to salvage partial value from a side that is clearly
    # collapsing to $0 — it never dumps on the small paper loss a fresh fill
    # shows from the spread.
    risk = RiskParams(stop_loss=0.45, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=15, max_positions=4)
    sizing = SizingParams(kelly_fraction=0.25, edge_estimate=0.08)

    # Exit tuning. Marks are on the live BID (what you'd actually receive); entry
    # crossed the ASK, so a just-opened position reads ~ -spread% instantly —
    # that is exactly why we must NOT stop on small negatives.
    LOCK_ARM = 0.20       # arm a trailing take once the bid is +20% over entry
    LOCK_GIVEBACK = 0.10  # ...then sell only when it slips 10% off that peak
    SALVAGE_STOP = 0.45   # cut a clearly-losing side (bid deep below entry) to
                          # recover the remaining cents instead of riding to $0

    # Entry edge gates. The OLD rules fired on delta alone (a "model optional"
    # branch) and on GROSS edge, which is exactly how the bot kept buying ~50/50
    # books at ~0.51 — a guaranteed loser against the real, independent oracle.
    # Now EVERY entry must clear a NET edge (after spread+slippage+fee), a model-
    # conviction floor, and a deeper-book minimum (better real fills, less adverse
    # selection). This is the lever that raises the real win rate.
    NET_EDGE_MIN = 0.04   # model edge that survives costs
    P_CONF = 0.58         # model must be at least this sure of our side
    PRICE_LO, PRICE_HI = 0.12, 0.88
    LIQ_MIN = 150.0

    def entry(self, s: Signal) -> Optional[Entry]:
        # Stay in the final ~4 minutes with time to fill, and only in a book deep
        # enough to enter AND exit without a thin-book haircut.
        if not (20 <= s.time_left <= 240 and s.liquidity >= self.LIQ_MIN):
            return None
        # UP — confirmed CEX up-move AND model conviction AND net edge after cost.
        if (s.oracle_delta > 0.0012 and s.p_up >= self.P_CONF
                and s.net_edge_up >= self.NET_EDGE_MIN
                and self.PRICE_LO <= s.yes_price <= self.PRICE_HI):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror.
        if (s.oracle_delta < -0.0012 and s.p_down >= self.P_CONF
                and s.net_edge_no >= self.NET_EDGE_MIN
                and self.PRICE_LO <= s.no_price <= self.PRICE_HI):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # "Best sell" exit for 5-minute binaries — three cases, in priority order.
        #
        # 1) RIDE A WINNER, SELL NEAR ITS BEST PRICE. Once the bid has run up
        #    (LOCK_ARM), keep holding while it climbs and sell only when it gives
        #    back a little from the peak. This banks close to the high bid instead
        #    of dumping at the first +15% tick — the old logic sold winners early
        #    into the spread and left most of the move (and many full $1 wins) on
        #    the table.
        if peak_pnl_pct >= self.LOCK_ARM and pnl_pct <= peak_pnl_pct - self.LOCK_GIVEBACK:
            return f"lock_win (peak +{peak_pnl_pct * 100:.0f}%, now {pnl_pct * 100:+.0f}%)"
        # 2) SALVAGE A CLEAR LOSER. If the bid has collapsed far below entry the
        #    side is almost certainly resolving to $0, so sell now to recover the
        #    remaining cents rather than holding to a total loss. We deliberately
        #    do NOT trip on small negatives — that is just the bid-ask spread on a
        #    fresh fill, and tripping there is what bled the account.
        if pnl_pct <= -self.SALVAGE_STOP:
            return f"salvage_stop ({pnl_pct * 100:.0f}%)"
        # 3) OTHERWISE HOLD TO SETTLEMENT. Winners collect the full $1.00/share,
        #    no exit spread is crossed, and there is no thin-book dump. The bot's
        #    settlement path books $1/$0 and the win auto-redeems on-chain — the
        #    same outcome path paper models, so live and paper now behave alike.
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


# --------------------------------------------------------------------------- #
# STRATEGY F — dip_snipe  (cheap longshot sniper, hold to settlement)
# --------------------------------------------------------------------------- #
class DipSnipe(Strategy):
    """Buy a CHEAP side only when the oracle confirms a spike with HIGH
    confidence, stake a flat ~$1, and hold to settlement for a big multiple.

    The thesis: occasionally the CEX spot spikes hard one way while the
    Polymarket book is still pricing the (about-to-win) side as a longshot.
    The Gaussian model — which weights the move by how little time is left
    (z = delta / (sigma·sqrt(t/300))) — turns very confident late in the
    window, so a late spike yields p≈0.8–0.95 while the side still trades at a
    few cents. We snipe that gap.

    Asymmetric by design: max loss is the ~$1 stake, max win is settlement at
    $1.00/share. Buying at $0.05 and settling at $1.00 ≈ 20x; at $0.10 ≈ 10x.
    Tighten PRICE_MAX / raise P_CONF for rarer, bigger multiples; loosen them
    for more frequent, smaller snipes.
    """

    name = "dip_snipe"
    # No early stop — a $1 longshot is meant to ride to resolution; the lock
    # below banks a near-certain win before a last-second reversal.
    risk = RiskParams(stop_loss=1.0, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=3, max_positions=6)
    # fixed_notional makes every snipe ~$1 regardless of the global ladder.
    sizing = SizingParams(kelly_fraction=0.5, edge_estimate=0.5, fixed_notional=1.0)

    P_CONF = 0.80        # model conviction floor on our side ("high confidence")
    PRICE_MAX = 0.15     # only buy cheap longshots (0.05≈20x, 0.10≈10x, 0.15≈6.7x)
    DELTA_MIN = 0.0012   # require a real confirmed CEX spike in our direction
    T_LO, T_HI = 6, 250  # leave a moment to fill; snipes cluster late in window
    LIQ_MIN = 20.0       # a $1 order needs almost no depth

    def entry(self, s: Signal) -> Optional[Entry]:
        if not (self.T_LO <= s.time_left <= self.T_HI and s.liquidity >= self.LIQ_MIN):
            return None
        # UP longshot: confirmed up-spike, model very confident UP, UP still cheap.
        if (s.oracle_delta >= self.DELTA_MIN and s.p_up >= self.P_CONF
                and 0.0 < s.yes_price <= self.PRICE_MAX and s.net_edge_up > 0):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror.
        if (s.oracle_delta <= -self.DELTA_MIN and s.p_down >= self.P_CONF
                and 0.0 < s.no_price <= self.PRICE_MAX and s.net_edge_no > 0):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # Ride to settlement (the bot settles automatically at t_end) so the
        # full $1.00/share multiple is captured. Only bail early to LOCK a win
        # that has essentially already happened — the price ran to the top, so
        # bank the large multiple rather than risk a final-second reversal.
        if pnl_pct >= 12.0:   # ~ +1200%: a ~$0.06 entry now marks near $0.80+
            return f"lock_win (+{pnl_pct * 100:.0f}%)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY G — penny_dip  (buy the 1-cent dip on a HUGE confirmed spike)
# --------------------------------------------------------------------------- #
class PennyDip(Strategy):
    """Buy a 1-cent longshot ONLY when the oracle confirms a *huge* spike with
    *very high* model confidence, stake a flat ~$1, and ride to settlement for
    ~50–100x.

    This is the most extreme member of the snipe family. Where `dip_snipe`
    buys anything cheap (<=0.15) on a modest confirmed move, `penny_dip` is
    deliberately rare and asymmetric:

      * price must be a true penny (<= 0.02), so settlement at $1.00 is ~50–100x;
      * the CEX move must be *huge* (oracle_delta >= 0.30%), not a flicker;
      * the model must be near-certain (p >= 0.90) on the side we buy.

    Max loss is the ~$1 stake; max win is the full $1.00/share at resolution.
    Because all three gates rarely align, this fires seldom — by design.
    """

    name = "penny_dip"
    # Pure longshot: no early stop, ride a $1 stake to resolution; the lock
    # below only fires once the win is all but certain.
    risk = RiskParams(stop_loss=1.0, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=2, max_positions=8)
    sizing = SizingParams(kelly_fraction=0.5, edge_estimate=0.5, fixed_notional=1.0)

    P_CONF = 0.90        # near-certain model conviction ("high confidence rate")
    PRICE_MAX = 0.02     # a true 1-cent dip (0.01≈100x, 0.02≈50x)
    DELTA_MIN = 0.0030   # a HUGE confirmed CEX spike in our direction (>=0.30%)
    T_LO, T_HI = 4, 240
    LIQ_MIN = 20.0       # a $1 order barely needs depth

    def entry(self, s: Signal) -> Optional[Entry]:
        if not (self.T_LO <= s.time_left <= self.T_HI and s.liquidity >= self.LIQ_MIN):
            return None
        # UP penny: huge confirmed up-spike, near-certain UP, UP priced at a penny.
        if (s.oracle_delta >= self.DELTA_MIN and s.p_up >= self.P_CONF
                and 0.0 < s.yes_price <= self.PRICE_MAX and s.net_edge_up > 0):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror.
        if (s.oracle_delta <= -self.DELTA_MIN and s.p_down >= self.P_CONF
                and 0.0 < s.no_price <= self.PRICE_MAX and s.net_edge_no > 0):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # Ride to settlement (auto-settled at t_end) for the full ~100x. Only bail
        # early to LOCK a win that has essentially happened — a 1c entry now marks
        # near the top, so bank the huge multiple before a last-second reversal.
        if pnl_pct >= 40.0:   # ~ +4000%: a ~$0.01 entry now marks ~$0.40+
            return f"lock_win (+{pnl_pct * 100:.0f}%)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY H — spike_x20  ($1 snipe, take x20 profit or settle)
# --------------------------------------------------------------------------- #
class SpikeX20(Strategy):
    """Snipe a cheap side for a flat ~$1 when the oracle confirms a *huge* spike
    with *high* confidence, then bank x20 the moment it's reached — or ride to
    settlement if it never spikes that far.

    Directly implements the ask: "snipe for $1 (stake) or x20 profit when the
    oracle confirms a huge spike with high confidence." The entry price cap of
    0.05 makes settlement at $1.00 ≈ 20x, and the take-profit lock banks +1900%
    (=20x on stake) as soon as the position marks there, rather than risking a
    final-second reversal.
    """

    name = "spike_x20"
    risk = RiskParams(stop_loss=1.0, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=3, max_positions=6)
    sizing = SizingParams(kelly_fraction=0.5, edge_estimate=0.5, fixed_notional=1.0)

    P_CONF = 0.85        # high model conviction on our side
    PRICE_MAX = 0.05     # cheap enough that settlement ≈ 20x (0.05 -> $1.00)
    DELTA_MIN = 0.0025   # a HUGE confirmed CEX spike in our direction (>=0.25%)
    T_LO, T_HI = 5, 250
    LIQ_MIN = 20.0
    X20_LOCK = 19.0      # +1900% pnl == 20x the stake -> bank it

    def entry(self, s: Signal) -> Optional[Entry]:
        if not (self.T_LO <= s.time_left <= self.T_HI and s.liquidity >= self.LIQ_MIN):
            return None
        # UP: huge confirmed up-spike, confident UP, UP still ~5c or cheaper.
        if (s.oracle_delta >= self.DELTA_MIN and s.p_up >= self.P_CONF
                and 0.0 < s.yes_price <= self.PRICE_MAX and s.net_edge_up > 0):
            return Entry("UP", "up", s.yes_price)
        # DOWN — mirror.
        if (s.oracle_delta <= -self.DELTA_MIN and s.p_down >= self.P_CONF
                and 0.0 < s.no_price <= self.PRICE_MAX and s.net_edge_no > 0):
            return Entry("DOWN", "dn", s.no_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # Bank x20 the instant it's marked; otherwise hold to settlement (which
        # also pays the full ~20x if it resolves our way).
        if pnl_pct >= self.X20_LOCK:
            return f"x20_target (+{pnl_pct * 100:.0f}%)"
        return None


# --------------------------------------------------------------------------- #
# STRATEGY I — sol_up  (UP-ONLY, tuned for the highest win rate)
# --------------------------------------------------------------------------- #
class SolUp(Strategy):
    """UP-only strategy built for the HIGHEST win rate.

    Per the user's ask, this NEVER buys the DOWN side — there is no DOWN branch
    at all, so paper and live only ever take UP positions. It is meant to be run
    on SOL alone (ASSETS=sol), though nothing here is SOL-specific; the per-asset
    EWMA sigma already adapts the model to SOL's volatility.

    How it maximises win rate: it only buys UP when the model is *highly
    confident* UP. Win rate rises monotonically with the conviction floor
    `P_CONVICTION` — push it up for an even higher hit rate (and fewer, smaller-
    odds trades), lower it for more frequent trades. We still require a confirmed
    CEX up-move and a POSITIVE net edge after costs, so we are buying winners that
    are at least fairly priced rather than blindly overpaying for favourites.

    HONEST CAVEAT (see the project memory): on these ~coin-flip 5-minute markets a
    high win rate is NOT the same as profit. Buying an 85c favourite that wins 85%
    of the time still loses money after fees. The net-edge gate keeps each entry
    from being structurally -EV, but the surest way to a *higher* number on the
    win-rate line is also the surest way to thinner per-trade profit. This dial is
    set where win rate is high while each entry still clears costs.
    """

    name = "sol_up"
    # Hold to settlement: a winning UP collects the full $1.00/share at resolution
    # and crosses no exit spread. Only a catastrophic adverse move bails early.
    risk = RiskParams(stop_loss=0.55, take_profit=1.0, hold_to_expiry=True,
                      cooldown_secs=8, max_positions=4)
    sizing = SizingParams(kelly_fraction=0.30, edge_estimate=0.04)

    P_CONVICTION = 0.66    # model must be at least this sure UP wins (the WR dial)
    NET_EDGE_MIN = 0.015   # still demand a positive edge AFTER costs (not -EV)
    DELTA_MIN = 0.0008     # a real, confirmed CEX up-move (not book noise)
    PRICE_LO, PRICE_HI = 0.15, 0.90   # allow favourites (high WR), avoid 0.99 ghosts
    T_LO, T_HI = 20, 270
    LIQ_MIN = 120.0

    def entry(self, s: Signal) -> Optional[Entry]:
        if not (self.T_LO <= s.time_left <= self.T_HI and s.liquidity >= self.LIQ_MIN):
            return None
        # UP only — no DOWN branch by design.
        if (s.p_up >= self.P_CONVICTION and s.oracle_delta >= self.DELTA_MIN
                and s.net_edge_up >= self.NET_EDGE_MIN
                and self.PRICE_LO <= s.yes_price <= self.PRICE_HI):
            return Entry("UP", "up", s.yes_price)
        return None

    def should_exit(self, pnl_pct, peak_pnl_pct, s):
        # Hold to settlement; only the catastrophic stop or the buzzer flatten fire.
        if pnl_pct <= -self.risk.stop_loss:
            return f"catastrophic_stop ({pnl_pct * 100:.0f}%)"
        if s.time_left < 5:
            return "flatten (<5s)"
        return None


_REGISTRY = {
    s.name: s for s in (FourMinuteRule(), OracleLag(), OracleLagPro(),
                        OracleFusion(), OracleQuant(), DipSnipe(),
                        PennyDip(), SpikeX20(), SolUp())
}


def get_strategy(name: str) -> Strategy:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise ValueError(f"Unknown strategy {name!r}; choose from {list(_REGISTRY)}")
