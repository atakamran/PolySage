import io
import json
import threading
import unittest
from unittest.mock import patch

from polysage import paper as p


class BookAcquisitionTests(unittest.TestCase):
    now = 1800000120

    def payload(self, token, timestamp=None):
        return dict(asset_id=token, timestamp=str(int((timestamp or self.now)*1000)),
                    tick_size='.01', min_order_size='5',
                    asks=[dict(price='.60' if token == '1' else '.41', size='10')],
                    bids=[dict(price='.59' if token == '1' else '.40', size='25')])

    def test_batch_maps_reordered_outcomes_without_two_separate_requests(self):
        rows = [self.payload('2'), self.payload('1')]
        with patch.object(p.clock, 'now', return_value=self.now), \
                patch.object(p, 'urlopen', return_value=io.BytesIO(json.dumps(rows).encode())) as opening:
            quotes = p.books({'UP': '1', 'DOWN': '2'})
        self.assertEqual(quotes['UP']['ask'], p.D('.60'))
        self.assertEqual(quotes['DOWN']['ask'], p.D('.41'))
        request = opening.call_args.args[0]
        self.assertEqual(request.full_url, 'https://clob.polymarket.com/books')
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(json.loads(request.data), [{'token_id': '1'}, {'token_id': '2'}])
        self.assertEqual(opening.call_count, 1)

    def test_batch_rejects_missing_duplicate_foreign_stale_and_empty_books(self):
        cases = [([self.payload('1')], ValueError),
                 ([self.payload('1'), self.payload('1')], ValueError),
                 ([self.payload('1'), self.payload('3')], ValueError),
                 ([self.payload('1', self.now-3), self.payload('2')], p.BookTimingError),
                 ([dict(self.payload('1'), asks=[]), self.payload('2')], p.NoLiquidityError)]
        for rows, error in cases:
            with self.subTest(rows=rows), patch.object(p.clock, 'now', return_value=self.now), \
                    patch.object(p, 'urlopen', return_value=io.BytesIO(json.dumps(rows).encode())):
                with self.assertRaises(error):
                    p.books({'UP': '1', 'DOWN': '2'})

    def test_slow_predictor_finishes_before_final_book_acquisition(self):
        instant = [self.now]
        metadata = dict(endDate='2027-01-15T08:05:00Z', closed=False, acceptingOrders=True,
                        feesEnabled=True, feeSchedule=dict(rate='.01', exponent=1))
        def predict():
            threading.Event().wait(.1)  # external predictor latency
            instant[0] += 3
            return dict(asof=instant[0], p_up=.8)
        def fetch(url, **kwargs):
            if '/books' in url:
                return [self.payload('1', instant[0]), self.payload('2', instant[0])]
            return self.payload(url.rsplit('=', 1)[1], instant[0])
        with patch.object(p.clock, 'now', side_effect=lambda: instant[0]), \
                patch.object(p, 'market', return_value=(metadata, {'UP': '1', 'DOWN': '2'})), \
                patch.object(p, 'get', side_effect=fetch):
            result = p.observe('eth', prediction=predict)
        self.assertEqual(result[4]['UP']['ts'], self.now+3)
        self.assertEqual(result[4]['DOWN']['ts'], self.now+3)


if __name__ == '__main__':
    unittest.main()
