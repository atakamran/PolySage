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
        self.worker = threading.Thread(target=self.run, daemon=True)

    def accept(self, event):
        with self.lock:
            if event.get("event_type") != "book":
                # Never reuse a snapshot across an unapplied delta or tick change.
                self.rows.clear()
                return
            token = event["asset_id"]
            if token not in self.tokens or event["market"] != self.condition:
                raise ValueError("Subscription identity mismatch")
            if token in self.rows and int(event["timestamp"]) <= int(self.rows[token]["timestamp"]):
                raise ValueError("Out-of-order book")
            self.rows[token] = event

    def read(self):
        with self.lock:
            return self.rows.copy()

    def close(self):
        self.stop.set()
        self.worker.join(timeout=3)

    def run(self):
        import websocket
        delay = 1
        while not self.stop.is_set():
            ws = None
            try:
                ws = websocket.create_connection(URL, timeout=2, redirect_limit=0)
                ws.send(json.dumps(dict(type="market", assets_ids=self.tokens)))
                ping = pong = time.monotonic()
                while not self.stop.is_set():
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
                self.error = type(exc).__name__
            finally:
                with self.lock:
                    self.rows.clear()
                if ws:
                    ws.close(timeout=1)
            self.stop.wait(delay)
            delay = min(30, delay*2)
