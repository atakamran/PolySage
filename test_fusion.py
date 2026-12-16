import math
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from polysage import paper as p
from polysage import fusion as f


class FusionTests(unittest.TestCase):
    start = 1800000000

    def candles(self, now, direction=1):
        result = []
        for second in range(self.start-180, int(now)):
            # Deterministic observed-like variation with a confirmed directional move.
            price = 100 + .008*math.sin(second*.7)
            if second >= self.start:
                price += direction*.001*(second-self.start)
            result.append([second*1000, str(price), str(price), str(price), str(price), "1", second*1000+999])
        return result

    def test_twap_variance_for_full_and_partially_known_window(self):
        self.assertAlmostEqual(f.future_variance_seconds(120), 80)
        self.assertAlmostEqual(f.future_variance_seconds(60), 20)
        self.assertAlmostEqual(f.future_variance_seconds(30), 2.5)

    def test_closed_candles_give_direction_and_no_future_leakage(self):
        now = self.start+180
        for direction in (1, -1):
            with self.subTest(direction=direction):
                rows = self.candles(now, direction)
                baseline = f.forecast(rows, start=self.start, end=self.start+300, now=now, reference=100)
                rows.append([int(now*1000), "999999", "999999", "999999", "999999", "1", int((now+1)*1000-1)])
                same = f.forecast(rows, start=self.start, end=self.start+300, now=now, reference=100)
                self.assertEqual(baseline, same)
                self.assertGreater(baseline['p_up'], .58) if direction>0 else self.assertLess(baseline['p_up'], .42)
                self.assertEqual(baseline['source'], 'binance_proxy')
                self.assertFalse(baseline['calibrated'])

    def test_gaps_and_stale_candles_fail_closed(self):
        now = self.start+180
        rows = self.candles(now)
        with self.assertRaisesRegex(ValueError, "gap"):
            f.forecast(rows[:50]+rows[51:], start=self.start, end=self.start+300, now=now, reference=100)
        with self.assertRaisesRegex(ValueError, "stale"):
            f.forecast(rows, start=self.start, end=self.start+300, now=now+10, reference=100)

    def test_partial_final_twap_includes_only_observed_part(self):
        now = self.start+270
        rows = self.candles(now)
        info = f.forecast(rows, start=self.start, end=self.start+300, now=now, reference=100)
        observed = sum(float(row[4])*info['basis_ratio'] for row in rows
                       if row[0] >= (self.start+240)*1000)
        self.assertAlmostEqual(info['expected_twap'], (observed+30*info['current_proxy'])/60)

    def test_prepare_uses_received_closed_candles_without_freezing_at_request_start(self):
        instant = [self.start+120.5]
        rows = self.candles(self.start+124)
        def fetch(url):
            instant[0] += 3
            return rows
        engine = f.Fusion()
        with patch.object(engine, 'reference', return_value=100):
            info = engine.prepare('eth', lambda: instant[0], fetch, uncertainty=.5)
        self.assertEqual(info['asof'], self.start+123)
        self.assertLessEqual(info['asof'], instant[0]-.5)

    def test_prepare_rejects_window_rollover_during_candle_request(self):
        instant = [self.start+299]
        def fetch(url):
            instant[0] += 3
            return self.candles(self.start+300)
        with patch.object(f.Fusion, 'reference', return_value=100):
            with self.assertRaisesRegex(ValueError, 'window changed'):
                f.Fusion().prepare('eth', lambda: instant[0], fetch)

    def test_delayed_response_cannot_turn_forming_last_candle_into_closed_data(self):
        instant = [self.start+120.5]
        # Server serialized the final candle while second 121 was still open;
        # by receipt even its nominal close time is earlier than our cutoff.
        rows = self.candles(self.start+122)
        def fetch(url):
            instant[0] += 3
            return rows
        with patch.object(f.Fusion, 'reference', return_value=100):
            info = f.Fusion().prepare('eth', lambda: instant[0], fetch, uncertainty=.5)
        self.assertEqual(info['asof'], self.start+121)

    def test_fee_is_not_double_counted_as_spread(self):
        quote = dict(ask=p.D('.60'), size=p.D(5), bid=p.D('.59'), support=p.D(1))
        other = dict(ask=p.D('.41'), size=p.D(5), bid=p.D('.40'), support=p.D(1))
        info = dict(p_up=.66, asof=self.start+180, calibrated=False)
        pick, reasons = f.choose(info, {'UP': quote, 'DOWN': other}, end=self.start+300,
                                 now=self.start+180, rate=p.D('.05'))
        self.assertEqual(pick, 'UP')
        self.assertEqual(reasons, [])
        info['p_up'] = .65
        pick, reasons = f.choose(info, {'UP': quote, 'DOWN': other}, end=self.start+300,
                                 now=self.start+180, rate=p.D('.05'))
        self.assertIsNone(pick)
        self.assertTrue(reasons)

    def test_discounted_low_probability_paper_candidate_uses_net_edge(self):
        quotes = {'UP': dict(ask=p.D('.88'), size=p.D(5)),
                  'DOWN': dict(ask=p.D('.13'), size=p.D(5))}
        info = dict(p_up=.78, asof=self.start+180, calibrated=False)
        pick, reasons = f.choose(info, quotes, end=self.start+300,
                                 now=self.start+180, rate=p.D('.01'))
        self.assertEqual(pick, 'DOWN')
        self.assertEqual(reasons, [])
        # Low confidence alone is no bar, but negative edge still is.
        info['p_up'] = .87
        pick, reasons = f.choose(info, quotes, end=self.start+300,
                                 now=self.start+180, rate=p.D('.01'))
        self.assertIsNone(pick)
        self.assertTrue(any('net edge' in reason for reason in reasons))

    def test_reference_requires_current_market_rule_and_positive_open(self):
        engine = f.Fusion()
        slug = f'btc-updown-5m-{self.start}'
        iso = lambda second: f.datetime.fromtimestamp(second, f.timezone.utc).isoformat().replace('+00:00', 'Z')
        market = dict(slug=slug, eventStartTime=iso(self.start), endDate=iso(self.start+300),
                      resolutionSource='https://data.chain.link/streams/btc-usd-twap-60s-streams',
                      cryptoMarketConfig=dict(asset='btc', duration='5m', twapEnabled=True, twapLookbackSeconds=60))
        event = dict(slug=slug, startTime=iso(self.start), markets=[market])
        with patch.object(engine, '_references', {}), patch('builtins.print'):
            fetch = lambda url: event if 'gamma-api' in url else dict(openPrice=100, timestamp=(self.start+1)*1000)
            self.assertEqual(engine.reference('btc', self.start, fetch), 100)
        for raw in (None, True, 0, -1, 'NaN', 'Infinity'):
            with self.subTest(openPrice=raw), self.assertRaises(ValueError):
                f.Fusion().reference('btc', self.start, lambda url: event if 'gamma-api' in url
                                     else dict(openPrice=raw, timestamp=(self.start+1)*1000))
        market['endDate'] = iso(self.start+600)
        with self.assertRaisesRegex(ValueError, 'window'):
            f.Fusion().reference('btc', self.start, fetch)
        market['endDate'] = iso(self.start+300)
        market['cryptoMarketConfig']['twapLookbackSeconds'] = 30
        with self.assertRaisesRegex(ValueError, 'TWAP'):
            f.Fusion().reference('btc', self.start, fetch)


class ResolutionV2Tests(unittest.TestCase):
    def test_v2_final_oracle_status_can_settle(self):
        market = dict(closed=True, outcomePrices=['1','0'], resolutionStatus='resolved', resolutionMechanism='oracle')
        self.assertEqual(p.winner_of(market, {'DOWN':'2','UP':'1'}), 'DOWN')
        for status in ('active', 'proposed', 'disputed'):
            market['resolutionStatus']=status
            self.assertIsNone(p.winner_of(market, {'DOWN':'2','UP':'1'}))

    def test_v2_payout_is_durable_and_applied_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'account'
            with closing(p.account(root)) as db, patch.object(p.clock,'now',return_value=1800000000):
                self.assertTrue(p.fill(db,'eth-updown-5m-1799999700','UP','1',1800000001,p.D('.60'),p.D('.01')))
            market=dict(closed=True,outcomePrices=['1','0'],resolutionStatus='resolved',resolutionMechanism='oracle')
            with closing(p.account(root)) as db, patch.object(p.clock,'now',return_value=1800000300), \
                    patch.object(p,'market',return_value=(market, {'UP':'1','DOWN':'2'})):
                p.resolve(db,'eth-updown-5m-1799999700','UP','1')
                p.resolve(db,'eth-updown-5m-1799999700','UP','1')
                state=p.summary(db)
                self.assertEqual(state['cash'],101.988)
                self.assertEqual(state['wins'],1)
                self.assertEqual(db.execute("select count(*) from events where kind='virtual-payout'").fetchone()[0],1)


class FusionRunnerTests(unittest.TestCase):
    def test_predictor_finishes_after_metadata_before_execution_books(self):
        now=1800000120
        order=[]
        def metadata(slug):
            order.append('market')
            return dict(endDate=f.datetime.fromtimestamp(now+180,f.timezone.utc).isoformat(),closed=False,acceptingOrders=True,
                        feesEnabled=True,feeSchedule=dict(rate='.01',exponent=1)), {'UP':'1','DOWN':'2'}
        def observed(tokens):
            self.assertEqual(order, ['market', 'prediction'])
            return {side: dict(ts=now,ask=p.D('.60'),bid=p.D('.59'),size=p.D(5),support=p.D(1))
                    for side in tokens}
        def prediction():
            self.assertEqual(order,['market'])
            order.append('prediction')
            return dict(asof=now,p_up=.8)
        with patch.object(p.clock,'now',return_value=now), patch.object(p,'market',side_effect=metadata), \
                patch.object(p,'books',side_effect=observed):
            result=p.observe('eth',prediction=prediction)
        self.assertEqual(result[-1]['p_up'],.8)

    def test_clock_recovery_recomputes_prediction_and_can_fill_same_cycle(self):
        with tempfile.TemporaryDirectory() as folder, closing(p.account(Path(folder)/'account')) as db:
            now=1800000120
            quotes={'UP':dict(ts=now,ask=p.D('.60'),bid=p.D('.59'),size=p.D(5),support=p.D(1)),
                    'DOWN':dict(ts=now,ask=p.D('.41'),bid=p.D('.40'),size=p.D(5),support=p.D(1))}
            predictions=[]
            info=dict(slug='eth-updown-5m-1800000000',p_up=.8,asof=now,reference=100)
            def observe(asset, *, prediction):
                result=prediction()
                if len(predictions)==1:
                    raise p.BookTimingError('stale first acquisition')
                return info['slug'], {'UP':'1','DOWN':'2'}, now+180, p.D('.01'), quotes, result
            def predict(*args):
                predictions.append(p.clock.synced)
                return dict(info)
            def sync():
                p.clock.synced=p.time.monotonic()
            with patch.object(p.clock,'synced',p.time.monotonic()-20), \
                    patch.object(p.clock,'now',return_value=now), patch.object(p.clock,'sync',side_effect=sync), \
                    patch.object(p,'observe',side_effect=observe), patch.object(p,'fusion_engine') as engine, \
                    patch.object(p.time,'sleep'), \
                    patch.object(p,'book',return_value=dict(ts=now+1,ask=p.D('.60'),size=p.D(5))):
                engine.prepare.side_effect=predict
                result=p.cycle(db,'eth',strategy='oracle_fusion')
            self.assertIn('PAPER BUY',result)
            self.assertEqual(len(predictions),2)
            self.assertNotEqual(predictions[0],predictions[1])
            self.assertEqual(db.execute('select count(*) from orders').fetchone()[0],1)

    def test_explicit_oracle_fusion_probe_needs_no_wallet_or_account(self):
        with patch.object(p, 'snapshot', return_value=('slug', {}, 1800000300, p.D('.01'), {})), \
                patch.object(p, 'account') as account, patch('builtins.print'):
            self.assertEqual(p.main(['--strategy', 'oracle_fusion', '--probe']), 0)
        account.assert_not_called()

    def test_fusion_can_enter_before_last90s_without_two_to_one_bid_gate(self):
        with tempfile.TemporaryDirectory() as folder, closing(p.account(Path(folder)/'account')) as db:
            now=1800000120
            quotes={'UP':dict(ts=now,ask=p.D('.60'),bid=p.D('.59'),size=p.D(5),support=p.D(1)),
                    'DOWN':dict(ts=now,ask=p.D('.41'),bid=p.D('.40'),size=p.D(5),support=p.D(1))}
            info=dict(slug='eth-updown-5m-1800000000',p_up=.80,asof=now,reference=100,
                      current_proxy=100.2,source='binance_proxy',calibrated=False,strategy=f.VERSION)
            with patch.object(p, 'snapshot', return_value=(info['slug'], {'UP':'1','DOWN':'2'}, now+180,p.D('.01'),quotes,info)), \
                    patch.object(p.clock,'now',return_value=now), patch.object(p.clock,'sync'), patch.object(p.time,'sleep'), \
                    patch.object(p,'fusion_engine'), \
                    patch.object(p,'book',return_value=dict(ts=now+1,ask=p.D('.60'),size=p.D(5))):
                message=p.cycle(db,'eth',strategy='oracle_fusion')
            self.assertIn('PAPER BUY',message)
            self.assertAlmostEqual(p.summary(db)['cash'],96.988)
