"""Transport recovery without relaxing executable quote or order limits."""
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polysage import paper as p
from polysage.stream import Feed


class TransportBudgetTests(unittest.TestCase):
    def test_slow_tls_setup_does_not_spend_the_book_read_timeout(self):
        def network(request, timeout):
            connect = timeout[0] if isinstance(timeout, tuple) else timeout
            if connect < 4:
                raise TimeoutError("TLS setup needs four seconds")
            return io.BytesIO(b'{"ok":true}')
        with patch.object(p.local, 'running', True, create=True), \
                patch.object(p, 'urlopen', side_effect=network), patch.object(p.time, 'sleep'):
            self.assertEqual(p.get('https://clob.polymarket.com/books'), {'ok': True})

    def test_metadata_read_can_recover_after_six_seconds(self):
        def network(request, timeout):
            read = timeout[1] if isinstance(timeout, tuple) else timeout
            if read < 6:
                raise TimeoutError("metadata response needs six seconds")
            return io.BytesIO(b'{"ok":true}')
        with patch.object(p.local, 'running', True, create=True), \
                patch.object(p, 'urlopen', side_effect=network), patch.object(p.time, 'sleep'):
            self.assertEqual(p.get('https://data-api.binance.vision/api/v3/klines'), {'ok': True})

    def test_arrival_deadline_prevents_another_transport_attempt(self):
        mono, requests = [10.0], []
        def network(request, timeout):
            requests.append(timeout)
            mono[0] += sum(timeout) if isinstance(timeout, tuple) else timeout*2
            raise TimeoutError('network unavailable')
        with patch.object(p.local, 'running', True, create=True), \
                patch.object(p.local, 'request_deadline', 11.5, create=True), \
                patch.object(p.time, 'monotonic', side_effect=lambda:mono[0]), \
                patch.object(p.time, 'sleep', side_effect=lambda delay:mono.__setitem__(0,mono[0]+delay)), \
                patch.object(p, 'urlopen', side_effect=network):
            with self.assertRaises(p.BookTimingError):
                p.get('https://clob.polymarket.com/book?token_id=1')
        self.assertEqual(len(requests), 1)
        self.assertLessEqual(mono[0], 11.5)


class RecoveryBehaviorTests(unittest.TestCase):
    def test_stale_book_reacquires_pair_without_recalibrating_recent_clock(self):
        clock = p.MarketClock()
        clock.synced = time.monotonic()-30
        payload = dict(asset_id='1', timestamp='97716', tick_size='.01', min_order_size='5',
                       asks=[dict(price='.80',size='10')], bids=[dict(price='.79',size='25')])
        attempts = []
        def observe(*args, **kwargs):
            attempts.append(1)
            if len(attempts) == 1:
                p.parse_book(payload, '1')
            return 'fresh pair'
        with patch.object(p, 'clock', clock), patch.object(clock, 'now', return_value=100), \
                patch.object(clock, 'sync', side_effect=AssertionError('Stale depth should not recalibrate a recent clock')), \
                patch.object(p, 'observe', side_effect=observe), patch.object(p.time, 'sleep'):
            self.assertEqual(p.snapshot('btc'), 'fresh pair')
        self.assertEqual(len(attempts), 2)

    def test_clock_backoff_is_reported_as_wait_without_network_or_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'account'
            p.account(root).close()
            clock = p.MarketClock()
            clock.retry_after = time.monotonic()+15
            stop = threading.Event()
            lines = []
            with patch.object(p, 'clock', clock), patch('builtins.print', side_effect=lambda s,**kw:lines.append(s)), \
                    patch.object(stop, 'wait', side_effect=lambda delay:stop.set()), \
                    patch.object(p, 'get', side_effect=AssertionError('cooldown must not request data')):
                p.monitor(root/'account.db', 'sol', 'momentum', stop, True)
            self.assertTrue(lines[0].startswith('[wait]'), lines)
            with closing(sqlite3.connect(root/'account.db')) as db:
                event = json.loads(db.execute("select detail from events where kind='cycle'").fetchone()[0])
                self.assertEqual(event['category'], 'clock_wait')

    def test_fresh_postarrival_websocket_depth_can_fill_without_rest_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            db = p.account(Path(folder)/'account')
            now, mono = 1800000240, [10.0]
            clock = p.MarketClock()
            clock.uncertainty = 0
            clock.now = lambda:now+mono[0]-10
            quote = dict(ask=p.D('.80'), condition='condition', tick=p.D('.01'), minimum=p.D(5))
            raw = dict(asset_id='1', market='condition', timestamp=str(int((now+.5)*1000)),
                       tick_size='.01',min_order_size='5',
                       asks=[dict(price='.80',size='10')], bids=[dict(price='.79',size='25')])
            feed = SimpleNamespace(read=lambda:{'1':raw})
            try:
                with patch.object(p,'clock',clock), patch.object(p.local,'feed',feed,create=True), \
                        patch.object(p.local,'running',True,create=True), \
                        patch.object(p.time,'sleep',side_effect=lambda delay:mono.__setitem__(0,mono[0]+delay)), \
                        patch.object(p.time,'monotonic',side_effect=lambda:mono[0]), \
                        patch.object(p,'book',side_effect=AssertionError('Unnecessary REST roundtrip')):
                    result = p.arrive(db,'eth-updown-5m-1800000000','UP',{'UP':'1','DOWN':'2'},
                                      now+60,quote,p.D('.01'),'oracle_fusion',p.D('.12'),5,now+.5,10)
                    self.assertIn('PAPER BUY',result)
                    self.assertEqual(p.summary(db)['cash'],95.992)
            finally:
                db.close()

    def test_empty_books_then_internet_outage_then_fresh_data_resume_same_account(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'account'
            with closing(p.account(root)) as db:
                identity = p.summary(db)['experiment']
            now = 1800000240
            clock = p.MarketClock()
            clock.synced = time.monotonic()
            clock.now = lambda:now
            quotes = {s:dict(ts=now,ask=p.D(a),bid=p.D(b),size=10,support=25)
                      for s,a,b in (('UP','.60','.59'),('DOWN','.41','.40'))}
            outcomes = [p.NoLiquidityError('Empty bids depth'), OSError('internet disconnected'),
                        ('eth-updown-5m-1800000000',{'UP':'1','DOWN':'2'},now+60,p.D('.01'),quotes)]
            stop, waits = threading.Event(), []
            def wait(delay):
                waits.append(delay)
                if len(waits)==3:
                    stop.set()
            with patch.object(p,'clock',clock), patch.object(p,'snapshot',side_effect=outcomes), \
                    patch.object(stop,'wait',side_effect=wait), patch('builtins.print'):
                p.monitor(root/'account.db','eth','momentum',stop,True)
            with closing(sqlite3.connect(root/'account.db')) as db:
                categories=[json.loads(raw)['category'] for raw, in db.execute("select detail from events where kind='cycle'")]
                self.assertEqual(categories,['liquidity','data_error','WAIT'])
                self.assertEqual(p.summary(db)['cash'],100)
                self.assertEqual(p.summary(db)['experiment'],identity)

    def test_invalid_websocket_arrival_uses_fresh_validated_rest_depth(self):
        now = 1800000240
        initial = dict(condition='condition',tick=p.D('.01'),minimum=p.D(5))
        row = dict(asset_id='1',market='condition',timestamp=str(int((now+.5)*1000)),
                   tick_size='.01',min_order_size='5',
                   asks=[dict(price='.80',size='10')],bids=[dict(price='.79',size='25')])
        rest = dict(row,timestamp=str(int((now+.6)*1000)),tick_size='.01',min_order_size='5',
                    asks=[dict(price='.75',size='10')],bids=[dict(price='.74',size='25')])
        cases = [dict(row,timestamp=str(now*1000)), dict(row,timestamp=str((now+3)*1000)),
                 dict(row,asset_id='2'), dict(row,market='other'),
                 dict(row,bids=[dict(price='.90',size='25')])]
        for invalid in cases:
            with self.subTest(invalid=invalid), patch.object(p.clock,'now',return_value=now+.6), \
                    patch.object(p.local,'feed',SimpleNamespace(read=lambda:{'1':invalid}),create=True), \
                    patch.object(p,'get',return_value=rest):
                result = p.arrival_book('1',now+.5,initial)
                self.assertEqual(result['ask'],p.D('.75'))
                self.assertEqual(result['condition'],'condition')

    def test_websocket_tick_change_cannot_be_overwritten_by_decision_metadata(self):
        now = 1800000240
        initial = dict(condition='condition',tick=p.D('.001'),minimum=p.D(5))
        row = dict(asset_id='1',market='condition',timestamp=str(int((now+.5)*1000)),
                   tick_size='.01',min_order_size='5',asks=[dict(price='.80',size='10')],
                   bids=[dict(price='.79',size='25')])
        with patch.object(p.clock,'now',return_value=now+.6), \
                patch.object(p.local,'feed',SimpleNamespace(read=lambda:{'1':row}),create=True):
            fresh = p.arrival_book('1',now+.5,initial)
            self.assertEqual(fresh['tick'],p.D('.01'))
            with self.assertRaises(ValueError):
                p.execution.execute(fresh,limit=p.D('.805'),rate=p.D('.01'),arrival=now+.5,
                                    received=now+.6,expiry=now+60)

    def test_websocket_missing_order_metadata_requires_rest_validation(self):
        now = 1800000240
        initial = dict(condition='condition',tick=p.D('.01'),minimum=p.D(5))
        row = dict(asset_id='1',market='condition',timestamp=str(int((now+.5)*1000)),
                   asks=[dict(price='.80',size='10')],bids=[dict(price='.79',size='25')])
        rest = dict(row,tick_size='.01',min_order_size='5',asks=[dict(price='.75',size='10')],
                    bids=[dict(price='.74',size='25')])
        with patch.object(p.clock,'now',return_value=now+.6), \
                patch.object(p.local,'feed',SimpleNamespace(read=lambda:{'1':row}),create=True), \
                patch.object(p,'get',return_value=rest):
            self.assertEqual(p.arrival_book('1',now+.5,initial)['ask'],p.D('.75'))

    def test_request_deadline_does_not_leak_to_subsequent_recovery_requests(self):
        with patch.object(p.local,'request_deadline',None,create=True), \
                patch.object(p.time,'monotonic',return_value=10), \
                patch.object(p,'urlopen',return_value=io.BytesIO(b'{"recovered":true}')):
            with self.assertRaises(p.BookTimingError), p.request_budget(9):
                p.get('https://clob.polymarket.com/time')
            self.assertEqual(p.get('https://clob.polymarket.com/time'),{'recovered':True})


class StreamReconnectTests(unittest.TestCase):
    def test_socket_retries_outage_and_allows_tls_setup_without_slowing_reads(self):
        import websocket
        feed = Feed(['1','2'],'condition')
        delivered = threading.Event()
        attempts, reads = [], []
        class Socket:
            sent = False
            def settimeout(self, timeout):
                reads.append(timeout)
            def send(self, raw):
                pass
            def recv(self):
                if not self.sent:
                    self.sent = True
                    return json.dumps([dict(event_type='book',asset_id=t,market='condition',timestamp='1') for t in ('1','2')])
                delivered.set()
                feed.stop.wait(.01)
                raise websocket.WebSocketTimeoutException()
            def close(self, **kwargs):
                pass
        def connect(url, timeout, **kwargs):
            attempts.append(timeout)
            if len(attempts)==1 or timeout<4:
                raise ConnectionResetError('offline or slow TLS setup')
            return Socket()
        with patch.object(websocket,'create_connection',side_effect=connect):
            feed.worker.start()
            try:
                self.assertTrue(delivered.wait(4),'feed did not recover after network returned')
                self.assertEqual(set(feed.read()),{'1','2'})
                self.assertEqual(reads,[2])
                self.assertEqual(feed.status()['connections'],1)
            finally:
                feed.close()


if __name__ == '__main__':
    unittest.main()
