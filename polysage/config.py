"""Central configuration, loaded once from the environment / .env file.

Paper mode reads NO secrets. Live mode requires ONLY POLY_PRIVATE_KEY: the key
signs orders AND its own EOA address holds the USDC collateral, so the funder is
derived automatically from the key. (Polymarket's old "Version 1" auth, which
needed a separate POLY_FUNDER + POLY_SIGNATURE_TYPE, is deprecated.) We validate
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
    "dip_snipe",
    "penny_dip",
    "spike_x20",
)


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _get_float(name: str, default: float) -> float:
    raw = _get(name)
    return float(raw) if raw else default


def _get_int(name: str, default: int) -> int:
    raw = _get(name)
    return int(raw) if raw else default


def _eoa_of(private_key: str) -> str:
    """EOA address a private key signs as (for validating funder vs signer)."""
    from eth_account import Account
    return Account.from_key(private_key).address


@dataclass
class Config:
    mode: str = "paper"
    strategy: str = "oracle_quant"
    assets: List[str] = field(default_factory=lambda: ["btc", "eth", "sol", "xrp"])

    # Live auth (unused / empty in paper mode).
    private_key: str = ""
    funder: str = ""
    signature_type: int = 1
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

    # --- Equity-tiered position sizing (the "ladder") --------------------
    # Risk this fraction of current EQUITY per trade (e.g. 0.03 = 3%), then
    # clamp to [$1 Polymarket minimum, max_notional]. So $15 -> ~$0.45 floored
    # to $1; $100 -> $3; $200 -> $5 (cap). Set risk_per_trade_pct=0 to fall back
    # to the flat NOTIONAL_PER_TRADE.
    risk_per_trade_pct: float = 0.03
    max_notional: float = 5.0  # hard cap on any single trade's notional
    # Minimum collateral spent per trade, in dollars. Every opened trade is at
    # least this big (overrides Kelly/ladder/share-min when they'd be smaller).
    min_trade_usd: float = 5.0

    # --- Account-level stops (paper mode; checked on equity every loop) ---
    # Auto-stop + let open trades settle, then exit, once equity reaches this.
    # 0 disables. (Your "$500 auto-close" target.)
    profit_target: float = 0.0
    # Trailing high-water stop. Arms only after equity is +arm_pct above the
    # session start ("don't trigger the first time"); once armed, stops if
    # equity falls giveback_pct below its peak. 0 giveback disables.
    trailing_arm_pct: float = 0.50       # arm after +50%
    trailing_giveback_pct: float = 0.0   # 0 = disabled; e.g. 0.30 = give back 30%
    # Absolute ruin floor: stop everything if equity drops to/below this. 0 off.
    hard_floor: float = 0.0

    # Paper-realism toggle. When True (default), paper fills pay the modeled
    # spread + slippage + fee from costs.py, matching live frictions. Set False
    # only to reproduce the old "optimistic" fills.
    realistic_fills: bool = True

    def __post_init__(self) -> None:
        # v2 auth: the funder/maker auto-derives to the key's own EOA whenever
        # POLY_FUNDER is blank. Done here (not just in validate/load) so EVERY
        # construction path — including tools that build Config() directly — gets
        # a usable funder and never signs with an empty maker address. Skipped for
        # the type-3 deposit-wallet flow, where the funder is the derived deposit
        # wallet (resolved in auth_v2), NOT the EOA.
        if (self.is_live and self.private_key and not self.funder
                and not self.is_v2):
            self.funder = _eoa_of(self.private_key)

    @property
    def is_live(self) -> bool:
        return self.mode == "live"

    @property
    def is_v2(self) -> bool:
        """True for the Polymarket V2 deposit-wallet flow (signature_type 3)."""
        return self.signature_type == 3

    @classmethod
    def load(cls) -> "Config":
        assets = [a.strip().lower() for a in _get("ASSETS", "btc,eth,sol,xrp").split(",") if a.strip()]
        cfg = cls(
            mode=_get("MODE", "paper").lower(),
            strategy=_get("STRATEGY", "oracle_quant").lower(),
            assets=assets,
            private_key=_get("POLY_PRIVATE_KEY"),
            funder=_get("POLY_FUNDER"),
            signature_type=_get_int("POLY_SIGNATURE_TYPE", 0),
            chain_id=_get_int("CHAIN_ID", 137),
            paper_bankroll=_get_float("PAPER_BANKROLL", 100.0),
            notional_per_trade=_get_float("NOTIONAL_PER_TRADE", 5.0),
            small_account_equity=_get_float("SMALL_ACCOUNT_EQUITY", 20.0),
            daily_loss_limit=_get_float("DAILY_LOSS_LIMIT", -5.0),
            max_concurrent_positions=_get_int("MAX_CONCURRENT_POSITIONS", 4),
            small_stake_mode=_get("SMALL_STAKE_MODE", "floor").lower(),
            risk_per_trade_pct=_get_float("RISK_PER_TRADE_PCT", 0.03),
            max_notional=_get_float("MAX_NOTIONAL", 5.0),
            min_trade_usd=_get_float("MIN_TRADE_USD", 5.0),
            profit_target=_get_float("PROFIT_TARGET", 0.0),
            trailing_arm_pct=_get_float("TRAILING_ARM_PCT", 0.50),
            trailing_giveback_pct=_get_float("TRAILING_GIVEBACK_PCT", 0.0),
            hard_floor=_get_float("HARD_FLOOR", 0.0),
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
        if self.min_trade_usd > self.max_notional:
            raise ValueError(
                f"MIN_TRADE_USD ({self.min_trade_usd}) cannot exceed MAX_NOTIONAL "
                f"({self.max_notional}); raise MAX_NOTIONAL so trades can reach the "
                "minimum, or lower MIN_TRADE_USD."
            )
        unknown = [a for a in self.assets if a not in BINANCE_SYMBOLS]
        if unknown:
            raise ValueError(
                f"Unknown asset(s) {unknown}; supported: {sorted(BINANCE_SYMBOLS)}"
            )
        if self.is_live:
            if not self.private_key:
                raise ValueError("LIVE mode requires POLY_PRIVATE_KEY")
            # v2 auth: the private key is the only required secret. When POLY_FUNDER
            # is left blank we auto-derive the maker/funder to the key's own EOA
            # address (exactly what the py-clob-client SDK does by default). Setting
            # POLY_FUNDER + POLY_SIGNATURE_TYPE is only needed for the legacy
            # Polymarket proxy (email/Magic = 1) or Safe (browser = 2) flows where
            # the collateral sits in a separate proxy wallet.
            # Type 3 (V2 deposit wallet) needs no funder here — auth_v2 derives the
            # deposit wallet from the key. For 0/1/2 fall back to the EOA when blank.
            if not self.funder and not self.is_v2:
                self.funder = _eoa_of(self.private_key)
            if self.signature_type not in (0, 1, 2, 3):
                raise ValueError(
                    f"POLY_SIGNATURE_TYPE={self.signature_type} is invalid. Valid "
                    "types: 0 (EOA / raw private-key wallet), 1 (POLY_PROXY — "
                    "email/Gmail/Magic), 2 (POLY_GNOSIS_SAFE — browser Web3), "
                    "3 (POLY_1271 — V2 deposit wallet holding pUSD)."
                )
            if self.signature_type == 0 and self.funder.lower() != _eoa_of(self.private_key).lower():
                raise ValueError(
                    "POLY_SIGNATURE_TYPE=0 means the signing EOA itself holds the "
                    "collateral, so POLY_FUNDER must equal the EOA address derived "
                    f"from POLY_PRIVATE_KEY ({_eoa_of(self.private_key)}). Your "
                    f"POLY_FUNDER is {self.funder}; if that proxy holds your USDC, "
                    "use signature_type 1 (email/Magic) or 2 (browser) instead."
                )
