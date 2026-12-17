"""Offline fixtures for shared order terms and prospective favorite research."""
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from polysage import execution, fusion, paper, research
from polysage.live import LiveExecution


class FavoriteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = paper.account(Path(tmp.name)/"paper")
        self.addCleanup(self.db.close)
        self.start = 1800000000
        self.now = self.start+225
        self.end = self.start+300
        self.tokens = dict(UP="1", DOWN="2")
        self.quotes = {"UP":self.quote(".92"), "DOWN":self.quote(".09")}
        self.info = dict(asof=self.now-1, p_up=.98, reference=100)
        self.args = dict(end=self.end, now=self.now, rate=D(".05"))

    def quote(self, ask):
        price = D(ask)
        return dict(ts=self.now, condition="condition", ask=price, size=D(20), bid=price-D(".01"),
                    support=D(30), asks=[(price,D(20))], tick=D(".01"), minimum=D(5))

    def plan_args(self, asset="btc"):
        return dict(
            slug=f"{asset}-updown-5m-{self.start}", outcome="UP", tokens=self.tokens,
            quotes=self.quotes, rate=D(".05" if asset=="btc" else ".01"),
            now=self.now, expiry=self.end, strategy=fusion.FAVORITE)

    def test_market_threshold_and_proxy_disagreement(self):
        self.assertIsNone(fusion.favorite_90({"UP":self.quote(".90")}))
        self.assertEqual(fusion.favorite_90({"UP":self.quote(".10")}),"DOWN")
        self.assertEqual(fusion.favorite_90(self.quotes),"UP")
        for update in [dict(p_up=.5),dict(p_up=.961),dict(asof=self.now-7)]:
            side, why = fusion.confirmed_favorite(self.info|update,self.quotes,**self.args)
            self.assertIsNone(side)
            self.assertTrue(why)
        q = dict(UP=self.quotes["DOWN"], DOWN=self.quotes["UP"])
        self.assertEqual(fusion.confirmed_favorite(self.info|dict(p_up=.02),q,**self.args)[0],"DOWN")

    def test_insufficient_market_depth_time_and_spread(self):
        for change in (dict(size=D(9)),dict(bid=D(".90"))):
            self.assertIsNone(fusion.confirmed_favorite(self.info, self.quotes|dict(
                UP=self.quotes["UP"]|change),**self.args)[0])
        for fn in (fusion.confirmed_favorite,fusion.favorite_entry):
            self.assertIsNone(fn(self.info,self.quotes,**(self.args|dict(end=self.now+95)))[0])

    def test_wait_reports_each_failed_threshold_and_selected_quote(self):
        # The BTC observation in the user's log: both confidence and edge fail.
        quotes = dict(UP=self.quote(".86"), DOWN=self.quote(".15"))
        side, reasons = fusion.confirmed_favorite(
            self.info|dict(p_up=.899), quotes, **self.args)
        self.assertIsNone(side)
        detail = "; ".join(reasons)
        self.assertIn("UP ask=0.86", detail)
        self.assertIn("proxy p=0.899 < 0.900", detail)
        self.assertIn("estimated net edge +0.033 < 0.040", detail)

    def test_price_cap_refusal_is_not_hidden_by_negative_edge(self):
        quotes = dict(UP=self.quote(".99"), DOWN=self.quote(".02"))
        side, reasons = fusion.confirmed_favorite(self.info, quotes, **self.args)
        self.assertIsNone(side)
        message = (f"WAIT btc-updown-5m-{self.start}: 75s left; fusion P(up)=0.980; "
                   + "; ".join(reasons))
        line = paper.status_line(message)
        self.assertIn("UP 0.99", line)
        self.assertIn("ask 0.99 > 0.95", line)
        self.assertIn("edge", line)

    def test_eligible_favorite_fills_five_shares_after_fresh_arrival(self):
        instant = [self.now]
        args = self.plan_args()
        snap = (args["slug"], self.tokens, self.end, args["rate"], self.quotes,
                self.info|dict(slug=args["slug"]))
        def fresh_book(*unused):
            instant[0] = self.now+.8
            return self.quotes["UP"]|dict(ts=self.now+.6)
        with patch.object(paper.local, "running", True, create=True), \
                patch.object(paper.clock, "synced", paper.time.monotonic()), \
                patch.object(paper.clock, "now", side_effect=lambda: instant[0]), \
                patch.object(paper.fusion_engine, "reference"), \
                patch.object(paper, "snapshot", return_value=snap), \
                patch.object(paper, "arrival_book", side_effect=fresh_book), \
                patch.object(paper.time, "sleep"):
            decision = paper.cycle(self.db, "btc", fusion.FAVORITE)
        self.assertTrue(decision.startswith("PAPER BUY"), decision)
        # 5 * .92 plus 5 * .05 * .92 * .08 = 4.6184.
        self.assertEqual(self.db.execute("select side,cost,fee from orders").fetchone(),
                         ("UP", 4618400, 18400))
        self.assertEqual(self.db.execute("select count(*) from reservations").fetchone()[0], 0)

    def test_each_coin_uses_same_five_share_plan_in_paper_and_preview(self):
        with patch.object(paper.local,"running",True,create=True), \
                patch.object(paper.clock,"synced",paper.time.monotonic()), \
                patch.object(paper.clock,"now",return_value=self.now), \
                patch.object(paper.fusion_engine,"reference"), patch.object(paper,"arrive",return_value="WAIT"):
            for asset in paper.ASSETS:
                args = self.plan_args(asset)
                snap = (args["slug"], self.tokens, self.end, args["rate"], self.quotes,
                        dict(self.info,slug=args["slug"]))
                with patch.object(paper,"snapshot",return_value=snap):
                    paper.cycle(self.db,asset,fusion.FAVORITE)
                raw, = self.db.execute("select detail from events where kind='intent' and slug=?",
                                       (args["slug"],)).fetchone()
                preview = LiveExecution.preview(**args)
                self.assertEqual(json.loads(raw)["plan"], json.loads(json.dumps(preview,default=str)))
                self.assertEqual((preview["shares"],preview["tif"]),(5,"FOK"))
                self.assertLess(preview["max_cost"],5)
        self.assertEqual(self.db.execute("select count(*) from events where kind='favorite-signal'").fetchone()[0],4)

    def test_reject_stale_mismatched_and_off_grid_plans(self):
        for change in (dict(ts=self.now-3),dict(condition="other"),dict(tick=D(".05")),
                       dict(minimum=D(6)),dict(size=D(4))):
            args = self.plan_args()
            args["quotes"] = self.quotes|dict(UP=self.quotes["UP"]|change)
            with self.assertRaises(ValueError):
                LiveExecution.preview(**args)
        for quantity in (4,6):
            with self.assertRaises(ValueError):
                execution.execute(self.quotes["UP"],limit=D(".92"),rate=D(".05"),arrival=self.now,
                                  received=self.now,expiry=self.end,quantity=D(quantity))

    def test_reconcile_exact_five_and_stop_on_fee_overrun(self):
        plan = dict(LiveExecution.preview(**self.plan_args()),order_id="order")
        trade = dict(id="a",side="BUY",asset_id="1",market="condition",taker_order_id="order",
                     price=".92",size="3",fee=".01104",status="CONFIRMED",transaction_hash="receipt")
        tail = dict(trade,id="b",size="2",fee=".00736")
        def check(items, delta="-4.6184"):
            return LiveExecution.reconcile(plan, items, balance_delta=delta, cumulative="5")
        self.assertEqual(check([trade,trade]),"blocked")
        self.assertEqual(check([trade,tail]),"reconciled")
        self.assertEqual(check([trade,dict(tail,fee=".01736")],"-4.6284"),"blocked")
        with self.assertRaises(RuntimeError):
            LiveExecution.submit(plan)

    def test_correct_signal_without_arrival_is_never_a_fill(self):
        row = dict(asset="btc",slug="btc-updown-5m-1800000000",regime="low",
                   quotes=self.quotes,at=self.now,start=self.start,rate=".05",y=1,resolved=self.end+45,
                   x=[.915]+[0]*7+[1,.98],arrival=None,arrivals={})
        self.assertEqual(research.compare_signals([row])["favorite_90"]["correct"],1)
        self.assertEqual(research.replay([row],favorite="favorite_90")["completed"],0)
        signal = json.dumps(dict(decision_ts=self.now,side="UP",favorite_90="UP"))
        for offset,count in ((.1,1),(.6,0)):
            report = research.logged_favorites([(row["slug"],signal,self.now+offset)],[row])
            self.assertEqual(report["eligible_labeled"],count)
        row["arrival"] = dict(received=self.now+1,quotes={
            key:dict(q,ts=self.now+.6) for key,q in self.quotes.items()})
        for style in ("favorite_90","confirmed_favorite"):
            self.assertEqual(research.replay([row],favorite=style)["completed"],1)
