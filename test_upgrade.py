import io
import json
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from polysage import execution, paper, public_http, registry, research
from polysage.live import LiveExecution
from polysage.stream import Feed


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.feed = Feed(["1","2"],"c")
        for token in self.feed.tokens:
            self.feed.accept(dict(asset_id=token, market="c", timestamp="5", event_type="book",
                                  epoch="a", seq=9, bids=[dict(price=".4",size="4")],
                                  asks=[dict(price=".42",size="6")]))
        self.change = dict(asset_id="1",price=".41",size="5",side="BUY",epoch="a",
                           seq=10,best_bid=".41",best_ask=".42")

    def send(self,*changes):
        self.feed.accept(dict(event_type="price_change",market="c",timestamp="6",price_changes=changes))

    def test_atomic_add_replace_delete_and_same_millisecond(self):
        old = self.feed.read()
        self.send(self.change,dict(self.change,seq=11,size="7"))
        self.assertEqual(len(old["1"]["bids"]),1)
        self.assertEqual(self.feed.read()["1"]["bids"][-1]["size"],"7")
        self.send(dict(self.change,seq=12,size="0",best_bid=".4"))
        self.assertEqual(self.feed.read()["1"]["bids"],old["1"]["bids"])
        self.assertEqual(self.feed.read()["2"],old["2"])
        self.assertEqual(self.feed.status()["changes"],3)

    def test_gap_invalidates_both_and_requires_resubscription(self):
        for bad in (dict(seq=12),dict(epoch="b"),dict(best_bid=".4"),dict(asset_id="3"),
                    dict(size="NaN"),dict(seq=9)):
            with self.subTest(bad=bad):
                self.setUp()
                self.send(self.change,dict(self.change,asset_id="2",**bad) if "asset_id" not in bad
                          else dict(self.change,**bad))
                self.assertFalse(self.feed.read())
                self.assertTrue(self.feed.refresh.is_set())

    def test_cached_book_without_sequence_is_not_guessed(self):
        self.feed.accept(dict(asset_id="1",market="c",timestamp="6",event_type="book"))
        self.send(self.change)
        self.assertFalse(self.feed.read())


class TransportTests(unittest.TestCase):
    def test_retry_and_successful_latency_are_distinct(self):
        url = "https://clob.polymarket.com/time"
        with patch.object(paper.local,"timings",[],create=True), patch.object(paper.time,"sleep"), \
                patch.object(paper,"urlopen",side_effect=[HTTPError(url,502,"",{},None),io.BytesIO(b"3")]):
            self.assertEqual(paper.get(url),3)
            self.assertEqual([item[2] for item in paper.local.timings],["http_502","ok"])

    def test_rate_limit_shared_and_expires(self):
        url = "https://clob.polymarket.com/time"
        with patch.dict(public_http._cooldowns,{},clear=True), patch.object(paper.time,"monotonic",return_value=1) as now, \
                patch.object(paper,"urlopen",side_effect=[HTTPError(url,429,"",{"Retry-After":"30"},None),io.BytesIO(b"3")]) as http:
            with self.assertRaisesRegex(OSError,"429"):
                paper.get(url)
            now.return_value = 30
            with self.assertRaisesRegex(OSError,"cooldown"):
                paper.get(url)
            now.return_value = 31
            self.assertEqual(paper.get(url),3)
            self.assertEqual(http.call_count,2)


class SafetyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)/"paper"
        self.db = paper.account(self.root)
        self.addCleanup(self.db.close)

    def test_stop_between_reservation_and_fill(self):
        self.assertTrue(paper.reserve(self.db,"btc",3500000))
        (self.root/"STOP").touch()
        self.assertFalse(paper.fill(self.db,"btc","UP","1",paper.clock.now()+60,D(".60"),D(".05")))
        self.assertFalse(paper.reserve(self.db,"eth",3500000))
        self.assertEqual(paper.summary(self.db)["cash"],100)

    def test_missing_production_reservation_fails_closed(self):
        self.assertFalse(paper.fill(self.db,"btc","UP","1",paper.clock.now()+60,D(".60"),D(".05"),
                                    require_reservation=True))

    def test_loss_pause_survives_restart_and_expires(self):
        with self.db:
            for i in range(4):
                self.db.execute("insert into orders values (?, 'UP','1',0,1000000,0,0,'DOWN',0,?)",
                                (str(i),100+i))
        with closing(paper.account(self.root)) as db, patch.object(paper.clock,"now",return_value=200) as now:
            self.assertFalse(paper.reserve(db,"btc",1000000))
            now.return_value = 1904
            self.assertTrue(paper.reserve(db,"btc",1000000))

    def test_data_pause_and_conservative_limits(self):
        with patch.object(paper.local,"data_pause",float("inf"),create=True):
            self.assertFalse(paper.reserve(self.db,"btc",1000000))
        opts = dict(cash=90000000, exposure=8000000, today=0,drawdown=0,slots=2)
        self.assertIsNone(paper.budget_reason(3000000,**opts))
        self.assertTrue(paper.budget_reason(3000000,cap=10000000,**opts))

    def test_execution_rejects_inconsistent_ladder(self):
        q = dict(ask=".4",size="6",asks=[(".4","4")],tick=".01",minimum="5",ts=10)
        with self.assertRaisesRegex(ValueError,"size"):
            execution.execute(q,limit=D(".4"),rate=D(".01"),arrival=10,received=11,expiry=100)

    def test_no_ack_credit_or_double_count(self):
        intent = dict(order_id="o",market="c",asset_id="1",tif="FOK",shares="5",limit=".4")
        row = dict(id="t",market="c",asset_id="1",side="BUY",status="CONFIRMED",price=".4",
                   size="5",fee=".01",transaction_hash="hash",taker_order_id="o")
        def check(items):
            return LiveExecution.reconcile(intent,items,balance_delta="-2.01",cumulative="5")
        self.assertEqual(check([]),"blocked")
        self.assertEqual(check([dict(row,status="MATCHED")]),"blocked")
        self.assertEqual(check([row,row]),"reconciled")
        with self.assertRaises(ValueError):
            check([row,dict(row,size="4")])
        with self.assertRaises(RuntimeError):
            LiveExecution().submit(intent)

    def test_latency_statistics_exclude_unknown_and_failed_attempts(self):
        with self.db:
            for status in ("data_error","WAIT"):
                paper.record(self.db,"btc","cycle",category=status,elapsed_ms=3,source="rest",
                             requests=[["legacy",2],["new",300,"timeout"],["new",4,"ok"]])
        report = research.telemetry(self.db)["btc"]
        self.assertEqual(report["success_latency"]["p95_ms"],4)
        self.assertEqual(report["request_error_rate"],.5)
        self.assertEqual(report["recovery_to_snapshot"]["n"],1)

    def test_archive_requires_pinned_hash_and_eligible_labels(self):
        path = self.root/"account.db"
        with self.assertRaisesRegex(ValueError,"hash-pinned"):
            registry.archive(path,"wrong",[])
        with self.assertRaisesRegex(ValueError,"empty"):
            registry.archive(path,registry.digest(path),[])

    def test_rollback_and_manifest_tampering(self):
        registry.rollback(self.root)
        self.assertEqual(json.loads((self.root/"history.jsonl").read_text())["name"],"fusion")
        key = "a"*64
        (self.root/key).mkdir()
        (self.root/key/"manifest.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"changed"):
            registry.verify(self.root,key)

    def test_registry_purges_delayed_outcomes(self):
        rows = [dict(start=i*300,resolved=(i+1)*300+5,y=i%2) for i in range(142)]
        self.assertEqual([len(v) for v in registry.split(rows)],[90,30,20])
        rows[0]["resolved"] = 999999
        with self.assertRaises(ValueError):
            registry.split(rows)
        self.assertFalse(registry.eligible(dict(windows=50,model=dict(delta_ci=None)),"model"))

    def test_cross_asset_feature_excludes_contemporaneous_observation(self):
        rows = [dict(start=i*300,asset=a,x=[0,0,0,0,i,0,1,.5]) for i in range(11) for a in ("btc","eth")]
        rows[-1]["x"][4] = -9999
        research.with_history(rows)
        self.assertAlmostEqual(rows[-2]["x"][-3],1)
        self.assertEqual(rows[0]["x"][-2],1)
