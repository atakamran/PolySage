"""Live auth for Polymarket V2 — the deposit-wallet / signature_type 3 flow.

This is the path for accounts whose collateral (pUSD) sits in a *deposit wallet*
(POLY_1271). It is NOT the same as the v1 EOA/Proxy/Safe flow in ``auth.py``:

  * collateral is pUSD held by the deposit wallet (derived from the EOA), not
    USDC.e held by the EOA/proxy,
  * orders are signed with ``SignatureTypeV2.POLY_1271`` (3) and BOTH maker and
    signer are the deposit wallet,
  * the SDK is ``py_clob_client_v2`` (the v1 ``py_clob_client`` order builder
    rejects type 3).

Prereqs (all already true for a wallet funded via the Polymarket UI / Bullpen):
the deposit wallet is deployed, holds pUSD, and has approved the V2 exchanges.
We only derive creds, sync the CLOB balance cache, and trade.
"""
from __future__ import annotations

from .live import retire

import json
import os

from .config import CLOB_HOST, Config
from .proxy import derive_deposit_wallet

# Cache v2 L2 creds separately from v1 so the two never collide.
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
_CREDS_PATH = os.path.join(_DATA_DIR, "l2_creds_v2.json")


def _eoa(private_key: str) -> str:
    from eth_account import Account
    return Account.from_key(private_key).address


def _load_cached_creds(address: str):
    from py_clob_client_v2 import ApiCreds
    try:
        with open(_CREDS_PATH, "r", encoding="utf-8") as fh:
            rec = json.load(fh).get(address.lower())
    except (OSError, ValueError):
        return None
    if not rec:
        return None
    try:
        return ApiCreds(api_key=rec["api_key"], api_secret=rec["api_secret"],
                        api_passphrase=rec["api_passphrase"])
    except KeyError:
        return None


def _save_cached_creds(address: str, creds) -> None:
    os.makedirs(_DATA_DIR, exist_ok=True)
    blob = {}
    if os.path.exists(_CREDS_PATH):
        try:
            with open(_CREDS_PATH, "r", encoding="utf-8") as fh:
                blob = json.load(fh)
        except (OSError, ValueError):
            blob = {}
    blob[address.lower()] = {"api_key": creds.api_key, "api_secret": creds.api_secret,
                             "api_passphrase": creds.api_passphrase}
    with open(_CREDS_PATH, "w", encoding="utf-8") as fh:
        json.dump(blob, fh, indent=2)


def _mask(secret: str) -> str:
    if not secret or len(secret) <= 8:
        return "****"
    return f"{secret[:4]}…{secret[-4:]}"


@retire
def build_live_client_v2(cfg: Config, *, refresh: bool = False, verbose: bool = True):
    """Build an authenticated v2 ClobClient for the deposit-wallet (type 3) flow.

    Returns ``(client, deposit_wallet)``. The deposit wallet is derived from the
    key (or taken from POLY_FUNDER if explicitly set).
    """
    from py_clob_client_v2 import (ApiCreds, ClobClient, SignatureTypeV2,
                                   AssetType, BalanceAllowanceParams)

    eoa = _eoa(cfg.private_key)
    # The maker/funder MUST be the deposit wallet, never the EOA. Config's
    # __post_init__ auto-fills cfg.funder with the EOA for the v1 flow, so we
    # ignore that here and derive the deposit wallet — only an explicit POLY_FUNDER
    # (env) that differs from the EOA overrides it.
    explicit = os.getenv("POLY_FUNDER", "").strip()
    deposit_wallet = (explicit if explicit and explicit.lower() != eoa.lower()
                      else derive_deposit_wallet(eoa))

    if verbose:
        print(f"[auth-v2] signature_type=3 (POLY_1271 / deposit wallet)")
        print(f"[auth-v2] signer EOA      = {eoa}")
        print(f"[auth-v2] deposit wallet  = {deposit_wallet}  (maker + funder)")

    # L1 client (no creds yet) to derive/create the L2 API key.
    l1 = ClobClient(host=CLOB_HOST, chain_id=cfg.chain_id, key=cfg.private_key,
                    signature_type=SignatureTypeV2.POLY_1271, funder=deposit_wallet)

    creds = None if refresh else _load_cached_creds(eoa)
    if creds is None:
        creds = l1.create_or_derive_api_key()
        _save_cached_creds(eoa, creds)
        if verbose:
            print(f"[auth-v2] L2 API creds derived + cached for {eoa} "
                  f"(key {_mask(creds.api_key)}).")
    elif verbose:
        print(f"[auth-v2] L2 API creds loaded from cache for {eoa} "
              f"(key {_mask(creds.api_key)}).")

    # Full L2 client used for trading.
    client = ClobClient(host=CLOB_HOST, chain_id=cfg.chain_id, key=cfg.private_key,
                        creds=creds, signature_type=SignatureTypeV2.POLY_1271,
                        funder=deposit_wallet)

    # Sync the CLOB collateral cache for type 3, or it reports $0 and rejects
    # orders for "insufficient balance" even though pUSD is funded.
    try:
        client.update_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL,
                                   signature_type=SignatureTypeV2.POLY_1271))
        if verbose:
            print("[auth-v2] CLOB balance cache synced (type 3).")
    except Exception as exc:
        if verbose:
            print(f"[auth-v2] balance sync warning: {exc}")

    return client, deposit_wallet
