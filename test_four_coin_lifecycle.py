"""Exercise every asset/direction through the real paper orchestration offline."""
import json
import math
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from polysage import paper as p


class FourCoinLifecycleTests(unittest.TestCase):
    def test_each_coin_can_fill_restart_and_settle_either_direction(self):
        start = 1800000000
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        for index, asset in enumerate(('btc', 'eth', 'sol', 'xrp'), 1):
            for side in ('UP', 'DOWN'):
                with self.subTest(asset=asset, side=side), tempfile.TemporaryDirectory() as folder:
                    instant = [start+120.0]
                    tokens = {'UP': str(index*10+1), 'DOWN': str(index*10+2)}
                    rate = '.05' if asset == 'btc' else '.01'
                    slug = f'{asset}-updown-5m-{start}'
                    market = dict(slug=slug, endDate=iso(start+300), eventStartTime=iso(start),
                                  acceptingOrders=True, closed=False, feesEnabled=True,
                                  feeSchedule=dict(rate=rate, exponent=1),
                                  outcomes=['Up', 'Down'], clobTokenIds=list(tokens.values()),
                                  cryptoMarketConfig=dict(asset=asset, duration='5m',
                                                         twapEnabled=True, twapLookbackSeconds=60),
                                  resolutionSource=f'https://data.chain.link/streams/{asset}-usd-twap-60s-streams')
                    event = dict(slug=slug, startTime=iso(start), markets=[market])
                    def book(token):
                        chosen = token == tokens[side]
                        return dict(asset_id=token, timestamp=str(int(instant[0]*1000)),
                                    tick_size='.01', min_order_size='5',
                                    asks=[dict(price='.60' if chosen else '.41', size='20')],
                                    bids=[dict(price='.59' if chosen else '.40', size='20')])
                    def fetch(url, *, book_tokens=None):
                        instant[0] += .15
                        if 'gamma-api' in url:
                            return event
                        if '/crypto-price?' in url:
                            return dict(openPrice=100, timestamp=int(instant[0]*1000))
                        if '/klines?' in url:
                            direction = 1 if side == 'UP' else -1
                            rows = []
                            for second in range(start-180, int(instant[0])+1):
                                price = 100+.008*math.sin(second*.7)
                                if second >= start:
                                    price += direction*.001*(second-start)
                                rows.append([second*1000, str(price), str(price), str(price),
                                             str(price), '1', second*1000+999])
                            return rows
                        if book_tokens is not None:
                            return [book(token) for token in reversed(book_tokens)]
                        return book(url.rsplit('=', 1)[1])
                    root = Path(folder)/'paper'
                    db = p.account(root)
                    try:
                        with patch.object(p.clock, 'now', side_effect=lambda: instant[0]), \
                                patch.object(p.clock, 'synced', p.time.monotonic()), \
                                patch.object(p.clock, 'uncertainty', 0), \
                                patch.object(p, 'get', side_effect=fetch), \
                                patch.object(p, 'fusion_engine', p.Fusion()), \
                                patch.object(p.time, 'sleep', side_effect=lambda delay: instant.__setitem__(0, instant[0]+delay)):
                            message = p.cycle(db, asset, strategy='oracle_fusion')
                            self.assertIn('PAPER BUY', message)
                            self.assertEqual(db.execute('select slug,side,token from orders').fetchone(),
                                             (slug, side, tokens[side]))
                            expected_cost = 3.06 if asset == 'btc' else 3.012
                            self.assertAlmostEqual(p.summary(db)['cash'], 100-expected_cost)
                            db.close()
                            db = p.account(root)
                            self.assertAlmostEqual(p.summary(db)['unsettled_cost'], expected_cost)
                            instant[0] = start+301
                            market.update(closed=True, acceptingOrders=False, resolutionStatus='resolved',
                                          resolutionMechanism='oracle',
                                          outcomePrices=['1', '0'] if side == 'UP' else ['0', '1'])
                            self.assertIn('SETTLED', p.cycle(db, asset, strategy='oracle_fusion'))
                            p.resolve(db, slug, side, tokens[side])
                            state = p.summary(db)
                            self.assertAlmostEqual(state['cash'], 105-expected_cost)
                            self.assertAlmostEqual(state['fees'], .06 if asset == 'btc' else .012)
                            self.assertEqual(state['unsettled_cost'], 0)
                            self.assertEqual(state['wins'], 1)
                            payouts = db.execute("select detail from events where kind='virtual-payout'").fetchall()
                            self.assertEqual([json.loads(row[0])['winner'] for row in payouts], [side])
                    finally:
                        db.close()
