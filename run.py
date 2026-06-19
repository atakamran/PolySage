#!/usr/bin/env python3
"""PolySage Python bot — entrypoint.

Usage:
    python run.py sim       # SIMULATION: watch the $100 paper bot on synthetic
                            #   markets (no network/keys). Best first run.
    python run.py watch     # print live signals from REAL data, place NO trades
    python run.py trade     # run the active strategy (paper or live per MODE)
    python run.py reset     # reset the saved paper account to the bankroll

  Live connection (need POLY_PRIVATE_KEY + POLY_FUNDER in .env):
    python run.py auth      # derive + cache L2 API creds from your key, verify
    python run.py auth --refresh   # force re-derive / rotate the cached L2 creds
    python run.py approve   # set the USDC allowance so live orders can fill
    python run.py balance   # READ-ONLY: print your live on-chain USDC balance

Overrides (work on any command, no need to edit .env):
    --strategy four_minute_rule|oracle_lag|oracle_lag_pro|oracle_fusion|
Examples:
    python run.py trade --strategy oracle_fusion --bankroll 250
    python run.py sim --strategy four_minute_rule --windows 200 --seed 42

Configuration comes from the environment / a local .env file (see .env.example).
The safe path is:  watch  ->  trade with MODE=paper  ->  trade with MODE=live.
"""
from __future__ import annotations

import sys
import time

from polysage.bot import Bot
from polysage.config import VALID_STRATEGIES, Config
from polysage.feeds import BinanceFeed, discover_markets, refresh_book
from polysage.signals import compute_signal
from polysage.strategies import get_strategy


def _flag(argv, name, cast, default):
    """Read `--name value` from argv, cast it, else return default."""
    if name in argv:
        try:
            return cast(argv[argv.index(name) + 1])
        except (IndexError, ValueError):
            print(f"[warn] bad value for {name}, using default {default}")
    return default


def apply_overrides(cfg: Config, argv) -> Config:
    """Let CLI flags override .env: --strategy, --bankroll, --assets, --mode."""
    cfg.strategy = _flag(argv, "--strategy", str, cfg.strategy).lower()
    cfg.paper_bankroll = _flag(argv, "--bankroll", float, cfg.paper_bankroll)
    cfg.notional_per_trade = _flag(argv, "--notional", float, cfg.notional_per_trade)
    cfg.mode = _flag(argv, "--mode", str, cfg.mode).lower()
    assets = _flag(argv, "--assets", str, "")
    if assets:
        cfg.assets = [a.strip().lower() for a in assets.split(",") if a.strip()]
    cfg.validate()
    return cfg


def cmd_watch(cfg: Config) -> None:
    """Print the live signal core for every active market — no trading."""
    print(f"[watch] strategy={cfg.strategy}  assets={','.join(cfg.assets)}  (no orders)")
    feed = BinanceFeed(cfg.assets)
    feed.start()
    strategy = get_strategy(cfg.strategy)
    markets: dict = {}
    time.sleep(3)

    while True:
        discover_markets(cfg.assets, feed.spot, markets)
        now = time.time()
        for slug, market in list(markets.items()):
            if market.t_end < now:
                continue
            refresh_book(market)
            spot = feed.spot.get(market.asset)
            if spot is None:
                continue
            s = compute_signal(
                asset=market.asset, spot_now=spot, ptb=market.ptb,
                yes_price=market.yes_price, no_price=market.no_price,
                time_left=market.t_end - now, liquidity=market.liquidity,
                sigma=feed.vol.sigma(market.asset),
                cost=max(market.yes_spread / 2.0, 0.004),
            )
            entry = strategy.entry(s)
            flag = f" <== ENTER {entry.side}" if entry else ""
            print(f"{market.asset:>4} t={s.time_left:5.0f}s  "
                  f"delta={s.oracle_delta * 100:+.3f}%  Pup={s.p_up:.3f}  σ={s.sigma:.4f}  "
                  f"yes={s.yes_price:.3f} netUP={s.net_edge_up:+.3f} "
                  f"netDN={s.net_edge_no:+.3f}{flag}")
        time.sleep(2)


def cmd_trade(cfg: Config) -> None:
    Bot(cfg).start()


def cmd_balance(cfg: Config) -> None:
    """READ-ONLY: print the live on-chain USDC collateral balance, then exit.

    Places no orders and starts no trading loop — it only authenticates and
    queries the balance, so it's safe to run for verifying live credentials
    without flipping MODE=live.
    """
    if not _require_live_creds(cfg, "balance"):
        return
    from polysage.auth import build_live_client
    from polysage.executor import Executor

    try:
        client = build_live_client(cfg)
    except Exception as exc:
        print(f"[balance] could not build live client: {exc}")
        return
    bal = Executor("live", client,
                   signature_type=cfg.signature_type).live_collateral_usd()
    if bal is None:
        print("[balance] could not read balance (see any errors above). "
              "Check POLY_FUNDER and POLY_SIGNATURE_TYPE match your login.")
    else:
        print(f"[balance] USDC collateral: ${bal:.2f}   (funder {cfg.funder})")


def _require_live_creds(cfg: Config, what: str) -> bool:
    """Shared guard: both POLY_PRIVATE_KEY and POLY_FUNDER must be set."""
    if not cfg.private_key or not cfg.funder:
        print(f"[{what}] need both POLY_PRIVATE_KEY and POLY_FUNDER set in .env")
        if not cfg.funder:
            print("  POLY_FUNDER is empty — it's your public 0x deposit/proxy "
                  "address from the Polymarket Deposit screen (not a secret).")
        return False
    return True


def cmd_auth(cfg: Config, argv) -> None:
    """Authenticate with a single private key and derive/cache L2 API creds.

    Mirrors the Polymarket CLI's single-key flow: the EOA key signs (L1), and
    L2 API creds are derived from it. We cache them to data/l2_creds.json so the
    next run reuses them; pass --refresh to force a re-derive (rotation). This
    places NO orders — it's the safe way to confirm your key connects.
    """
    if not _require_live_creds(cfg, "auth"):
        return
    from polysage.auth import build_live_client, eoa_address

    refresh = "--refresh" in argv
    print(f"[auth] signing address (EOA) = {eoa_address(cfg.private_key)}")
    try:
        build_live_client(cfg, refresh=refresh)
    except Exception as exc:
        print(f"[auth] FAILED to authenticate: {exc}")
        print("  Check POLY_PRIVATE_KEY is correct and POLY_SIGNATURE_TYPE "
              "matches how you log in to Polymarket (1 for email/Gmail/Magic, "
              "2 for MetaMask/browser, 0 for a raw EOA).")
        return
    print("[auth] OK — connected to Polymarket CLOB. Creds cached in "
          "data/l2_creds.json. Next: 'python run.py approve' then 'balance'.")


def cmd_approve(cfg: Config) -> None:
    """Set the USDC collateral allowance so live orders can actually fill.

    The exchange cannot pull your USDC until you grant an allowance (the CLI's
    `approve set`). Run this once per wallet before trading live. Places no
    trades. For a raw EOA (signature type 0) this needs a little POL for gas.
    """
    if not _require_live_creds(cfg, "approve"):
        return
    from polysage.auth import build_live_client, ensure_allowances

    try:
        client = build_live_client(cfg)
    except Exception as exc:
        print(f"[approve] could not authenticate: {exc}")
        return
    ok = ensure_allowances(client, cfg)
    print("[approve] done." if ok else "[approve] allowance NOT set — see error above.")


def cmd_reset(cfg: Config) -> None:
    """Reset the persistent paper account back to the starting bankroll."""
    import os
    from polysage.ledger import Ledger

    data_dir = os.path.join(os.path.dirname(__file__), "data")
    state_path = os.path.join(data_dir, "paper_account.json")
    fresh = Ledger(starting_cash=cfg.paper_bankroll)
    fresh.save(state_path)
    print(f"[reset] paper account reset to ${cfg.paper_bankroll:.2f}")
    print(f"        ({state_path})")


def cmd_calibrate(cfg: Config, argv) -> None:
    """Real-outcome calibration harness (READ-ONLY: no keys, no orders).

      python run.py calibrate record  [--minutes N] [--decision-t 180]
      python run.py calibrate analyze [--strategy ..] [--shares 5]
                                       [--net-edge X] [--p-conf Y] [--bankroll 50]

    `record` observes live windows and labels each with the REAL Gamma oracle
    outcome; `analyze` measures calibration, paper self-grading bias, and the
    strategy's true expectancy + a sweep of the entry thresholds.
    """
    from polysage import calibrate

    # argv is the full token list, e.g. ["calibrate", "record", "--minutes", ..].
    sub = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else "analyze"
    if sub == "record":
        minutes = _flag(argv, "--minutes", float, None)
        decision_t = _flag(argv, "--decision-t", float, 180.0)
        calibrate.Recorder(cfg.assets, decision_t=decision_t).run(minutes=minutes)
    elif sub == "analyze":
        calibrate.analyze(
            strategy_name=_flag(argv, "--strategy", str, cfg.strategy).lower(),
            shares=_flag(argv, "--shares", float, 5.0),
            net_edge_min=_flag(argv, "--net-edge", float, None),
            p_conf=_flag(argv, "--p-conf", float, None),
            bankroll=_flag(argv, "--bankroll", float, cfg.paper_bankroll))
    else:
        print("usage: python run.py calibrate [record|analyze] ...")


def cmd_sim(cfg: Config, argv) -> None:
    from polysage.sim import Simulator

    def opt(flag, default, cast):
        if flag in argv:
            try:
                return cast(argv[argv.index(flag) + 1])
            except (IndexError, ValueError):
                pass
        return default

    windows = opt("--windows", 40, int)
    seed = opt("--seed", None, int)
    speed = opt("--speed", 120.0, float)
    Simulator(cfg, windows=windows, seed=seed, speed=speed).run()


def main() -> int:
    args = sys.argv[1:]
    # Default to `trade` when no command is given OR when the first token is a
    # flag (e.g. `python run.py --bankroll 15`), so flag-only invocations run the
    # bot instead of being mistaken for an unknown command.
    command = args[0] if (args and not args[0].startswith("-")) else "trade"

    try:
        cfg = Config.load()
        cfg = apply_overrides(cfg, args)
    except ValueError as exc:
        from polysage.logx import init_logging
        init_logging(to_file=False)
        print(f"[config error] {exc}")
        print(f"  valid strategies: {', '.join(VALID_STRATEGIES)}")
        return 2

    # Pretty, timestamped logs (+ a teed data/logs/<mode>_*.log for the
    # long-running commands). One-shot commands stay terminal-only.
    from polysage.logx import init_logging
    long_running = command in ("trade", "run", "watch", "sim", "calibrate")
    log_path = init_logging(mode="live" if cfg.is_live else "paper",
                            to_file=long_running)
    if log_path:
        print(f"[log] session log -> {log_path}")

    try:
        if command == "reset":
            cmd_reset(cfg)
        elif command == "sim":
            cmd_sim(cfg, args)
        elif command == "calibrate":
            cmd_calibrate(cfg, args)
        elif command == "watch":
            cmd_watch(cfg)
        elif command == "balance":
            cmd_balance(cfg)
        elif command == "auth":
            cmd_auth(cfg, args)
        elif command == "approve":
            cmd_approve(cfg)
        elif command in ("trade", "run"):
            cmd_trade(cfg)
        else:
            print(__doc__)
            return 1
    except KeyboardInterrupt:
        print("\n[shutdown] stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
