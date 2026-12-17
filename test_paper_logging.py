import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from polysage import paper as p


class CompactDecisionTests(unittest.TestCase):
    def test_favorite_window_wait_explains_opening_and_closing(self):
        for remaining, expected in ((93, 'entry opens in 3s'),
                                    (59, 'entry closed')):
            message = (f'WAIT eth-updown-5m-1797447000: {remaining}s left; fusion P(up)=0.944; '
                       'favorite entry window requires 60-90s remaining')
            with self.subTest(remaining=remaining):
                line = p.status_line(message)
                self.assertIn(expected, line)
                self.assertIn('60-90s', line)

    def test_wait_keeps_coin_signal_and_reason_without_long_market_metadata(self):
        message = ('WAIT btc-updown-5m-1797447000: 240s left; fusion P(up)=0.838 '
                   '[uncalibrated proxy]; PTB=43350.056542; DOWN ask=0.16; model p=0.162; '
                   'estimated net edge=+0.001; estimated net edge +0.001 < 0.040')
        line = p.status_line(message)
        self.assertIn('BTC', line)
        self.assertIn('240s', line)
        self.assertIn('DOWN', line)
        self.assertIn('+0.001', line)
        self.assertIn('edge too low', line)
        self.assertNotIn('1797447000', line)
        self.assertNotIn('PTB=', line)
        self.assertNotIn('pUP', line)
        self.assertLess(len(line), 80)

    def test_held_exposure_and_resolution_are_short_and_unambiguous(self):
        line = p.status_line('WAIT eth-updown-5m-1797447000: 92s left; fusion P(up)=0.900 '
                             '[uncalibrated proxy]; PTB=1340.679549; shared account exposure already held by XRP')
        self.assertIn('ETH', line)
        self.assertIn('position held: XRP', line)
        self.assertNotIn('PTB', line)
        pending = p.status_line('WAIT xrp-updown-5m-1797447000: expired position pending official resolution')
        self.assertIn('awaiting official settlement', pending)
        self.assertNotIn('1797447000', pending)

    def test_every_cycle_still_prints_regular_decisions_and_changed_http_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            db = p.account(Path(folder)/'paper')
            try:
                outcomes = ['WAIT btc-updown-5m-1: 200s left; entry window',
                            'WAIT btc-updown-5m-1: 195s left; entry window',
                            OSError('market data host: HTTP 429'),
                            OSError('market data host: HTTP 500'), KeyboardInterrupt()]
                with patch.object(p, 'cycle', side_effect=outcomes), \
                        patch.object(p.time, 'sleep'), patch('builtins.print') as output:
                    with self.assertRaises(KeyboardInterrupt):
                        p.run_loop(db, False, assets=('btc',))
                lines = [call.args[0] for call in output.call_args_list]
                self.assertEqual(len(lines), 4)
                self.assertIn('200s', lines[0])
                self.assertIn('195s', lines[1])
                self.assertIn('429', lines[2])
                self.assertIn('500', lines[3])
            finally:
                db.close()


class AccountHeartbeatTests(unittest.TestCase):
    def test_rates_exclude_pending_positions_and_cancelled_intents(self):
        with tempfile.TemporaryDirectory() as folder:
            db = p.account(Path(folder)/'paper')
            try:
                with db:
                    p.record(db, "cancelled", "cancel")
                    for i, paid in enumerate((None, 5000000, 0, 5000000)):
                        db.execute("insert into orders values (?,?,?,?,?,?,?,?,?,?)",
                                   (str(i), "UP", str(i+1), 100, 2000000, 0, 80,
                                    None if paid is None else ("UP" if paid else "DOWN"),
                                    paid, None if paid is None else 110))
                state = p.summary(db)
                self.assertEqual(state["win_rate"], 2/3)
                self.assertEqual(state["loss_rate"], 1/3)
                self.assertIn("W/L 2/1 (W 66.67% / L 33.33%)", p.account_line(state))
            finally:
                db.close()

    def test_balance_is_not_repeated_between_periodic_reports_after_a_trade(self):
        with tempfile.TemporaryDirectory() as folder:
            db = p.account(Path(folder)/'paper')
            traded = [False]
            def cycle(*args, **kwargs):
                if traded[0]:
                    raise KeyboardInterrupt
                traded[0] = True
                p.fill(db, 'btc-updown-5m-1', 'UP', '1', p.clock.now()+60, p.D('.60'), p.D('.05'))
                return 'PAPER BUY btc-updown-5m-1: 5 UP shares @ 0.60 plus simulated fee'
            try:
                with patch.object(p, 'cycle', side_effect=cycle), \
                        patch.object(p.time, 'sleep'), patch('builtins.print') as output:
                    with self.assertRaises(KeyboardInterrupt):
                        p.run_loop(db, False, assets=('btc',))
                lines = [call.args[0] for call in output.call_args_list]
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0].startswith('[paper buy]'))
            finally:
                db.close()

    def test_reports_unchanged_account_during_blocked_work_and_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            db = p.account(Path(folder)/'paper')
            seen = threading.Event()
            lines = []
            def capture(line, **kwargs):
                if line.startswith('[account]'):
                    lines.append(line)
                    if len(lines) >= 2:
                        seen.set()
            try:
                with patch('builtins.print', side_effect=capture):
                    with p.account_heartbeat(db, interval=.03):
                        # Simulate the trader waiting on a slow remote request.
                        self.assertTrue(seen.wait(2))
                    count = len(lines)
                    time.sleep(.08)
                    self.assertEqual(len(lines), count)
                self.assertIn('$100.00', lines[0])
                self.assertIn('W/L 0/0 (rates pending)', lines[0])
                self.assertEqual(p.summary(db)['cash'], 100)
                self.assertFalse(any(t.name == 'paper-account-log' for t in threading.enumerate()))
            finally:
                db.close()

    def test_reporter_uses_a_separate_readonly_connection(self):
        with tempfile.TemporaryDirectory() as folder:
            db = p.account(Path(folder)/'paper')
            seen = threading.Event()
            original = p.summary
            errors = []
            def inspect(reader):
                try:
                    reader.execute('delete from orders')
                    errors.append('write unexpectedly succeeded')
                except p.sqlite3.OperationalError as error:
                    if 'readonly' not in str(error).lower():
                        errors.append(str(error))
                result = original(reader)
                seen.set()
                return result
            try:
                with patch.object(p, 'summary', side_effect=inspect), patch('builtins.print'):
                    with p.account_heartbeat(db, interval=.02):
                        self.assertTrue(seen.wait(2))
                self.assertEqual(errors, [])
            finally:
                db.close()
