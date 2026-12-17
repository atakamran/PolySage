import json
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from polysage import execution, paper as p, research
from polysage.stream import Feed


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.q = dict(ts=11, tick=".01", minimum="5", ask=".50",
                      asks=[(".50", "2"), (".51", "2"), (".52", "10")])
        self.args = dict(rate=D(".05"), arrival=10.5, received=11.2, expiry=30)

    def test_fak_cancels_remainder_and_fok_cancels_whole_order(self):
        self.assertIsNone(execution.execute(self.q, limit=D(".51"), **self.args))
        match = execution.execute(self.q, limit=D(".51"), tif="FAK", **self.args)
        self.assertEqual(match["shares"], 4)
        self.assertEqual(match["unfilled"], 1)
        self.assertEqual(match["slippage"], D(".02"))
        self.assertEqual(match["fee"], D(".04999"))
        full = execution.execute(self.q, limit=D(".52"), **self.args)
        self.assertEqual(full["gross"], D("2.54"))
        self.assertEqual(full["shares"], 5)

    def test_invalid_replay(self):
        for changes in (dict(ts=10), dict(ts=12), dict(tick=".02"), dict(minimum="6"),
                        dict(asks=[(".50","2"),(".50","4")])):
            with self.assertRaises(ValueError):
                execution.execute(self.q | changes, limit=D(".52"), **self.args)

    def test_ws_delta_invalidates_both_sides(self):
        feed = Feed(["1","2"], "condition")
        event = dict(asset_id="1", market="condition", timestamp="1", event_type="book")
        feed.accept(event)
        self.assertEqual(feed.read()["1"], event)
        with self.assertRaises(ValueError):
            feed.accept(event)
        feed.accept(dict(event_type="price_change"))
        self.assertFalse(feed.read())
        with self.assertRaises(ValueError):
            feed.accept(event | dict(market="wrong"))

    def test_reconnect_cannot_repopulate_from_old_connection(self):
        feed = Feed(["1", "2"], "condition")
        event = dict(asset_id="1", market="condition", timestamp="1", event_type="book")
        feed.accept(event)
        feed.reconnect()
        feed.accept(event | dict(timestamp="2"))
        self.assertFalse(feed.read())

    def test_close_clears_depth_even_without_started_worker(self):
        feed = Feed(["1", "2"], "condition")
        feed.accept(dict(asset_id="1", market="condition", timestamp="1", event_type="book"))
        feed.close()
        self.assertFalse(feed.read())

    def test_disconnect_resubscribes_and_replaces_both_old_books(self):
        import websocket
        first_seen, disconnect, second_seen = threading.Event(), threading.Event(), threading.Event()
        feed = Feed(["1", "2"], "condition")
        class Socket:
            def __init__(self, generation):
                self.generation, self.sent = generation, False
            def settimeout(self, timeout):
                pass
            def send(self, raw):
                subscription = json.loads(raw)
                if subscription != dict(type="market", assets_ids=["1", "2"]):
                    raise ValueError("Wrong subscription")
            def recv(self):
                if not self.sent:
                    self.sent = True
                    return json.dumps([dict(event_type="book", asset_id=t, market="condition",
                                            timestamp=str(self.generation)) for t in ("1", "2")])
                if self.generation == 1:
                    first_seen.set()
                    if not disconnect.wait(3):
                        raise TimeoutError("Test did not trigger disconnect")
                    raise ConnectionResetError("network disconnected")
                second_seen.set()
                feed.stop.wait(.01)
                raise websocket.WebSocketTimeoutException()
            def close(self, **kwargs):
                pass
        with patch.object(websocket, "create_connection", side_effect=[Socket(1), Socket(2)]):
            feed.worker.start()
            try:
                self.assertTrue(first_seen.wait(3))
                self.assertEqual({e["timestamp"] for e in feed.read().values()}, {"1"})
                disconnect.set()
                self.assertTrue(second_seen.wait(4))
                self.assertEqual(set(feed.read()), {"1", "2"})
                self.assertEqual({e["timestamp"] for e in feed.read().values()}, {"2"})
                self.assertEqual(feed.status()["connections"], 2)
            finally:
                disconnect.set()
                feed.close()


class AccountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"account"
        self.db = p.account(self.root)
        self.addCleanup(self.db.close)

    def test_concurrent_reservations_and_interruption(self):
        barrier = threading.Barrier(4)
        def order(asset):
            with closing(sqlite3.connect(self.root/"account.db")) as db:
                barrier.wait(timeout=5)
                return p.reserve(db, asset, 3000000)
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(order, p.ASSETS)), 4)
        self.assertEqual(p.summary(self.db)["cash"], 88)
        self.assertEqual(p.summary(self.db)["reserved"], 12)
        p.recover(self.db)
        p.recover(self.db)
        self.assertEqual(p.summary(self.db)["cash"], 100)
        self.assertEqual(self.db.execute("select count(*) from events where kind='cancel'").fetchone()[0], 4)

    def test_pending_exposure_never_spendable(self):
        with patch.object(p.clock, "now", return_value=100):
            p.fill(self.db, "eth", "UP", "1", 120, D(".8"), D(".01"))
            self.assertEqual(p.summary(self.db)["active_cost"], 4.008)
        with patch.object(p.clock, "now", return_value=130):
            state = p.summary(self.db)
            self.assertEqual(state["awaiting_settlement"], 4.008)
            self.assertEqual(state["cash"], 95.992)
            self.assertTrue(p.reserve(self.db, "btc", 2000000))
            self.assertEqual(p.summary(self.db)["cash"], 93.992)
            self.assertFalse(p.reserve(self.db, "eth", 2000000))

    def test_workers_do_not_wait_for_slow_asset(self):
        stop, blocked, fast = threading.Event(), threading.Event(), threading.Event()
        def cycle(db, asset, strategy):
            if asset == "btc":
                blocked.set()
                self.assertTrue(fast.wait(3))
            else:
                self.assertTrue(blocked.wait(3))
                fast.set()
            stop.set()
            return "WAIT sample"
        with patch.object(p, "cycle", side_effect=cycle), patch("builtins.print"), ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(p.monitor, self.root/"account.db", a, "momentum", stop, True)
                       for a in ("btc","eth")]
            for job in futures:
                job.result()
        self.assertEqual(self.db.execute("select count(*) from events where kind='cycle'").fetchone()[0], 2)


class ResearchTests(unittest.TestCase):
    def test_unresolved_markets_do_not_starve_newer_labels(self):
        with tempfile.TemporaryDirectory() as folder, closing(p.account(Path(folder)/"account")) as db:
            tokens = {"UP":"1", "DOWN":"2"}
            with db:
                for start in range(0, 2700, 300):
                    p.record(db, f"btc-updown-5m-{start}", "snapshot", tokens=tokens)
            def market(slug):
                final = slug.endswith("-2400")
                return dict(closed=final, outcomePrices=["1", "0"],
                            resolutionStatus="resolved" if final else "active",
                            resolutionMechanism="oracle"), tokens
            with patch.object(p, "market", side_effect=market):
                research.collect(db, limit=8)
                research.collect(db, limit=8)
            self.assertEqual(research.labels(db)["btc-updown-5m-2400"][0], "UP")

    def test_label_network_wait_does_not_block_trading_writer(self):
        with tempfile.TemporaryDirectory() as folder, closing(p.account(Path(folder)/"account")) as db:
            path = Path(folder)/"account"/"account.db"
            tokens = {"UP":"1", "DOWN":"2"}
            with db:
                for start in (0, 300, 600):
                    p.record(db, f"btc-updown-5m-{start}", "snapshot", tokens=tokens)
            entered, wrote = threading.Event(), threading.Event()
            def write():
                self.assertTrue(entered.wait(3))
                with closing(sqlite3.connect(path, timeout=2)) as writer, writer:
                    writer.execute("begin immediate")
                    p.record(writer, "eth", "cycle", category="WAIT")
                    wrote.set()
            def market(slug):
                entered.set()
                self.assertTrue(wrote.wait(3))
                return dict(closed=True, outcomePrices=["1", "0"],
                            resolutionStatus="resolved", resolutionMechanism="oracle"), tokens
            with ThreadPoolExecutor(1) as pool, patch.object(p, "market", side_effect=market):
                writer = pool.submit(write)
                research.collect(db, limit=1)
                writer.result(timeout=3)
            self.assertEqual(db.execute("select count(*) from events where kind='official-label'").fetchone()[0], 1)
            self.assertEqual(db.execute("select count(*) from events where kind='cycle'").fetchone()[0], 1)

    def test_fold_purges_unresolved_labels_and_same_window_assets(self):
        rows = [dict(start=i*300, resolved=(i+1)*300+30, y=y)
                for i in range(143) for y in (0,1)]
        rows[0]["resolved"] = 999999
        first, second = research.folds(rows)
        train, cal, test = first
        self.assertNotIn(rows[0], train)
        self.assertLess(max(r["resolved"] for r in train), min(r["start"] for r in cal))
        self.assertLess(max(r["resolved"] for r in cal), min(r["start"] for r in test))
        self.assertEqual(len(test), 40)
        self.assertGreaterEqual(len({r["start"] for r in train}), 90)
        self.assertGreaterEqual(len({r["start"] for r in cal}), 30)
        self.assertEqual(len(second[2]), 2)
        self.assertIsNone(research.evaluate(rows[:50])["promoted"])

    def test_matching_conditions_for_momentum_and_fusion(self):
        quotes = {side:dict(ask=D(price), bid=D(price)-D(".01"), size=D(10), support=D(25))
                  for side,price in (("UP",".70"),("DOWN",".31"))}
        q = dict(ask=".70", size="10", ts=241, tick=".01", minimum="5", asks=[(".70","10")])
        row = dict(asset="eth", regime="low", start=0, at=240, y=1, resolved=400, rate=".01",
                   quotes=quotes, arrival=dict(received=241.1, quotes={"UP":q}))
        for predictions in (None, [.85,.85]):
            report = research.replay([row,row], predictions)
            self.assertEqual(report["completed"], 1)
            self.assertEqual(report["reasons"]["shared exposure"], 1)
            self.assertEqual(report["pnl"], 1.4895)

    def test_no_confidence_interval_for_one_correlated_window(self):
        self.assertIsNone(research.interval([dict(start=0)]*100, [1]*100))
