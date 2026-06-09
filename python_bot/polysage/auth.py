"""Live authentication — build and authenticate the Polymarket CLOB client.

Two layers (get both right or live silently fails on a funded account):

  LAYER A — funding wallet + signature type. The EOA private key always SIGNS,
  but `funder` (the maker) must be the address that HOLDS the USDC.e collateral:

      Login type                     signature_type   funder =
      MetaMask / raw EOA             0                the EOA address itself
      Older browser proxy / contract 1                the contract-wallet addr
      Gnosis Safe                    2                the Safe proxy address
      Gmail / email (Magic deposit)  3 (POLY_1271)    the PROXY / deposit addr

  THE #1 LIVE BUG is signer != funder. For Gmail/Magic (3), proxy (1) and Safe
  (2) the collateral sits in the proxy/deposit wallet, so `funder` must be that
  address while the EOA key signs.

  LAYER B — L2 API credentials, derived once from the EOA key. They authenticate
  the REST channel; orders are additionally EIP-712 signed by the EOA key.

Mirrors what the official Polymarket CLI does with a single private key:
  * the EOA private key signs everything (L1),
  * L2 API creds (key / secret / passphrase) are *derived* from that one key via
    create_or_derive_api_creds() — the SDK equivalent of the CLI's
    `create_or_derive_api_key` (GET /auth/derive-api-key, else POST /auth/api-key),
  * here we additionally CACHE those derived creds to disk and support a forced
    REFRESH (re-derive / rotate), which the Rust CLI does not do.

Paper mode never imports this module, so py-clob-client is only needed for live.
"""
from __future__ import annotations

import json
import os
from typing import Optional

from .config import CLOB_HOST, Config

# Where derived L2 API creds are cached between runs (git-ignored data dir).
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
_CREDS_PATH = os.path.join(_DATA_DIR, "l2_creds.json")

_SIG_TYPE_NAMES = {
    0: "MetaMask / raw EOA",
    1: "POLY_PROXY (Polymarket proxy wallet)",
    2: "POLY_GNOSIS_SAFE (older email/Magic 'deposit wallet')",
    3: "POLY_1271 (email/Gmail/Magic deposit wallet — usually this)",
}


def _enable_poly_1271_order_signing() -> None:
    """Allow signatureType=3 (POLY_1271) orders to be BUILT and SIGNED.

    py-order-utils 0.3.2 (the latest) hard-rejects signatureType 3 in
    OrderBuilder._validate_inputs — its allow-list is only [EOA(0), POLY_PROXY(1),
    POLY_GNOSIS_SAFE(2)] — so create_order() raises ValidationException("Invalid
    order inputs") for email/Gmail/Magic (1271) wallets, even though the CLOB
    REST API and balance reads accept type 3 fine.

    The signing math is IDENTICAL for every type: an ECDSA signature over the
    EIP-712 order hash, produced by the EOA key. `signatureType` is only a field
    in the order struct telling Polymarket HOW to verify it (type 3 -> verify via
    ERC-1271 against the funder/maker contract). So we simply widen the allow-list
    to include 3. This is a targeted validator patch, not a change to the signature
    itself. Applied once, idempotently.
    """
    from py_order_utils.builders import order_builder as _ob
    if getattr(_ob.OrderBuilder, "_poly1271_patched", False):
        return
    from py_order_utils.model.sides import BUY as _BUY, SELL as _SELL

    def _validate_inputs(self, data) -> bool:  # noqa: ANN001
        return not (
            data.maker is None
            or data.tokenId is None
            or data.makerAmount is None
            or data.takerAmount is None
            or data.side is None
            or data.side not in [_BUY, _SELL]
            or not data.feeRateBps.isnumeric()
            or int(data.feeRateBps) < 0
            or not data.nonce.isnumeric()
            or int(data.nonce) < 0
            or not data.expiration.isnumeric()
            or int(data.expiration) < 0
            or data.signatureType is None
            or data.signatureType not in [0, 1, 2, 3]  # 3 = POLY_1271 added
        )

    _ob.OrderBuilder._validate_inputs = _validate_inputs
    _ob.OrderBuilder._poly1271_patched = True
    print("[auth] enabled POLY_1271 (type 3) order signing "
          "(py-order-utils validator widened to allow signatureType 3).")


def eoa_address(private_key: str) -> str:
    """Public EOA address that the private key signs as (NOT the funder)."""
    from eth_account import Account
    return Account.from_key(private_key).address


def _load_cached_creds(address: str):
    """Return cached ApiCreds for this EOA address, or None.

    Creds are keyed by signing address so a different key never reuses stale
    creds. Any read/parse error is treated as "no cache" (we just re-derive).
    """
    from py_clob_client.clob_types import ApiCreds
    try:
        with open(_CREDS_PATH, "r", encoding="utf-8") as fh:
            blob = json.load(fh)
    except (OSError, ValueError):
        return None
    rec = blob.get(address.lower())
    if not rec:
        return None
    try:
        return ApiCreds(
            api_key=rec["api_key"],
            api_secret=rec["api_secret"],
            api_passphrase=rec["api_passphrase"],
        )
    except KeyError:
        return None


def _save_cached_creds(address: str, creds) -> None:
    """Persist derived creds for this EOA address (merging with any existing)."""
    os.makedirs(_DATA_DIR, exist_ok=True)
    blob = {}
    if os.path.exists(_CREDS_PATH):
        try:
            with open(_CREDS_PATH, "r", encoding="utf-8") as fh:
                blob = json.load(fh)
        except (OSError, ValueError):
            blob = {}
    blob[address.lower()] = {
        "api_key": creds.api_key,
        "api_secret": creds.api_secret,
        "api_passphrase": creds.api_passphrase,
    }
    with open(_CREDS_PATH, "w", encoding="utf-8") as fh:
        json.dump(blob, fh, indent=2)
    # Best-effort lock-down on POSIX; Windows ignores chmod bits.
    try:
        os.chmod(_CREDS_PATH, 0o600)
    except OSError:
        pass


def build_live_client(cfg: Config, *, refresh: bool = False, verbose: bool = True):
    """Construct, authenticate and return a ready-to-trade ClobClient.

    L2 credential lifecycle (the "derive + refresh" the official CLI relies on,
    extended here with on-disk caching):
      1. derive the EOA address from the single private key,
      2. unless ``refresh``, reuse cached L2 creds for that address if present,
      3. otherwise call create_or_derive_api_creds() — derives existing creds or
         creates them on first use — and cache the result for next run.
    """
    # Imported lazily so paper mode has zero hard dependency on the SDK.
    from py_clob_client.client import ClobClient

    if verbose:
        print(f"[auth] signature_type={cfg.signature_type} "
              f"({_SIG_TYPE_NAMES.get(cfg.signature_type, '?')})")
        print(f"[auth] funder (collateral holder) = {cfg.funder}")

    # Email/Gmail (POLY_1271) accounts need the order-signing validator widened.
    if cfg.signature_type == 3:
        _enable_poly_1271_order_signing()

    if cfg.signature_type in (1, 2, 3) and verbose:
        print("[auth] NOTE: if orders are rejected with a signature/'does not "
              "match' error, try a different proxy type (3 for email/Gmail/Magic, "
              "1 or 2 for older proxy/Safe wallets). Verify a $1 order fills first.")

    client = ClobClient(
        host=CLOB_HOST,
        key=cfg.private_key,
        chain_id=cfg.chain_id,
        signature_type=cfg.signature_type,
        funder=cfg.funder,
    )
    # NOTE: do NOT override the L1/L2 auth headers' POLY_ADDRESS to the funder.
    # L1 auth (create/derive API key) is signed by the EOA and must carry the EOA
    # address, or Polymarket returns 401 "Invalid L1 Request headers". The SDK
    # already routes the funder correctly via the `funder=` constructor arg above.

    # LAYER B: load cached L2 creds, or derive (and cache) them from the EOA key.
    address = eoa_address(cfg.private_key)
    creds = None if refresh else _load_cached_creds(address)
    if creds is not None:
        client.set_api_creds(creds)
        if verbose:
            print(f"[auth] L2 API credentials loaded from cache for {address} "
                  f"(key {_mask(creds.api_key)}).")
    else:
        creds = client.create_or_derive_api_creds()
        client.set_api_creds(creds)
        _save_cached_creds(address, creds)
        if verbose:
            verb = "re-derived (refresh)" if refresh else "derived"
            print(f"[auth] L2 API credentials {verb} and cached for {address} "
                  f"(key {_mask(creds.api_key)}).")
    return client


def _mask(secret: str) -> str:
    """Show only the first/last 4 chars of a secret for safe logging."""
    if not secret or len(secret) <= 8:
        return "****"
    return f"{secret[:4]}…{secret[-4:]}"


def ensure_allowances(client, cfg: Config, verbose: bool = True) -> bool:
    """Set the collateral (USDC) allowance so live orders can actually fill.

    Equivalent to the CLI's ``approve set``: without an allowance, the exchange
    cannot pull your USDC and every order is rejected. For Magic/proxy wallets
    (signature types 1/2/3) the SDK drives this through the gasless relayer; for
    a raw EOA (type 0) it triggers an on-chain approval that needs a little POL
    (MATIC) for gas. Returns True on success.
    """
    from py_clob_client.clob_types import AssetType, BalanceAllowanceParams
    try:
        params = BalanceAllowanceParams(
            asset_type=AssetType.COLLATERAL,
            signature_type=cfg.signature_type,
        )
        resp = client.update_balance_allowance(params)
        if verbose:
            print(f"[approve] collateral allowance updated: {resp}")
        return True
    except Exception as exc:
        if verbose:
            print(f"[approve] failed to update allowance: {exc}")
        return False
