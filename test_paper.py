import io
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from unittest.mock import patch
from polysage import paper as p


class PublicHttpTests(unittest.TestCase):
    url = "https://clob.polymarket.com/book?token_id=123"

    def test_identified_public_get(self):
        with patch.object(p, "urlopen", return_value=io.BytesIO(b'{"asks": []}')) as opening:
            self.assertEqual(p.get(self.url), {"asks": []})
        request = opening.call_args.args[0]
        self.assertEqual(request.full_url, self.url)
        self.assertEqual(request.get_method(), "GET")
        self.assertIn("PolySage/", request.get_header("User-agent"))
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(opening.call_args.kwargs["timeout"], 15)

    def test_transient_handshake_timeout_recovers(self):
        error = URLError(TimeoutError("The handshake operation timed out"))
        with patch.object(p, "urlopen", side_effect=[error, io.BytesIO(b'{}')]) as opening, \
                patch.object(p.time, "sleep") as sleep:
            self.assertEqual(p.get(self.url), {})
        self.assertEqual(opening.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_connection_reset_recovers(self):
        with patch.object(p, "urlopen", side_effect=[ConnectionResetError(), io.BytesIO(b'{}')]), \
                patch.object(p.time, "sleep"):
            self.assertEqual(p.get(self.url), {})

    def test_timeout_is_bounded_and_names_endpoint(self):
        for error in (TimeoutError("timed out"), URLError(TimeoutError("handshake timed out"))):
            with self.subTest(error=error), patch.object(p, "urlopen", side_effect=error) as opening, \
                    patch.object(p.time, "sleep") as sleep:
                with self.assertRaisesRegex(OSError, r"clob.polymarket.com/book.*timed out.*2 attempts"):
                    p.get(self.url)
                self.assertEqual(opening.call_count, 2)
                sleep.assert_called_once_with(1)

    def test_forbidden_names_endpoint_without_retry_or_body(self):
        body = io.BytesIO(b"private proxy error details")
        error = HTTPError(self.url, 403, "Forbidden", {}, body)
        with patch.object(p, "urlopen", side_effect=error) as opening, \
                patch.object(p.time, "sleep") as sleep:
            with self.assertRaisesRegex(OSError, r"clob.polymarket.com/book.*HTTP 403.*access denied") as raised:
                p.get(self.url)
        opening.assert_called_once()
        sleep.assert_not_called()
        self.assertNotIn("private proxy", str(raised.exception))
        self.assertNotIn("token_id", str(raised.exception))
        self.assertTrue(body.closed)

    def test_certificate_failure_is_not_retried(self):
        error = URLError(ssl.SSLCertVerificationError("untrusted certificate"))
        with patch.object(p, "urlopen", side_effect=error) as opening, \
                patch.object(p.time, "sleep") as sleep:
            with self.assertRaisesRegex(OSError, "TLS certificate verification failed"):
                p.get(self.url)
        opening.assert_called_once()
        sleep.assert_not_called()

    def test_invalid_json_is_not_retried(self):
        with patch.object(p, "urlopen", return_value=io.BytesIO(b'not json')) as opening, \
                patch.object(p.time, "sleep") as sleep:
            with self.assertRaises(ValueError):
                p.get(self.url)
        opening.assert_called_once()
        sleep.assert_not_called()


class PaperTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "account"
        self.db = p.account(self.root)
        self.addCleanup(lambda: self.db.close())

    def buy(self):
        p.fill(self.db, "s", "UP", "1", p.time.time()+10, p.D(".8"), p.D(".05"))

    def test_restart_and_settlement(self):
        self.assertEqual(p.summary(self.db)["cash"], 100)
        self.buy()
        self.db.close()
        self.db = p.account(self.root)
        self.buy()
        self.assertEqual(p.summary(self.db)["cash"], 95.96)
        self.db.execute("update orders set expiry=0")
        self.db.commit()
        m = dict(closed=True, outcomePrices=["0.01","0.99"], umaResolutionStatus="resolved")
        with patch.object(p, "market", return_value=(m, {"DOWN":"2","UP":"1"})):
            p.resolve(self.db, "s", "UP", "1")
            self.assertEqual(p.summary(self.db)["wins"], 0)
            m["outcomePrices"] = ["0","1"]
            p.resolve(self.db, "s", "UP", "1")
            p.resolve(self.db, "s", "UP", "1")
        self.assertEqual(p.summary(self.db)["cash"], 100.96)
        self.assertEqual(p.summary(self.db)["fees"], .04)

    def test_missing_db_no_reseed(self):
        self.db.close()
        (self.root/"account.db").unlink()
        with self.assertRaises(p.sqlite3.OperationalError):
            p.account(self.root)

    def test_loss_stop(self):
        self.buy()
        with self.db:
            self.db.execute("update orders set paid=0,settled=?", (p.time.time(),))
        p.fill(self.db, "t", "UP", "2", p.time.time()+10, p.D(".75"), p.D(".05"))
        self.assertEqual(p.summary(self.db)["cash"], 95.96)

    def test_stale_depth(self):
        with patch.object(p, "get", return_value=dict(timestamp="1", asset_id="1")):
            with self.assertRaisesRegex(ValueError, "Book is stale"):
                p.book("1")

    def test_clock_skew_identifies_cause(self):
        with patch.object(p, "get", return_value=dict(timestamp="100950", asset_id="1")), \
                patch.object(p.time, "time", return_value=100):
            with self.assertRaisesRegex(ValueError, r"0\.950s ahead of local clock.*synchronize"):
                p.book("1")

    def test_wrong_token_identifies_cause(self):
        with patch.object(p, "get", return_value=dict(timestamp="100000", asset_id="2")), \
                patch.object(p.time, "time", return_value=100):
            with self.assertRaisesRegex(ValueError, "Book token mismatch"):
                p.book("1")

    def test_prearrival_book_identifies_cause(self):
        with patch.object(p, "get", return_value=dict(timestamp="100000", asset_id="1")), \
                patch.object(p.time, "time", return_value=100.5):
            with self.assertRaisesRegex(ValueError, "Book predates simulated order arrival"):
                p.book("1", after=100.1)

    def test_network_failure_preserves_account(self):
        with patch.object(p, "urlopen", side_effect=URLError(TimeoutError("handshake timed out"))), \
                patch.object(p.time, "sleep"), patch("builtins.print") as output:
            self.assertEqual(p.run_loop(self.db, once=True), 2)
        self.assertEqual(p.summary(self.db)["cash"], 100)
        self.assertEqual(self.db.execute("select count(*) from orders").fetchone()[0], 0)
        self.assertIn("gamma-api.polymarket.com/events/slug/", str(output.call_args))

    def test_retry_cannot_make_stale_book_valid(self):
        payload = (b'{"timestamp": "1000", "asset_id": "1"}')
        with patch.object(p, "urlopen", side_effect=[TimeoutError(), io.BytesIO(payload)]), \
                patch.object(p.time, "sleep"), patch.object(p.time, "time", return_value=100):
            with self.assertRaisesRegex(ValueError, "Book is stale"):
                p.book("1")

    def test_public_only_and_arrival(self):
        start = 1800000000
        now = start+240
        m = dict(slug=f"btc-updown-5m-{start}", outcomes=["Down","Up"],
                 clobTokenIds=["22","11"], acceptingOrders=True, closed=False,
                 endDate="2027-01-15T08:05:00Z", feesEnabled=True)
        def fetch(url):
            if url.startswith("https://gamma-api.polymarket.com/events/slug/"):
                return dict(slug=m["slug"], markets=[m])
            self.assertTrue(url.startswith("https://clob.polymarket.com/book?token_id="))
            token = url.split("=")[1]
            up = token == "11"
            return dict(timestamp=int(p.time.time()*1000), asset_id=token,
                        tick_size=".01", min_order_size="5",
                        asks=[dict(price=".80" if up else ".21", size="10")],
                        bids=[dict(price=".79" if up else ".20", size="25")])
        with patch.object(p, "get", side_effect=fetch), patch.object(p.time, "time", return_value=now) as clock, patch.object(p.time, "sleep") as sleep:
            sleep.side_effect = lambda delay: setattr(clock, "return_value", now+delay)
            p.cycle(self.db)
        self.assertEqual(p.summary(self.db)["unsettled_cost"], 4.04)
        self.assertFalse(any(k.startswith("py_clob_client") for k in sys.modules))

    def test_single_writer(self):
        guard = p.writer_lock(self.root)
        self.addCleanup(guard.close)
        with self.assertRaises(p.sqlite3.OperationalError):
            p.writer_lock(self.root)

    def test_insufficient_depth(self):
        with patch.object(p, "get", return_value=dict(timestamp=int(p.time.time()*1000),
                asset_id="1", tick_size=".01", min_order_size="5", asks=[], bids=[])):
            with self.assertRaises(ValueError):
                p.book("1")
