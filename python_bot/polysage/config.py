"""Central configuration, loaded once from the environment / .env file.

Paper mode reads NO secrets. Live mode additionally requires POLY_PRIVATE_KEY
and POLY_FUNDER. We validate eagerly so a misconfigured live run fails loudly
at startup instead of silently doing nothing.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List

try:
    from dotenv import load_dotenv

    load_dotenv()  # populate os.environ from a local .env if present
except ImportError:  # python-dotenv is optional; env vars still work without it
    pass


# Polymarket CLOB REST host and the Gamma discovery API.
CLOB_HOST = "https://clob.polymarket.com"
GAMMA_HOST = "https://gamma-api.polymarket.com"

# Gaussian model constant — per-window volatility of the normalized move.
# z = oracle_delta / (SIGMA * sqrt(time_left / 300)); P_up = Phi(z).
SIGMA = 0.0028

# Binance trade-stream symbols for every asset we know how to trade.
BINANCE_SYMBOLS = {
    "btc": "btcusdt",
    "eth": "ethusdt",
    "sol": "solusdt",
    "xrp": "xrpusdt",
    "doge": "dogeusdt",
    "bnb": "bnbusdt",
}

VALID_STRATEGIES = (
    "four_minute_rule",
    "oracle_lag",
    "oracle_lag_pro",
    "oracle_fusion",
    "oracle_quant",
)


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _get_float(name: str, default: float) -> float:
    raw = _get(name)
    return float(raw) if raw else default


def _get_int(name: str, default: int) -> int:
    raw = _get(name)
    return int(raw) if raw else default


@dataclass
class Config:
    mode: str = "paper"
    strategy: str = "oracle_quant"
    assets: List[str] = field(default_factory=lambda: ["btc", "eth", "sol", "xrp"])

    # Live auth (unused / empty in paper mode).
    private_key: str = ""
    funder: str = ""
    signature_type: int = 3
    chain_id: int = 137

    # Risk / sizing.
    paper_bankroll: float = 100.0
    notional_per_trade: float = 5.0
    # When equity drops below this, size each trade as equity / max positions
    # instead of the fixed notional (keeps a small account from over-betting).
    small_account_equity: float = 20.0
    daily_loss_limit: float = -5.0
    max_concurrent_positions: int = 4
    small_stake_mode: str = "floor"  # "floor" | "skip"

    # Paper-realism toggle. When True (default), paper fills pay the modeled
    # spread + slippage + fee from costs.py, matching live frictions. Set False
    # only to reproduce the old "optimistic" fills.
    realistic_fills: bool = True

    @property
    def is_live(self) -> bool:
        return self.mode == "live"

    @classmethod
    def load(cls) -> "Config":
        assets = [a.strip().lower() for a in _get("ASSETS", "btc,eth,sol,xrp").split(",") if a.strip()]
        cfg = cls(
            mode=_get("MODE", "paper").lower(),
            strategy=_get("STRATEGY", "oracle_quant").lower(),
            assets=assets,
            private_key=_get("POLY_PRIVATE_KEY"),
            funder=_get("POLY_FUNDER"),
            signature_type=_get_int("POLY_SIGNATURE_TYPE", 3),
            chain_id=_get_int("CHAIN_ID", 137),
            paper_bankroll=_get_float("PAPER_BANKROLL", 100.0),
            notional_per_trade=_get_float("NOTIONAL_PER_TRADE", 5.0),
            small_account_equity=_get_float("SMALL_ACCOUNT_EQUITY", 20.0),
            daily_loss_limit=_get_float("DAILY_LOSS_LIMIT", -5.0),
            max_concurrent_positions=_get_int("MAX_CONCURRENT_POSITIONS", 4),
            small_stake_mode=_get("SMALL_STAKE_MODE", "floor").lower(),
            realistic_fills=_get("REALISTIC_FILLS", "true").lower() not in ("0", "false", "no"),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.mode not in ("paper", "live"):
            raise ValueError(f"MODE must be 'paper' or 'live', got {self.mode!r}")
        if self.strategy not in VALID_STRATEGIES:
            raise ValueError(
                f"STRATEGY must be one of {VALID_STRATEGIES}, got {self.strategy!r}"
            )
        unknown = [a for a in self.assets if a not in BINANCE_SYMBOLS]
        if unknown:
            raise ValueError(
                f"Unknown asset(s) {unknown}; supported: {sorted(BINANCE_SYMBOLS)}"
            )
        if self.is_live:
            if not self.private_key:
                raise ValueError("LIVE mode requires POLY_PRIVATE_KEY")
            if not self.funder:
                raise ValueError("LIVE mode requires POLY_FUNDER (collateral address)")
            if self.signature_type not in (0, 1, 2, 3):
                raise ValueError("POLY_SIGNATURE_TYPE must be 0, 1, 2 or 3")
