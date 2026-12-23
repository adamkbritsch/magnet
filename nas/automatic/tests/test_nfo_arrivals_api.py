"""The arrivals design's endpoints: the default-off switch, the LAST-LEGS shortlist read endpoint, and the
bring-back POST both pullers (the Offloaded-list button, the lever) go through. Made-up titles only."""
import http.server
import json
import os
import shutil
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from unittest import mock

from automatic import __main__ as service
from automatic.api import API, make_handler
from automatic.nfo import arrivals
from automatic.nfo.bars import ONE_LEFT
from automatic.nfo.doc import Link, MovieDoc
from automatic.nfo.service import Nfo
from automatic.nfo.types import Check
from automatic.store import Store

MOVIES_OFF = "/queue/Disk2/Movies-Offloaded"
AUTOMATED = "/queue/Disk2/Movies"
NOW = 1_800_000_000.0


def one_link_left():
    """A movie with a single alive link: under the design that is LAST-LEGS whatever its score."""
    check = Check("2026-12-20T00:00:00+00:00", 3, 0, 0, 3, "scrape", 0)
    return MovieDoc(title="Dune Part Two", year=2024,
                    links=[Link(id="l1", kind="movie", status="alive", checks=[check])])


class ArrivalsEndpoints(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.docs = {}
        self.ctx = types.SimpleNamespace(store=self.store, roots=lambda: None, paths=None,
                                         log=lambda m: None, read=self.docs.get)
        self.nfo = Nfo(self.ctx, env_rename=False)
        gate = types.SimpleNamespace(qbit=types.SimpleNamespace(configured=True, blocked=False, last_error=""),
                                     known={})
        self.api = API(gate, None, self.store, "tok", ("/downloads/", "/seedbox/downloads/"), log=lambda m: None)
        self.api.nfo_api = self.nfo
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.api))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url + path, data=data, method=method)
        r.add_header("Authorization", "Bearer tok")
        if data is not None:
            r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def index(self, path, **kw):
        self.store.nfo_index(path, kw.pop("kind", "movie"), kw.pop("redownload", None), "", 1000,
                             "2026-12-01T00:00:00+00:00")

    # -- the switch --------------------------------------------------------------------------
    def test_the_switch_reads_its_environment(self):
        env = {"NFO_WRITE": "true", "NFO_ARRIVALS": "true"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(service.arrivals_enabled())
        for drop in ("NFO_ARRIVALS", "NFO_WRITE"):                       # either one missing: off
            with mock.patch.dict(os.environ, {k: v for k, v in env.items() if k != drop}, clear=True):
                self.assertFalse(service.arrivals_enabled())
        with mock.patch.dict(os.environ, {"NFO_WRITE": "true", "NFO_ARRIVALS": "TRUE"}, clear=True):
            self.assertTrue(service.arrivals_enabled(), "casing is no matter")
        with mock.patch.dict(os.environ, {"NFO_WRITE": "true", "NFO_ARRIVALS": "false"}, clear=True):
            self.assertFalse(service.arrivals_enabled())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(service.arrivals_enabled(), "default off")

    # -- switch off --------------------------------------------------------------------------
    def test_the_endpoints_answer_as_if_they_were_not_there(self):
        self.index(f"{MOVIES_OFF}/Dune Part Two (2024)")
        self.assertEqual(self.call("GET", "/v1/nfo/offloaded/last-legs")[0], 404)
        self.assertEqual(self.call("POST", "/v1/nfo/bring-back", {"path": f"{MOVIES_OFF}/Dune Part Two (2024)"})[0], 404)

    # -- switch on ----------------------------------------------------------------------------
    def armed(self):
        service.arm_arrivals(self.api, self.ctx, self.store)
        return self.nfo.arrivals

    def test_the_shortlist_endpoint_answers_once_arrivals_is_armed(self):
        self.armed()
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path, redownload=80)
        self.docs[path] = one_link_left()
        code, got = self.call("GET", "/v1/nfo/offloaded/last-legs")
        self.assertEqual(code, 200)
        rows = got["items"]
        self.assertEqual([(r["path"], r["title"], r["year"], r["type"], r["health"]) for r in rows],
                         [(path, "Dune Part Two", 2024, "movie", ONE_LEFT)])
        self.assertIsNone(rows[0]["days_since_play"])

    def test_a_healthy_title_is_not_offered(self):
        self.armed()
        strong = Check("2026-12-20T00:00:00+00:00", 9, 0, 0, 3, "scrape", 0)
        path = f"{MOVIES_OFF}/Quiet Bay (2015)"
        self.index(path, redownload=97)
        self.docs[path] = MovieDoc(title="Quiet Bay", year=2015,
                                   links=[Link(id="l1", kind="movie", status="alive", checks=[strong]),
                                          Link(id="l2", kind="movie", status="alive", checks=[strong])])
        self.assertEqual(self.call("GET", "/v1/nfo/offloaded/last-legs")[1]["items"], [])

    def test_the_bring_back_endpoint_marks_and_stays_idempotent(self):
        self.armed()
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        code, got = self.call("POST", "/v1/nfo/bring-back", {"path": path})
        self.assertEqual(code, 200)
        self.assertEqual((got["row"]["state"], got["row"]["by"]), ("arriving", "owner"))
        code, again = self.call("POST", "/v1/nfo/bring-back", {"path": path, "by": "ai"})
        self.assertEqual(again, got, "a second pull returns the open row and starts nothing else")
        self.assertEqual(self.nfo.arrivals.arriving(), {path})

    def test_a_path_that_is_not_offloaded_is_refused(self):
        self.armed()
        self.index(f"{AUTOMATED}/Quiet Bay (2015)")
        self.assertEqual(self.call("POST", "/v1/nfo/bring-back", {"path": f"{AUTOMATED}/Quiet Bay (2015)"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/nfo/bring-back", {})[0], 400)

    def test_arming_tells_everything_which_titles_are_on_their_way_back(self):
        arr = self.armed()
        self.assertEqual(self.ctx.bringing(), arr.arriving())   # bound methods: equal, not identical
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        self.call("POST", "/v1/nfo/bring-back", {"path": path})
        self.assertEqual(self.ctx.bringing(), {path})

    def test_the_marks_live_under_their_own_key(self):
        self.armed()
        path = f"{MOVIES_OFF}/Dune Part Two (2024)"
        self.index(path)
        self.call("POST", "/v1/nfo/bring-back", {"path": path})
        self.assertEqual(list(self.store.get(arrivals.ARRIVALS_KEY)), [path])


if __name__ == "__main__":
    unittest.main()