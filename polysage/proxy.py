"""Derive a Polymarket funder/maker wallet from a signer EOA — the "just the
private key" flow other clients (e.g. Bullpen) use.

Polymarket never trades from your raw EOA's balance directly unless you funded
the EOA itself. Instead, logging in deploys a deterministic wallet that HOLDS
your USDC.e and is controlled by your EOA. There are three schemes, each tied to
a CLOB ``signature_type``:

    signature_type   wallet                       funder (maker) =
    0  EOA           your raw key's address        the EOA itself
    1  POLY_PROXY    Magic/email 1167 proxy        CREATE2(proxy_factory, …)
    2  POLY_GNOSIS   browser/MetaMask Gnosis Safe  CREATE2(safe_factory, …)

The CREATE2 inputs (factory addresses + init-code hashes) are Polymarket's
published constants, mirrored from py-builder-relayer-client. Given the EOA we
can therefore compute the Safe (type 2) and Proxy (type 1) addresses with no
network call — exactly what a "paste only your key" client does internally.

``detect_funder`` then picks the right (funder, signature_type) by checking which
candidate actually holds USDC.e on Polygon, defaulting to the plain EOA (type 0).
"""
from __future__ import annotations

import json
import urllib.request
from typing import Optional, Tuple

# --- Polymarket CREATE2 constants (Polygon, chain 137) ----------------------
# Source: Polymarket/py-builder-relayer-client (constants.py + config.py).
SAFE_INIT_CODE_HASH = "0x2bce2127ff07fb632d16c8347c4ebf501f4841168bed00d9e6ef715ddb6fcecf"
PROXY_INIT_CODE_HASH = "0xd21df8dc65880a8606f09fe0ce3df9b8869287ab0b058be05aa9e8af6330a00b"
SAFE_FACTORY = "0xaacFeEa03eb1561C4e67d661e40682Bd20E3541b"
PROXY_FACTORY = "0xaB45c5A4B0c941a2F231C04C3f49182e1A254052"

# --- V2 deposit-wallet (signature_type 3 / POLY_1271) -----------------------
# The deposit wallet HOLDS pUSD and is the maker/funder for type-3 orders.
DEPOSIT_WALLET_FACTORY = "0x00000000000Fb5C9ADea0298D729A0CB3823Cc07"
DEPOSIT_WALLET_IMPLEMENTATION = "0x58CA52ebe0DadfdF531Cde7062e76746de4Db1eB"
# ERC-1967 UUPS clone init-code pieces (mirrored from py-builder-relayer-client).
_ERC1967_CONST1 = "0xcc3735a920a3ca505d382bbc545af43d6000803e6038573d6000fd5b3d6000f3"
_ERC1967_CONST2 = "0x5155f3363d3d373d3d363d7f360894a13ba1a3210667c828492db98dca3e2076"
_ERC1967_PREFIX = 0x61003D3D8160233D3973

# pUSD — Polymarket V2 collateral token on Polygon.
PUSD = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB"

# Polymarket collateral token on Polygon (USDC.e).
USDCE = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
POLYGON_RPCS = (
    "https://polygon-pokt.nodies.app",
    "https://polygon-bor-rpc.publicnode.com",
    "https://polygon-rpc.com",
)


def _create2(bytecode_hash: str, deployer: str, salt: bytes) -> str:
    from eth_utils import keccak, to_bytes, to_checksum_address
    bh = bytecode_hash[2:] if bytecode_hash.startswith("0x") else bytecode_hash
    dp = deployer[2:] if deployer.startswith("0x") else deployer
    digest = keccak(b"\xff" + to_bytes(hexstr=dp) + salt + to_bytes(hexstr=bh))
    return to_checksum_address(digest[-20:].hex())


def derive_safe(eoa: str) -> str:
    """Gnosis Safe (signature_type 2) wallet address for ``eoa``."""
    from eth_abi import encode
    from eth_utils import keccak, to_checksum_address
    a = to_checksum_address(eoa)
    salt = keccak(encode(["address"], [a]))
    return _create2(SAFE_INIT_CODE_HASH, to_checksum_address(SAFE_FACTORY), salt)


def derive_proxy(eoa: str) -> str:
    """Magic/email 1167 proxy (signature_type 1) wallet address for ``eoa``."""
    from eth_abi.packed import encode_packed
    from eth_utils import keccak, to_checksum_address
    a = to_checksum_address(eoa)
    salt = keccak(encode_packed(["address"], [a]))
    return _create2(PROXY_INIT_CODE_HASH, to_checksum_address(PROXY_FACTORY), salt)


def derive_deposit_wallet(eoa: str) -> str:
    """Polymarket V2 deposit wallet (signature_type 3 / POLY_1271) for ``eoa``.

    UUPS ERC-1967 clone deployed by the deposit-wallet factory; holds pUSD and is
    the maker/funder for type-3 orders. Mirrors py-builder-relayer-client's
    ``derive_uups_deposit_wallet``.
    """
    from eth_abi import encode
    from eth_utils import keccak, to_bytes, to_checksum_address
    owner = to_checksum_address(eoa)
    factory = to_checksum_address(DEPOSIT_WALLET_FACTORY)
    impl = to_checksum_address(DEPOSIT_WALLET_IMPLEMENTATION)
    wallet_id = to_bytes(hexstr=owner).rjust(32, b"\x00")
    args = encode(["address", "bytes32"], [factory, wallet_id])
    n = len(args)
    combined = (_ERC1967_PREFIX + (n << 56)).to_bytes(10, "big")
    init_code = (combined + to_bytes(hexstr=impl) + to_bytes(hexstr="0x6009")
                 + to_bytes(hexstr=_ERC1967_CONST2) + to_bytes(hexstr=_ERC1967_CONST1)
                 + args)
    bytecode_hash = "0x" + keccak(init_code).hex()
    return _create2(bytecode_hash, factory, keccak(args))


def candidates(eoa: str) -> list[Tuple[int, str]]:
    """All (signature_type, funder) pairs to try, EOA first."""
    return [(0, eoa), (1, derive_proxy(eoa)), (2, derive_safe(eoa))]


def _usdce_balance(address: str, rpc: str) -> Optional[float]:
    """USDC.e balance (dollars) of ``address`` on Polygon, or None on error."""
    data = "0x70a08231" + address.lower().replace("0x", "").rjust(64, "0")
    payload = {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
               "params": [{"to": USDCE, "data": data}, "latest"]}
    req = urllib.request.Request(
        rpc, json.dumps(payload).encode(),
        {"Content-Type": "application/json", "User-Agent": "polysage"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = json.load(r).get("result")
        return int(raw, 16) / 1e6 if raw and raw not in ("0x", "") else 0.0
    except Exception:
        return None


def _pick_rpc() -> Optional[str]:
    for rpc in POLYGON_RPCS:
        payload = {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}
        req = urllib.request.Request(
            rpc, json.dumps(payload).encode(),
            {"Content-Type": "application/json", "User-Agent": "polysage"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                if "result" in json.load(r):
                    return rpc
        except Exception:
            continue
    return None


def detect_funder(eoa: str, *, verbose: bool = True) -> Tuple[int, str, Optional[float]]:
    """Return the (signature_type, funder, usdce_balance) to trade with.

    Checks the on-chain USDC.e balance of the EOA, the derived proxy and the
    derived Safe, and returns whichever holds collateral. Falls back to the plain
    EOA (type 0) when nothing is funded or the chain can't be reached — so a brand
    new / empty key still produces a usable (and honest) config.
    """
    rpc = _pick_rpc()
    if rpc is None:
        if verbose:
            print("[funder] no Polygon RPC reachable; defaulting to EOA (type 0).")
        return (0, eoa, None)

    best: Tuple[int, str, float] = (0, eoa, -1.0)
    for sig_type, addr in candidates(eoa):
        bal = _usdce_balance(addr, rpc)
        if verbose:
            shown = "ERR" if bal is None else f"${bal:.2f}"
            label = {0: "EOA  ", 1: "proxy", 2: "safe "}[sig_type]
            print(f"[funder] type {sig_type} {label} {addr}  USDC.e={shown}")
        if bal is not None and bal > best[2]:
            best = (sig_type, addr, bal)

    sig_type, funder, bal = best
    if bal <= 0:
        if verbose:
            print("[funder] no derived wallet holds USDC.e on Polygon; using EOA "
                  "(type 0). Fund one of the addresses above to trade.")
        return (0, eoa, 0.0)
    if verbose:
        print(f"[funder] auto-selected signature_type={sig_type} funder={funder} "
              f"(holds ${bal:.2f} USDC.e).")
    return (sig_type, funder, bal)
