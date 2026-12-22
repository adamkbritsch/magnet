"""W4 Task 10: the metadata check in qB's magnet-check category (N4: a hash already in qB is read in place,
never added and never removed)."""
import json
import os
import shutil
import tempfile
import unittest
import urllib.parse
from unittest import mock

import fakes
from automatic.nfo.check import AT_ONCE, METACHECK_KEY, QB_BUSY, MetadataChecker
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
        self.qbit = QBit(self.qb.url, os.path.join(self.tmp, "secrets.json"))
        self.now = [1_000_000.0]
        self.checker = self.make()

    def tearDown(self):
        self.qb.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self):
        clock = lambda: self.now[0]
        return MetadataChecker(Torrents(self.qbit, log=lambda *a: None, clock=clock), self.qbit, self.store, clock=clock)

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
            self.qb.torrents[h(n)].update(downloaded=0, files=[{"name": "Example.Film.2017.mkv", "size": 1000}])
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

    def test_one_at_a_time_and_queue_survives_restart(self):
        self.assertEqual(AT_ONCE, 1)                                 # the hub, 2026-12-22: one at a time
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


if __name__ == "__main__":
    unittest.main()
