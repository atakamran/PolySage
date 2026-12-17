"""Portfolio invariants: real SQLite, only external market/time boundaries replaced."""
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from polysage import paper as p, research


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"account"
        self.db = p.account(self.root)
        self.addCleanup(lambda: self.db.close())
        self.now = 1800000240
        mock = patch.object(p.clock, "now", return_value=self.now)
        mock.start()
        self.addCleanup(mock.stop)

    def buy(self, asset, price=".20", end=1800000300):
        return p.fill(self.db, f"{asset}-updown-5m-1800000000", "UP", "1", end,
                      p.D(price), p.D(".01"))

    def test_four_affordable_coins_can_be_held_together(self):
        for asset in p.ASSETS:
            self.assertTrue(self.buy(asset), asset)
        state = p.summary(self.db)
        self.assertEqual(state["cash"], 95.968)
        self.assertEqual(state["unsettled_cost"], 4.032)
        self.assertEqual(state["realized"], 0)
        self.assertEqual(state["drawdown"], 0)

    def test_all_four_can_buy_five_shares_at_strategy_price_ceiling(self):
        for asset in p.ASSETS:
            rate = p.D(".05") if asset == "btc" else p.D(".01")
            self.assertTrue(p.fill(self.db, f"{asset}-updown-5m-1800000000", "UP", "1",
                                   self.now+60, p.D(".88"), rate))
        state = p.summary(self.db)
        self.assertEqual(state["open_positions"], 4)
        self.assertEqual(state["unsettled_cost"], 17.64224)
        self.assertEqual(state["cash"], 82.35776)

    def test_same_asset_cannot_stack_across_windows(self):
        self.assertTrue(self.buy("btc"))
        self.assertFalse(p.fill(self.db, "btc-updown-5m-1800000300", "DOWN", "2",
                                self.now+600, p.D(".20"), p.D(".01")))
        self.assertFalse(p.reserve(self.db, "btc-updown-5m-1800000600", 1000000))

    def test_reservations_are_independent_but_aggregate_budget_is_atomic(self):
        barrier = threading.Barrier(4)
        def reserve(asset):
            with closing(sqlite3.connect(self.root/"account.db")) as db:
                barrier.wait(timeout=5)
                return p.reserve(db, f"{asset}-updown-5m-1800000000", 5000000)
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(reserve, p.ASSETS)), 4)
        self.assertEqual(p.summary(self.db)["reserved"], 20)
        self.assertFalse(p.reserve(self.db, "btc-updown-5m-1800000300", 100000))
        p.recover(self.db)
        self.assertEqual(p.summary(self.db)["cash"], 100)
        self.assertEqual(self.db.execute("select count(*) from events where kind='cancel'").fetchone()[0], 4)

    def test_unsettled_and_reserved_costs_share_loss_budget(self):
        self.assertTrue(self.buy("btc", ".60"))  # 3.012 dollars at risk
        with self.db:
            self.db.execute("insert into orders values ('old','UP','9',0,15000000,0,0,'DOWN',0,?)", (self.now,))
        self.assertTrue(p.reserve(self.db, "eth-updown-5m-1800000000", 1500000))
        self.assertFalse(p.reserve(self.db, "sol-updown-5m-1800000000", 600000))
        self.assertFalse(self.buy("xrp", ".20"))
        self.assertEqual(p.summary(self.db)["cash"], 80.488)

    def test_expired_btc_does_not_prevent_eth_strategy_entry(self):
        self.assertTrue(self.buy("btc"))
        with self.db:
            self.db.execute("update orders set expiry=?", (self.now-1,))
        quotes = {s: dict(ts=self.now, ask=p.D(a), bid=p.D(b), size=p.D(10), support=p.D(25))
                  for s,a,b in (("UP", ".70", ".69"), ("DOWN", ".31", ".30"))}
        observation = ("eth-updown-5m-1800000000", {"UP":"1", "DOWN":"2"},
                       self.now+60, p.D(".01"), quotes)
        with patch.object(p, "snapshot", return_value=observation), patch.object(p.time, "sleep"), \
                patch.object(p, "book", return_value=dict(ts=self.now+1, ask=p.D(".70"), size=p.D(10))):
            self.assertIn("PAPER BUY", p.cycle(self.db, "eth"))
        self.assertEqual(self.db.execute("select count(*) from orders where paid is null").fetchone()[0], 2)

    def test_each_held_asset_resolves_its_own_order_once(self):
        for asset in p.ASSETS:
            self.assertTrue(self.buy(asset))
        with self.db:
            self.db.execute("update orders set expiry=?", (self.now-1,))
        market = dict(closed=True, outcomePrices=["1", "0"], resolutionStatus="resolved", resolutionMechanism="oracle")
        with patch.object(p, "market", return_value=(market, {"UP":"1", "DOWN":"2"})):
            for asset in reversed(p.ASSETS):
                self.assertIn("SETTLED", p.cycle(self.db, asset))
        self.assertEqual(p.summary(self.db)["cash"], 115.968)
        self.assertEqual(p.summary(self.db)["wins"], 4)

    def test_marks_require_every_unsettled_position(self):
        self.assertTrue(self.buy("btc"))
        self.assertTrue(self.buy("eth"))
        with self.db:
            p.record(self.db, "btc-updown-5m-1800000000", "mark", bid_value=1.5)
        self.assertIsNone(p.summary(self.db)["unrealized_value"])
        with self.db:
            p.record(self.db, "eth-updown-5m-1800000000", "mark", bid_value=2.0)
        self.assertEqual(p.summary(self.db)["unrealized_value"], 3.5)

    def test_subset_manages_all_previously_held_assets(self):
        for asset in ("btc", "eth", "sol"):
            self.assertTrue(self.buy(asset))
        with patch.object(p, "cycle", return_value="HOLD position") as cycle, patch("builtins.print"):
            p.run_loop(self.db, once=True, assets=("xrp",))
        self.assertEqual({call.args[1] for call in cycle.call_args_list}, set(p.ASSETS))

    def test_interrupted_legacy_reservation_is_released_without_rewriting_orders(self):
        self.assertTrue(self.buy("btc"))
        identity = p.summary(self.db)["experiment"]
        with self.db:
            self.db.execute("create table reservation(slot integer primary key check(slot=1),slug text,amount integer)")
            self.db.execute("insert into reservation values(1,'eth-updown-5m-1800000000',1000000)")
        p.recover(self.db)
        self.assertEqual(p.summary(self.db)["cash"], 98.992)
        self.assertEqual(p.summary(self.db)["experiment"], identity)

    def test_held_coin_still_contributes_an_independent_research_observation(self):
        self.assertTrue(self.buy("eth"))
        quotes = {s: dict(ts=self.now, ask=p.D(a), bid=p.D(b), size=p.D(10), support=p.D(25))
                  for s,a,b in (("UP", ".60", ".59"), ("DOWN", ".41", ".40"))}
        slug = "eth-updown-5m-1800000000"
        observation = (slug, {"UP":"1", "DOWN":"2"}, self.now+60, p.D(".01"), quotes,
                       dict(slug=slug, asof=self.now, p_up=.85, reference=100))
        with patch.object(p.local, "running", True, create=True), \
                patch.object(p.local, "sampled", None, create=True), \
                patch.object(p.clock, "synced", p.time.monotonic()), \
                patch.object(p.fusion_engine, "reference", return_value=100), \
                patch.object(p, "snapshot", return_value=observation), \
                patch.object(p, "book", return_value=dict(ts=self.now, support=5, bid=p.D(".59"))):
            self.assertIn("HOLD", p.cycle(self.db, "eth", "oracle_fusion"))
        self.assertEqual(self.db.execute("select count(*) from events where kind='prediction'").fetchone()[0], 1)
        self.assertEqual(self.db.execute("select count(*) from orders").fetchone()[0], 1)
        p.local.shadow = None


class PortfolioReplayTests(unittest.TestCase):
    def row(self, asset, *, start=0, resolved=400, win=True):
        quotes = {side:dict(ask=p.D(price), bid=p.D(price)-p.D(".01"), size=p.D(10), support=p.D(25))
                  for side,price in (("UP", ".70"), ("DOWN", ".31"))}
        q = dict(ask=".70", size="10", ts=start+241, tick=".01", minimum="5", asks=[(".70", "10")])
        return dict(slug=f"{asset}-updown-5m-{start}", asset=asset, regime="low", start=start,
                    at=start+240, resolved=resolved, y=int(win), quotes=quotes, rate=".01",
                    arrival=dict(received=start+241.1, quotes={"UP":q}))

    def test_replay_can_enter_four_coins_before_any_resolves(self):
        rows = [self.row(asset) for asset in p.ASSETS]
        report = research.replay(rows, [.85]*4)
        self.assertEqual(report["completed"], 4)
        self.assertAlmostEqual(report["pnl"], 5.958)

    def test_replay_loss_stop_counts_all_pending_exposure(self):
        rows = []
        # Four initial losses cost 14.042. Next window admits only one more
        # 3.5105 entry. Future wins cannot replenish the budget before resolution.
        for start, win in ((0, False), (600, True)):
            rows.extend(self.row(asset, start=start, resolved=start+500, win=win) for asset in p.ASSETS)
        report = research.replay(rows, [.85]*8)
        self.assertEqual(report["completed"], 5)
        self.assertEqual(report["reasons"]["risk"], 3)
        self.assertAlmostEqual(report["pnl"], -12.5525)

    def test_replay_does_not_spend_future_wins(self):
        rows = [self.row(asset, resolved=5000) for asset in p.ASSETS]
        rows += [self.row(asset, start=600, resolved=5100) for asset in p.ASSETS]
        report = research.replay(rows, [.85]*8)
        self.assertEqual(report["completed"], 4)
        self.assertEqual(report["reasons"]["shared exposure"], 4)

    def test_replay_must_afford_decision_limit_before_price_improves(self):
        rows = [self.row(asset, resolved=400, win=False) for asset in p.ASSETS]
        rows.append(self.row("btc", start=600, resolved=1000, win=False))
        improved = self.row("eth", start=1200, resolved=1600)
        improved["arrival"]["quotes"]["UP"].update(ask=".12", asks=[(".12", "10")])
        report = research.replay(rows+[improved], [.85]*6)
        self.assertEqual(report["completed"], 5)
        self.assertEqual(report["reasons"]["risk"], 1)
        self.assertAlmostEqual(report["pnl"], -17.5525)

    def test_replay_keeps_full_intent_reserved_until_arrival(self):
        rows = [self.row(asset, resolved=400, win=False) for asset in p.ASSETS]
        for index, asset in enumerate(("btc", "eth")):
            row = self.row(asset, start=600, resolved=1000)
            row["at"] += index*.1
            row["arrival"]["quotes"]["UP"].update(ask=".12", asks=[(".12", "10")])
            rows.append(row)
        report = research.replay(rows, [.85]*6)
        self.assertEqual(report["completed"], 5)
        self.assertEqual(report["reasons"]["risk"], 1)
        self.assertAlmostEqual(report["pnl"], -9.64728)


if __name__ == "__main__":
    unittest.main()
