"""One public subscription per asset. Reconstruct only provably contiguous depth."""
from decimal import Decimal as D
import json
import threading
import time

URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"


class Feed:
    def __init__(self, tokens, condition):
        self.tokens = tuple(tokens)
        self.condition = condition
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.rows = {}
        self.error = None
        self.refresh = threading.Event()
        self.connections = self.book_events = self.invalidations = 0
        self.changes = self.gaps = 0
        self.worker = threading.Thread(target=self.run, daemon=True)

    def accept(self, event):
        with self.lock:
            if self.refresh.is_set() or self.stop.is_set():
                return
            kind = event.get("event_type")
            if kind == "last_trade_price" and event.get("market") == self.condition and event.get("asset_id") in self.tokens:
                return
            if kind == "price_change" and event.get("price_changes"):
                try:
                    self._apply(event)
                except (ArithmeticError, ValueError, TypeError, KeyError, AttributeError):
                    self.gaps += 1
                    self.invalidations += 1
                    self.rows.clear()
                    self.refresh.set()
                return
            if kind != "book":
                self.rows.clear()
                self.invalidations += 1
                return
            token = event["asset_id"]
            if token not in self.tokens or event["market"] != self.condition:
                raise ValueError("Subscription identity mismatch")
            old = self.rows.get(token)
            if old:
                elapsed = int(event["timestamp"]) - int(old["timestamp"])
                comparable = old.get("epoch") and old["epoch"] == event.get("epoch")
                step = event.get("seq", -1) - old.get("seq", -1) if comparable else 0
                if elapsed < 0 or step < 0 or (elapsed == 0 and step == 0):
                    self.rows.clear()
                    raise ValueError("Out-of-order book")
            self.rows[token] = event
            self.book_events += 1

    def _apply(self, event):
        # Raw market channel uses per-outcome epoch/seq. The subscription
        # cache sometimes lacks a baseline. Never infer it from a first delta.
        if event["market"] != self.condition:
            raise ValueError("Wrong condition")
        updated = self.rows.copy()
        for change in event["price_changes"]:
            token = change["asset_id"]
            if token not in self.tokens:
                raise ValueError("Unknown outcome token")
            if token not in updated:
                self.rows.clear()
                self.invalidations += 1
                return
            row = updated[token]
            if "seq" not in row or "epoch" not in row:
                self.rows.clear()
                self.invalidations += 1
                return  # REST until a sequenced live snapshot arrives
            if (not row["epoch"] or row["epoch"] != change["epoch"]
                    or type(change["seq"]) is not int or type(row["seq"]) is not int
                    or change["seq"] != row["seq"]+1
                    or int(event["timestamp"]) < int(row["timestamp"])):
                raise ValueError("Gap in market channel")
            key = {"BUY":"bids", "SELL":"asks"}[change["side"]]
            price, size = D(change["price"]), D(change["size"])
            levels = {D(v["price"]):v for v in row[key]}
            if (len(levels) != len(row[key]) or not 0 < price < 1
                    or not size.is_finite() or size < 0):
                raise ValueError("Invalid level")
            if size:
                levels[price] = dict(price=str(price), size=str(size))
            else:
                del levels[price]
            row = dict(row, timestamp=event["timestamp"], hash=change.get("hash"),
                       seq=change["seq"], **{key:list(levels.values())})
            bid = max(D(v["price"]) for v in row["bids"])
            ask = min(D(v["price"]) for v in row["asks"])
            if bid >= ask or bid != D(change["best_bid"]) or ask != D(change["best_ask"]):
                raise ValueError("Top of book mismatch")
            updated[token] = row
        self.rows = updated
        self.changes += len(event["price_changes"])

    def reconnect(self):
        """Discard cached depth immediately and request a fresh subscription."""
        with self.lock:
            self.rows.clear()
            self.refresh.set()

    def status(self):
        with self.lock:
            return dict(connections=self.connections, book_events=self.book_events,
                        invalidations=self.invalidations, error=self.error,
                        changes=self.changes, gaps=self.gaps)

    def read(self):
        with self.lock:
            return self.rows.copy()

    def close(self):
        self.stop.set()
        with self.lock:
            self.rows.clear()
        if self.worker.is_alive():
            self.worker.join(timeout=6)

    def run(self):
        import websocket
        delay = 1
        while not self.stop.is_set():
            ws = None
            try:
                ws = websocket.create_connection(URL, timeout=5, redirect_limit=0)
                ws.settimeout(2)  # short reads/heartbeat after a slower TLS setup
                ws.send(json.dumps(dict(type="market", assets_ids=self.tokens)))
                with self.lock:
                    self.connections += 1
                ping = pong = time.monotonic()
                while not self.stop.is_set():
                    if self.refresh.is_set():
                        self.refresh.clear()
                        raise ConnectionError("Fresh subscription requested")
                    now = time.monotonic()
                    if now-pong > 25:
                        raise TimeoutError("Missing PONG")
                    if now-ping >= 10:
                        ws.send("PING")
                        ping = now
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if raw == "PONG":
                        pong = time.monotonic()
                        delay = 1
                        continue
                    data = json.loads(raw)
                    for item in data if isinstance(data, list) else [data]:
                        self.accept(item)
                    self.error = None
            except (OSError, websocket.WebSocketException, KeyError, TypeError,
                    AttributeError, ValueError) as exc:
                status = getattr(exc, "status_code", None)
                self.error = type(exc).__name__ + (f" HTTP {status}" if status else "")
            finally:
                with self.lock:
                    self.rows.clear()
                if ws:
                    try:
                        ws.close(timeout=1)
                    except (OSError, websocket.WebSocketException):
                        pass
            self.stop.wait(delay)
            delay = min(30, delay*2)
