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
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import requests

from .config import BINANCE_SYMBOLS, CLOB_HOST, GAMMA_HOST
from .vol import VolEstimator


# --------------------------------------------------------------------------- #
# Spot feed (leading CEX price)
# --------------------------------------------------------------------------- #
class SpotFeed:
    """Latest spot price per asset, sourced ONLY from Binance.

    Primary  : Binance trade WebSocket (lowest latency — best for LIVE).
    Fallback : Binance REST poll (main API host, then Binance's own data mirror).
               Both write the same dict; the WS naturally wins when it is
               delivering ticks. No CoinGecko / CryptoCompare — Binance only.

    SPOT_SOURCE env: auto (default) | binance.
    """

    def __init__(self, assets: List[str]):
        self.assets = assets
        self.spot: Dict[str, float] = {}
        self.last_tick_ts: float = 0.0
        self.source: str = os.getenv("SPOT_SOURCE", "auto").strip().lower()
        self._symbols = {BINANCE_SYMBOLS[a]: a for a in assets}
        # Live per-asset volatility estimate, fed by every spot tick and read by
        # the signal core so P_up uses each asset's real, current vol.
        self.vol = VolEstimator()

    def _record(self, asset: str, price: float) -> None:
        """Store a fresh spot price and update the volatility estimate."""
        now = time.time()
        self.spot[asset] = price
        self.last_tick_ts = now
        self.vol.update(asset, price, now)

    def start(self) -> None:
        # Binance's trade WS gives the lowest latency (best for the live edge)
        # but is geo-blocked in some regions (HTTP 451). The REST poll is the
        # reliable baseline/fallback and ALWAYS runs; the WS naturally wins
        # whenever it is delivering ticks.
        if self.source in ("auto", "binance"):
            threading.Thread(target=self._binance_ws, daemon=True).start()
        threading.Thread(target=self._rest_poll, daemon=True).start()

    # -- Binance WebSocket (primary) ------------------------------------- #
    def _binance_ws(self) -> None:
        import websocket  # websocket-client

        streams = "/".join(f"{s}@trade" for s in self._symbols)
        url = f"wss://stream.binance.com:9443/stream?streams={streams}"
        last_warn = [0.0]

        def on_message(_ws, message):
            try:
                d = json.loads(message)["data"]
                asset = self._symbols.get(d["s"].lower())
                if asset:
                    self._record(asset, float(d["p"]))
            except Exception as exc:
                print("[binance] parse error:", exc)

        def on_error(_ws, err):
            # A periodic "ping/pong timed out" is NOT a geo-block — it's the busy
            # multi-asset @trade stream delaying a pong; run_forever reconnects on
            # its own and ticks resume. Only surface it when the feed has actually
            # gone quiet (a real outage), and throttle so reconnect spam stays calm.
            now = time.time()
            # Before the first tick last_tick_ts is 0; report "startup" rather than
            # a nonsensical epoch-sized age.
            stale = (now - self.last_tick_ts) if self.last_tick_ts else None
            if (stale is None or stale > 30) and now - last_warn[0] > 30:
                last_warn[0] = now
                age = "startup" if stale is None else f"no tick for {stale:.0f}s"
                print(f"[binance] ws reconnecting ({age}; "
                      f"Binance REST fallback covers the gap): {err}")

        # Binance pings the client every ~20s and websocket-client auto-pongs, so
        # the link stays alive on its own; our client ping is just a dead-connection
        # probe. Keep it lenient (was 20/10, which the high-volume stream tripped)
        # so a delayed pong can't kill an otherwise-healthy Binance connection.
        while True:
            try:
                ws = websocket.WebSocketApp(url, on_message=on_message, on_error=on_error)
                ws.run_forever(ping_interval=30, ping_timeout=20, reconnect=3)
            except Exception:
                pass
            time.sleep(5)

    # -- REST poll (Binance-only; the fallback when the trade WS hiccups) -- #
    # Binance is the ONLY spot source (no CoinGecko / CryptoCompare). For
    # resilience against a transient DNS/network blip on the main host we fall
    # back to Binance's OWN public market-data mirror (data-api.binance.vision),
    # so the price always comes from Binance — never another exchange/aggregator.
    _BINANCE_HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")

    def _rest_poll(self) -> None:
        """Poll Binance spot via REST until it answers; retry on a blip.

        Binance's trade WS is the low-latency primary; this loop is the reliable
        Binance baseline that always runs. It tries the main API host first and
        the Binance data mirror second, then backs off and retries — it never
        leaves Binance.
        """
        providers = [(f"binance-rest ({h})", lambda h=h: self._fetch_binance_rest(h))
                     for h in self._BINANCE_HOSTS]
        active = ""
        while True:
            got = False
            for name, fetch in providers:
                try:
                    prices = fetch()
                except Exception:
                    prices = None
                if prices:
                    for a, px in prices.items():
                        self._record(a, px)
                    got = True
                    if active != name:
                        print(f"[spot] REST feed active via {name}.")
                        active = name
                    break
            time.sleep(2 if got else 6)

    def _fetch_binance_rest(self, host: str = "https://api.binance.com") -> Dict[str, float]:
        rev = {BINANCE_SYMBOLS[a].upper(): a for a in self.assets if a in BINANCE_SYMBOLS}
        # Binance rejects whitespace in the `symbols` JSON (HTTP 400, code -1100),
        # so emit compact JSON with no space after the comma.
        r = requests.get(f"{host}/api/v3/ticker/price",
                         params={"symbols": json.dumps(list(rev), separators=(",", ":"))},
                         timeout=8)
        r.raise_for_status()
        return {rev[row["symbol"]]: float(row["price"])
                for row in r.json() if row.get("symbol") in rev}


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
    yes_price: float = 0.5     # UP ask  (cost to BUY UP)
    no_price: float = 0.5      # DOWN ask (cost to BUY DOWN)
    yes_bid: float = 0.5       # UP bid  (proceeds to SELL UP)
    no_bid: float = 0.5        # DOWN bid (proceeds to SELL DOWN)
    liquidity: float = 0.0
    # Polymarket order constraints for THIS market (from Gamma). The 5-min
    # up/down markets use min_size=5 shares, tick=0.01, neg_risk=False.
    min_size: float = 5.0
    tick_size: float = 0.01
    neg_risk: bool = False
    # Real CLOB depth, best-first (price, size). None => use modeled fallback.
    up_asks: Optional[List[Tuple[float, float]]] = None
    up_bids: Optional[List[Tuple[float, float]]] = None
    no_asks: Optional[List[Tuple[float, float]]] = None
    no_bids: Optional[List[Tuple[float, float]]] = None

    @property
    def yes_spread(self) -> float:
        return max(0.0, self.yes_price - self.yes_bid)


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
                yes_bid=yes,
                no_bid=round(1.0 - yes, 4),
                liquidity=float(m.get("liquidityClob") or m.get("liquidity") or 0),
                min_size=float(m.get("orderMinSize") or 5),
                tick_size=float(m.get("orderPriceMinTickSize") or 0.01),
                neg_risk=bool(m.get("negRisk") or False),
            )
            print(f"[discover] live window {slug}  PTB={spot[asset]:.4f}  "
                  f"yes={yes:.3f}  tleft={t_end - now:.0f}s")
        except Exception as exc:
            print(f"[discover] skip {slug}:", exc)


def _clob_price(token_id: str, side: str) -> Optional[float]:
    """Best ask (side=buy) or best bid (side=sell) for a token, or None.

    Per the Polymarket SDK maintainers, /price is the authoritative touch price
    (the /book top can briefly go stale), so we anchor the touch to /price.
    """
    try:
        resp = requests.get(
            f"{CLOB_HOST}/price",
            params={"token_id": token_id, "side": side},
            timeout=3,
        )
        resp.raise_for_status()
        px = float(resp.json()["price"])
        return px if 0.0 < px < 1.0 else None
    except Exception:
        return None  # keep last-known price on a transient error


def _clob_book(token_id: str) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Fetch the live CLOB order book; return (asks_best_first, bids_best_first).

    asks_best_first is sorted by price ascending (lowest = best to buy);
    bids_best_first is sorted by price descending (highest = best to sell).
    """
    try:
        resp = requests.get(f"{CLOB_HOST}/book",
                            params={"token_id": token_id}, timeout=4)
        resp.raise_for_status()
        d = resp.json()
        asks = [(float(x["price"]), float(x["size"])) for x in d.get("asks", [])]
        bids = [(float(x["price"]), float(x["size"])) for x in d.get("bids", [])]
        asks.sort(key=lambda lv: lv[0])           # best ask first (lowest price)
        bids.sort(key=lambda lv: lv[0], reverse=True)  # best bid first (highest)
        return asks, bids
    except Exception:
        return [], []


# Keep only book depth within this distance of the authoritative touch, so a
# transiently-stale far level (e.g. 0.99/0.01 placeholders) can't pollute fills.
_DEPTH_BAND = 0.15


def refresh_book(market: Market) -> None:
    """Refresh the UP token's touch prices AND real depth from the live CLOB.

    The touch (best ask/bid) comes from /price (authoritative); the surrounding
    depth comes from /book so paper fills can WALK the real book for true
    slippage. The complementary DOWN quotes are derived (a DOWN buy == an UP
    sell):  DOWN ask = 1 - UP bid,  DOWN bid = 1 - UP ask.
    """
    yes_ask = _clob_price(market.token_up, "buy")
    yes_bid = _clob_price(market.token_up, "sell")
    if yes_ask is not None:
        market.yes_price = yes_ask
    if yes_bid is not None:
        market.yes_bid = yes_bid
    if market.yes_bid > market.yes_price:  # coherence across two polls
        market.yes_bid = market.yes_price
    market.no_price = round(1.0 - market.yes_bid, 4)
    market.no_bid = round(1.0 - market.yes_price, 4)

    asks, bids = _clob_book(market.token_up)
    # Anchor depth to the authoritative touch and drop stale far levels.
    up_asks = [(p, s) for p, s in asks
               if market.yes_price - 1e-9 <= p <= market.yes_price + _DEPTH_BAND]
    up_bids = [(p, s) for p, s in bids
               if market.yes_bid - _DEPTH_BAND <= p <= market.yes_bid + 1e-9]
    market.up_asks = up_asks or None
    market.up_bids = up_bids or None
    # DOWN depth = mirror of UP: buying DOWN consumes UP bids, selling DOWN hits UP asks.
    market.no_asks = ([(round(1.0 - p, 4), s) for p, s in up_bids] or None) if up_bids else None
    market.no_bids = ([(round(1.0 - p, 4), s) for p, s in up_asks] or None) if up_asks else None


def fetch_resolution(slug: str) -> Optional[str]:
    """Look up the REAL Polymarket outcome of a (now-ended) window by slug.

    Returns "UP", "DOWN", or None if it has not resolved yet. We read the
    market's `outcomePrices` and treat ~[1,0]/[0,1] as decided. NOTE: for these
    5-minute crypto markets UMA resolution often lags well beyond a useful wait
    (outcomePrices can sit near the last trade for minutes), so this is used as
    the *preferred, authoritative-when-available* source while the bot settles in
    practice on the close-price outcome captured at t_end. Authoritative if a
    long-running bot revisits, or when Polymarket posts faster.
    """
    try:
        resp = requests.get(f"{GAMMA_HOST}/events", params={"slug": slug}, timeout=8)
        resp.raise_for_status()
        events = resp.json()
    except Exception:
        return None
    for ev in events:
        if ev.get("slug") != slug:
            continue
        markets = ev.get("markets") or []
        if not markets:
            return None
        try:
            prices = json.loads(markets[0].get("outcomePrices") or "[]")
            up = float(prices[0])
        except (ValueError, IndexError, TypeError):
            return None
        if up >= 0.99:
            return "UP"
        if up <= 0.01:
            return "DOWN"
        return None  # not decisively resolved yet
    return None
