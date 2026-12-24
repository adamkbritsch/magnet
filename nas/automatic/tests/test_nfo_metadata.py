"""W4 Task 10: the metadata check in qB's magnet-check category (N4: a hash already in qB is read in place,
never added and never removed)."""
import json
import os
import shutil
import tempfile
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest import mock

import fakes
from automatic.nfo import check
from automatic.nfo.check import AT_ONCE, METACHECK_KEY, QB_BUSY, TEXT_TIMEOUT_S, MetadataChecker
from automatic.nfo.constants import CHECK_CATEGORY, METADATA_TIMEOUT_S
from automatic.qbit import QBit
from automatic.store import Store
from automatic.torrents import Torrents


class _Handler(fakes._QBHandler):
    """The shared fake, plus `torrents/info?filter=...` (every torrent; the checker reads the states), qB's
    default save path, and the save path an add asks for."""
    def _go(self, method):
        path, _, query = self.path.partition("?")
        if path == "/api/v2/app/defaultSavePath" and "QBT_SID_6885=sess" in (self.headers.get("Cookie") or ""):
            self.server.owner.calls.append((method, path, []))
            return self._send(200, b"/downloads")
        if path == "/api/v2/torrents/add":
            got = super()._go(method)
            q = self.server.owner
            fields = {f["name"]: f["data"].decode() for f in q.calls[-1][2] if f["filename"] is None}
            for u in fields.get("urls", "").splitlines():
                t = q.torrents[fakes.magnet_hash(u)]
                t["save_path"] = fields.get("savepath", "/downloads")
                t["downloaded"] = 0
            return got
        if (path == "/api/v2/torrents/info" and "filter" in dict(urllib.parse.parse_qsl(query))
                and "QBT_SID_6885=sess" in (self.headers.get("Cookie") or "")):
            q = self.server.owner
            q.calls.append((method, path, []))
            return self._send(200, json.dumps([dict(t, files=None) for t in q.torrents.values()]).encode(),
                              "application/json")
        return super()._go(method)


class QB(fakes.FakeQBit):
    def __init__(self):
        self.torrents, self.calls, self.logins, self.free = {}, [], 0, 500 * 1024 ** 3
        fakes._Server.__init__(self, _Handler)


def form(call):
    return {f["name"]: f["data"].decode() for f in call[2] if f["filename"] is None}


def h(n):
    return "%040x" % (0xabc000 + n)


def magnet(n):
    return "magnet:?xt=urn:btih:" + h(n)


class MetadataCheckTest(unittest.TestCase):
    def setUp(self):
        self.qb = QB()
        self.tmp = tempfile.mkdtemp()
        with open(os.path.join(self.tmp, "secrets.json"), "w") as f:
            json.dump({"qb_username": "admin", "qb_password": QB.PASSWORD}, f)
        self.store = Store(os.path.join(self.tmp, "c.db"))
        self.addCleanup(self.store.close)
        self.qbit = QBit(self.qb.url, os.path.join(self.tmp, "secrets.json"))
        self.now = [1_000_000.0]
        self.texts, self.reads = {}, []
        self.checker = self.make()

    def tearDown(self):
        self.qb.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self):
        clock = lambda: self.now[0]
        return MetadataChecker(Torrents(self.qbit, log=lambda *a: None, clock=clock), self.qbit, self.store, clock=clock,
                               read=self.read)

    def read(self, rel):
        """The relay's read of a seedbox file, by its path under qB's default save path."""
        self.reads.append(rel)
        if rel not in self.texts:
            raise OSError("404 " + rel)
        return self.texts[rel]

    def prios(self):
        return [form(c) for c in self.qb.actions("/api/v2/torrents/filePrio")]

    def adds(self):
        return [form(c) for c in self.qb.actions("/api/v2/torrents/add")]

    def deletes(self):
        return [form(c) for c in self.qb.actions("/api/v2/torrents/delete")]

    def test_metadata_check_never_deletes_existing_torrent(self):
        self.qb.torrents[h(1)] = {"hash": h(1), "name": "Example.Film.2017", "category": "Movies", "state": "uploading",
                                  "progress": 1.0, "added_on": 1, "downloaded": 1000,
                                  "files": [{"name": "Example.Film.2017/Example.Film.2017.mkv", "size": 1000}]}
        self.checker.queue(h(1), magnet(1), [], 1050)
        self.assertEqual(self.checker.tick(), [{"infohash": h(1), "verdict": "ok", "name": "Example.Film.2017",
                                                "files": [["Example.Film.2017/Example.Film.2017.mkv", 1000]]}])
        self.assertEqual((self.adds(), self.deletes()), ([], []))
        self.assertIn(h(1), self.qb.torrents)

    def test_check_adds_started_in_magnet_check_with_stop_condition(self):
        self.checker.queue(h(2), magnet(2), ["S01E01"], None)
        self.assertEqual(self.checker.tick(), [])
        [fields] = self.adds()
        self.assertEqual((fields["category"], fields["stopCondition"], fields["urls"]),
                         (CHECK_CATEGORY, "MetadataReceived", magnet(2)))
        self.assertNotIn("paused", fields)
        self.assertNotIn("stopped", fields)
        self.qb.torrents[h(2)]["downloaded"] = 0
        self.qb.finish_metadata(h(2), [("Example.Show.S01E01.mkv", 900)])
        self.assertEqual(self.checker.tick(), [{"infohash": h(2), "verdict": "ok", "files": [["Example.Show.S01E01.mkv", 900]]}])
        [gone] = self.deletes()
        self.assertEqual((gone["hashes"], gone["deleteFiles"]), (h(2), "false"))

    def test_metadata_results_carry_the_file_list(self):
        self.checker.queue(h(6), magnet(6), ["S01"], None)
        self.checker.tick()
        self.qb.torrents[h(6)]["downloaded"] = 0
        names = [("Example.Show.S01/Example.Show.S01E01.mkv", 900), ("Example.Show.S01/Example.Show.S01E02.mkv", 901)]
        self.qb.finish_metadata(h(6), names)
        self.assertEqual(self.checker.tick(), [{"infohash": h(6), "verdict": "ok", "files": [list(n) for n in names]}])

    def test_the_full_name_from_metadata_comes_back_with_the_result(self):
        self.checker.queue(h(9), magnet(9), ["S01"], None)
        self.checker.tick()
        self.qb.torrents[h(9)]["downloaded"] = 0
        full = "Example.Show.S01.2160p.WEB-DL.DDP5.1.Atmos.HDR.H.265-GRP"
        self.qb.finish_metadata(h(9), [(full + "/Example.Show.S01E01.mkv", 900)], name=full)
        [done] = self.checker.tick()
        self.assertEqual(done["name"], full)

    def two_finished(self):
        for n in (1, 2):
            self.checker.queue(h(n), magnet(n), [], None)
        self.checker.tick()
        for n in (1, 2):
            self.qb.torrents[h(n)]["downloaded"] = 0
            self.qb.finish_metadata(h(n), [(f"Example.Film.{n}.mkv", 900)])
        log = []
        return SimpleNamespace(store=self.store, log=log.append, logged=log, enqueue=lambda row: None)

    def look(self, ctx, fails):
        """One look at the checks, saving the ones of these hashes failing."""
        def save(ctx, infohash, now):
            tried.append(infohash)
            if infohash in fails:
                raise OSError("the database is locked")
        tried = []
        with mock.patch.object(check.detail, "files_known", save):
            check._metadata(ctx, self.checker, check.now_of(SimpleNamespace(clock=lambda: self.now[0])))
        return tried

    def test_a_result_that_fails_to_save_is_tried_again_and_costs_no_other(self):
        ctx = self.two_finished()
        self.assertEqual(sorted(self.look(ctx, {h(1), h(2)})), [h(1), h(2)])
        self.assertEqual(sorted(self.look(ctx, ())), [h(1), h(2)])
        self.assertEqual(self.look(ctx, ()), [], "saved: off the list")
        self.assertEqual(check.link_files(self.store, h(2))["files"], [["Example.Film.2.mkv", 900]])

    def test_a_result_that_never_saves_is_set_aside(self):
        ctx = self.two_finished()
        self.assertEqual(sorted(self.look(ctx, {h(1)})), [h(1), h(2)])
        self.assertEqual(self.look(ctx, {h(1)}), [h(1)])
        self.assertEqual(self.look(ctx, {h(1)}), [])
        self.assertIn("set aside", ctx.logged[-1])

    def test_a_result_saved_halfway_still_says_it_holds_our_file(self):
        """Its file list was stored before the failure: the second try must not take that for old news."""
        ctx, rows = self.two_finished(), []
        ctx.enqueue = rows.append
        self.store.nfo_links_set("/queue/Vol/Movies/Example Film (2017)",
                                 [{"link_id": "L1", "kind": "movie", "covers": "", "infohash": h(1), "uri": magnet(1), "name": "a",
                                   "status": "alive"}])
        with mock.patch.object(check, "_our_files", return_value=(True, True)):
            self.look(ctx, {h(1)})
            self.assertEqual(rows, [])
            self.look(ctx, ())
        self.assertEqual(len(rows), 1)

    def test_timeout_gives_dead_and_removes_check_torrent(self):
        self.checker.queue(h(3), magnet(3), [], 1000)
        self.checker.tick()
        self.qb.torrents[h(3)]["downloaded"] = 0
        self.now[0] += METADATA_TIMEOUT_S - 1
        self.assertEqual(self.checker.tick(), [])
        self.now[0] += 1
        self.assertEqual(self.checker.tick(), [{"infohash": h(3), "verdict": "dead"}])
        self.assertEqual([(d["hashes"], d["deleteFiles"]) for d in self.deletes()], [(h(3), "false")])
        self.assertNotIn(h(3), self.qb.torrents)

    @mock.patch("automatic.nfo.check.AT_ONCE", 2)      # two at once, to see both outcomes in one tick
    def test_downloaded_bytes_means_keep_files_and_flag(self):
        self.checker.queue(h(4), magnet(4), [], 1000)
        self.checker.queue(h(5), magnet(5), [], 1000)
        self.checker.tick()
        self.qb.torrents[h(4)]["downloaded"] = 5                    # some bytes were written: keep them
        self.qb.torrents[h(5)].update(downloaded=0, category="Movies")    # someone moved it: not ours to touch
        for n in (4, 5):
            self.qb.finish_metadata(h(n), [("Example.Film.2017.mkv", 1000)])
        out = sorted(self.checker.tick(), key=lambda r: r["infohash"])
        one = [["Example.Film.2017.mkv", 1000]]
        self.assertEqual(out, [{"infohash": h(4), "verdict": "ok", "files": one, "left": True},
                               {"infohash": h(5), "verdict": "ok", "files": one, "left": True}])
        self.assertEqual([(d["hashes"], d["deleteFiles"]) for d in self.deletes()], [(h(4), "false")])
        self.assertIn(h(5), self.qb.torrents)

    def test_check_torrent_that_vanished_is_unknown_not_dead(self):
        self.checker.queue(h(4), magnet(4), [], 1000)
        self.checker.tick()
        del self.qb.torrents[h(4)]                    # removed by hand, or lost in a qB error
        self.now[0] += METADATA_TIMEOUT_S
        self.assertEqual(self.checker.tick(), [{"infohash": h(4), "verdict": "unknown"}])

    @mock.patch("automatic.nfo.check.AT_ONCE", 2)      # two running, the error between their finishes
    def test_a_finished_check_survives_a_qb_error_later_in_the_tick(self):
        for n in (5, 6):
            self.checker.queue(h(n), magnet(n), [], None)
        self.checker.tick()
        for n in (5, 6):
            self.qb.torrents[h(n)]["downloaded"] = 0
            self.qb.finish_metadata(h(n), [("Example.Film.2017.mkv", 1000)])
        real, seen = self.checker._row, []
        def flaky(x):
            seen.append(x)
            if len(seen) == 2:
                raise RuntimeError("qB went away")
            return real(x)
        self.checker._row = flaky
        with self.assertRaises(RuntimeError):
            self.checker.tick()
        self.checker._row = real
        self.assertEqual(sorted(d["infohash"] for d in self.checker.tick()), [h(5), h(6)])

    def test_check_torrent_left_by_a_crash_is_cleaned_up(self):
        # a checker that recorded the add, added it, and died before saving the check as running
        item = {"infohash": h(7), "magnet": magnet(7), "covers": [], "nas_size": 1000, "first": False}
        self.store.put(METACHECK_KEY, {"queue": [], "active": {}, "finished": [], "adding": {h(7): item}})
        self.qb.torrents[h(7)] = {"hash": h(7), "name": h(7), "category": CHECK_CATEGORY, "state": "stoppedDL",
                                  "progress": 0.0, "added_on": 2, "downloaded": 0,
                                  "save_path": "/downloads/magnet-check/" + h(7),
                                  "files": [{"name": "Example.Film.2017.mkv", "size": 1000}]}
        self.assertEqual(self.make().tick(), [{"infohash": h(7), "verdict": "ok", "files": [["Example.Film.2017.mkv", 1000]]}])
        self.assertEqual(self.adds(), [])
        self.assertEqual([(d["hashes"], d["deleteFiles"]) for d in self.deletes()], [(h(7), "false")])

    def test_a_recorded_add_that_never_reached_qb_is_added_again(self):
        item = {"infohash": h(8), "magnet": magnet(8), "covers": [], "nas_size": 1000, "first": False}
        self.store.put(METACHECK_KEY, {"queue": [], "active": {}, "finished": [], "adding": {h(8): item}})
        self.make().tick()
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(8)])

    def test_a_torrent_in_magnet_check_it_never_added_is_read_and_left(self):
        # the hub's rule (a): a hash already in qB, in any category, is read where it is; nothing added or removed
        self.qb.torrents[h(9)] = {"hash": h(9), "name": "Example.Film.2017", "category": CHECK_CATEGORY,
                                  "state": "stoppedDL", "progress": 0.0, "added_on": 2, "downloaded": 0,
                                  "files": [{"name": "Example.Film.2017.mkv", "size": 1000}]}
        self.checker.queue(h(9), magnet(9), [], 1000)
        self.assertEqual(self.checker.tick(), [{"infohash": h(9), "verdict": "ok", "name": "Example.Film.2017",
                                                "files": [["Example.Film.2017.mkv", 1000]]}])
        self.assertEqual((self.adds(), self.deletes()), ([], []))
        self.assertIn(h(9), self.qb.torrents)

    def test_each_check_gets_its_own_save_folder(self):
        self.checker.queue(h(2), magnet(2), [], None)
        self.checker.tick()
        [fields] = self.adds()
        self.assertEqual((fields["savepath"], fields["autoTMM"]), ("/downloads/magnet-check/" + h(2), "false"))

    @mock.patch("automatic.nfo.check.AT_ONCE", 1)
    def test_gating_links_are_checked_first(self):
        for n in (10, 11):
            self.checker.queue(h(n), magnet(n), [], 1000)
        self.checker.queue(h(12), magnet(12), [], 1000, first=True)
        self.checker.tick()
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(12)])

    def test_no_new_check_while_a_real_download_waits_for_a_slot(self):
        self.qb.torrents[h(300)] = {"hash": h(300), "name": "z", "category": "Movies", "state": "queuedDL",
                                    "progress": 0.0, "added_on": 1, "files": []}
        self.checker.queue(h(6), magnet(6), [], 1000)
        self.assertEqual((self.checker.tick(), self.adds()), ([], []))
        self.qb.torrents[h(300)]["state"] = "downloading"
        self.checker.tick()
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(6)])

    def test_no_new_checks_while_qb_busy(self):
        for n in range(QB_BUSY):
            self.qb.torrents[h(100 + n)] = {"hash": h(100 + n), "name": "x", "category": "TV", "state": "downloading",
                                            "progress": 0.1, "added_on": 1, "files": []}
        self.qb.torrents[h(200)] = {"hash": h(200), "name": "y", "category": "TV", "state": "stoppedDL",
                                    "progress": 0.1, "added_on": 1, "files": []}      # stopped: no load
        self.checker.queue(h(6), magnet(6), [], 1000)
        self.assertEqual((self.checker.tick(), self.adds()), ([], []))
        self.qb.torrents[h(100)]["state"] = "uploading"
        self.checker.tick()
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(6)])

    def test_a_check_is_forced_so_it_takes_none_of_the_owners_download_slots(self):
        # in the add itself: forced by a second call, one whose metadata came first would start again
        self.checker.queue(h(2), magnet(2), [], None)
        self.checker.tick()
        self.assertEqual([(a["forced"], a["stopCondition"]) for a in self.adds()], [("true", "MetadataReceived")])
        self.assertEqual(self.qb.actions("/api/v2/torrents/setForceStart"), [])

    def test_twenty_four_run_at_once_and_a_finished_one_makes_room(self):
        self.assertEqual(AT_ONCE, 24)                                # the hub, 2026-12-23: in hours, not days
        self.assertGreater(AT_ONCE, QB_BUSY)                         # its own checks are not the owner's load
        for n in range(AT_ONCE + 2):
            self.checker.queue(h(n), magnet(n), [], 1000)
        self.checker.tick()
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(n) for n in range(AT_ONCE)])
        self.assertEqual((self.checker.tick(), len(self.adds())), ([], AT_ONCE))
        self.qb.finish_metadata(h(3), [("Example.Film.2017.mkv", 1000)])
        self.assertEqual([r["infohash"] for r in self.checker.tick()], [h(3)])
        self.assertEqual([a["urls"] for a in self.adds()][AT_ONCE:], [magnet(AT_ONCE)])

    def test_a_look_at_many_checks_asks_qb_once(self):
        for n in range(AT_ONCE):
            self.checker.queue(h(n), magnet(n), [], 1000)
        self.checker.tick()
        self.qb.calls.clear()
        self.checker.tick()
        self.assertEqual([c[1] for c in self.qb.calls], ["/api/v2/torrents/info"])     # none has its metadata yet

    def test_starting_many_checks_asks_qb_each_thing_once(self):
        # one call to the seedbox takes about half a second
        for n in range(AT_ONCE):
            self.checker.queue(h(n), magnet(n), [], 1000)
        self.checker.tick()
        paths = [c[1] for c in self.qb.calls if c[1] != "/api/v2/auth/login"]
        self.assertEqual(paths.count("/api/v2/torrents/add"), AT_ONCE)
        self.assertEqual({p: paths.count(p) for p in paths if p != "/api/v2/torrents/add"}, {
            "/api/v2/torrents/info": 3,                  # already there? the owner's downloads; the look itself
            "/api/v2/torrents/categories": 1, "/api/v2/torrents/createCategory": 1, "/api/v2/app/defaultSavePath": 1})

    def test_a_check_moved_since_the_look_began_is_left_alone(self):
        self.checker.queue(h(4), magnet(4), [], 1000)
        self.checker.tick()
        self.qb.torrents[h(4)]["downloaded"] = 0
        self.qb.finish_metadata(h(4), [("Example.Film.2017.mkv", 1000)])
        real = self.qbit.get_json

        def moving(path, params=None):
            got = real(path, params)
            if path == "/api/v2/torrents/files":
                self.qb.torrents[h(4)]["category"] = "Movies"        # moved by hand after the look at them all
            return got
        self.qbit.get_json = moving
        [done] = self.checker.tick()
        self.assertTrue(done["left"])
        self.assertEqual(self.deletes(), [])

    def test_no_new_checks_on_request_but_running_ones_are_collected(self):
        for n in (1, 2):
            self.checker.queue(h(n), magnet(n), [], 1000)
        with mock.patch("automatic.nfo.check.AT_ONCE", 1):
            self.checker.tick()
        self.assertTrue(self.checker.running())
        self.qb.torrents[h(1)]["downloaded"] = 0
        self.qb.finish_metadata(h(1), [("Example.Film.2017.mkv", 1000)])
        self.assertEqual([r["infohash"] for r in self.checker.tick(new=False)], [h(1)])
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(1)])
        self.assertEqual((self.checker.running(), self.checker.waiting()), (False, True))

    @mock.patch("automatic.nfo.check.AT_ONCE", 1)
    def test_the_queue_goes_in_order_and_survives_a_restart(self):
        for n in range(10, 13):
            self.checker.queue(h(n), magnet(n), [], 1000)
        self.checker.queue(h(10), magnet(10), [], 1000)               # queued twice: still one check
        self.checker.tick()
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(10)])
        again = self.make()                                          # a service restart
        again.tick()
        self.assertEqual(len(self.adds()), 1)
        self.qb.finish_metadata(h(10), [("Example.Film.2017.mkv", 1000)])
        self.assertEqual([r["infohash"] for r in again.tick()], [h(10)])
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(10), magnet(11)])   # started in the same tick
        self.assertTrue(again.waiting())
        self.qb.finish_metadata(h(11), [("Example.Film.2017.mkv", 1000)])
        again.tick()
        self.qb.finish_metadata(h(12), [("Example.Film.2017.mkv", 1000)])
        again.tick()
        self.assertFalse(again.waiting())



SHOW_FILES = [("Example.Show.S01/Example.Show.S01E01.mkv", 9_000_000_000), ("Example.Show.S01/Example.Show.S01.nfo", 6000),
              ("Example.Show.S01/Example.Show.S01E02.mkv", 9_000_000_001)]
SHOW_NAME = "Example.Show.S01.2160p.WEB-DL-GRP"
SHOW_NFO = "Example.Show.S01/Example.Show.S01.nfo"
SUMMARY = b"  VIDEO......: HEVC 3840x2160 HDR10\n  AUDIO......: English DD+ 5.1 Atmos\n"


class TextCheckTest(unittest.TestCase):
    """W4 Task 21: a check that also reads the torrent's own .nfo or mediainfo .txt, for a link whose name
    leaves a floor attribute unknown. Only that file is fetched, one check at a time, and only files in the
    check's own folder (magnet-check/<hash>) are ever deleted."""
    setUp, tearDown, make, read = (MetadataCheckTest.setUp, MetadataCheckTest.tearDown, MetadataCheckTest.make,
                                   MetadataCheckTest.read)
    adds, deletes, prios = MetadataCheckTest.adds, MetadataCheckTest.deletes, MetadataCheckTest.prios

    def fetching(self, n, files=SHOW_FILES, name=SHOW_NAME):
        self.checker.queue(h(n), magnet(n), ["S01"], None, text=True)
        self.checker.tick()
        self.qb.torrents[h(n)]["downloaded"] = 0
        self.qb.finish_metadata(h(n), files, name=name)
        return self.checker.tick()

    def fetched(self, n, data=SUMMARY):
        self.qb.torrents[h(n)]["files"][1]["progress"] = 1.0
        self.qb.torrents[h(n)]["downloaded"] = 6000
        self.texts[f"magnet-check/{h(n)}/{SHOW_NFO}"] = data

    def test_a_text_check_fetches_only_its_text_file(self):
        self.assertEqual(self.fetching(20), [])                       # the text is on its way: not done yet
        [prio] = self.prios()
        self.assertEqual((prio["hash"], sorted(prio["id"].split("|")), prio["priority"]), (h(20), ["0", "2"], "0"))
        paths = [c[1] for c in self.qb.calls]
        self.assertLess(paths.index("/api/v2/torrents/filePrio"), paths.index("/api/v2/torrents/start"))
        self.assertEqual(self.deletes(), [])

    def test_a_fetched_text_is_read_and_its_torrent_removed_with_its_files(self):
        self.fetching(20)
        self.fetched(20)
        [done] = self.checker.tick()
        self.assertEqual(done["text"], {"file": SHOW_NFO, "source": "nfo-file",
                                        "attrs": {"resolution": "2160p", "hdr": "HDR10", "audio": "DDP",
                                                  "channels": "5.1", "atmos": "true",
                                                  "language": "en"}})
        self.assertEqual((done["verdict"], done["name"], len(done["files"])), ("ok", SHOW_NAME, 3))
        self.assertNotIn("left", done)
        self.assertEqual(self.reads, [f"magnet-check/{h(20)}/{SHOW_NFO}"])
        [gone] = self.deletes()
        self.assertEqual((gone["hashes"], gone["deleteFiles"]), (h(20), "true"))

    def test_a_mediainfo_txt_is_marked_as_mediainfo(self):
        files = [("Example.Film.2017/Example.Film.2017.mkv", 2000), ("Example.Film.2017/MediaInfo.txt", 900)]
        self.checker.queue(h(28), magnet(28), [], 2000, text=True)
        self.checker.tick()
        self.qb.torrents[h(28)]["downloaded"] = 0
        self.qb.finish_metadata(h(28), files, name="Example.Film.2017.2160p.WEB-DL-GRP")
        self.checker.tick()
        self.qb.torrents[h(28)]["files"][1]["progress"] = 1.0
        self.texts[f"magnet-check/{h(28)}/Example.Film.2017/MediaInfo.txt"] = b"Audio\nFormat : E-AC-3\nChannel(s) : 6 channels\n"
        [done] = self.checker.tick()
        self.assertEqual(done["text"], {"file": "Example.Film.2017/MediaInfo.txt", "source": "mediainfo",
                                        "attrs": {"audio": "DDP", "channels": "5.1"}})

    def test_a_check_restarted_mid_fetch_carries_on(self):
        self.fetching(20)
        self.checker = self.make()
        self.fetched(20)
        [done] = self.checker.tick()
        self.assertEqual(done["text"]["file"], SHOW_NFO)
        self.assertEqual(len(self.adds()), 1)

    def test_other_checks_go_on_while_a_text_is_fetched(self):
        self.fetching(20)
        self.checker.queue(h(27), magnet(27), [], None)
        self.checker.tick()
        self.assertEqual([a["urls"] for a in self.adds()], [magnet(20), magnet(27)])

    def test_a_text_check_reads_a_torrent_already_in_qb_in_place(self):
        self.qb.torrents[h(21)] = {"hash": h(21), "name": "Example.Film.2017", "category": "Movies", "state": "uploading",
                                   "progress": 1.0, "added_on": 1, "downloaded": 1000, "save_path": "/downloads/Movies",
                                   "files": [{"name": "Example.Film.2017/Example.Film.2017.mkv", "size": 1000, "progress": 1.0},
                                             {"name": "Example.Film.2017/Example.Film.2017.nfo", "size": 300, "progress": 1.0}]}
        self.texts["Movies/Example.Film.2017/Example.Film.2017.nfo"] = b"AUDIO......: DTS-HD MA 7.1\n"
        self.checker.queue(h(21), magnet(21), [], 1000, text=True)
        [done] = self.checker.tick()
        self.assertEqual(done["text"]["attrs"], {"audio": "DTS-HD MA", "channels": "7.1"})
        self.assertEqual((self.adds(), self.deletes(), self.prios()), ([], [], []))
        self.assertEqual(self.qb.actions("/api/v2/torrents/start"), [])
        self.assertIn(h(21), self.qb.torrents)

    def test_a_torrent_already_in_qb_whose_text_isnt_there_is_left_as_it_is(self):
        self.qb.torrents[h(22)] = {"hash": h(22), "name": "Example.Film.2017", "category": "Movies", "state": "stoppedDL",
                                   "progress": 0.0, "added_on": 1, "downloaded": 0, "save_path": "/downloads/Movies",
                                   "files": [{"name": "Example.Film.2017/Example.Film.2017.mkv", "size": 1000, "progress": 0.0},
                                             {"name": "Example.Film.2017/Example.Film.2017.nfo", "size": 300, "progress": 0.0}]}
        self.checker.queue(h(22), magnet(22), [], 1000, text=True)
        [done] = self.checker.tick()
        self.assertNotIn("text", done)
        self.assertEqual((self.adds(), self.deletes(), self.prios(), self.reads), ([], [], [], []))
        self.assertEqual(self.qb.actions("/api/v2/torrents/start"), [])

    def test_a_check_moved_out_of_its_folder_fetches_nothing_and_keeps_its_files(self):
        self.checker.queue(h(23), magnet(23), ["S01"], None, text=True)
        self.checker.tick()
        self.qb.torrents[h(23)].update(downloaded=0, save_path="/downloads/TV")        # moved by hand
        self.qb.finish_metadata(h(23), SHOW_FILES, name=SHOW_NAME)
        [done] = self.checker.tick()
        self.assertNotIn("text", done)
        self.assertEqual((self.prios(), self.qb.actions("/api/v2/torrents/start")), ([], []))
        [gone] = self.deletes()
        self.assertEqual(gone["deleteFiles"], "false")

    def test_a_check_whose_incomplete_files_go_elsewhere_fetches_nothing(self):
        self.checker.queue(h(24), magnet(24), ["S01"], None, text=True)
        self.checker.tick()
        self.qb.torrents[h(24)].update(downloaded=0, download_path="/downloads/incomplete")
        self.qb.finish_metadata(h(24), SHOW_FILES, name=SHOW_NAME)
        [done] = self.checker.tick()
        self.assertEqual(self.prios(), [])
        [gone] = self.deletes()
        self.assertEqual(gone["deleteFiles"], "false")

    def test_a_check_moved_while_fetching_keeps_its_files(self):
        self.fetching(25)
        self.fetched(25)
        self.qb.torrents[h(25)]["save_path"] = "/downloads/TV"
        [done] = self.checker.tick()
        [gone] = self.deletes()
        self.assertEqual(gone["deleteFiles"], "false")
        self.assertTrue(done["left"])

    def test_a_check_moved_out_of_magnet_check_while_fetching_is_left_alone(self):
        self.fetching(25)
        self.qb.torrents[h(25)]["category"] = "TV"
        self.now[0] += TEXT_TIMEOUT_S
        [done] = self.checker.tick()
        self.assertEqual(self.deletes(), [])
        self.assertTrue(done["left"])

    def test_a_fetch_not_done_in_time_is_given_up_and_cleaned_up(self):
        self.fetching(26)
        self.now[0] += TEXT_TIMEOUT_S - 1
        self.assertEqual(self.checker.tick(), [])
        self.now[0] += 1
        [done] = self.checker.tick()
        self.assertEqual(done["text"], {"file": SHOW_NFO, "error": "not downloaded in time"})
        self.assertEqual(done["verdict"], "ok")
        [gone] = self.deletes()
        self.assertEqual((gone["hashes"], gone["deleteFiles"]), (h(26), "true"))

    def test_a_text_the_relay_cant_read_is_given_up(self):
        self.fetching(26)
        self.fetched(26)
        self.texts.clear()
        [done] = self.checker.tick()
        self.assertEqual(done["text"]["error"], "not readable")
        self.assertEqual(self.deletes()[0]["deleteFiles"], "true")

    def test_a_torrent_with_no_text_file_is_checked_as_before(self):
        self.checker.queue(h(29), magnet(29), ["S01E01"], None, text=True)
        self.checker.tick()
        self.qb.torrents[h(29)]["downloaded"] = 0
        self.qb.finish_metadata(h(29), [("Example.Show.S01E01.mkv", 900), ("RARBG.txt", 31)])
        [done] = self.checker.tick()
        self.assertNotIn("text", done)
        self.assertEqual((self.prios(), self.deletes()[0]["deleteFiles"]), ([], "false"))

    def test_a_running_check_takes_a_later_text_request(self):
        self.checker.queue(h(32), magnet(32), ["S01"], None)
        self.checker.tick()                                     # added; its metadata isn't back yet
        self.checker.queue(h(32), magnet(32), ["S01"], None, text=True)
        self.qb.torrents[h(32)]["downloaded"] = 0
        self.qb.finish_metadata(h(32), SHOW_FILES, name=SHOW_NAME)
        self.assertEqual(self.checker.tick(), [])               # fetching its text now
        self.assertEqual(len(self.prios()), 1)

    def test_a_queued_check_takes_a_later_text_request(self):
        self.checker.queue(h(31), magnet(31), [], None)
        self.checker.queue(h(31), magnet(31), [], None, text=True)
        self.assertTrue(self.store.get(METACHECK_KEY)["queue"][0]["text"])


if __name__ == "__main__":
    unittest.main()
