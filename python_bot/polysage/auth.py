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

Paper mode never imports this module, so py-clob-client is only needed for live.
"""
from __future__ import annotations

from .config import CLOB_HOST, Config

_SIG_TYPE_NAMES = {
    0: "MetaMask / raw EOA",
    1: "POLY_PROXY (Polymarket proxy wallet)",
    2: "POLY_GNOSIS_SAFE (email/Magic 'deposit wallet' — usually this)",
}


def build_live_client(cfg: Config):
    """Construct, authenticate and return a ready-to-trade ClobClient."""
    # Imported lazily so paper mode has zero hard dependency on the SDK.
    from py_clob_client.client import ClobClient

    print(f"[auth] signature_type={cfg.signature_type} "
          f"({_SIG_TYPE_NAMES.get(cfg.signature_type, '?')})")
    print(f"[auth] funder (collateral holder) = {cfg.funder}")

    if cfg.signature_type in (1, 2):
        print("[auth] NOTE: if orders are rejected with a signature/'does not "
              "match' error, try the other proxy type (1<->2). If BOTH fail, this "
              "wallet likely needs ERC-1271 signing the stock library can't do — "
              "use a MetaMask/EOA wallet (type 0). Verify a $1 order fills first.")

    client = ClobClient(
        host=CLOB_HOST,
        key=cfg.private_key,
        chain_id=cfg.chain_id,
        signature_type=cfg.signature_type,
        funder=cfg.funder,
    )
    # LAYER B: derive (or fetch) the L2 API creds from the EOA key and attach them.
    client.set_api_creds(client.create_or_derive_api_creds())
    print("[auth] L2 API credentials derived and attached.")
    return client
