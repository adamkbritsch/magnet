"""The relay client's raw-file calls (the seedbox worker's job and result files)."""
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from automatic.nfo.constants import WORKER_ROOT
from automatic.sorter import Relay, RelayError

FILES = {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _path(self):
        u = urllib.parse.urlparse(self.path)
        return u.path, urllib.parse.parse_qs(u.query).get("path", [""])[0]

    def do_POST(self):
        route, path = self._path()
        if route != "/v1/upload" or self.headers.get("Authorization") != "Bearer tok":
            self.send_response(404); self.end_headers(); return
        FILES[path] = self.rfile.read(int(self.headers["Content-Length"]))
        body = b'{"ok": true}'
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route, path = self._path()
        if route != "/v1/fetch" or path not in FILES:
            self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Length", str(len(FILES[path]))); self.end_headers()
        self.wfile.write(FILES[path])


class RelayFiles(unittest.TestCase):
    def setUp(self):
        FILES.clear()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.relay = Relay(f"http://127.0.0.1:{self.server.server_address[1]}", "tok", timeout=5)

    def test_upload_then_fetch_gives_the_same_bytes(self):
        p = f"{WORKER_ROOT}/jobs/j1.json"
        self.relay.upload(p, b'{"id": "j1"}')
        self.assertEqual(FILES[p], b'{"id": "j1"}')
        self.assertEqual(self.relay.fetch(p), b'{"id": "j1"}')

    def test_fetch_refuses_more_than_its_limit_and_a_missing_file(self):
        FILES[f"{WORKER_ROOT}/results/big.json"] = b"x" * 100
        with self.assertRaises(RelayError):
            self.relay.fetch(f"{WORKER_ROOT}/results/big.json", limit=99)
        self.assertEqual(len(self.relay.fetch(f"{WORKER_ROOT}/results/big.json", limit=100)), 100)
        with self.assertRaises(RelayError):
            self.relay.fetch(f"{WORKER_ROOT}/results/none.json")


if __name__ == "__main__":
    unittest.main()
