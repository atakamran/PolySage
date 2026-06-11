"""Read-only LIVE diagnostics for a Polymarket Gmail/Magic account.

Proves the whole live pipeline works WITHOUT spending anything:
  1. auth     — derive/cache L2 API creds from the private key
  2. balance  — CLOB get_balance_allowance for every signature type
  3. signing  — build + EIP-712 SIGN a real order (NEVER posts it)
  4. on-chain — USDC.e / native-USDC held by the proxy on Polygon
  5. data-api — Polymarket's own reported portfolio value

It posts NO orders and changes NO allowances. Secrets are masked.

    python tools/live_check.py
"""
from __future__ import annotations
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv
load_dotenv()

from polysage.config import Config
from polysage.auth import build_live_client, eoa_address

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
USDCE = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"   # Polymarket collateral
USDC_NATIVE = "0x3c499c542cEF5E3811e1192ce70d8cc03d5c3359"
POLY_RPCS = ["https://polygon-pokt.nodies.app", "https://rpc.ankr.com/polygon"]


def _post(url, payload, timeout=15):
    req = urllib.request.Request(url, json.dumps(payload).encode(),
                                 {**UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _get(url, timeout=15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.load(r)


def _rpc():
    for c in POLY_RPCS:
        try:
            if "result" in _post(c, {"jsonrpc": "2.0", "id": 1,
                                     "method": "eth_blockNumber", "params": []}):
                return c
        except Exception:
            pass
    return None


def _erc20(rpc, token, addr):
    data = "0x70a08231" + addr.lower().replace("0x", "").rjust(64, "0")
    r = _post(rpc, {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                    "params": [{"to": token, "data": data}, "latest"]})
    raw = r.get("result")
    return int(raw, 16) / 1e6 if raw and raw not in ("0x", "") else None


def _first_live_token():
    """Return one currently-open updown-5m token id (for the signing test)."""
    import time
    from datetime import datetime, timezone
    now = time.time()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        evs = _get(f"https://gamma-api.polymarket.com/events?closed=false"
                   f"&end_date_min={now_iso}&limit=100&order=endDate&ascending=true")
    except Exception:
        return None
    for ev in evs:
        slug = ev.get("slug", "")
        if "-updown-5m-" not in slug:
            continue
        try:
            t_end = int(slug.rsplit("-", 1)[-1])
            if not (30 < t_end - now <= 310):
                continue
            return json.loads(ev["markets"][0]["clobTokenIds"])[0], slug
        except Exception:
            continue
    return None


def _check_v2(cfg):
    """Read-only check for the V2 deposit-wallet flow (signature_type 3)."""
    from polysage.auth_v2 import build_live_client_v2
    from polysage.proxy import derive_deposit_wallet, PUSD
    from py_clob_client_v2 import (AssetType, BalanceAllowanceParams, SignatureTypeV2,
                                   OrderArgs, Side, PartialCreateOrderOptions)
    eoa = eoa_address(cfg.private_key)
    dw = derive_deposit_wallet(eoa)
    print("=" * 64)
    print(" LIVE CHECK — V2 deposit wallet (read-only, posts/spends nothing)")
    print("=" * 64)
    print(f" signer EOA      : {eoa}")
    print(f" deposit wallet  : {dw}  (maker + funder, holds pUSD)")
    print(f" sig_type        : 3  (POLY_1271)")

    print("\n[1] AUTH + balance sync")
    client, _ = build_live_client_v2(cfg, verbose=True)

    print("\n[2] CLOB collateral (pUSD, type 3)")
    resp = client.get_balance_allowance(BalanceAllowanceParams(
        asset_type=AssetType.COLLATERAL, signature_type=SignatureTypeV2.POLY_1271))
    bal = float(resp.get("balance", "0")) / 1e6
    approved = any(int(v) > 0 for v in (resp.get("allowances") or {}).values())
    print(f"     pUSD buying power = ${bal:.2f}   exchanges_approved={approved}")

    print("\n[3] ON-CHAIN pUSD in deposit wallet")
    rpc = _rpc()
    print(f"     deposit wallet pUSD = ${_erc20(rpc, PUSD, dw)}" if rpc
          else "     no Polygon RPC reachable.")

    print("\n[4] ORDER SIGNING (sign only, NOT posted)")
    tok = _first_live_token()
    if tok:
        token_id, slug = tok
        try:
            client.create_order(
                OrderArgs(token_id=token_id, price=0.40, size=5, side=Side.BUY),
                PartialCreateOrderOptions(tick_size="0.01"))
            print(f"     signed a type-3 BUY on {slug}: OK — NOT posted.")
        except Exception as e:
            print(f"     signing FAILED: {e}")
    else:
        print("     no open updown-5m market right now; skipped.")
    print(f"\nDone. ${bal:.2f} pUSD is live buying power — the bot can trade it.")
    return 0


def main():
    cfg = Config(mode="live",
                 private_key=os.getenv("POLY_PRIVATE_KEY", ""),
                 funder=os.getenv("POLY_FUNDER", ""),
                 signature_type=int(os.getenv("POLY_SIGNATURE_TYPE", "0")),
                 chain_id=137)
    if not cfg.private_key:
        print("Set POLY_PRIVATE_KEY in .env first.")
        return 1
    if cfg.is_v2:
        return _check_v2(cfg)
    # v2 auth: with POLY_FUNDER blank, Config auto-derives it to the key's EOA.

    eoa = eoa_address(cfg.private_key)
    print("=" * 64)
    print(" LIVE CHECK (read-only — posts nothing, spends nothing)")
    print("=" * 64)
    print(f" signer EOA : {eoa}")
    print(f" funder     : {cfg.funder}")
    print(f" sig_type   : {cfg.signature_type}  "
          f"(0 = EOA/just-the-key, 1 = Gmail/Magic proxy, 2 = browser Safe)")
    if cfg.funder.lower() == eoa.lower():
        print(" funder == signer EOA (v2 auto): collateral must sit at THIS address.")

    # 1) AUTH
    print("\n[1] AUTH")
    client = build_live_client(cfg, verbose=True)

    # 2) BALANCE for each signature type
    from py_clob_client.clob_types import AssetType, BalanceAllowanceParams
    print("\n[2] CLOB collateral balance by signature_type")
    for t in (0, 1, 2):
        try:
            resp = client.get_balance_allowance(
                BalanceAllowanceParams(asset_type=AssetType.COLLATERAL, signature_type=t))
            raw = resp.get("balance", "0")
            bal = float(raw)/1e6
            approved = any(int(v) > 0 for v in (resp.get("allowances") or {}).values())
            print(f"     type {t}: ${bal:.2f}   exchanges_approved={approved}")
        except Exception as e:
            print(f"     type {t}: ERROR {e}")

    # 3) ORDER SIGNING (sign only — never posted)
    print("\n[3] ORDER SIGNING (sign only, NOT posted)")
    tok = _first_live_token()
    if tok:
        token_id, slug = tok
        try:
            from py_clob_client.clob_types import OrderArgs
            from py_clob_client.order_builder.constants import BUY
            signed = client.create_order(OrderArgs(token_id=token_id, price=0.10,
                                                   size=10, side=BUY))
            ok = bool(getattr(signed, "signature", None) or getattr(signed, "order", None))
            print(f"     signed a BUY on {slug}: signing {'OK' if ok else 'returned'} "
                  f"(type {cfg.signature_type} + funder accepted) — NOT posted.")
        except Exception as e:
            print(f"     signing FAILED: {e}")
    else:
        print("     no open updown-5m market right now; skipped.")

    # 4) ON-CHAIN (Polygon)
    print("\n[4] On-chain USDC on Polygon")
    rpc = _rpc()
    if rpc:
        for label, addr in (("EOA  ", eoa), ("proxy", cfg.funder)):
            print(f"     {label} {addr[:10]}…  "
                  f"USDC.e=${_erc20(rpc, USDCE, addr)}  "
                  f"USDC(native)=${_erc20(rpc, USDC_NATIVE, addr)}")
    else:
        print("     no Polygon RPC reachable from here.")

    # 5) DATA-API
    print("\n[5] Polymarket data-api portfolio value")
    for label, addr in (("EOA  ", eoa), ("proxy", cfg.funder)):
        try:
            print(f"     {label} {_get(f'https://data-api.polymarket.com/value?user={addr}')}")
        except Exception as e:
            print(f"     {label} ERR {e}")

    print("\nDone. If [2]/[4] show $0 but the website shows a balance, your funds "
          "are not yet USDC.e on Polygon (still on Ethereum / mid-bridge).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
