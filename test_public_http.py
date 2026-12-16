import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request
from unittest.mock import patch

import requests

from polysage import public_http as h


class PersistentPublicHttpTests(unittest.TestCase):
    def test_public_reads_never_inherit_netrc_credentials(self):
        response = requests.Response()
        response.status_code = 200
        response._content = b'{}'
        response._content_consumed = True
        with patch('requests.sessions.get_netrc_auth', return_value=('example', 'example')), \
                patch.object(h._session, 'send', return_value=response) as send:
            with h.urlopen(Request('https://clob.polymarket.com/time'), timeout=2) as result:
                self.assertEqual(json.load(result), {})
        self.assertNotIn('Authorization', send.call_args.args[0].headers)

    def test_consecutive_json_reads_reuse_one_connection(self):
        connections = []
        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def do_GET(self):
                connections.append(self.client_address)
                data = b'{"ok": true}'
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            request = Request(f'http://127.0.0.1:{server.server_port}/time')
            for _ in range(2):
                with h.urlopen(request, timeout=2) as response:
                    self.assertEqual(json.load(response), {'ok': True})
            self.assertEqual(len(connections), 2)
            self.assertEqual(connections[0], connections[1])
        finally:
            h.close()
            server.shutdown()
            server.server_close()
            worker.join()
