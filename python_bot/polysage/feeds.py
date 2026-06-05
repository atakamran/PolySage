"""Real-time data feeds.

  - BinanceFeed   : trade WebSocket per asset -> the LEADING spot price.
  - MarketBook    : Polymarket CLOB best bid/ask for a token (REST midpoint
                    fallback; swap in the CLOB book WS for live-grade latency).
  - discover_markets : Gamma API -> active 5m up/down windows + capture PTB.

The 5m market slug looks like `btc-updown-5m-<unix_end_ts>`. PRICE-TO-BEAT
(PTB) is the spot price at the instant we first see a fresh window; every
strategy's oracle_delta is measured against it.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Dict, List

import requests

from .config import BINANCE_SYMBOLS, CLOB_HOST, GAMMA_HOST


# --------------------------------------------------------------------------- #
# Spot feed (leading CEX price)
# --------------------------------------------------------------------------- #
class SpotFeed:
    """Latest spot price per asset, from the best source available.

    Primary  : Binance trade WebSocket (lowest latency — best for LIVE).
    Fallback : CryptoCompare REST poll (works where Binance is geo-blocked,
               e.g. HTTP 451 "restricted location"). Higher latency, fine for
               PAPER / demo. Both write the same dict; the WS naturally wins
               when it is delivering ticks.

    SPOT_SOURCE env: auto (default) | binance | cryptocompare.
    """

    def __init__(self, assets: List[str]):
        self.assets = assets
        self.spot: Dict[str, float] = {}
        self.last_tick_ts: float = 0.0
        self.source: str = os.getenv("SPOT_SOURCE", "auto").strip().lower()
        self._cc_key = os.getenv("CRYPTOCOMPARE_API_KEY", "").strip()
        self._symbols = {BINANCE_SYMBOLS[a]: a for a in assets}

    def start(self) -> None:
        if self.source in ("auto", "binance"):
            threading.Thread(target=self._binance_ws, daemon=True).start()
        if self.source in ("auto", "cryptocompare"):
            threading.Thread(target=self._cryptocompare_poll, daemon=True).start()

    # -- Binance WebSocket (primary) ------------------------------------- #
    def _binance_ws(self) -> None:
        import websocket  # websocket-client

        streams = "/".join(f"{s}@trade" for s in self._symbols)
        url = f"wss://stream.binance.com:9443/stream?streams={streams}"
        warned = False

        def on_message(_ws, message):
            try:
                d = json.loads(message)["data"]
                asset = self._symbols.get(d["s"].lower())
                if asset:
                    self.spot[asset] = float(d["p"])
                    self.last_tick_ts = time.time()
            except Exception as exc:
                print("[binance] parse error:", exc)

        def on_error(_ws, err):
            nonlocal warned
            if not warned:
                print("[binance] ws unavailable (geo-block?), using fallback:", err)
                warned = True

        while True:
            try:
                ws = websocket.WebSocketApp(url, on_message=on_message, on_error=on_error)
                ws.run_forever(ping_interval=20, ping_timeout=10, reconnect=3)
            except Exception:
                pass
            time.sleep(5)

    # -- CryptoCompare REST poll (fallback) ------------------------------ #
    def _cryptocompare_poll(self) -> None:
        fsyms = ",".join(a.upper() for a in self.assets)
        url = "https://min-api.cryptocompare.com/data/pricemulti"
        params = {"fsyms": fsyms, "tsyms": "USD"}
        if self._cc_key:
            params["api_key"] = self._cc_key
        announced = False
        while True:
            try:
                r = requests.get(url, params=params, timeout=8)
                r.raise_for_status()
                data = r.json()
                for a in self.assets:
                    px = data.get(a.upper(), {}).get("USD")
                    if px:
                        self.spot[a] = float(px)
                        self.last_tick_ts = time.time()
                if not announced:
                    print("[spot] CryptoCompare fallback feed active.")
                    announced = True
            except Exception as exc:
                print("[cryptocompare] poll error:", exc)
            time.sleep(2)


# Backwards-compatible alias.
BinanceFeed = SpotFeed


# --------------------------------------------------------------------------- #
# Polymarket market state
# --------------------------------------------------------------------------- #
@dataclass
class Market:
    slug: str
    asset: str
    ptb: float                 # price-to-beat captured at window open
    t_end: int                 # unix ts of window resolution
    token_up: str
    token_dn: str
    yes_price: float = 0.5     # UP ask
    no_price: float = 0.5      # DOWN ask
    liquidity: float = 0.0


def discover_markets(assets: List[str], spot: Dict[str, float],
                     known: Dict[str, Market]) -> None:
    """Find the currently-live 5m up/down windows and register each once.

    Polymarket exposes these under the Gamma /events endpoint. The event slug
    is `<asset>-updown-5m-<unix_end_ts>`; each event embeds a single market with
    `clobTokenIds` (Up, Down) plus best bid/ask. We only register a window when
    it is currently OPEN (0 < t_end - now <= ~310s) so PTB = the spot at the
    instant we first see the fresh window.
    """
    now = time.time()
    # end_date_min = now is the key filter: without it the API returns stale /
    # far-future windows and the genuinely-open one is missing from the page.
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        resp = requests.get(
            f"{GAMMA_HOST}/events",
            params={"closed": "false", "end_date_min": now_iso, "limit": 100,
                    "order": "endDate", "ascending": "true"},
            timeout=10,
        )
        resp.raise_for_status()
        events = resp.json()
    except Exception as exc:
        print("[discover] error:", exc)
        return
    for ev in events:
        slug = ev.get("slug", "")
        if "-updown-5m-" not in slug:
            continue
        asset = slug.split("-")[0]
        if asset not in assets or slug in known:
            continue
        try:
            t_end = int(slug.rsplit("-", 1)[-1])
        except ValueError:
            continue
        # Only the live window: opened, not yet resolved.
        if not (0 < t_end - now <= 310):
            continue
        if asset not in spot:
            continue  # need a spot reading to anchor PTB
        markets = ev.get("markets") or []
        if not markets:
            continue
        m = markets[0]
        try:
            toks = json.loads(m["clobTokenIds"])
            yes = float(m.get("bestAsk") or m.get("outcomePrices", ["0.5"])[0] or 0.5)
            known[slug] = Market(
                slug=slug,
                asset=asset,
                ptb=spot[asset],
                t_end=t_end,
                token_up=toks[0],
                token_dn=toks[1],
                yes_price=yes,
                no_price=round(1.0 - yes, 4),
                liquidity=float(m.get("liquidityClob") or m.get("liquidity") or 0),
            )
            print(f"[discover] live window {slug}  PTB={spot[asset]:.4f}  "
                  f"yes={yes:.3f}  tleft={t_end - now:.0f}s")
        except Exception as exc:
            print(f"[discover] skip {slug}:", exc)


def refresh_book(market: Market) -> None:
    """Update the Up/Down ask prices from the CLOB /price endpoint.

    /price?token_id=<up>&side=buy returns the live best ask for the Up token.
    Good enough for paper/watch; for LIVE fills, subscribe to the CLOB
    order-book WebSocket instead of polling REST.
    """
    try:
        resp = requests.get(
            f"{CLOB_HOST}/price",
            params={"token_id": market.token_up, "side": "buy"},
            timeout=3,
        )
        resp.raise_for_status()
        yes = float(resp.json()["price"])
        if 0.0 < yes < 1.0:
            market.yes_price = yes
            market.no_price = round(1.0 - yes, 4)
    except Exception:
        pass  # keep last-known prices on a transient error
