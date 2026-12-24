"""The .nfo service's context and endpoints (made-up titles only)."""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from unittest import mock

from automatic.nfo import queue
from automatic.nfo.magnets import public_magnet
from automatic.nfo.doc import MovieDoc, ShowDoc
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.rename import Renamer, off
from automatic.api import API, make_handler
from automatic.nfo.doc import MadeFrom, read_doc
from automatic.nfo.check import META_FIRST_KEY
from automatic.nfo.service import FIRST_MAX, Nfo, NfoContext, sonarr_imdb
from automatic.nfo.watch import NfoHooks
from automatic.nfo.writer import NfoWriter
from automatic.decider.clock import OwnerClock
from automatic.decider.tag import Tags
from automatic.seasons import LibraryMap
from automatic.store import Store
from test_nfo_writer import FakeLibrary, streams

MOVIES, TV = "/queue/Disk2/Movies", "/queue/Disk2/TV-Shows"
FILM = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"


class Context(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        disk = os.path.join(self.tmp, "Disk2")
        os.makedirs(os.path.join(disk, "Movies", "Quiet Bay (2015)"))
        os.makedirs(os.path.join(disk, "Movies", "Empty Film (2001)"))
        with open(os.path.join(disk, "Movies", "Quiet Bay (2015)", FILM), "wb") as f:
            f.write(b"x" * 10)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        paths = Paths({"/queue/Disk2": disk}, {}, LibraryMap(""))
        roots = lambda: Roots([MOVIES], [TV])
        self.ctx = NfoContext(store=self.store, relay=None, qbit=None, paths=paths, roots=roots, plex=None,
                              log=lambda m: None, streaming=lambda: False, clock=lambda: 1_800_000_000.0)
        NfoHooks(self.store, roots, paths, lambda m: None).arrived(f"{MOVIES}/Quiet Bay (2015)/{FILM}", via="mac")
        NfoWriter(self.store, roots, FakeLibrary({FILM: streams()}), None, lambda m: None, paths=paths).tick()

    def test_read_gives_the_targets_doc_or_none(self):
        doc = self.ctx.read(f"{MOVIES}/Quiet Bay (2015)")
        self.assertIsInstance(doc, MovieDoc)
        self.assertEqual([v.file for v in doc.versions], [FILM])
        self.assertIsNone(self.ctx.read(f"{MOVIES}/Empty Film (2001)"))
        self.assertIsNone(self.ctx.torrents, "optional: W4's metadata check passes its Torrents")

    def test_enqueue_takes_a_builders_row(self):
        row = queue.abandon(f"{MOVIES}/Quiet Bay (2015)", "a" * 40, "displaced", 1_800_000_000.0, "")
        self.assertTrue(self.ctx.enqueue(row))
        self.assertFalse(self.ctx.enqueue(row), "the same row twice is one row")

    def test_attention_posts_and_clears_by_key(self):
        self.ctx.attention("nfo-worker-stale", "The seedbox worker stopped", "no results for 30 min")
        self.assertEqual(self.store.get("attention.posted")["nfo-worker-stale"]["at"], 1_800_000_000.0)
        self.ctx.attention_clear("nfo-worker-stale")
        self.assertNotIn("nfo-worker-stale", self.store.get("attention.posted") or {})


EXAMPLE = MOVIES + "/Example Film (2001)"
MASTER = "Example Movie (2001) [2160p BluRay AI-Enhanced x265 10bit HDR10 DTS 5.1].mkv"
SOURCE = "Example.Movie.2001.1080p.BluRay.x264.DTS.5.1-GRP"


class Endpoints(unittest.TestCase):
    """The real handler on a free port, as the other API tests run it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.disk = os.path.join(self.tmp, "Disk2")
        os.makedirs(os.path.join(self.disk, "Movies"))
        os.makedirs(os.path.join(self.disk, "TV-Shows"))
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.paths = Paths({"/queue/Disk2": self.disk}, {}, LibraryMap(""))
        self.roots = lambda: Roots([MOVIES], [TV])
        self.ctx = NfoContext(store=self.store, relay=None, qbit=None, paths=self.paths, roots=self.roots,
                              plex=None, log=lambda m: None, streaming=lambda: False,
                              clock=lambda: 1_800_000_000.0)
        self.lib = FakeLibrary()
        self.writer = NfoWriter(self.store, self.roots, None, None, lambda m: None, paths=self.paths)
        self.imdb = {}
        self.nfo = Nfo(self.ctx, env_rename=False, series_imdb=lambda target, doc: self.imdb.get(target, ""))
        gate = types.SimpleNamespace(qbit=types.SimpleNamespace(configured=True, blocked=False, last_error=""),
                                     known={})
        self.api = API(gate, None, self.store, "tok", ("/downloads/", "/seedbox/downloads/"), log=lambda m: None)
        self.api.nfo_api = self.nfo
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.api))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(self, method, path, body=None, token="tok"):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url + path, data=data, method=method)
        if token:
            r.add_header("Authorization", f"Bearer {token}")
        if data is not None:
            r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def file(self, relay, size=10):
        host = self.paths.to_host(relay)
        os.makedirs(os.path.dirname(host), exist_ok=True)
        with open(host, "wb") as f:
            f.write(b"x" * size)
        return relay

    def written(self, relay):
        self.file(relay)
        NfoHooks(self.store, self.roots, self.paths, lambda m: None).arrived(relay, via="mac")
        self.writer.tick()
        return relay

    def rows(self):
        return [(r["kind"], r["state"]) for r in self.store._rows("SELECT kind, state FROM nfo_queue ORDER BY id")]

    def doc(self, target):
        return self.ctx.read(target)

    # -- tags ----------------------------------------------------------------------------
    def test_the_tags_are_listed_and_ended(self):
        self.assertEqual(self.call("GET", "/v1/tags")[0], 404, "no play log, no tags")
        self.api.tags = Tags(self.store, "1", clock=OwnerClock("", lambda: 1_800_000_000.0))
        self.store.tag_put("plex://show/s1", "watching", "2027-01-10", "2027-05-12", "magnet")
        code, got = self.call("GET", "/v1/tags")
        self.assertEqual((code, [(t["guid"], t["until"], t["state"]) for t in got["tags"]]),
                         (200, [("plex://show/s1", "2027-05-12", "waiting")]))
        one = {"guid": "plex://show/s1", "reason": "watching"}
        self.assertEqual(self.call("POST", "/v1/tags/end", one, token="no")[0], 401)
        self.assertEqual(self.call("POST", "/v1/tags/end", {"guid": "plex://show/s1"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/tags/end", one), (200, {"ended": True}))
        self.assertEqual(self.call("POST", "/v1/tags/end", one), (200, {"ended": False}))
        self.assertEqual(self.call("GET", "/v1/tags"), (200, {"tags": []}))

    # -- settings ------------------------------------------------------------------------
    def test_settings_default_from_env_and_put_persists(self):
        self.assertEqual(self.call("GET", "/v1/nfo/settings"), (200, {"rename": False}))
        fresh = NfoContext(**{**self.ctx.__dict__, "store": Store(os.path.join(self.tmp, "t.db"))})
        self.assertEqual(Nfo(fresh, env_rename=True).settings(), {"rename": True}, "a fresh NAS: its env")
        self.store.put("nfo.rename.halted", {"key": "poster-guard-missing"})
        self.assertEqual(self.call("PUT", "/v1/nfo/settings", {"rename": True}), (200, {"rename": True}))
        self.assertIsNone(self.store.get("nfo.rename.halted"), "switching it on clears a halt")
        self.assertEqual(Nfo(self.ctx, env_rename=False).settings(), {"rename": True}, "kept in the store")
        self.assertEqual(self.call("PUT", "/v1/nfo/settings", {"rename": False}), (200, {"rename": False}))

    def test_settings_say_why_renaming_stopped_and_switching_it_on_clears_that(self):
        self.store.put("nfo.rename.halted", {"reason": "one lost its labels", "at": 5})
        for key in ("nfo-rename-halted", "nfo-rename-guard"):
            self.ctx.attention(key, "Stopped", "one lost its labels")
        self.assertEqual(self.nfo.settings(), {"rename": False, "halted": {"reason": "one lost its labels", "at": 5}})
        self.assertEqual(self.nfo.set_settings({"rename": True}), {"rename": True})
        self.assertEqual(self.store.get("attention.posted") or {}, {})

    # -- a film's names by hand -----------------------------------------------------------
    def renaming(self):
        asked = []
        mover = types.SimpleNamespace(
            names=lambda folder=None: [{"id": 4, "state": "moved", "src": EXAMPLE, "name": {"a.mkv": "b.mkv"}, "by": "rename",
                                        "note": None, "error": None, "at": 5}] if folder in (None, EXAMPLE) else [],
            enqueue_names=lambda *a: asked.append(a) or {"id": 5})
        self.nfo.renamer = Renamer(self.store, self.paths, mover, log=lambda m: None)
        return asked

    def test_without_the_library_move_no_file_can_be_renamed(self):
        for method, body in (("GET", None), ("POST", {"path": EXAMPLE})):
            self.assertEqual(self.call(method, "/v1/nfo/rename", body)[0], 404)

    def test_the_owner_asks_for_one_films_names(self):
        self.renaming()
        for f in ("Example.Film.2001.1080p.WEB-DL.x264-GRP.mkv", "Example.Film.2001.720p.WEB-DL.x264-GRP.mkv",
                  "Trailers/one.mkv"):
            self.file(f"{EXAMPLE}/{f}")
        self.assertEqual(self.call("POST", "/v1/nfo/rename", {"path": EXAMPLE + "/"}), (202, {"queued": 2}))
        bodies = [json.loads(r["body"]) for r in self.store._rows("SELECT body FROM nfo_queue ORDER BY id")]
        self.assertEqual({b["reason"] for b in bodies}, {"name"})
        self.assertEqual(self.call("POST", "/v1/nfo/rename", {"path": bodies[0]["path"]})[1], {"queued": 0},
                         "it waits already")
        self.ctx.clock = lambda: 1_800_000_060.0
        self.assertEqual(self.call("POST", "/v1/nfo/rename", {"path": bodies[0]["path"]})[1], {"queued": 1})

    def test_only_films_can_be_asked_for(self):
        self.renaming()
        episode = self.file(f"{TV}/Third Show (2010)/Season 1/Third.Show.S01E01.mkv")
        loose = self.file(f"{MOVIES}/Loose.Film.2001.mkv")
        for path in (episode, loose, MOVIES, f"{MOVIES}/Not There (2001)", "/elsewhere/x.mkv", "", None):
            self.assertEqual(self.call("POST", "/v1/nfo/rename", {"path": path})[0], 400, path)
        self.assertEqual(self.rows(), [])

    def test_the_owner_undoes_a_films_last_rename_and_sees_them_all(self):
        asked = self.renaming()
        self.assertEqual(self.call("POST", "/v1/nfo/rename", {"path": EXAMPLE, "undo": True}), (202, {"id": 5}))
        self.assertEqual(asked, [(EXAMPLE, {"b.mkv": "a.mkv"}, "owner")])
        self.assertEqual(self.call("POST", "/v1/nfo/rename", {"path": EXAMPLE + " 2", "undo": True})[0], 400)
        status, got = self.call("GET", "/v1/nfo/rename")
        self.assertEqual((status, got["rename"], [j["id"] for j in got["jobs"]]), (200, False, [4]))

    def test_settings_put_rejects_a_non_bool(self):
        for body in ({"rename": "yes"}, {"rename": 1}, {}):
            status, _ = self.call("PUT", "/v1/nfo/settings", body)
            self.assertEqual(status, 400, body)
        self.assertEqual(self.nfo.settings(), {"rename": False})

    # -- the links that gate an action (W1 Task 16) ----------------------------------------
    def test_put_first_replaces_the_list(self):
        a, b = f"{TV}/Example Show", f"{MOVIES}/Quiet Bay (2015)"
        self.assertEqual(self.call("PUT", "/v1/nfo/first", {"targets": [a, b]}), (200, {"targets": [a, b]}))
        self.assertEqual(self.store.get(META_FIRST_KEY), [a, b], "where W4 reads it")
        self.assertEqual(self.call("PUT", "/v1/nfo/first", {"targets": [b]}), (200, {"targets": [b]}))
        self.assertEqual(self.store.get(META_FIRST_KEY), [b], "replaced, not added to")

    def test_put_first_refuses_a_path_outside_the_relay(self):
        self.store.put(META_FIRST_KEY, [f"{TV}/Example Show"])
        for body in ({"targets": ["/etc/passwd"]}, {"targets": [f"{TV}/ok", 7]}, {"targets": "x"}, {}):
            self.assertEqual(self.call("PUT", "/v1/nfo/first", body)[0], 400, body)
        self.assertEqual(self.store.get(META_FIRST_KEY), [f"{TV}/Example Show"], "nothing changed")

    def test_put_first_needs_the_token(self):
        self.assertEqual(self.call("PUT", "/v1/nfo/first", {"targets": []}, token=None)[0], 401)
        self.assertIsNone(self.store.get(META_FIRST_KEY))

    def test_put_first_dedupes_and_caps(self):
        many = [f"{TV}/Show {i}" for i in range(FIRST_MAX + 5)]
        status, body = self.call("PUT", "/v1/nfo/first", {"targets": [many[0]] + many})
        self.assertEqual(status, 200)
        self.assertEqual(body["targets"], many[:FIRST_MAX], "the first one once, then cut at the cap")

    # -- notes and process ---------------------------------------------------------------
    def test_notes_queue_each_kind_and_reject_an_unknown_op_whole(self):
        show = f"{TV}/Example Show"
        self.file(f"{show}/Season 01/Example Show - S01E01.mkv")
        self.file(f"{show}/Season 01/Example Show - S01E02.mkv")
        film = self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        before = len(self.rows())
        bad = {"notes": [{"op": "arrived", "path": show, "is_dir": True, "via": "mac"}, {"op": "renamed", "path": film}]}
        self.assertEqual(self.call("POST", "/v1/nfo/notes", bad), (400, {"error": "unknown note op 'renamed'"}))
        self.assertEqual(self.call("POST", "/v1/nfo/notes", {"notes": [{"op": "moved", "to": film}]})[0], 400)
        self.assertEqual(len(self.rows()), before, "nothing queued from a refused batch")
        notes = {"notes": [
            {"op": "arrived", "path": show, "is_dir": True, "via": "mac"},
            {"op": "moved", "from": film, "to": f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015).mkv", "is_dir": False},
            {"op": "removed", "path": f"{show}/Season 01/Example Show - S01E09.mkv"},
            {"op": "expect", "src": "/seedbox/downloads/Movies/Sky-Hook.2011.1080p.WEB-DL-GRP",
             "dest_dir": MOVIES, "dest_name": "Sky-Hook (2011)", "hash": "b" * 40}]}
        self.assertEqual(self.call("POST", "/v1/nfo/notes", notes), (200, {"queued": 5}))
        self.assertEqual(sorted(k for k, s in self.rows()[before:]), ["arrival", "arrival", "expect", "moved", "removed"])

    def test_a_move_note_in_the_library_that_queues_nothing_is_logged(self):
        film = self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        inside = {"op": "moved", "from": film, "to": film.replace("Quiet", "Quieter"), "is_dir": False}
        outside = {"op": "moved", "from": "/queue/Disk2/Downloads/a", "to": "/queue/Disk2/Downloads/b", "is_dir": True}

        def logged():
            return [e["message"] for e in self.store.events(500) if e["kind"] == "nfo_note_unused"]
        self.assertEqual(self.call("POST", "/v1/nfo/notes", {"notes": [inside, outside]}), (200, {"queued": 1}))
        self.assertEqual(logged(), [])
        self.assertEqual(self.call("POST", "/v1/nfo/notes", {"notes": [inside]}), (200, {"queued": 0}))
        self.assertEqual(len(logged()), 1)
        self.assertIn(inside["to"], logged()[0])

    def test_a_removed_folder_note_drops_its_entries_and_a_gone_folder_its_index(self):
        show = f"{TV}/Example Show"
        self.written(f"{show}/Season 01/Example Show - S01E01.mkv")
        self.written(f"{show}/Season 02/Example Show - S02E01.mkv")
        gone = self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        shutil.rmtree(self.paths.to_host(f"{show}/Season 01"))
        shutil.rmtree(self.paths.to_host(f"{MOVIES}/Quiet Bay (2015)"))
        got = self.call("POST", "/v1/nfo/notes", {"notes": [{"op": "removed", "path": f"{show}/Season 01"},
                                                           {"op": "removed", "path": f"{MOVIES}/Quiet Bay (2015)"}]})
        self.assertEqual(got, (200, {"queued": 2}))
        self.writer.tick()
        files = [e.file for s in self.doc(show).seasons for e in s.episodes if e.on_nas]
        self.assertEqual(files, ["Season 02/Example Show - S02E01.mkv"])
        self.assertIsNotNone(self.store.nfo_item(show))
        self.assertIsNone(self.store.nfo_item(f"{MOVIES}/Quiet Bay (2015)"), gone)
        self.assertEqual(self.store.nfo_links(target=f"{MOVIES}/Quiet Bay (2015)"), [])

    def test_process_rejects_an_unknown_reason_and_more_than_500_paths(self):
        film = self.file(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        self.assertEqual(self.call("POST", "/v1/nfo/process", {"paths": [film], "reason": "sweep"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/nfo/process", {"paths": [film] * 501, "reason": "backfill"})[0], 400)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.call("POST", "/v1/nfo/process", {"paths": [film, "/queue/Disk2/Other/x.mkv"],
                                                               "reason": "backfill"}), (200, {"queued": 1}))
        self.assertEqual(self.rows(), [("process", "queued")])
        for n in (1, 0):            # a second pass: the same file once more, and only once
            self.assertEqual(self.call("POST", "/v1/nfo/process", {"paths": [film], "reason": "again"}), (200, {"queued": n}))

    def test_by_hand_a_title_is_done_over_each_time_it_is_asked(self):
        film = self.file(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        ask = lambda reason="manual": self.call("POST", "/v1/nfo/process", {"paths": [film], "reason": reason})[1]["queued"]
        self.assertEqual((ask(), ask()), (1, 0), "two clicks in a row are one job")
        self.writer.tick()
        self.assertEqual(self.rows(), [("process", "written")])
        self.assertEqual((ask(), ask()), (1, 0), "one that is done doesn't stand in the way")
        self.assertEqual(self.rows(), [("process", "queued")])
        row = lambda: self.store._rows("SELECT id FROM nfo_queue")[0]["id"]
        for state, n in (("waiting", 0), ("failed", 1), ("written", 1)):
            self.store.nfo_mark([row()], state)
            self.assertEqual(ask(), n, state)

    def test_only_by_hand_is_a_title_done_over(self):
        film = self.file(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        ask = lambda reason: self.call("POST", "/v1/nfo/process", {"paths": [film], "reason": reason})[1]["queued"]
        for state in ("written", "failed"):
            for reason in ("watcher", "backfill", "again"):
                with self.subTest(reason, state=state):
                    self.store._exec("DELETE FROM nfo_queue")
                    self.assertEqual(ask(reason), 1)
                    self.store._exec("UPDATE nfo_queue SET state=?", (state,))
                    self.assertEqual(ask(reason), 0)
                    self.assertEqual(self.rows(), [("process", state)])

    # -- known records -------------------------------------------------------------------
    def row(self, h, name, nas_path, **kw):
        return dict({"infohash": h * 40, "name": name, "nas_path": nas_path, "sources": ["sorter"],
                     "first_seen": "2026-01-02T03:04:05Z", "trackers": [], "magnet": f"magnet:?xt=urn:btih:{h * 40}"}, **kw)

    def test_known_attaches_matching_rows_and_counts_the_rest(self):
        film = self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        rows = [self.row("c", "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP", film),
                self.row("d", "Quiet.Bay.2015.720p.WEB-DL.DD5.1-GRP", film),
                self.row("e", "Other.Film.2001.1080p.BluRay-GRP", f"{MOVIES}/Other Film (2001)/x.mkv")]
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": rows}), (200, {"attached": 1, "unmatched": 2}))
        self.writer.tick()
        doc = self.doc(f"{MOVIES}/Quiet Bay (2015)")
        known = [ln for ln in doc.links if ln.infohash == "c" * 40]
        self.assertEqual([(ln.found.how, ln.found.at, ln.uri) for ln in known],
                         [("known-record", "2026-01-02T03:04:05Z", public_magnet("c" * 40, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP"))])
        self.assertIn(known[0].id, doc.versions[0].covered_by.split())
        self.assertFalse(any(ln.infohash == "d" * 40 for ln in doc.links), "a worse release is never the link")

    def test_known_made_from_row_attaches_by_basename_and_matches_the_source(self):
        self.written(f"{MOVIES}/Example Movie (2001)/{MASTER}")
        row = self.row("f", SOURCE, MASTER, made_from={"release": SOURCE, "by": "visionary"})
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": [row]}), (200, {"attached": 1, "unmatched": 0}))
        self.writer.tick()
        doc = self.doc(f"{MOVIES}/Example Movie (2001)")
        self.assertEqual(doc.versions[0].made_from, MadeFrom(SOURCE, "visionary"))
        link = next(ln for ln in doc.links if ln.infohash == "f" * 40)
        self.assertEqual(doc.versions[0].covered_by, link.id, "the 1080p source covers its 4K master")

    def test_known_row_with_no_magnet_gets_one_with_its_trackers(self):
        film = self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        row = self.row("c", "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP", film, magnet="",
                       trackers=["udp://tracker.example:1337/announce", "https://t.example/a?x=1&y=2"])
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": [row]})[1]["attached"], 1)
        self.writer.tick()
        uri = next(ln.uri for ln in self.doc(f"{MOVIES}/Quiet Bay (2015)").links if ln.infohash == "c" * 40)
        self.assertEqual(uri, public_magnet("c" * 40, "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP", "",
                                            ["udp://tracker.example:1337/announce"]))
        self.assertIn("tracker.example", uri)
        self.assertNotIn("t.example%2Fa", uri, "an address that could hold a key is left out")

    def test_known_made_from_rows_with_no_hash_set_made_from_and_add_no_link(self):
        other = "Example Movie (2001) [1080p BluRay AI-Enhanced x264 DTS 5.1].mkv"
        self.written(f"{MOVIES}/Example Movie (2001)/{MASTER}")
        self.written(f"{MOVIES}/Example Movie (2001)/{other}")
        rows = [dict(self.row("f", SOURCE, MASTER, made_from={"release": SOURCE, "by": "visionary"}), infohash="",
                     magnet=""),
                dict(self.row("g", SOURCE, other, made_from={"release": SOURCE, "by": "ai"}), infohash="", magnet="")]
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": rows}), (200, {"attached": 2, "unmatched": 0}))
        self.writer.tick()
        doc = self.doc(f"{MOVIES}/Example Movie (2001)")
        self.assertEqual(sorted((v.file, v.made_from) for v in doc.versions),
                         sorted([(MASTER, MadeFrom(SOURCE, "visionary")), (other, MadeFrom(SOURCE, "ai"))]),
                         "both rows land: one folder, two files")
        self.assertEqual([ln for ln in doc.links if ln.found.how == "known-record"], [], "no link: it is searched")

    def test_known_made_from_basename_on_two_files_is_unmatched(self):
        self.written(f"{MOVIES}/Example Movie (2001)/{MASTER}")
        self.written(f"{MOVIES}/Example Movie (2001) Copy/Example Movie (2001)/{MASTER}")
        rows = [self.row("f", SOURCE, MASTER, made_from={"release": SOURCE, "by": "visionary"}),
                self.row("a", SOURCE, "No Such Master.mkv", made_from={"release": SOURCE, "by": "ai"})]
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": rows}), (200, {"attached": 0, "unmatched": 2}))
        self.assertNotIn("link", [k for k, _ in self.rows()])

    def test_known_finds_a_record_by_its_name_when_its_path_does_not(self):
        self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        show = f"{TV}/Example Show (2015)"
        name = "Example.Show.S01E01.The.Pier.1080p.WEB-DL.DDP5.1.H.264-GRP"
        self.written(f"{show}/Season 01/{name}.mkv")
        gone = "/queue/Disk2/Downloads/old name.mkv"
        rows = [self.row("c", "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-ABC", gone), self.row("d", name, ""),
                self.row("e", "Quiet.Bay.2015.720p.WEB-DL.DD5.1-GRP", ""), self.row("f", "Other.Film.2001.1080p.BluRay-GRP", "")]
        want = {"attached": 2, "unmatched": 2, "original": 1, "why": {"not in the library": 1, "resolution": 1}}
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"dry_run": rows}), (200, want))
        self.assertNotIn("link", [k for k, _ in self.rows()], "a dry run queues nothing")
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": rows}), (200, {"attached": 2, "unmatched": 2}))
        self.writer.tick()
        [film], [ep] = self.doc(f"{MOVIES}/Quiet Bay (2015)").links, self.doc(show).links
        self.assertEqual((film.infohash, film.found.how), ("c" * 40, "known-record"))
        self.assertEqual((ep.infohash, ep.found.how, ep.covers), ("d" * 40, "original-download", "S01E01"))
        self.assertEqual(self.doc(show).seasons[0].episodes[0].covered_by, ep.id)

    def test_a_dropped_link_stays_dropped_whatever_its_old_path_says(self):
        film = self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        name, there = "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-ABC", f"{MOVIES}/Quiet Bay (2015)"
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": [self.row("c", name, film)]})[1]["attached"], 1)
        self.writer.tick()
        self.store.nfo_enqueue(*queue.abandon(there, "c" * 40, "no-seeders", 1_800_000_000.0, ""))
        self.writer.tick()
        self.assertEqual([k.infohash for k in self.doc(there).history], ["c" * 40])
        worse = self.row("d", "Quiet.Bay.2015.720p.BluRay.x264.DTS.5.1-ABC", film)
        other = self.row("c", name.replace("Quiet.Bay", "Stille.Bucht"), film)      # only its path leads here
        rows, before = [self.row("c", name, film), worse, other], self.rows()
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"dry_run": rows}),
                         (200, {"attached": 0, "unmatched": 3, "original": 0,
                                "why": {"dropped before": 1, "resolution": 1, "no match": 1}}))
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"rows": rows}), (200, {"attached": 0, "unmatched": 3}))
        self.assertEqual(self.rows(), before, "nothing is queued")

    def test_a_dry_run_says_when_a_masters_file_is_not_there(self):
        row = self.row("f", SOURCE, "No Such Master.mkv", made_from={"release": SOURCE, "by": "visionary"})
        self.assertEqual(self.call("POST", "/v1/nfo/known", {"dry_run": [row]})[1]["why"], {"file not found": 1})

    def test_known_refuses_a_body_that_is_neither(self):
        for body in ({}, {"rows": "x"}, {"dry_run": True}):
            self.assertEqual(self.call("POST", "/v1/nfo/known", body)[0], 400)

    # -- weak, live, attention -----------------------------------------------------------
    def test_weak_lists_scored_items_below_the_threshold(self):
        self.store.nfo_index(f"{MOVIES}/A (2001)", "movie", 40, "one seeder", 1, 1)
        self.store.nfo_index(f"{MOVIES}/B (2002)", "movie", 80, "", 1, 1)
        self.store.nfo_index(f"{TV}/C", "show", None, "", 1, 1)
        want = [{"path": f"{MOVIES}/A (2001)", "kind": "movie", "redownload": 40, "reason": "one seeder"}]
        self.assertEqual(self.call("GET", "/v1/nfo/weak?below=60"), (200, want))
        self.assertEqual(self.call("GET", "/v1/nfo/weak"), (200, want), "60 unless said")
        self.assertEqual(len(self.call("GET", "/v1/nfo/weak?below=90")[1]), 2)

    def test_live_endpoints_say_not_built_until_w4(self):
        self.enterContext(mock.patch.dict(sys.modules, {"automatic.nfo.search": None}))   # as if not on disk
        for method, path, body in (("GET", "/v1/nfo/live/next?site=example&limit=5", None),
                                   ("POST", "/v1/nfo/live/result", {"id": "j1", "outcome": "no-results", "results": []})):
            self.assertEqual(self.call(method, path, body),
                             (404, {"error": "live search is not built on this NAS yet"}))

    def stub_search(self, items, remaining=None):
        stub = types.ModuleType("automatic.nfo.search")
        seen = {}

        def live_next(store, site, limit):
            seen["next"] = (site, limit)
            return {"items": items, "remaining": remaining} if remaining is not None else items

        def live_result(store, body):
            seen["result"] = body
            return {"ok": True}
        stub.live_next, stub.live_result = live_next, live_result
        sys.modules["automatic.nfo.search"] = stub
        self.addCleanup(sys.modules.pop, "automatic.nfo.search", None)
        return seen

    def test_the_live_queue_serves_nothing_unless_nfo_live_is_true(self):
        # the hub (12-22): the Mac's queue waits for its fixtures and the owner's go; misses still queue, no lease is
        # taken, and the installed app just looks again later
        item = {"id": "j1", "query": "Quiet Bay 2015", "target": "movie", "min_seeders": 2}
        for value in (None, "", "false", "1"):
            env = {} if value is None else {"NFO_LIVE": value}
            with mock.patch.dict(os.environ, env, clear=False):
                if value is None:
                    os.environ.pop("NFO_LIVE", None)
                seen = self.stub_search([item], remaining=7)
                self.assertEqual(self.call("GET", "/v1/nfo/live/next?site=example&limit=5"),
                                 (200, {"items": [], "remaining": 0, "held": True}), value)
                self.assertNotIn("next", seen, "nothing is leased while held")
        with mock.patch.dict(os.environ, {"NFO_LIVE": "true"}):
            self.stub_search([item], remaining=7)
            self.assertEqual(self.call("GET", "/v1/nfo/live/next?site=example&limit=5"),
                             (200, {"items": [item], "remaining": 7}))

    def test_live_next_passes_page_and_remaining_through(self):
        self.enterContext(mock.patch.dict(os.environ, {"NFO_LIVE": "true"}))
        item = {"id": "j1", "query": "Quiet Bay 2015", "target": "movie", "min_seeders": 2,
                "page": "https://example.invalid/torrent/1/"}
        seen = self.stub_search([item], remaining=7)
        self.assertEqual(self.call("GET", "/v1/nfo/live/next?site=example&limit=5"), (200, {"items": [item], "remaining": 7}))
        self.assertEqual(seen["next"], ("example", 5))
        self.stub_search([item])
        self.assertEqual(self.call("GET", "/v1/nfo/live/next?site=example"), (200, {"items": [item]}))
        body = {"id": "j1", "outcome": "no-results", "results": []}
        self.assertEqual(self.call("POST", "/v1/nfo/live/result", body), (200, {"ok": True}))

    def test_live_items_carry_imdb_from_the_nfo_or_sonarr(self):
        self.writer.plex = FakeLibrary({FILM: streams()})
        self.written(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        self.written(f"{TV}/Example Show/Season 01/Example Show - S01E01.mkv")
        self.imdb[f"{TV}/Example Show"] = "tt0000002"
        items = [{"id": "m", "query": "Quiet Bay 2015", "target": "movie", "min_seeders": 2,
                  "nfo_target": f"{MOVIES}/Quiet Bay (2015)"},
                 {"id": "s", "query": "Example Show S01", "target": "season", "min_seeders": 2,
                  "nfo_target": f"{TV}/Example Show"},
                 {"id": "x", "query": "Elsewhere", "target": "movie", "min_seeders": 2}]
        self.stub_search(items)
        self.enterContext(mock.patch.dict(os.environ, {"NFO_LIVE": "true"}))
        got = self.call("GET", "/v1/nfo/live/next?site=example&limit=5")[1]["items"]
        self.assertEqual([i.get("imdb") for i in got], ["tt0000001", "tt0000002", None])

    def test_sonarr_imdb_finds_the_series_by_its_folder_and_caches(self):
        calls = []

        class FakeSonarr:
            def get(self, path, **params):
                calls.append(path)
                return [{"path": "/tv/Example Show", "title": "Example Show", "year": 2009, "imdbId": "tt0000002"},
                        {"path": "/tv/Other", "title": "Example Show", "year": 2009, "imdbId": ""}]
        paths = types.SimpleNamespace(from_sonarr=lambda p: p.replace("/tv/", f"{TV}/"))
        look = sonarr_imdb(FakeSonarr(), paths, clock=lambda: 0.0)
        doc = ShowDoc(title="Example Show", year=2009)
        self.assertEqual([look(f"{TV}/{t}", doc) for t in ("Example Show", "Other", "Missing")], ["tt0000002", "", ""])
        self.assertEqual(look(f"{TV}/Example Show", ShowDoc(title="Example Show", year=1999)), "", "another show of that name")
        self.assertEqual(calls, ["series"], "one series list per 10 minutes")

    def test_posted_attention_items_show_and_clear(self):
        self.assertEqual(self.call("POST", "/v1/attention", {"key": "poster-guard-missing", "title": "Posters missing",
                                                             "detail": "3 films"}), (200, {"ok": True}))
        self.assertEqual(self.api.attention()[-1],
                         {"key": "poster-guard-missing", "title": "Posters missing", "detail": "3 films"})
        self.assertEqual(self.call("POST", "/v1/attention", {"title": "no key"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/attention", {"key": "poster-guard-missing", "clear": True}),
                         (200, {"ok": True}))
        self.assertEqual(self.api.attention(), [])
        self.api.nfo_api = None
        self.assertEqual(self.call("POST", "/v1/attention", {"key": "k", "title": "t"}), (200, {"ok": True}),
                         "not an /v1/nfo route: on whether or not the writer is")

    # -- off, and the token --------------------------------------------------------------
    def test_nfo_routes_are_404_when_the_writer_is_off(self):
        self.api.nfo_api = None
        for method, path, body in (("GET", "/v1/nfo/settings", None), ("PUT", "/v1/nfo/settings", {"rename": True}),
                                   ("POST", "/v1/nfo/notes", {"notes": []}), ("GET", "/v1/nfo/weak", None),
                                   ("GET", "/v1/nfo/live/next?site=x", None)):
            self.assertEqual(self.call(method, path, body), (404, {"error": "no such endpoint"}), path)

    def test_put_needs_the_token_like_every_v1_route(self):
        self.assertEqual(self.call("PUT", "/v1/nfo/settings", {"rename": True}, token=None)[0], 401)
        self.assertEqual(self.call("PUT", "/v1/nfo/settings", {"rename": True}, token="wrong")[0], 401)
        self.assertEqual(self.call("PUT", "/v1/overview", {}), (404, {"error": "no such endpoint"}))
        self.assertEqual(self.nfo.settings(), {"rename": False})


class Startup(unittest.TestCase):
    def test_the_nfo_writer_is_off_unless_nfo_write_is_set(self):
        from unittest import mock
        import automatic.__main__ as main
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NFO_WRITE", None)
            self.assertFalse(main.nfo_enabled())
        for value, on in (("true", True), ("TRUE", True), ("false", False), ("", False), ("yes", False)):
            with mock.patch.dict(os.environ, {"NFO_WRITE": value}):
                self.assertEqual(main.nfo_enabled(), on, value)

    def test_w4s_checker_needs_its_own_switch_and_the_writer(self):
        from unittest import mock
        import automatic.__main__ as main
        for write, check, on in (("true", "true", True), ("true", "", False), ("", "true", False),
                                 ("true", "yes", False), ("TRUE", "True", True)):
            with mock.patch.dict(os.environ, {"NFO_WRITE": write, "NFO_CHECK": check}):
                self.assertEqual(main.nfo_check_enabled(), on, (write, check))

    def _started(self, env, plex=None, sonarr_slow=None):
        from unittest import mock
        import automatic.__main__ as main
        started = []

        class Thread:
            def __init__(self, target=None, args=(), kwargs=None, name="", daemon=False):
                self.name, self.target, self.args = name, target, args

            def start(self):
                started.append((self.name, self.target, self.args))
                with_trash[self.name] = api.trash is not None
                order.append(self.name)
        with_trash = self.with_trash = {}
        order = self.__dict__.setdefault("order", [])
        relay = types.SimpleNamespace(call=lambda *a, **k: {"active": self.jobs})
        sorter = types.SimpleNamespace(relay_map={}, plex_map={}, relay=relay, nfo=None, torrent_for=lambda s: None,
                                       will_replace=lambda paths: "a replace" if paths == [MOVIES + "/Quiet Bay (2015)"] else "",
                                       categories=lambda: [{"kind": "tv", "folders": [TV]},
                                                           {"kind": "movies", "folders": [MOVIES]}])
        api = types.SimpleNamespace(streaming=lambda: False, torrents=None, nfo=None, nfo_api=None, organize=None, trash=None,
                                    mover=types.SimpleNamespace(nfo=None, view=lambda: {"jobs": []}, floor=50))
        self.jobs, self.sorter = [], sorter
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with mock.patch.object(main.threading, "Thread", Thread), \
                mock.patch.dict(os.environ, dict(env, DATA_DIR=tmp)), \
                mock.patch.object(main, "plex_access", lambda: plex):
            ctx = main.start_nfo(Store(os.path.join(tmp, "s.db")), None, sorter, api, None, LibraryMap(""), None,
                                 sonarr_slow)
        self.api, self.data = api, tmp
        return ctx, started

    def test_the_library_move_is_off_unless_its_switch_is_on_and_plex_is_there(self):
        px = ("http://127.0.0.1:9", "token")
        for value, plex, on in (("", px, False), ("yes", px, False), ("true", None, False), ("true", px, True)):
            _, started = self._started({"NFO_WRITE": "true", "NFO_CHECK": "", "LIBRARY_MOVE": value,
                                        "AUTOEMPTY_HOLDS_DIR": ""}, plex)
            self.assertEqual("library-move" in [n for n, _, _ in started], on, (value, plex))
            self.assertEqual(getattr(self.api, "library_move", None) is not None, on)
        self.assertEqual(self.api.library_move.holds_dir, os.path.join(self.data, "autoempty-holds"))
        self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": "true", "AUTOEMPTY_HOLDS_DIR": "/shared/holds"}, px)
        self.assertEqual(self.api.library_move.holds_dir, "/shared/holds")

    def test_the_trash_needs_its_switch_and_the_mover(self):
        from automatic.trash import Trash
        px = ("http://127.0.0.1:9", "token")
        for value, move, on in (("", "true", False), ("yes", "true", False), ("true", "", False), ("true", "true", True)):
            ctx, started = self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": move, "TRASH": value, "OWNER_TZ": ""}, px)
            self.assertEqual("trash" in [n for n, _, _ in started], on, (value, move))
            self.assertEqual(isinstance(self.api.trash, Trash), on)
        self.assertTrue(self.with_trash["library-move"], "it tells the mover first what a restart kept from it")
        trash = self.api.trash
        self.assertIs(trash.mover, self.api.library_move)
        self.assertEqual(trash.remove.folder, "/jobs")
        self.assertEqual(trash.libraries, trash.mover.items.folders)
        self.assertEqual((str(trash.zone), trash.read), ("UTC", ctx.read))
        self.assertEqual((trash.floor, self.sorter.make_room, self.api.mover.make_room), (50, trash.make_room, trash.make_room), "what is new asks it for room")
        self.assertIs(self.api.make_room([], 1), False, "an import too")
        self.assertIs(self.api.library_move.trash(), trash, "right before it begins it asks the Trash")
        self.api.decider = None
        self.assertIsNone(trash.week(), "and the Trash the week's list, which comes up later")
        self.api.decider = types.SimpleNamespace(week="the list")
        self.assertEqual(trash.week(), "the list")
        self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": "true", "TRASH": "true", "OWNER_TZ": "Pacific/Honolulu"}, px)
        self.assertEqual(str(self.api.trash.zone), "Pacific/Honolulu", "its days are the owner's")

    def test_switched_off_the_trash_takes_back_what_waits_before_the_mover_goes_on(self):
        from unittest import mock
        for value, on in (("", False), ("true", True)):
            with mock.patch("automatic.trash.Trash") as made:
                made.side_effect = lambda *a, **k: self.order.append("made") or mock.DEFAULT
                self.order = []
                self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": "true", "TRASH": value, "OWNER_TZ": ""}, ("http://127.0.0.1:9", "token"))
            self.assertEqual((made.call_args.kwargs["on"], [n for n in self.order if n in ("made", "library-move")]), (on, ["made", "library-move"]), value)
            self.assertEqual(self.api.trash is not None, on, "off, its routes answer 404")
            self.assertIs(self.api.library_move.trash(), made.return_value, "off, it is asked too: one that had begun may wait again")

    def test_the_library_move_asks_visionary_and_keeps_the_rename_record(self):
        shared = os.path.join(tempfile.mkdtemp(), "magnet", "renames.jsonl")
        self.addCleanup(shutil.rmtree, os.path.dirname(os.path.dirname(shared)))
        on = {"NFO_WRITE": "true", "LIBRARY_MOVE": "true"}
        self._started({**on, "VISIONARY_URL": "http://mac:1", "VISIONARY_KEY": "/keys/visionary-look", "RENAMES_COPY": shared},
                      plex=("http://127.0.0.1:9", "token"))
        mover = self.api.library_move
        self.assertEqual((mover.visionary.urls, mover.visionary.key_file, mover.visionary.follows),
                         (["http://mac:1"], "/keys/visionary-look", True))
        mover.record(TV + "/Quiet Bay (2015) (2015)", TV + "/Quiet Bay (2015)", "folder")
        mover.record(EXAMPLE + "/a.mkv", EXAMPLE + "/b.mkv", "file")
        for path in (os.path.join(self.data, "renames.jsonl"), shared):
            with open(path) as f:
                lines = [json.loads(x) for x in f]
            self.assertEqual([(x["old"], x["new"], x["by"], x["kind"]) for x in lines],
                             [(TV + "/Quiet Bay (2015) (2015)", TV + "/Quiet Bay (2015)", "organizer", "folder"),
                              (EXAMPLE + "/a.mkv", EXAMPLE + "/b.mkv", "rename", "file")])
        self._started({**on, "VISIONARY_URL": "", "RENAMES_COPY": ""}, plex=("http://127.0.0.1:9", "token"))
        self.assertFalse(self.api.library_move.visionary.status()["on"] or self.api.library_move.visionary.follows)

    def test_the_library_move_waits_for_copies_and_for_replaces_and_the_nfo_only_for_copies(self):
        _, started = self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": "true"}, ("http://127.0.0.1:9", "token"))
        writer = next(target for name, target, _ in started if name == "nfo").__self__
        here = MOVIES + "/Quiet Bay (2015)"
        self.assertEqual((self.api.library_move.copying([MOVIES]), self.api.library_move.copying([here]), writer.moving([here])),
                         ("", "a replace", ""))
        self.jobs.append({"src": here, "dest_dir": "/queue/Disk2/movies-automated"})
        self.assertEqual({self.api.library_move.copying([here]), writer.moving([here])}, {"a copy into it or out of it is on its way"})

    def test_the_sorter_can_ask_whether_someone_watches(self):
        from automatic.api import API
        sorter = types.SimpleNamespace()
        with tempfile.TemporaryDirectory() as tmp:
            gate = types.SimpleNamespace(qbit=types.SimpleNamespace(configured=True, blocked=False, last_error=""), known={})
            api = API(gate, None, Store(os.path.join(tmp, "s.db")), "tok", ("/a/", "/b/"), sorter=sorter)
        self.assertEqual(sorter.streaming, api.streaming)

    def test_new_names_come_from_the_library_move_and_need_it(self):
        px = ("http://127.0.0.1:9", "token")
        _, started = self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": "", "NFO_RENAME": "1"}, px)
        writer = started[0][1].__self__
        self.assertEqual((writer.rename, self.api.nfo_api.renamer), (None, None))
        ctx, started = self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": "true", "NFO_RENAME": "1"}, px)
        writer, renamer = started[0][1].__self__, self.api.nfo_api.renamer
        self.assertEqual((writer.rename, renamer.mover), (renamer.offer, self.api.library_move))
        self.assertEqual(off(ctx.store), "", "the mover goes by the starting value too")
        ctx, _ = self._started({"NFO_WRITE": "true", "LIBRARY_MOVE": "true", "NFO_RENAME": "0"}, px)
        self.assertIn("switched off", off(ctx.store))

    def test_start_nfo_starts_the_checker_only_with_its_switch(self):
        """The searches and the link checks, each in its own thread."""
        from unittest import mock
        from automatic.nfo import check, search
        _, started = self._started({"NFO_WRITE": "true", "NFO_CHECK": ""})
        self.assertEqual([n for n, _, _ in started], ["nfo", "nfo-watch"])
        ctx, started = self._started({"NFO_WRITE": "true", "NFO_CHECK": "true"})
        self.assertEqual([n for n, _, _ in started], ["nfo", "nfo-watch", "nfo-check", "nfo-links"])
        self.assertIs(started[2][1], search.run)
        self.assertIs(started[2][2][0], ctx)
        for name, target, args in started[2:]:
            ran = []

            class Stop(Exception):
                pass

            def stop(_):
                raise Stop
            with mock.patch.object(search, "tick", lambda c: ran.append(("search", c)) or 1), \
                    mock.patch.object(check, "tick", lambda c: ran.append(("check", c)) or 1), self.assertRaises(Stop):
                target(*args, sleep=stop)
            self.assertEqual(ran, [({"nfo-check": "search", "nfo-links": "check"}[name], ctx)], name)

    def test_the_endpoints_know_whether_the_checks_run(self):
        for switch in ("", "true"):
            with mock.patch("automatic.nfo.service.Nfo") as made:
                self._started({"NFO_WRITE": "true", "NFO_CHECK": switch})
            self.assertIs(made.call_args.kwargs["checks"], switch == "true")

    def test_the_episode_lists_ask_the_patient_sonarr_in_a_thread_of_their_own(self):
        slow = object()
        ctx, started = self._started({"NFO_WRITE": "true", "NFO_CHECK": ""}, sonarr_slow=slow)
        self.assertEqual([n for n, _, _ in started], ["nfo", "nfo-watch", "nfo-lists"])
        self.assertEqual((started[2][1].__self__, ctx.lists.sonarr), (ctx.lists, slow))
        self.assertIs(started[0][1].__self__.lists, ctx.lists, "the writer applies them")
        self.assertEqual(ctx.lists.tvmaze.gap, 1.0, "TVmaze: one call a second at most")

    def test_start_nfo_wires_every_hook_and_starts_both_threads(self):
        from unittest import mock
        import automatic.__main__ as main
        started = []

        class Thread:
            def __init__(self, target=None, args=(), kwargs=None, name="", daemon=False):
                self.name, self.kwargs, self.target = name, kwargs or {}, target

            def start(self):
                started.append((self.name, self.kwargs))
                targets.append(self.target)
        targets, jobs, moves, asked = [], [], [], []
        relay = types.SimpleNamespace(call=lambda method, path: {"active": jobs})
        sonarr = types.SimpleNamespace(get=lambda what: asked.append(what) or [])
        sorter = types.SimpleNamespace(relay_map={"/queue/Disk2": "/vol/Disk2"}, plex_map={}, relay=relay, nfo=None,
                                       torrent_for=lambda src: None,
                                       categories=lambda: [{"kind": "tv", "folders": [TV]},
                                                           {"kind": "movies", "folders": [MOVIES]},
                                                           {"kind": "movies", "automated": True,
                                                            "folders": ["/queue/Disk2/movies-automated"]}])
        api = types.SimpleNamespace(streaming=lambda: False, torrents=None, nfo=None, nfo_api=None,
                                    mover=types.SimpleNamespace(nfo=None, view=lambda: {"jobs": moves}))
        seasons = types.SimpleNamespace(nfo=None)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with mock.patch.object(main.threading, "Thread", Thread), \
                mock.patch.dict(os.environ, {"NFO_RENAME": "1", "DATA_DIR": tmp}), \
                mock.patch.object(main, "plex_access", lambda: None):
            ctx = main.start_nfo(Store(os.path.join(tmp, "s.db")), None, sorter, api, seasons, LibraryMap(""), sonarr)
        self.assertIs(sorter.nfo, api.nfo)
        self.assertIs(api.mover.nfo, api.nfo)
        self.assertIs(ctx.sorter, sorter, "a file is replaced through its step")
        self.assertIs(seasons.nfo, api.nfo)
        self.assertEqual(api.nfo_api.settings(), {"rename": True})
        self.assertEqual(ctx.roots().movies, [MOVIES, "/queue/Disk2/movies-automated"],
                         "automated folders get .nfo files like any library folder")
        self.assertEqual(ctx.paths.to_disk(f"{MOVIES}/x.mkv"), f"{MOVIES}/x.mkv")
        self.assertEqual([n for n, _ in started], ["nfo", "nfo-watch"])
        self.assertIs(started[1][1]["finder"], sorter.torrent_for)
        writer = targets[0].__self__
        self.assertEqual(writer.created_log, os.path.join(tmp, "nfo-created.jsonl"), "G1's rollback list")
        self.assertEqual((writer.series(f"{TV}/Example Show", ShowDoc()), asked), (None, ["series"]), "Sonarr is asked who a show is")
        here = f"{MOVIES}/Quiet Bay (2015)"
        self.assertEqual(writer.moving([here]), "")
        jobs.append({"src": here, "dest_dir": "/queue/Disk2/movies-automated"})
        self.assertIn("copy", writer.moving([here]), "the relay's jobs")
        jobs.clear()
        moves.append({"src": here, "dest_dir": "/queue/Disk2/movies-automated", "state": "queued"})
        self.assertIn("copy", writer.moving([here]), "the mover's")
        moves.clear()
        api.library_move = types.SimpleNamespace(busy=lambda paths: f"library move of {paths[0]}")
        self.assertIn("library move", writer.moving([here]), "and the library mover's")
        api.library_move = None
        api.organize = types.SimpleNamespace(busy=lambda paths: f"organizer has {paths[0]}")
        self.assertIn("organizer", writer.moving([here]), "and the organizer's")

    def test_the_tags_need_no_nfo_files_and_a_wrong_zone_stops_nothing(self):
        import automatic.__main__ as main
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        store, said = Store(os.path.join(tmp, "s.db")), []
        with mock.patch.dict(os.environ, {"OWNER_TZ": "Asia/Tokyo", "OWNER_ACCOUNT": "7"}), mock.patch.object(main, "log", said.append):
            tags = main.make_tags(store, None, None)
            self.assertEqual((str(tags.clock.zone), tags.owner, tags.folders, said), ("Asia/Tokyo", "7", None, []))
            os.environ.update(OWNER_TZ="Nowhere/Town", OWNER_ACCOUNT="")
            tags = main.make_tags(store, None, None)
            self.assertEqual((str(tags.clock.zone), tags.owner, len(said)), ("UTC", "1", 1))
        ctx = NfoContext(store=store, relay=None, qbit=None, paths=Paths({"/queue/Disk2": tmp}, {tmp: "/data"}), log=print, plex=None,
                         roots=lambda: Roots([MOVIES], [TV]), streaming=lambda: False, clock=lambda: 1_800_000_000.0)
        plex = types.SimpleNamespace(get=lambda path: {"Metadata": []})
        tags = main.make_tags(store, ctx, plex)
        self.assertEqual(tags.folders("plex://show/s1", "/data/TV-Shows/Example Show/e.mkv"), ([f"{TV}/Example Show"], False))
        self.assertEqual((tags.enqueue, tags.read), (ctx.enqueue, ctx.read))


if __name__ == "__main__":
    unittest.main()
