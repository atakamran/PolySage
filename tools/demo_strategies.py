"""Fast demo-test of every strategy on the synthetic simulator.

Runs each registered strategy across several seeds (multi-seed so a single lucky
window can't crown a winner), with the verbose per-trade prints silenced, and
reports the mean ROI as a round number percent plus trade count and win rate.

Synthetic data — a behavioural smoke test, NOT a live-performance promise.
"""
from __future__ import annotations

import contextlib
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from polysage.config import VALID_STRATEGIES, Config
from polysage.sim import Simulator

SEEDS = [1, 7, 42, 99, 123, 2024]
WINDOWS = 200


def run_one(strategy: str, seed: int):
    os.environ.update({"MODE": "paper", "STRATEGY": strategy,
                       "PAPER_BANKROLL": "100"})
    cfg = Config.load()
    cfg.strategy = strategy
    sim = Simulator(cfg, windows=WINDOWS, seed=seed, speed=10_000_000.0)
    with contextlib.redirect_stdout(io.StringIO()):
        sim.run()
    L = sim.ledger
    eq = L.equity([])
    roi = (eq / L.starting_cash - 1) * 100
    return roi, L.total, L.win_rate * 100


def main():
    print("=" * 74)
    print(f" DEMO TEST — {len(VALID_STRATEGIES)} strategies x {len(SEEDS)} seeds "
          f"x {WINDOWS} windows  (synthetic)")
    print("=" * 74)
    print(f" {'strategy':18} {'mean ROI':>9}  {'roundpct':>8}  "
          f"{'trades':>7}  {'win%':>6}")
    print("-" * 74)
    rows = []
    for strat in VALID_STRATEGIES:
        rois, trades, wrs = [], 0, []
        for seed in SEEDS:
            roi, n, wr = run_one(strat, seed)
            rois.append(roi)
            trades += n
            if n:
                wrs.append(wr)
        mean_roi = sum(rois) / len(rois)
        round_pct = int(round(mean_roi))
        win = sum(wrs) / len(wrs) if wrs else 0.0
        rows.append((strat, mean_roi, round_pct, trades, win))
        print(f" {strat:18} {mean_roi:>+8.1f}%  {round_pct:>+7d}%  "
              f"{trades:>7}  {win:>5.0f}%")
    print("-" * 74)
    ranked = sorted(rows, key=lambda r: r[1], reverse=True)
    best = ranked[0]
    print(f" BEST: {best[0]}  ({best[2]:+d}% mean ROI over {len(SEEDS)} seeds, "
          f"{best[3]} trades, {best[4]:.0f}% win)")
    print("=" * 74)


if __name__ == "__main__":
    main()
