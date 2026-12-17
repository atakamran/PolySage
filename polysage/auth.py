"""Live authentication — build and authenticate the Polymarket CLOB client.

Two layers (get both right or live silently fails on a funded account):

  LAYER A — funding wallet + signature type. The EOA private key always SIGNS,
  but `funder` (the maker) must be the address that HOLDS the USDC.e collateral.
  Polymarket / py-order-utils define EXACTLY three signature types — there is no
  type 3:

      Login type                     signature_type   funder =
      MetaMask / raw EOA             0 (EOA)          the EOA address itself
      Gmail / email (Magic deposit)  1 (POLY_PROXY)   the PROXY / deposit addr
      MetaMask / browser (Web3)      2 (POLY_GNOSIS)  the Safe proxy address

  THE #1 LIVE BUG is the wrong signature type. For a Gmail/Magic account the EOA
  signs (and must match the derived API key) while the proxy/deposit wallet holds
  the collateral — so signature_type=1 (POLY_PROXY) with funder=proxy is correct.
  Using a non-existent type (the old "3 / POLY_1271") makes the exchange treat
  the order as ERC-1271 and expect the funder *contract* to be the signer, which
  mismatches the EOA-owned API key; the CLOB then rejects with "the order signer
  address has to be the address of the API KEY".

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

from .live import retire

import json
import os
from typing import Optional

from .config import CLOB_HOST, Config

# Where derived L2 API creds are cached between runs (git-ignored data dir).
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
_CREDS_PATH = os.path.join(_DATA_DIR, "l2_creds.json")

_SIG_TYPE_NAMES = {
    0: "EOA (MetaMask / raw private-key wallet)",
    1: "POLY_PROXY (email/Gmail/Magic deposit wallet — usually this)",
    2: "POLY_GNOSIS_SAFE (MetaMask / browser Web3 login)",
}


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


@retire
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

    # "Just the private key" flow: when POLY_FUNDER is not explicitly set, derive
    # the Polymarket Safe/Proxy wallets from the key and auto-pick whichever holds
    # USDC.e on Polygon (exactly what clients like Bullpen do internally). An
    # explicit POLY_FUNDER always wins, so power users can still pin a wallet.
    if not os.getenv("POLY_FUNDER", "").strip():
        from .proxy import detect_funder
        eoa = eoa_address(cfg.private_key)
        sig_type, funder, _bal = detect_funder(eoa, verbose=verbose)
        cfg.signature_type, cfg.funder = sig_type, funder

    if verbose:
        print(f"[auth] signature_type={cfg.signature_type} "
              f"({_SIG_TYPE_NAMES.get(cfg.signature_type, '?')})")
        print(f"[auth] funder (collateral holder) = {cfg.funder}")

    if cfg.signature_type in (1, 2) and verbose:
        print("[auth] NOTE: the EOA signs and must match the derived API key; the "
              "funder/proxy holds the USDC. If orders are rejected with a signer / "
              "'does not match' error, switch the proxy type (1 for email/Gmail/"
              "Magic, 2 for MetaMask/browser Web3). Verify a $1 order fills first.")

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


@retire
def ensure_allowances(client, cfg: Config, verbose: bool = True) -> bool:
    """Set the collateral (USDC) allowance so live orders can actually fill.

    Equivalent to the CLI's ``approve set``: without an allowance, the exchange
    cannot pull your USDC and every order is rejected. For Magic/proxy wallets
    (signature types 1/2) the SDK drives this through the gasless relayer; for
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
