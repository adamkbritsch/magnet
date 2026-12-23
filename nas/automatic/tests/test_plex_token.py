"""The Plex token travels only in the X-Plex-Token header, never in a URL: a URL is what
ends up in error text, logs and attention items."""
import http.server
import json
import threading
import types
import unittest
import urllib.error

from automatic.api import API
from automatic.seasons import Plex

TOKEN = "tok-not-a-real-one-123"


class _Recorder(http.server.BaseHTTPRequestHandler):
    seen, posted = [], []
    status = 200
    body = {"MediaContainer": {"size": 0, "Directory": []}}

    def do_GET(self):
        type(self).seen.append((self.path, self.headers.get("X-Plex-Token")))
        data = json.dumps(type(self).body).encode()
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        type(self).posted.append((self.headers.get("Content-Type"),
                                  self.rfile.read(int(self.headers["Content-Length"]))))
        self.do_GET()

    def log_message(self, *a):
        pass


class TokenOnlyInTheHeader(unittest.TestCase):
    def setUp(self):
        _Recorder.seen, _Recorder.posted, _Recorder.status = [], [], 200
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def assert_header_only(self):
        self.assertTrue(_Recorder.seen)
        for path, header in _Recorder.seen:
            self.assertNotIn(TOKEN, path)
            self.assertNotIn("X-Plex-Token", path)
            self.assertEqual(header, TOKEN)

    def test_the_library_client_sends_the_token_as_a_header(self):
        Plex(self.url, TOKEN).get("/library/sections")
        Plex(self.url, TOKEN).get("/library/sections/4/all?includeGuids=1")
        self.assert_header_only()

    def test_a_picture_is_sent_as_it_is_not_as_a_form(self):
        Plex(self.url, TOKEN).post("/library/metadata/12/posters", b"\xff\xd8 a=b&c")
        self.assertEqual(_Recorder.posted, [("application/octet-stream", b"\xff\xd8 a=b&c")])
        self.assert_header_only()

    def test_the_stream_check_sends_the_token_as_a_header(self):
        api = types.SimpleNamespace(plex=(self.url, TOKEN), stream_guard_status="", _paused_since={})
        api._plex_sessions = lambda: API._plex_sessions(api)
        self.assertFalse(API.streaming(api))
        self.assertEqual(len(_Recorder.seen), 1, "with no stream-guard file, Plex itself is asked")
        self.assert_header_only()

    def test_the_watched_shows_lookup_sends_the_token_as_a_header(self):
        self.assertEqual(API.watching(types.SimpleNamespace(plex=(self.url, TOKEN), watched_days=7)), [])
        self.assert_header_only()

    def test_a_plex_error_names_no_token(self):
        _Recorder.status = 500
        with self.assertRaises(urllib.error.HTTPError) as caught:
            Plex(self.url, TOKEN).get("/library/sections")
        e = caught.exception
        for text in (str(e), repr(e), e.geturl(), str(e.filename)):
            self.assertNotIn(TOKEN, text)


if __name__ == "__main__":
    unittest.main()
