import sqlite3
import tempfile
import threading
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
            self.assertEqual(sum(pool.map(order, p.ASSETS)), 1)
        self.assertEqual(p.summary(self.db)["cash"], 97)
        self.assertEqual(p.summary(self.db)["reserved"], 3)
        p.recover(self.db)
        p.recover(self.db)
        self.assertEqual(p.summary(self.db)["cash"], 100)
        self.assertEqual(self.db.execute("select count(*) from events where kind='cancel'").fetchone()[0], 1)

    def test_pending_exposure_never_spendable(self):
        with patch.object(p.clock, "now", return_value=100):
            p.fill(self.db, "eth", "UP", "1", 120, D(".8"), D(".01"))
            self.assertEqual(p.summary(self.db)["active_cost"], 4.008)
        with patch.object(p.clock, "now", return_value=130):
            state = p.summary(self.db)
            self.assertEqual(state["awaiting_settlement"], 4.008)
            self.assertEqual(state["cash"], 95.992)
            self.assertFalse(p.reserve(self.db, "btc", 2000000))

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
    def test_fold_purges_unresolved_labels_and_same_window_assets(self):
        rows = [dict(start=i*300, resolved=(i+1)*300+30, y=y)
                for i in range(141) for y in (0,1)]
        rows[0]["resolved"] = 999999
        first, second = research.folds(rows)
        train, cal, test = first
        self.assertNotIn(rows[0], train)
        self.assertLess(max(r["resolved"] for r in train), min(r["start"] for r in cal))
        self.assertLess(max(r["resolved"] for r in cal), min(r["start"] for r in test))
        self.assertEqual(len(test), 40)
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
