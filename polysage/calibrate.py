"""Real-outcome calibration & backtest harness.

Records live 5-minute windows with the FULL signal feature set captured at a
fixed decision time, then labels each window with the TRUE Polymarket oracle
resolution (Gamma `outcomePrices`) - NOT the bot's own spot feed. This is the
honest fix for the paper-vs-live gap: paper mode grades its own outcome with the
same leading feed that picked the trade (inflating the win rate), whereas this
harness scores every window against the independent oracle that actually settles
your money.

With a labeled dataset you can measure the things that matter:
  * CALIBRATION  - does model P(win) match the realized win rate?
  * PAPER BIAS   - how often does the spot-close label disagree with the oracle?
  * EXPECTANCY   - real $/trade and $/hour for a strategy, after costs.
  * FRONTIER     - sweep the entry thresholds to find the best expectancy.

Two commands (both READ-ONLY - no keys, no orders, public APIs only):
    python run.py calibrate record  [--minutes N] [--assets btc,eth,sol,xrp]
                                     [--decision-t 180]
    python run.py calibrate analyze [--strategy oracle_fusion] [--shares 5]
                                     [--net-edge X] [--p-conf Y] [--bankroll 50]

Dataset: data/calibration/windows.jsonl  (append-only; survives restarts, so you
can record across many sessions and analyze the pooled history at any time).
"""
from __future__ import annotations

import json
import os
import time
from typing import Dict, List, Optional

from .feeds import (Market, SpotFeed, discover_markets, fetch_resolution,
                    refresh_book)
from .signals import Signal, compute_signal, taker_fee

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                        "data", "calibration")
DATASET = os.path.join(DATA_DIR, "windows.jsonl")


def _entry_cost(market: Market) -> float:
    """Per-share entry cost a hold-to-settlement trade pays: half-spread + the
    real Polymarket taker fee at the ask. Settlement crosses no book, so this is
    the one-leg cost the net edge must clear."""
    half_spread = max(market.yes_spread / 2.0, 0.004)
    return half_spread + taker_fee(market.yes_price)


# --------------------------------------------------------------------------- #
# Recorder
# --------------------------------------------------------------------------- #
class Recorder:
    """Observe live windows and persist (features @ decision-time + real outcome).

    Read-only: uses the public spot feed + Gamma/CLOB REST. Places no orders and
    needs no keys, so it is safe to run anytime alongside (or instead of) trading.
    """

    def __init__(self, assets: List[str], decision_t: float = 180.0,
                 resolve_timeout: float = 1200.0):
        self.assets = assets
        self.decision_t = decision_t          # snapshot when t_left first <= this
        self.resolve_timeout = resolve_timeout  # give the oracle this long to post
        self.feed = SpotFeed(assets)
        self.markets: Dict[str, Market] = {}
        self.snapped: Dict[str, dict] = {}    # slug -> decision-time row (pre-outcome)
        self.awaiting: Dict[str, dict] = {}   # slug -> row awaiting resolution
        self.done: set = set()
        self._last_poll: Dict[str, float] = {}
        os.makedirs(DATA_DIR, exist_ok=True)

    def run(self, minutes: Optional[float] = None) -> None:
        self.feed.start()
        print(f"[calibrate] recording {','.join(self.assets)} -> {DATASET}")
        print(f"[calibrate] snapshot @ t_left<= {self.decision_t:.0f}s; true outcome "
              f"via Gamma (poll up to {self.resolve_timeout / 60:.0f}m). READ-ONLY.")
        if minutes:
            print(f"[calibrate] will record for ~{minutes:.0f} min, then finalize.")
        else:
            print("[calibrate] recording until Ctrl+C.")
        time.sleep(3)
        deadline = time.time() + minutes * 60 if minutes else None
        try:
            while True:
                now = time.time()
                discover_markets(self.assets, self.feed.spot, self.markets)
                for slug, market in list(self.markets.items()):
                    tleft = market.t_end - now
                    if tleft > 0:
                        refresh_book(market)
                        if (slug not in self.snapped and slug not in self.done
                                and 15 <= tleft <= self.decision_t):
                            row = self._snapshot(market, now)
                            if row:
                                self.snapped[slug] = row
                                print(f"[calibrate] snap {slug} t={tleft:.0f}s "
                                      f"delta={row['oracle_delta'] * 100:+.3f}% "
                                      f"Pup={row['p_up']:.3f} yes={row['yes_price']:.3f} "
                                      f"netUP={row['net_edge_up']:+.3f} "
                                      f"netDN={row['net_edge_no']:+.3f}")
                    elif slug in self.snapped and slug not in self.awaiting and slug not in self.done:
                        # Window just ended: capture the close spot once (the bot's
                        # self-graded label) and start awaiting the real oracle.
                        row = self.snapped[slug]
                        row["close_spot"] = self.feed.spot.get(market.asset)
                        row["t_end_seen_ts"] = now
                        self.awaiting[slug] = row
                    elif tleft < -self.resolve_timeout - 60 and slug not in self.awaiting:
                        # Ended long ago and we never snapped it - forget it.
                        self.markets.pop(slug, None)

                for slug in list(self.awaiting):
                    self._try_resolve(slug, now)

                # Stop once past the deadline AND nothing is left to resolve.
                if deadline and now >= deadline and not self.awaiting:
                    break
                time.sleep(2)
        except KeyboardInterrupt:
            print("\n[calibrate] stopping - finalizing any awaiting windows...")
        for slug in list(self.awaiting):
            self._finalize(slug, source_if_unresolved="spot_close_only")
        n = sum(1 for _ in open(DATASET, encoding="utf-8")) if os.path.exists(DATASET) else 0
        print(f"[calibrate] done. dataset now has {n} labeled windows -> {DATASET}")
        print("[calibrate] analyze with:  python run.py calibrate analyze")

    def _snapshot(self, market: Market, now: float) -> Optional[dict]:
        spot = self.feed.spot.get(market.asset)
        if spot is None:
            return None
        cost = _entry_cost(market)
        s = compute_signal(
            asset=market.asset, spot_now=spot, ptb=market.ptb,
            yes_price=market.yes_price, no_price=market.no_price,
            time_left=market.t_end - now, liquidity=market.liquidity,
            sigma=self.feed.vol.sigma(market.asset), cost=cost)
        return {
            "slug": market.slug, "asset": market.asset, "t_end": market.t_end,
            "decision_ts": now, "time_left": s.time_left,
            "ptb": market.ptb, "spot_now": spot,
            "oracle_delta": s.oracle_delta, "z": s.z,
            "p_up": s.p_up, "p_down": s.p_down, "sigma": s.sigma,
            "yes_price": market.yes_price, "no_price": market.no_price,
            "yes_bid": market.yes_bid, "no_bid": market.no_bid,
            "net_edge_up": s.net_edge_up, "net_edge_no": s.net_edge_no,
            "gaussian_edge_up": s.gaussian_edge_up, "gaussian_edge_no": s.gaussian_edge_no,
            "liquidity": market.liquidity, "cost": cost,
        }

    def _try_resolve(self, slug: str, now: float) -> None:
        row = self.awaiting[slug]
        if now - self._last_poll.get(slug, 0.0) >= 30.0:  # poll Gamma <=1x/30s/slug
            self._last_poll[slug] = now
            outcome = fetch_resolution(slug)
            if outcome is not None:
                row["real_outcome"] = outcome
                row["outcome_source"] = "real_oracle"
                self._finalize(slug)
                return
        if now - row["t_end_seen_ts"] > self.resolve_timeout:
            self._finalize(slug, source_if_unresolved="spot_close_only")

    def _finalize(self, slug: str, source_if_unresolved: Optional[str] = None) -> None:
        row = self.awaiting.pop(slug, None)
        self.done.add(slug)
        self.markets.pop(slug, None)
        self.snapped.pop(slug, None)
        if row is None:
            return
        cs, ptb = row.get("close_spot"), row.get("ptb")
        row["spot_close_outcome"] = (("UP" if cs > ptb else "DOWN")
                                     if (cs is not None and ptb) else None)
        if "real_outcome" not in row:
            row["real_outcome"] = None
            row["outcome_source"] = source_if_unresolved or "unresolved"
        row["resolved_ts"] = time.time()
        with open(DATASET, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        ro, sc = row.get("real_outcome"), row.get("spot_close_outcome")
        flag = "" if (ro is None or sc is None) else (" agree" if ro == sc else " DISAGREE")
        print(f"[calibrate] resolved {slug}: real={ro} spot_close={sc}{flag} "
              f"(src={row['outcome_source']})")


# --------------------------------------------------------------------------- #
# Analyzer
# --------------------------------------------------------------------------- #
def _load() -> List[dict]:
    if not os.path.exists(DATASET):
        return []
    out = []
    with open(DATASET, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def _row_to_signal(r: dict) -> Signal:
    """Rebuild the exact decision-time Signal from a stored row."""
    return compute_signal(
        asset=r["asset"], spot_now=r["spot_now"], ptb=r["ptb"],
        yes_price=r["yes_price"], no_price=r["no_price"],
        time_left=r["time_left"], liquidity=r["liquidity"],
        sigma=r["sigma"], cost=r["cost"])


def _eval_strategy(strat, labeled: List[dict], shares: float) -> dict:
    """Apply a strategy's entry gate to every labeled window and score the
    resulting trades against the REAL oracle outcome."""
    trades = []
    for r in labeled:
        e = strat.entry(_row_to_signal(r))
        if e is None:
            continue
        price = e.price
        fee = taker_fee(price)
        win = (r["real_outcome"] == e.side)
        pnl = ((1.0 - price - fee) if win else (-price - fee)) * shares
        trades.append({"r": r, "side": e.side, "win": win, "pnl": pnl,
                       "price": price, "stake": price * shares})
    n = len(trades)
    wins = sum(1 for t in trades if t["win"])
    pnl = sum(t["pnl"] for t in trades)
    stake = sum(t["stake"] for t in trades)
    return {"n": n, "wins": wins, "pnl": pnl, "stake": stake,
            "wr": wins / n if n else 0.0,
            "exp": pnl / n if n else 0.0, "trades": trades}


def analyze(strategy_name: str = "oracle_fusion", shares: float = 5.0,
            net_edge_min: Optional[float] = None, p_conf: Optional[float] = None,
            bankroll: float = 50.0) -> None:
    from .strategies import get_strategy

    rows = _load()
    labeled = [r for r in rows if r.get("real_outcome") in ("UP", "DOWN")]
    print("=" * 70)
    print(f" CALIBRATION REPORT - {len(rows)} windows recorded, "
          f"{len(labeled)} with a REAL oracle outcome")
    print("=" * 70)
    if not rows:
        print("No data yet. Run `python run.py calibrate record --minutes 120`\n"
              "first (let it run a couple hours so windows actually resolve).")
        return
    if not labeled:
        print("Windows recorded, but none have a REAL oracle label yet - UMA can\n"
              "lag minutes. Keep `calibrate record` running, or re-run analyze\n"
              "later (the recorder finalizes each window once Gamma posts).")
        return

    # 1) PAPER SELF-GRADING BIAS - how often does the spot-close label (what paper
    #    mode scores with) actually match the independent oracle?
    both = [r for r in labeled if r.get("spot_close_outcome")]
    if both:
        agree = sum(1 for r in both if r["real_outcome"] == r["spot_close_outcome"])
        pct = agree / len(both) * 100
        print(f"\n[1] PAPER SELF-GRADING BIAS")
        print(f"    spot-close label matched the REAL oracle in {agree}/{len(both)} "
              f"= {pct:.0f}% of windows.")
        print(f"    -> ~{100 - pct:.0f}% of paper outcomes are self-graded noise; "
              f"expect LIVE win rate below paper by roughly that gap.")

    # 2) CALIBRATION - model P(UP) vs realized UP rate, in probability buckets.
    print(f"\n[2] MODEL CALIBRATION  (is P_up honest?)")
    print(f"    {'P_up bucket':>12} {'n':>5} {'model':>7} {'real UP%':>9}")
    buckets = [(0.0, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 1.01)]
    for lo, hi in buckets:
        grp = [r for r in labeled if lo <= r["p_up"] < hi]
        if not grp:
            continue
        model = sum(r["p_up"] for r in grp) / len(grp)
        realup = sum(1 for r in grp if r["real_outcome"] == "UP") / len(grp)
        print(f"    {f'[{lo:.1f},{hi:.1f})':>12} {len(grp):>5} {model:>7.2f} "
              f"{realup * 100:>8.0f}%")

    # 3) STRATEGY EXPECTANCY at the REAL outcome (current or overridden gates).
    strat = get_strategy(strategy_name)
    if net_edge_min is not None and hasattr(strat, "NET_EDGE_MIN"):
        strat.NET_EDGE_MIN = net_edge_min
    if p_conf is not None and hasattr(strat, "P_CONF"):
        strat.P_CONF = p_conf
    res = _eval_strategy(strat, labeled, shares)
    span_h = max(1e-9, (max(r["decision_ts"] for r in labeled)
                        - min(r["decision_ts"] for r in labeled)) / 3600.0)
    print(f"\n[3] STRATEGY EXPECTANCY - {strategy_name}"
          + (f"  (NET_EDGE_MIN={getattr(strat, 'NET_EDGE_MIN', '?')}, "
             f"P_CONF={getattr(strat, 'P_CONF', '?')})" if hasattr(strat, 'NET_EDGE_MIN') else ""))
    if res["n"] == 0:
        print("    0 trades would have fired on this dataset - the gate is too "
              "strict for what was recorded, or the edge wasn't there. Record "
              "more, or loosen --net-edge / --p-conf.")
    else:
        tph = res["n"] / span_h
        print(f"    trades={res['n']}  win_rate={res['wr'] * 100:.0f}%  "
              f"avg_stake=${res['stake'] / res['n']:.2f}")
        print(f"    expectancy = ${res['exp']:+.3f}/trade  "
              f"({res['exp'] / (res['stake'] / res['n']) * 100:+.1f}% of stake)")
        print(f"    observed frequency ~ {tph:.1f} qualifying trades/hour "
              f"(over {span_h:.1f}h recorded)")
        # Honest projection: linear (no compounding), plus the variance caveat.
        per_hr = res["exp"] * tph
        print(f"\n    --- HONEST ${bankroll:.0f} PROJECTION (real-oracle expectancy) ---")
        if res["exp"] <= 0:
            print(f"    Expectancy is <= 0 -> ${bankroll:.0f} BLEEDS, ~"
                  f"${per_hr:+.2f}/hour. Do NOT trade this live; tune the gates"
                  f" (section [4]) until expectancy is clearly positive first.")
        else:
            for h in (1, 3, 6):
                print(f"    after {h:>2}h: ~${bankroll + per_hr * h:6.2f}  "
                      f"(+${per_hr * h:.2f}, at ${per_hr:+.2f}/h)")
            print(f"    NOTE: linear estimate, no compounding; REAL results swing "
                  f"widely trade-to-trade. This is an expectancy, not a promise.")

    # 4) THRESHOLD FRONTIER - sweep the gate to find the best expectancy.
    if hasattr(strat, "NET_EDGE_MIN") and hasattr(strat, "P_CONF"):
        print(f"\n[4] THRESHOLD FRONTIER  (pick the row with the best +EV that still "
              f"trades enough)")
        print(f"    {'net_edge':>9} {'p_conf':>7} {'trades':>7} {'WR%':>5} "
              f"{'$/trade':>8} {'$/hour':>8}")
        base_ne, base_pc = strat.NET_EDGE_MIN, strat.P_CONF
        for ne in (0.02, 0.03, 0.04, 0.05, 0.06):
            for pc in (0.54, 0.56, 0.58, 0.62):
                strat.NET_EDGE_MIN, strat.P_CONF = ne, pc
                rr = _eval_strategy(strat, labeled, shares)
                if rr["n"] == 0:
                    continue
                tph = rr["n"] / span_h
                print(f"    {ne:>9.2f} {pc:>7.2f} {rr['n']:>7} "
                      f"{rr['wr'] * 100:>5.0f} {rr['exp']:>+8.3f} "
                      f"{rr['exp'] * tph:>+8.2f}")
        strat.NET_EDGE_MIN, strat.P_CONF = base_ne, base_pc
    print()
    src = {}
    for r in labeled:
        src[r.get("outcome_source", "?")] = src.get(r.get("outcome_source", "?"), 0) + 1
    print(f"[outcomes by source] {src}  "
          f"(real_oracle = trustworthy; spot_close_only = fell back, treat as soft)")
