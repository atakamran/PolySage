"""One public subscription per asset. Consume complete books only."""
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
        self.worker = threading.Thread(target=self.run, daemon=True)

    def accept(self, event):
        with self.lock:
            if self.refresh.is_set() or self.stop.is_set():
                return
            if event.get("event_type") != "book":
                # Never reuse a snapshot across an unapplied delta or tick change.
                self.rows.clear()
                self.invalidations += 1
                return
            token = event["asset_id"]
            if token not in self.tokens or event["market"] != self.condition:
                raise ValueError("Subscription identity mismatch")
            if token in self.rows and int(event["timestamp"]) <= int(self.rows[token]["timestamp"]):
                raise ValueError("Out-of-order book")
            self.rows[token] = event
            self.book_events += 1

    def reconnect(self):
        """Discard cached depth immediately and request a fresh subscription."""
        with self.lock:
            self.rows.clear()
            self.refresh.set()

    def status(self):
        with self.lock:
            return dict(connections=self.connections, book_events=self.book_events,
                        invalidations=self.invalidations, error=self.error)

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
                    ws.close(timeout=1)
            self.stop.wait(delay)
            delay = min(30, delay*2)
