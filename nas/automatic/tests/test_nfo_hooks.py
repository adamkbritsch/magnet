"""Every arrival and move reaches the .nfo queue; the magnet is recorded before the seedbox copy
goes (made-up titles only)."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import automatic.sorter as so
from automatic.api import API
from automatic.mover import Mover
from automatic.nfo import queue
from automatic.nfo.magnets import public_magnet
from automatic.nfo.doc import read_doc
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.watch import NfoHooks, RelayWatch, Sweep, WriterWatch
from automatic.nfo.writer import NfoWriter
from automatic.seasons import LibraryMap, Seasons
from automatic.store import Store
from test_nfo_writer import FakeLibrary, streams
from test_sorter import FakeQB, FakeRelay

H = "a" * 40
MOVIES, TV = "/queue/Disk2/Movies", "/queue/Disk2/TV-Shows"
FILM = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"
MAGNET = f"magnet:?xt=urn:btih:{H}&dn=Quiet.Bay"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.disk = os.path.join(self.tmp, "Disk2")
        for d in ("Movies", "TV-Shows"):
            os.makedirs(os.path.join(self.disk, d))
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.paths = Paths({"/queue/Disk2": self.disk}, {}, LibraryMap(f"{self.disk}/TV-Shows>/tv>/data/tv"))
        self.roots = lambda: Roots([MOVIES], [TV])
        self.hooks = NfoHooks(self.store, self.roots, self.paths, lambda m: None)

    def put(self, relay, data=b"x" * 10):
        p = self.paths.to_host(relay)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return relay

    def rows(self, kind=None):
        rows = self.store._rows("SELECT * FROM nfo_queue ORDER BY id")
        for r in rows:
            import json
            r["body"] = json.loads(r["body"])
        return [r for r in rows if kind is None or r["kind"] == kind]


class Hooks(Base):
    def test_a_hook_that_fails_logs_and_never_breaks_its_caller(self):
        logged = []

        def broken():
            raise RuntimeError("no roots")
        hooks = NfoHooks(self.store, broken, self.paths, logged.append)
        film = self.put(f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv")
        self.assertEqual(hooks.arrived(film, "relay"), 0)
        self.assertEqual(hooks.moved(film, film + ".old", False), 0)
        self.assertEqual(hooks.process(film, "manual"), 0)
        hooks.sorter_done({"hash": "1" * 40}, [{"dest_dir": f"{MOVIES}/Quiet Bay (2015)", "src": film}], False)
        self.assertEqual(len(logged), 4, logged)
        self.assertTrue(all("no roots" in m for m in logged), logged)

    def test_sorter_records_the_magnet_before_deleting_the_torrent(self):
        qb, relay = FakeQB(), FakeRelay({"/queue/Disk2": 900})
        s = so.Sorter(qb, relay, self.store, relay_map={"/queue/Disk2": self.disk}, log=lambda m: None)
        s.nfo = self.hooks
        dest_dir = f"{MOVIES}/Quiet Bay (2015)"
        self.put(f"{dest_dir}/{FILM}")
        relay.states[1] = {"id": 1, "state": "done", "src": "/seedbox/downloads/Movies/Quiet.Bay.2015.mkv",
                           "dest_dir": dest_dir, "dest_name": FILM, "is_dir": False}
        seen_at_delete = []
        qb.delete = lambda hashes: seen_at_delete.append([r["body"]["magnet"] for r in self.rows("arrival")])
        self.store.put("sorter.superseed", {H: {"ended": True}})
        t = {"hash": H, "name": "Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP", "magnet_uri": MAGNET,
             "category": "Movies"}
        s._advance(t, {"name": "Movies", "remove_after": True}, {"status": "copying", "jobs": [1],
                                                                 "dests": [dest_dir]})
        self.assertEqual(seen_at_delete, [[public_magnet(H, t["name"])]])
        (row,) = self.rows("arrival")
        self.assertEqual((row["target"], row["body"]["file"], row["body"]["infohash"], row["body"]["release"],
                          row["body"]["via"], row["body"]["size"]),
                         (dest_dir, f"{dest_dir}/{FILM}", H, t["name"], "sorter", 10))

    E = ["/tv/Example Show/Season 01/Example Show - S01E0%d.mkv" % n for n in (1, 2)]

    def sonarr_api(self, why=("done", "", None)):
        api = API.__new__(API)
        api.store, api.match, api.seasons, api.nfo = self.store, None, None, self.hooks

        class Sonarr:
            def command(self, cid):
                return {"status": "completed"}
        api.sonarr = Sonarr()
        api.store.put("copy.override", {})
        self.store._exec("INSERT INTO transfers (hash, name, command_id, status, message, created, updated) "
                         "VALUES (?,?,?,?,?,?,?)", (H, "Example.Show.S01", 7, "running", "", 1.0, 1.0))
        api._grabs_by_hash = lambda: {}
        api._imported = lambda h, created: [{"episodeId": 1, "seriesId": 9, "data": {"importedPath": self.E[0]}},
                                            {"episodeId": 2, "seriesId": 9, "data": {"importedPath": self.E[1]}}]
        api._why_not_imported = lambda h, eps: why
        return api

    def sonarr_rows(self):
        return [(r["target"], r["body"]["file"], r["body"]["infohash"], r["body"]["via"]) for r in self.rows("arrival")]

    def test_sonarr_import_queues_each_imported_file(self):
        self.sonarr_api().check_transfers()
        self.assertEqual(self.sonarr_rows(),
                         [(f"{TV}/Example Show", f"{TV}/Example Show/Season 01/Example Show - S01E0{n}.mkv", H, "sonarr")
                          for n in (1, 2)])

    def test_a_partly_imported_pack_queues_what_arrived(self):
        self.sonarr_api(("failed", "S01E03 is missing", time.time() + 3600)).check_transfers()
        self.assertEqual(len(self.sonarr_rows()), 2, "the episodes on the NAS keep their magnet")

    def test_direct_and_by_hand_imports_are_queued_too(self):
        api = self.sonarr_api()
        api.store.put("copy.override", {H: {"command": 7, "series": 9, "why": "a lower score"}})
        api._override_landed = lambda ov, created: {1: self.E[0]}
        api.check_transfers()
        self.assertEqual([r[1] for r in self.sonarr_rows()], [f"{TV}/Example Show/Season 01/Example Show - S01E01.mkv"])
        self.store._exec("UPDATE transfers SET status='running'", ())

        class Match:
            def hashes(self, grabs):
                return {H: {"series": 9, "episodeId": 2}}

            def arrived(self, order, created):
                return {"path": Hooks.E[1]}
        api.match = Match()
        api.check_transfers()
        self.assertEqual([r[1] for r in self.sonarr_rows()][1:],
                         [f"{TV}/Example Show/Season 01/Example Show - S01E02.mkv"])

    def test_mover_done_queues_a_move_and_a_failed_move_queues_nothing(self):
        m = Mover([self.disk], self.store, log=lambda m: None, floor=0)
        m.nfo = self.hooks
        src = self.paths.to_host(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        job = {"id": "j1", "src": src, "dest_dir": self.paths.to_host(f"{MOVIES}/Quiet Bay (2015)/Extras"),
               "dest_name": FILM, "is_dir": False, "state": "running"}
        m._finish(dict(job), "failed", error="no room")
        self.assertEqual(self.rows(), [])
        m._finish(dict(job), "done")
        (row,) = self.rows("moved")
        self.assertEqual((row["target"], row["body"]["src"], row["body"]["dest"], row["body"]["is_dir"]),
                         (f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay (2015)/{FILM}",
                          f"{MOVIES}/Quiet Bay (2015)/Extras/{FILM}", False))
        folder = dict(job, id="j3", is_dir=True, src=self.paths.to_host(f"{MOVIES}/Quiet Bay (2015)"),
                      dest_dir=self.paths.to_host(MOVIES), dest_name="Quiet Bay (2016)")
        m._finish(folder, "done")
        row = self.rows("moved")[-1]
        self.assertEqual((row["target"], row["body"]["dest"], row["body"]["is_dir"]),
                         (f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay (2016)", True))
        copy = dict(job, id="j2", keep=True, dest_dir=self.paths.to_host(f"{MOVIES}/Other Film (2011)"))
        self.put(f"{MOVIES}/Other Film (2011)/{FILM}")
        m._finish(copy, "done")
        (row,) = self.rows("arrival")
        self.assertEqual((row["target"], row["body"]["via"]), (f"{MOVIES}/Other Film (2011)", "mover"))

    def test_season_tidy_queues_one_move_per_file(self):
        class Sonarr:
            def call(self, *a, **k):
                return {"id": 1}
        show = self.paths.to_host(f"{TV}/Example Show")
        seasons = Seasons(Sonarr(), None, LibraryMap(f"{self.disk}/TV-Shows>/tv>/data/tv"), self.store,
                          log=lambda m: None, data_dir=self.tmp)
        seasons.nfo = self.hooks
        moves = [[f"{show}/Example Show - S01E0{n}.mkv", f"{show}/Season 01/Example Show - S01E0{n}.mkv"]
                 for n in (1, 2)]
        seasons._after_move({"show": show, "done": moves, "path": moves[0][0], "title": "Example Show",
                             "series": 9})
        rows = self.rows("moved")
        self.assertEqual([(r["target"], r["body"]["src"], r["body"]["dest"]) for r in rows],
                         [(f"{TV}/Example Show", f"{TV}/Example Show/Example Show - S01E0{n}.mkv",
                           f"{TV}/Example Show/Season 01/Example Show - S01E0{n}.mkv") for n in (1, 2)])

    def test_the_same_move_of_another_file_is_a_row_of_its_own(self):
        """A file replaced under its name takes the way the first one took. Noted twice, a move stays one row."""
        src, dest = f"{TV}/Example Show/Season 01/e1.mkv", f"{TV}/Example Show/Season 1/e1.mkv"

        def noted():
            self.hooks.season_moved([(self.paths.to_host(src), self.paths.to_host(dest))])
            return len(self.rows("moved"))
        self.put(dest)
        self.assertEqual((noted(), noted()), (1, 1))
        self.put(dest, b"another copy")
        self.assertEqual((noted(), noted()), (2, 2))
        at = os.stat(self.paths.to_host(dest))
        os.utime(self.paths.to_host(dest), (at.st_atime, at.st_mtime + 60))
        self.assertEqual((noted(), noted()), (3, 3), "as big as the one before, but another")
        os.remove(self.paths.to_host(dest))
        self.assertEqual((noted(), noted()), (4, 4), "it went on before the note came: told all the same")

    def test_hooks_are_inert_without_nfo(self):
        self.assertIsNone(so.Sorter(FakeQB(), FakeRelay({}), self.store, log=lambda m: None).nfo)
        self.assertIsNone(Mover([self.disk], self.store, log=lambda m: None).nfo)
        self.assertIsNone(Seasons(None, None, LibraryMap(""), self.store, log=lambda m: None,
                                  data_dir=self.tmp).nfo)
        m = Mover([self.disk], self.store, log=lambda m: None, floor=0)
        m._finish({"id": "j", "src": "/x", "dest_dir": self.disk, "dest_name": "x", "is_dir": False,
                   "state": "running"}, "done")
        self.assertEqual(self.rows(), [])


class FolderNotes(Base):
    """A note for a moved folder that doesn't say so (Magnet's MCP move tool sends is_dir false): the
    destination on disk is a folder, so it is a folder move, and the rows still to do follow it."""

    def test_the_same_move_made_again_is_a_new_row(self):
        a, b = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay (2016)"
        for src, dest, is_dir in ((a, b, True), (f"{a}/{FILM}", f"{a}/Extras/{FILM}", False)):
            before = len(self.rows("moved"))
            for n in range(1, 6):               # there, back, there, back, there
                first, again = (self.hooks.moved(src, dest, is_dir) for _ in "ab")     # noted by the mover, and by whoever asked for it
                self.assertEqual((first, again, len(self.rows("moved")) - before), (1, 0, n))
                self.assertEqual((self.rows("moved")[-1]["body"]["src"], self.rows("moved")[-1]["body"]["dest"]), (src, dest))
                src, dest = dest, src

    def test_a_show_folder_moved_with_a_note_that_says_file_is_a_folder_move(self):
        auto = "/queue/Disk2/tv-automated"
        os.makedirs(os.path.join(self.disk, "tv-automated"))
        roots = lambda: Roots([MOVIES], [TV, auto])
        hooks = NfoHooks(self.store, roots, self.paths, lambda m: None)
        src, dest = f"{TV}/Example Show (2020)", f"{auto}/Example Show (2020)"
        ep = "Season 1/Example Show (2020) - S01E01.mkv"
        self.put(f"{src}/{ep}")
        hooks.arrived(f"{src}/{ep}", via="sweep")
        shutil.move(self.paths.to_host(src), self.paths.to_host(dest))
        self.assertEqual(hooks.moved(src, dest, False), 1)
        moved = self.rows("moved")
        self.assertEqual([(r["target"], r["body"]["is_dir"]) for r in moved], [(src, True)])
        NfoWriter(self.store, roots, FakeLibrary({}), None, lambda m: None, paths=self.paths).tick()
        self.assertEqual({r["target"] for r in self.rows() if r["state"] in ("queued", "waiting")}, {dest})

    def test_a_file_moved_with_a_note_that_says_file_stays_a_file_move(self):
        a = f"{MOVIES}/Quiet Bay (2015)"
        self.put(f"{a}/{FILM}")
        self.put(f"{a}/Old/{FILM}")
        os.remove(self.paths.to_host(f"{a}/Old/{FILM}"))
        self.hooks.moved(f"{a}/Old/{FILM}", f"{a}/{FILM}", False)
        self.assertEqual([r["body"]["is_dir"] for r in self.rows("moved")], [False])


class FakeJobsRelay:
    def __init__(self):
        self.recent = []

    def call(self, method, path, params=None, body=None):
        assert (method, path) == ("GET", "v1/jobs")
        return {"active": [], "recent": list(self.recent)}


class Watch(Base):
    def test_relay_watch_queues_finished_jobs_once_and_resolves_the_hash(self):
        relay = FakeJobsRelay()
        pack = f"{TV}/Example Show/Season 01"
        for n in (1, 2):
            self.put(f"{pack}/Example Show - S01E0{n}.mkv")
        self.put(f"{pack}/notes.txt")
        self.put(f"{TV}/Other Show/Season 01/Other Show - S01E01.mkv")      # half-copied by a failed job
        relay.recent = [{"id": 5, "state": "done", "src": "/seedbox/downloads/TV/Example.Show.S01",
                         "dest_dir": f"{TV}/Example Show", "dest_name": "Season 01", "is_dir": True},
                        {"id": 6, "state": "failed", "src": "/seedbox/downloads/TV/x", "dest_dir": TV,
                         "dest_name": "Other Show", "is_dir": True},
                        {"id": 7, "state": "done", "src": "/queue/Disk2/Inbox/y.mkv", "dest_dir": "/queue/Disk2/Inbox2",
                         "dest_name": "y.mkv", "is_dir": False}]
        finder = lambda src: {"hash": H, "magnet_uri": MAGNET, "name": "Example.Show.S01"} \
            if src == "/seedbox/downloads/TV/Example.Show.S01" else None
        w = RelayWatch(self.store, relay, self.roots, finder, lambda m: None, hooks=self.hooks)
        w.tick()
        w.tick()
        rows = self.rows("arrival")
        self.assertEqual([(r["body"]["file"].rsplit("/", 1)[1], r["body"]["infohash"], r["body"]["via"])
                          for r in rows], [(f"Example Show - S01E0{n}.mkv", H, "relay") for n in (1, 2)])
        self.assertEqual(self.store.get("nfo.relay_seen"), [5, 6, 7])

    def test_one_arrival_seen_three_ways_lands_once(self):
        dest_dir = f"{MOVIES}/Quiet Bay (2015)"
        self.put(f"{dest_dir}/{FILM}")
        self.hooks.arrived(f"{dest_dir}/{FILM}", via="mac")                    # the Mac's note first
        t = {"hash": H, "name": "Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP", "magnet_uri": MAGNET}
        job = {"id": 1, "state": "done", "src": "/seedbox/downloads/Movies/q.mkv", "dest_dir": dest_dir,
               "dest_name": FILM, "is_dir": False}
        self.hooks.sorter_done(t, [job], False)
        relay = FakeJobsRelay()
        relay.recent = [job]
        RelayWatch(self.store, relay, self.roots, lambda src: t, lambda m: None, hooks=self.hooks).tick()
        self.assertEqual(len(self.rows()), 1)
        lib = FakeLibrary({FILM: streams()})
        NfoWriter(self.store, self.roots, lib, None, lambda m: None, paths=self.paths).tick()
        doc = read_doc(os.path.join(self.paths.to_host(dest_dir), "movie.nfo"))
        self.assertEqual((len(doc.versions), [ln.infohash for ln in doc.links], doc.links[0].uri),
                         (1, [H], public_magnet(H, t["name"])))

    def test_a_magnet_that_comes_after_the_file_was_written_is_still_added(self):
        dest_dir = f"{MOVIES}/Quiet Bay (2015)"
        self.put(f"{dest_dir}/{FILM}")
        self.hooks.arrived(f"{dest_dir}/{FILM}", via="mac")
        lib = FakeLibrary({FILM: streams()})
        w = NfoWriter(self.store, self.roots, lib, None, lambda m: None, paths=self.paths)
        w.tick()
        self.hooks.sorter_done({"hash": H, "name": "Quiet.Bay.2015-GRP", "magnet_uri": MAGNET},
                               [{"id": 1, "state": "done", "src": "/seedbox/x", "dest_dir": dest_dir,
                                 "dest_name": FILM, "is_dir": False}], False)
        w.tick()
        doc = read_doc(os.path.join(self.paths.to_host(dest_dir), "movie.nfo"))
        self.assertEqual(([ln.infohash for ln in doc.links], len(self.rows())), ([H], 1))

    def test_apple_double_files_are_never_videos(self):
        # A Mac leaves "._" metadata twins on SMB shares under the video's own name (12-22: 412 on
        # the NAS). They are never a film's version or a show's episode.
        a, show = f"{MOVIES}/Quiet Bay (2015)", f"{TV}/Example Show (2016)"
        ep = "Example Show (2016) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"
        for p in (f"{a}/{FILM}", f"{show}/Season 1/{ep}"):
            self.put(p)
            self.put(p.rsplit("/", 1)[0] + "/._" + p.rsplit("/", 1)[1], data=b"\0" * 4)
        self.assertEqual([v[0].rsplit("/", 1)[-1] for v in self.hooks.videos(a)], [FILM])
        self.assertEqual([v[0].rsplit("/", 1)[-1] for v in self.hooks.videos(show)], [ep])
        self.assertEqual(self.hooks.videos(f"{a}/._{FILM}"), [])
        lib = FakeLibrary({FILM: streams(), ep: streams()})
        w = NfoWriter(self.store, self.roots, lib, None, lambda m: None, paths=self.paths)
        self.hooks.arrived(f"{a}/{FILM}", via="mac")
        self.hooks.arrived(f"{show}/Season 1/{ep}", via="mac")
        w.tick()
        before = len(self.rows())
        Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
        self.assertEqual([r["body"].get("path", "") for r in self.rows()[before:] if r["kind"] == "process"], [])
        self.store.nfo_enqueue(*queue.process(show, f"{show}/Season 1/._{ep}", "sweep", size=4, mtime=1))
        w.tick()                                # a row queued before this fix: the twin never takes the entry
        doc = read_doc(os.path.join(self.paths.to_host(show), "tvshow.nfo"))
        self.assertEqual([e.file for s in doc.seasons for e in s.episodes] + [e.file for e in doc.extras],
                         [f"Season 1/{ep}"])

    def sweep_library(self):
        lib = FakeLibrary({FILM: streams(), "Quiet Bay (2015) [2160p WEB-DL HEVC DDP 5.1].mkv": streams(res="4k")})
        a = f"{MOVIES}/Quiet Bay (2015)"
        self.put(f"{a}/{FILM}")
        self.put(f"{a}/Quiet Bay (2015) [2160p WEB-DL HEVC DDP 5.1].mkv")
        self.hooks.arrived(f"{a}/{FILM}", via="mac")
        self.hooks.arrived(f"{a}/Quiet Bay (2015) [2160p WEB-DL HEVC DDP 5.1].mkv", via="mac")
        NfoWriter(self.store, self.roots, lib, None, lambda m: None, paths=self.paths).tick()
        return a

    def test_sweep_finds_strays_gone_files_hand_edits_and_mismatches(self):
        a = self.sweep_library()
        host = self.paths.to_host(a)
        os.remove(os.path.join(host, FILM))                                         # gone
        self.put(f"{a}/Quiet Bay (2015) [720p WEB-DL x264 AAC 2.0].mkv")            # a stray
        os.rename(os.path.join(host, "Quiet Bay (2015) [2160p WEB-DL HEVC DDP 5.1].mkv"),
                  os.path.join(host, "Quiet Bay (2015) [1080p WEB-DL HEVC DDP 5.1].mkv"))   # renamed by hand
        nfo = os.path.join(host, "movie.nfo")
        with open(nfo, "ab") as f:
            f.write(b"\n")                                                          # a hand edit
        os.utime(nfo, (time.time() + 5, time.time() + 5))
        self.put(f"{MOVIES}/Loose Film (2001).mkv")                                 # loose: W2's sweep, not this
        before = len(self.rows())
        Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
        new = self.rows()[before:]
        got = sorted((r["kind"], r["body"].get("path", "").rsplit("/", 1)[-1]) for r in new)
        self.assertEqual(got, sorted([("process", "Quiet Bay (2015) [720p WEB-DL x264 AAC 2.0].mkv"),
                                      ("process", "Quiet Bay (2015) [1080p WEB-DL HEVC DDP 5.1].mkv"),
                                      ("removed", FILM),
                                      ("removed", "Quiet Bay (2015) [2160p WEB-DL HEVC DDP 5.1].mkv"),
                                      ("reread", "movie.nfo")]))
        self.assertTrue(all(r["body"].get("reason", "sweep") == "sweep" for r in new if r["kind"] == "process"))
        self.assertEqual(os.listdir(host).count("movie.nfo"), 1)

    def test_sweep_follows_a_rename_made_behind_its_back(self):
        a = f"{MOVIES}/Quiet Bay (2015)"
        uhd = "Quiet Bay (2015) [2160p WEB-DL HEVC DDP 5.1].mkv"
        self.put(f"{a}/{FILM}", b"x" * 11)
        self.put(f"{a}/{uhd}", b"x" * 12)
        for f in (FILM, uhd):
            self.hooks.arrived(f"{a}/{f}", via="mac")
        lib = FakeLibrary({FILM: streams(), uhd: streams(res="4k")})
        NfoWriter(self.store, self.roots, lib, None, lambda m: None, paths=self.paths).tick()
        host = self.paths.to_host(a)
        renamed = "Quiet Bay (2015) [1080p BluRay x264 DTS-HD MA 5.1]-GRP.mkv"     # an old renamer's work
        os.rename(os.path.join(host, FILM), os.path.join(host, renamed))
        before = len(self.rows())
        Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
        new = self.rows()[before:]
        self.assertEqual([(r["kind"], r["body"].get("src"), r["body"].get("dest")) for r in new],
                         [("moved", f"{a}/{FILM}", f"{a}/{renamed}")])
        NfoWriter(self.store, self.roots, lib, None, lambda m: None, paths=self.paths).tick()
        doc = read_doc(os.path.join(host, "movie.nfo"))
        self.assertEqual(sorted(v.file for v in doc.versions), sorted([renamed, uhd]))

    def test_sweep_walks_film_folders_inside_collection_folders(self):
        self.put(f"{MOVIES}/Bay Collection/Quiet Bay (2015)/{FILM}")
        self.put(f"{MOVIES}/Bay Collection/Quiet Bay (2015)/Featurettes/Making Of.mkv")
        self.put(f"{MOVIES}/Bay Collection/Sky-Hook (2011).mkv")
        Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
        self.assertEqual(sorted((r["target"], r["body"]["path"].rsplit("/", 1)[1]) for r in self.rows()),
                         [(f"{MOVIES}/Bay Collection", "Sky-Hook (2011).mkv"),
                          (f"{MOVIES}/Bay Collection/Quiet Bay (2015)", FILM)])

    def test_sweep_reports_a_name_that_disagrees_with_its_entry(self):
        a = self.sweep_library()
        host = self.paths.to_host(a)
        nfo = os.path.join(host, "movie.nfo")
        with open(nfo, encoding="utf-8") as f:
            text = f.read().replace('resolution="1080p"', 'resolution="720p"', 1)
        with open(nfo, "w", encoding="utf-8") as f:
            f.write(text)
        Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
        self.assertIn("nfo_mismatch", [e["kind"] for e in self.store.events()])
        self.assertTrue(os.path.exists(os.path.join(host, FILM)))

    def test_sweep_waits_while_someone_streams(self):
        self.put(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        playing, now = [True], [1_800_000_000.0]
        sweep = Sweep(self.store, self.roots, lambda: playing[0], lambda m: None, paths=self.paths,
                      clock=lambda: now[0])
        sweep.tick()
        self.assertEqual(self.rows(), [])
        playing[0] = False
        sweep.tick()
        self.assertEqual([r["kind"] for r in self.rows()], ["process"])
        self.put(f"{MOVIES}/Other Film (2011)/Other Film (2011) [1080p WEB-DL x264 AAC 2.0].mkv")
        now[0] += 6 * 3600 - 60
        sweep.tick()                                    # not due again for six hours
        self.assertEqual(len(self.rows()), 1)
        now[0] += 60
        sweep.tick()
        self.assertEqual(len(self.rows()), 2)

    def test_watch_run_runs_both_and_one_failing_part_stops_neither(self):
        import threading
        from types import SimpleNamespace
        from automatic.nfo.watch import watch_run

        class Down:
            def call(self, *a, **k):
                raise OSError("relay down")
        self.put(f"{MOVIES}/Quiet Bay (2015)/{FILM}")
        logged, stop = [], threading.Event()
        stop.set()                                      # one pass, then return
        ctx = SimpleNamespace(store=self.store, relay=Down(), roots=self.roots, paths=self.paths,
                              log=logged.append, streaming=lambda: False, clock=time.time)
        folder = os.path.join(self.tmp, "nfo-archive")
        watch_run(ctx, finder=lambda src: None, stop=stop, archive_dir=folder)
        self.assertEqual([r["kind"] for r in self.rows()], ["process"], "the sweep still ran")
        self.assertTrue(any("relay" in m for m in logged))
        with mock.patch("automatic.nfo.watch.Archive") as made:
            watch_run(ctx, finder=lambda src: None, stop=stop, archive_dir=folder)
        self.assertEqual((made.call_args.args[3], made.return_value.tick.call_count), (folder, 1))



class SweepIndex(Base):
    def test_the_sweep_drops_index_rows_for_folders_that_are_gone(self):
        gone, kept = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Sky-Hook (2011)"
        self.put(f"{kept}/Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv")
        for t in (gone, kept):
            self.store.nfo_index(t, "movie", None, "", 1, 1)
            self.store.nfo_links_set(t, [{"link_id": "L1", "kind": "movie", "infohash": "1" * 40}])
        Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
        self.assertEqual([i["path"] for i in self.store.nfo_items()], [kept])
        self.assertEqual({r["target"] for r in self.store.nfo_links()}, {kept})

    def test_many_folders_gone_at_once_change_nothing_and_are_reported(self):
        """A drive that died, with an empty one in its place, is not a clean-out."""
        names = [f"{MOVIES}/Example Film {i} (2001)" for i in range(6)] + [f"{TV}/Example Show {i}" for i in range(5)]
        for t in names:
            self.store.nfo_index(t, "movie", None, "", 1, 1)
        os.makedirs(self.paths.to_host(TV), exist_ok=True)
        os.makedirs(self.paths.to_host(MOVIES), exist_ok=True)

        def sweep():
            self.store.put("nfo.sweep_at", 0)
            Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
            return self.store.get("attention.posted") or {}
        posted = sweep()
        self.assertEqual(len(self.store.nfo_items()), 11)
        self.assertEqual(list(posted), ["nfo-folders-gone"])
        self.assertIn("11", posted["nfo-folders-gone"]["title"])
        at = posted["nfo-folders-gone"]["at"]
        self.assertEqual(sweep()["nfo-folders-gone"]["at"], at, "the same news is posted once")
        self.put(f"{names[0]}/Example Film 0 (2001).mkv")
        self.assertEqual(sweep(), {})
        self.assertEqual([i["path"] for i in self.store.nfo_items()], [names[0]], "ten or fewer are taken as gone")

    def test_many_that_stay_gone_for_a_week_with_their_drive_there_leave_the_index(self):
        films = [f"{MOVIES}/Example Film {i} (2001)" for i in range(12)]
        shows = [f"{TV}/Example Show {i}" for i in range(3)]
        for t in films + shows:
            self.store.nfo_index(t, "movie", None, "", 1, 1)
        self.put(f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015).mkv")
        os.makedirs(self.paths.to_host(TV), exist_ok=True)      # nothing at all in it: it may be a drive that died
        now, day = 1_800_000_000, 86400

        def sweep(at):
            self.store.put("nfo.sweep_at", 0)
            Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths, clock=lambda: at).tick()
            return {i["path"] for i in self.store.nfo_items()}
        self.assertEqual(sweep(now), set(films + shows))
        self.put(f"{films[0]}/Example Film 0 (2001).mkv")       # it was away for a while
        sweep(now + day)
        shutil.rmtree(self.paths.to_host(films[0]))
        sweep(now + 2 * day)
        self.assertEqual(sweep(now + 7 * day - 1), set(films + shows))
        self.assertIn("nfo-folders-gone", self.store.get("attention.posted"))
        self.assertEqual(sweep(now + 7 * day), {films[0], *shows}, "the one that was back starts its week again")
        self.assertEqual(sweep(now + 7 * day + 1), set(), "ten or fewer are taken as gone")
        self.assertEqual(self.store.get("attention.posted") or {}, {})

    def test_a_drive_that_died_keeps_its_index_however_long(self):
        films = [f"{MOVIES}/Example Film {i} (2001)" for i in range(12)]
        for t in films:
            self.store.nfo_index(t, "movie", None, "", 1, 1)
        os.makedirs(self.paths.to_host(MOVIES), exist_ok=True)
        for at in (1_800_000_000, 1_800_000_000 + 30 * 86400, 1_800_000_000 + 60 * 86400):
            self.store.put("nfo.sweep_at", 0)
            Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths, clock=lambda: at).tick()
        self.assertEqual(len(self.store.nfo_items()), 12)

    def test_the_sweep_keeps_the_index_when_the_volume_is_missing(self):
        self.store.nfo_index(f"{MOVIES}/Quiet Bay (2015)", "movie", None, "", 1, 1)
        shutil.rmtree(self.disk)
        Sweep(self.store, self.roots, lambda: False, lambda m: None, paths=self.paths).tick()
        self.assertEqual(len(self.store.nfo_items()), 1, "an unmounted volume is not a deleted library")


class WriterAlive(Base):
    """A writer that finishes no tick for 30 minutes is reported by the watch thread."""
    def look(self, watch, now):
        self.now = now
        watch.tick()
        return (self.store.get("attention.posted") or {}).get("nfo-writer-stuck")

    def test_a_writer_that_finishes_no_tick_for_30_minutes_is_reported_until_it_does(self):
        self.now = 1_800_000_000.0
        t0 = self.now
        w = NfoWriter(self.store, self.roots, FakeLibrary({}), None, lambda m: None, clock=lambda: self.now, paths=self.paths)
        w.round()
        watch = WriterWatch(self.store, clock=lambda: self.now)
        self.assertIsNone(self.look(watch, t0 + 29 * 60))
        item = self.look(watch, t0 + 31 * 60)
        self.assertIn("30 minutes", item["title"] + item["detail"])
        self.assertEqual(self.look(watch, t0 + 50 * 60)["at"], item["at"], "the same news is posted once")
        w.round()
        self.assertIsNone(self.look(watch, t0 + 51 * 60))

    def test_a_round_that_fails_is_not_a_finished_one(self):
        self.now = 1_800_000_000.0
        w = NfoWriter(self.store, self.roots, FakeLibrary({}), None, lambda m: None, clock=lambda: self.now, paths=self.paths)
        w.tick = lambda: 1 / 0
        watch = WriterWatch(self.store, clock=lambda: self.now)
        self.now += 31 * 60
        w.round()
        self.assertIsNotNone(self.look(watch, self.now))

    def test_a_service_that_was_off_gets_its_30_minutes_first(self):
        self.store.put("nfo.writer_at", 1_000.0)
        self.now = 1_800_000_000.0
        watch = WriterWatch(self.store, clock=lambda: self.now)
        self.assertIsNone(self.look(watch, self.now + 60))


class Attention(Base):
    def test_attention_posts_from_many_threads_are_all_kept(self):
        import threading
        from automatic.nfo.writer import attention_post

        def post(n):
            for i in range(40):
                attention_post(self.store, f"k-{n}-{i}", "t", "d")
        threads = [threading.Thread(target=post, args=(n,)) for n in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.store.get("attention.posted")), 240)

if __name__ == "__main__":
    unittest.main()
