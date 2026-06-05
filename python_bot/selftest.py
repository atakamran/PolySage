"""Offline self-test: exercises the full signal -> strategy -> sizing -> ledger
path with synthetic data (no network). Confirms the logic works end to end."""
from polysage.config import Config
from polysage.signals import compute_signal
from polysage.strategies import get_strategy
from polysage.sizing import size_order
from polysage.ledger import Ledger, Trade
from polysage.executor import Executor

print("1) imports OK")

# A clear oracle-lag-up scenario: BTC spot 0.3% above the window open (PTB),
# UP priced near 0.50 with plenty of time and liquidity -> should ENTER UP.
s = compute_signal(
    asset="btc", spot_now=100_300.0, ptb=100_000.0,
    yes_price=0.50, no_price=0.50, time_left=150.0, liquidity=500.0,
)
print(f"2) signal: oracle_delta={s.oracle_delta*100:.3f}%  P_up={s.p_up:.3f}  "
      f"edge_up={s.gaussian_edge_up:+.3f}")
assert s.oracle_delta > 0 and s.p_up > 0.5

for name in ("four_minute_rule", "oracle_lag", "oracle_lag_pro", "oracle_fusion"):
    strat = get_strategy(name)
    entry = strat.entry(s)
    print(f"   {name:18} -> {entry.side if entry else 'no-entry'}")

# Sizing on a $100 paper bankroll anchor.
strat = get_strategy("oracle_lag_pro")
entry = strat.entry(s)
assert entry and entry.side == "UP", "oracle_lag_pro should enter UP here"
sized = size_order(edge=s.gaussian_edge_up, price=entry.price,
                   kelly_fraction=strat.sizing.kelly_fraction,
                   notional=5.0, small_stake_mode="floor")
print(f"3) sized order: {sized.shares} shares @ {sized.price:.3f} = ${sized.usd:.2f}")
assert sized.usd >= 1.0 and sized.shares == round(sized.shares, 4)

# Ledger / executor round trip on a $100 paper account.
ledger = Ledger(starting_cash=100.0)
ex = Executor("paper")
pos = ex.open(slug="btc-updown-5m-123", asset="btc", side=entry.side,
              token_id="tok_up", sized=sized)
ledger.on_open(pos.usd)
# Simulate a winning exit at 0.62.
exit_price = 0.62
pnl = pos.realized_usd(exit_price)
ledger.on_close(Trade("btc-updown-5m-123", "btc", "UP", pos.shares,
                      pos.entry, exit_price, pnl, "take_profit"),
                pos.shares * exit_price)
print(f"4) {ledger.summary([])}")
assert ledger.cash > 100.0, "winning trade should grow the $100 bankroll"

# Config validation: paper needs no keys; live without keys must fail.
import os
os.environ.update({"MODE": "paper", "STRATEGY": "oracle_lag_pro", "PAPER_BANKROLL": "100"})
cfg = Config.load()
assert cfg.paper_bankroll == 100.0 and not cfg.is_live
try:
    os.environ["MODE"] = "live"
    Config.load()
    raise AssertionError("live without keys should have raised")
except ValueError as e:
    print(f"5) live-guard works: {e}")

print("\nALL SELF-TESTS PASSED")
