"""Offline self-test: exercises the full signal -> strategy -> sizing -> cost
-> ledger path with synthetic data (no network). Confirms the logic — including
the new volatility estimator and the cost/fill realism model — works end to end.
"""
from polysage.config import Config
from polysage.costs import CostModel, buy_fill, settle_fill
from polysage.signals import compute_signal
from polysage.strategies import get_strategy
from polysage.sizing import size_order
from polysage.ledger import Ledger, Trade
from polysage.executor import Executor
from polysage.vol import VolEstimator

print("1) imports OK")

# A clear oracle-lag-up scenario: BTC spot 0.3% above the window open (PTB),
# UP priced near 0.50 with plenty of time and liquidity -> should ENTER UP.
s = compute_signal(
    asset="btc", spot_now=100_300.0, ptb=100_000.0,
    yes_price=0.50, no_price=0.50, time_left=150.0, liquidity=500.0,
    cost=0.01,
)
print(f"2) signal: oracle_delta={s.oracle_delta*100:.3f}%  P_up={s.p_up:.3f}  "
      f"edge_up={s.gaussian_edge_up:+.3f}  net_edge_up={s.net_edge_up:+.3f}  "
      f"sigma={s.sigma:.4f}")
assert s.oracle_delta > 0 and s.p_up > 0.5
assert s.net_edge_up == s.gaussian_edge_up - 0.01  # cost flows through

for name in ("four_minute_rule", "oracle_lag", "oracle_lag_pro",
             "oracle_fusion", "oracle_quant", "dip_snipe",
             "penny_dip", "spike_x20"):
    strat = get_strategy(name)
    entry = strat.entry(s)
    print(f"   {name:18} -> {entry.side if entry else 'no-entry'}")

# Volatility estimator: feed a noisy series, confirm it produces a sane sigma.
ve = VolEstimator()
price, t = 100.0, 0.0
import random
rng = random.Random(1)
for _ in range(200):
    t += 1.0
    price *= (1 + rng.gauss(0, 0.0003))
    ve.update("btc", price, t)
sig = ve.sigma("btc")
print(f"3) vol estimator sigma(btc)={sig:.4f}  (clamped, finite)")
assert 0.0008 <= sig <= 0.02

# Sizing on the cost-aware net edge.
strat = get_strategy("oracle_quant")
entry = strat.entry(s)
assert entry and entry.side == "UP", "oracle_quant should enter UP here"
sized = size_order(edge=s.net_edge_up, price=entry.price,
                   kelly_fraction=strat.sizing.kelly_fraction,
                   notional=5.0, small_stake_mode="floor")
print(f"4) sized order: {sized.shares} shares @ {sized.price:.3f} = ${sized.usd:.2f}")
assert sized.usd >= 1.0 and sized.shares == round(sized.shares, 4)

# 4b) dip_snipe: a LATE confirmed up-spike (small time_left => high model
# conviction) with the UP side still cheap -> snipe UP for a flat ~$1
# (fixed_notional). A normal mid-priced 0.50 signal must NOT trigger it.
snipe_sig = compute_signal(
    asset="btc", spot_now=100_150.0, ptb=100_000.0,
    yes_price=0.06, no_price=0.94, time_left=20.0, liquidity=300.0, cost=0.005,
)
dip = get_strategy("dip_snipe")
dentry = dip.entry(snipe_sig)
print(f"4b) dip_snipe on cheap+confident spike -> "
      f"{dentry.side if dentry else 'no-entry'}  "
      f"(P_up={snipe_sig.p_up:.3f} yes={snipe_sig.yes_price:.2f})")
assert dentry and dentry.side == "UP", "dip_snipe should snipe the cheap UP longshot"
assert dip.entry(s) is None, "dip_snipe must NOT fire on a mid-priced 0.50 signal"
dsized = size_order(edge=snipe_sig.net_edge_up, price=dentry.price,
                    kelly_fraction=dip.sizing.kelly_fraction,
                    notional=dip.sizing.fixed_notional, small_stake_mode="floor",
                    min_shares=5.0, min_usd=dip.sizing.fixed_notional)
print(f"    snipe sized: {dsized.shares} sh @ {dsized.price:.3f} = ${dsized.usd:.2f} "
      f"(~20x if it settles UP)")
assert 1.0 <= dsized.usd <= 1.10, f"snipe stake should be ~$1, got ${dsized.usd}"

# 4c) penny_dip + spike_x20: a HUGE late up-spike (big delta, tiny time_left =>
# near-certain model conviction) with the UP side priced at a penny -> both must
# snipe UP for a flat ~$1. The earlier mid-priced 0.50 signal must NOT trigger
# either, and dip_snipe's milder cheap-but-not-penny scenario must not trip the
# stricter penny_dip price/Delta gates.
spike_sig = compute_signal(
    asset="btc", spot_now=100_450.0, ptb=100_000.0,
    yes_price=0.02, no_price=0.98, time_left=15.0, liquidity=300.0, cost=0.004,
)
for sname, mult in (("penny_dip", "~50-100x"), ("spike_x20", "~20x")):
    strat = get_strategy(sname)
    e = strat.entry(spike_sig)
    print(f"4c) {sname:10} on huge+near-certain penny spike -> "
          f"{e.side if e else 'no-entry'}  "
          f"(delta={spike_sig.oracle_delta*100:+.2f}% P_up={spike_sig.p_up:.3f} "
          f"yes={spike_sig.yes_price:.2f})  [{mult}]")
    assert e and e.side == "UP", f"{sname} should snipe the penny UP longshot"
    assert strat.entry(s) is None, f"{sname} must NOT fire on a mid-priced 0.50 signal"
    sz = size_order(edge=spike_sig.net_edge_up, price=e.price,
                    kelly_fraction=strat.sizing.kelly_fraction,
                    notional=strat.sizing.fixed_notional, small_stake_mode="floor",
                    min_shares=5.0, min_usd=strat.sizing.fixed_notional)
    assert 1.0 <= sz.usd <= 1.10, f"{sname} stake should be ~$1, got ${sz.usd}"
# penny_dip's 1c gate is stricter than dip_snipe: the milder 0.06 snipe signal
# (which dip_snipe takes) must be rejected by penny_dip's PRICE_MAX=0.02.
assert get_strategy("penny_dip").entry(snipe_sig) is None, \
    "penny_dip must reject a 0.06 entry (not a true 1-cent dip)"

# Cost model: a marketable buy crosses the ask + pays slippage.
fill = buy_fill(quoted_ask=0.50, shares=10.0, liquidity=500.0, model=CostModel())
print(f"5) buy fill: avg {fill.price:.4f} (touch 0.500)  slip ${fill.slippage_usd:.4f}")
assert fill.price >= 0.50 and fill.slippage_usd >= 0.0

# Ledger / executor round trip on a $100 paper account WITH realistic costs.
ledger = Ledger(starting_cash=100.0)
ex = Executor("paper", cost_model=CostModel(), realistic=True)
pos = ex.open(slug="btc-updown-5m-123", asset="btc", side=entry.side,
              token_id="tok_up", sized=sized, liquidity=500.0,
              asks=[(sized.price, sized.shares)])
ledger.on_open(pos.usd)
# Settle as a WIN: each share pays $1.00.
res = ex.close(pos, 1.0, "resolved-win", liquidity=500.0, settlement=True)
ledger.on_close(Trade("btc-updown-5m-123", "btc", "UP", pos.shares,
                      pos.entry, res.exit_price, res.realized_usd, "resolved-win",
                      fee=pos.entry_fee + res.fee_usd,
                      slippage=pos.entry_slippage + res.slippage_usd),
                res.proceeds_usd)
print(f"6) {ledger.summary([])}")
assert ledger.cash > 100.0, "winning trade should grow the $100 bankroll"

# Config validation: paper needs no keys; live without keys must fail.
import os
os.environ.update({"MODE": "paper", "STRATEGY": "oracle_quant", "PAPER_BANKROLL": "100"})
cfg = Config.load()
assert cfg.paper_bankroll == 100.0 and not cfg.is_live and cfg.realistic_fills
try:
    os.environ["MODE"] = "live"
    # Clear any real creds a local .env may have loaded, so this tests the guard
    # itself rather than the developer's live configuration.
    os.environ.pop("POLY_PRIVATE_KEY", None)
    os.environ.pop("POLY_FUNDER", None)
    Config.load()
    raise AssertionError("live without keys should have raised")
except ValueError as e:
    print(f"7) live-guard works: {e}")

print("\nALL SELF-TESTS PASSED")
