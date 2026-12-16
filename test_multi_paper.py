import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polysage import logx
from polysage import paper as p


class MultiPaperTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = p.account(Path(folder.name) / "account")
        self.addCleanup(self.db.close)

    def test_four_assets_use_own_slugs_and_verified_fees(self):
        now = 1800000240
        for asset, rate in (("btc", ".05"), ("eth", ".01"), ("sol", ".01"), ("xrp", ".01")):
            m = dict(endDate="2027-01-15T08:05:00Z", closed=False, acceptingOrders=True,
                     feesEnabled=True, feeSchedule=dict(rate=rate, exponent=1))
            quote = dict(ts=now)
            with self.subTest(asset=asset), patch.object(p.clock, "now", return_value=now), \
                    patch.object(p, "market", return_value=(m, {"UP": "1", "DOWN": "2"})) as market, \
                    patch.object(p, "book", return_value=quote):
                result = p.observe(asset)
                market.assert_called_once_with(f"{asset}-updown-5m-1800000000")
                self.assertEqual(result[3], p.D(rate))

    def test_missing_fee_metadata_is_rejected(self):
        m = dict(endDate="2027-01-15T08:05:00Z", closed=False, acceptingOrders=True, feesEnabled=True)
        with patch.object(p.clock, "now", return_value=1800000240), \
                patch.object(p, "market", return_value=(m, {})):
            with self.assertRaisesRegex(ValueError, "fee schedule"):
                p.observe("eth")

    def test_failure_in_btc_does_not_stop_other_coins(self):
        with patch.object(p, "cycle", side_effect=[ValueError("bad BTC"), "WAIT ETH", "WAIT SOL", "WAIT XRP"]) as cycle, \
                patch("builtins.print") as output:
            self.assertEqual(p.run_loop(self.db, once=True), 2)
        self.assertEqual([c.args[1] for c in cycle.call_args_list], ["btc", "eth", "sol", "xrp"])
        self.assertIn("[wait] XRP", " ".join(str(c) for c in output.call_args_list))
        self.assertEqual(p.summary(self.db)["cash"], 100)

    def test_shared_cash_prevents_second_coin_exposure(self):
        now = p.clock.now()
        self.assertTrue(p.fill(self.db, "btc-updown-5m-1", "UP", "1", now+60, p.D(".8"), p.D(".05")))
        self.assertFalse(p.fill(self.db, "eth-updown-5m-1", "DOWN", "2", now+60, p.D(".8"), p.D(".01")))
        self.assertEqual(self.db.execute("select count(*) from orders").fetchone()[0], 1)

    def test_probe_checks_all_assets_without_account(self):
        result = ("slug", {}, 1800000300, p.D(".01"), {})
        with patch.object(p, "snapshot", return_value=result) as snapshot, \
                patch.object(p, "account") as account, patch("builtins.print"):
            self.assertEqual(p.main(["--probe"]), 0)
        self.assertEqual([c.args[0] for c in snapshot.call_args_list], ["btc", "eth", "sol", "xrp"])
        account.assert_not_called()

    def test_subset_keeps_existing_position_under_management(self):
        p.fill(self.db, "btc-updown-5m-1", "UP", "1", p.clock.now()+60, p.D(".8"), p.D(".05"))
        with patch.object(p, "cycle", return_value="HOLD shared position") as cycle, patch("builtins.print"):
            p.run_loop(self.db, once=True, assets=("eth",))
        self.assertEqual([call.args[1] for call in cycle.call_args_list], ["btc", "eth"])

    def test_empty_book_skips_only_that_asset(self):
        with patch.object(p, "cycle", side_effect=[p.NoLiquidityError("Empty asks"), "WAIT ETH", "WAIT SOL", "WAIT XRP"]), \
                patch("builtins.print") as output:
            self.assertEqual(p.run_loop(self.db, once=True), 2)
        lines = [str(call.args[0]) for call in output.call_args_list]
        self.assertIn("[skip] BTC | Empty asks", lines)
        self.assertIn("[wait] XRP", lines)

    def test_invalid_asset_does_not_open_account(self):
        with patch.object(p, "account") as account, patch("sys.stderr", new=io.StringIO()):
            with self.assertRaises(SystemExit):
                p.main(["--assets", "doge"])
        account.assert_not_called()

    def test_existing_logger_has_status_colors_and_plain_output(self):
        for tag, color in (("wait", "byellow"), ("skip", "yellow"), ("no trade", "bred"), ("paper buy", "bgreen")):
            with self.subTest(tag=tag), patch.object(logx, "_use_colour", True):
                terminal, plain = logx._format(f"[{tag}] BTC sample")
                self.assertIn("\x1b["+logx._FG[color]+"m", terminal)
                self.assertNotIn("\x1b", plain)
            with patch.object(logx, "_use_colour", False):
                self.assertNotIn("\x1b", logx._format(f"[{tag}] BTC sample")[0])


class ClockBudgetTests(unittest.TestCase):
    def test_conservative_bound_handles_slow_whole_second_samples(self):
        clock = p.MarketClock()
        mono = [10.0]
        def sample(url):
            mono[0] += 1.2
            return int(1800000000 + mono[0])
        with patch.object(p.time, "monotonic", side_effect=lambda: mono[0]), \
                patch.object(p.time, "sleep", side_effect=lambda delay: mono.__setitem__(0, mono[0]+delay)), \
                patch.object(p, "get", side_effect=sample):
            clock.sync()
            self.assertGreaterEqual(clock.offset, 1800000000)
            self.assertLessEqual(clock.uncertainty, 2)
            self.assertGreater(clock.uncertainty, .9)

    def test_failed_clock_sync_has_network_backoff(self):
        clock = p.MarketClock()
        mono = [10.0]
        def sample(url):
            mono[0] += 5
            return int(1800000000 + mono[0])
        with patch.object(p.time, "monotonic", side_effect=lambda: mono[0]), \
                patch.object(p.time, "sleep"), patch.object(p, "get", side_effect=sample) as get:
            with self.assertRaises(p.BookTimingError):
                clock.sync()
            count = get.call_count
            with self.assertRaises(p.BookTimingError):
                clock.sync()
            self.assertEqual(get.call_count, count)
            self.assertIsNone(clock.offset)
