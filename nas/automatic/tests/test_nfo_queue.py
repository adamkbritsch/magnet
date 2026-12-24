"""The .nfo queue, the item and link index, and the check log in the store (made-up paths only)."""
import os
import tempfile
import threading
import time
import unittest

from automatic.nfo import queue as Q
from automatic.nfo.types import Check
from automatic.store import Store

SHOW = "/queue/Media/TV/Example Show"
MOVIE = "/queue/Media/Movies/Quiet Bay (2015)"
H = "00000000000000000000000000000000000000a1"


def arrival_for(size, mtime, name="Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"):
    return Q.arrival(MOVIE, f"{MOVIE}/{name}", H, "magnet:?xt=urn:btih:" + H, "Quiet.Bay.2015.1080p-GRP", "sorter",
                     size=size, mtime=mtime)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(os.path.join(tempfile.mkdtemp(), "s.db"))
        self.addCleanup(self.store.close)

    def test_a_retry_adds_nothing_but_a_replaced_file_does(self):
        self.assertTrue(self.store.nfo_enqueue(*arrival_for(size=1, mtime=1)))
        self.assertFalse(self.store.nfo_enqueue(*arrival_for(size=1, mtime=1)))
        self.assertTrue(self.store.nfo_enqueue(*arrival_for(size=2, mtime=5)))

    def test_file_rows_are_keyed_by_file_and_carry_the_infohash(self):
        a = Q.arrival(SHOW, f"{SHOW}/Season 01/E01.mkv", H, None, None, "sorter", size=5, mtime=1)
        b = Q.arrival(SHOW, f"{SHOW}/Season 01/E02.mkv", H, None, None, "sorter", size=5, mtime=1)
        self.assertNotEqual(a[2], b[2])
        self.assertEqual(a[2], Q.file_key("Season 01/E01.mkv", 5, 1))
        self.assertEqual((a[0], a[1], a[3]["infohash"]), (SHOW, "arrival", H))
        for row in (Q.process(SHOW, f"{SHOW}/Season 01/E01.mkv", "manual", size=5, mtime=1),
                    Q.removed(SHOW, f"{SHOW}/Season 01/E01.mkv", size=5, mtime=1)):
            self.assertEqual(row[2], a[2])
        moved = Q.moved(SHOW, f"{SHOW}/Season 01/E01.mkv", f"{SHOW}/Season 01/E01b.mkv", False, size=5, mtime=1)
        self.assertEqual(moved[3]["dest"], f"{SHOW}/Season 01/E01b.mkv")

    def test_a_loose_movie_row_says_so(self):
        folder = "/queue/Media/Movies"
        row = Q.arrival(folder, f"{folder}/Untitled Home Video.mkv", None, None, None, "relay", loose=True)
        self.assertEqual((row[0], row[3]["loose"]), (folder, True))

    def test_w4_rows_use_their_own_keys(self):
        c = Check("2026-12-21T15:30:00-07:00", 5, 1, 100, 3, "scrape", 2)
        self.assertEqual(Q.link(SHOW, "S01", {"infohash": H})[1:3], ("link", H))
        self.assertEqual(Q.check(SHOW, H, c, "alive", 0.9)[2], f"{H}@{c.at}")
        self.assertEqual(Q.check(SHOW, H, c, "alive", 0.9)[3]["check"]["confirmed"], 2)
        self.assertEqual(Q.search(SHOW, "S01E01", "2026-12-21T10:00:00-07:00", "no-match", "")[2],
                         "S01E01@2026-12-21T10:00:00-07:00")
        self.assertEqual(Q.abandon(SHOW, H, "dead-a-month", "2026-12-21T00:00:00-07:00", "")[1], "abandon")

    def test_evidence_row_key_is_infohash_at(self):
        payload = {"name": "Example.Show.S01.1080p.WEB-DL.DDP5.1.Atmos-GRP",
                   "attrs": {"atmos": {"value": "true", "source": "metadata-name"}}, "at": "2026-12-22T09:00:00-07:00"}
        target, kind, key, body = Q.evidence(SHOW, H.upper(), payload)
        self.assertEqual((target, kind, key), (SHOW, "evidence", f"{H}@2026-12-22T09:00:00-07:00"))
        self.assertEqual(body, {"infohash": H, **payload})

    def test_concurrent_queue_entries_same_show_all_land(self):
        start = threading.Barrier(4)

        def producer(n):
            start.wait()
            for i in range(50):
                self.store.nfo_enqueue(*Q.arrival(SHOW, f"{SHOW}/Season 01/E{n}-{i}.mkv", H, None, None, "sorter",
                                                  size=i, mtime=n))
        threads = [threading.Thread(target=producer, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.store.nfo_due(time.time(), 1000)), 200)

    def test_due_rows_are_oldest_first_with_body_decoded(self):
        self.store.nfo_enqueue(*arrival_for(1, 1, name="a.mkv"))
        self.store.nfo_enqueue(*arrival_for(1, 1, name="b.mkv"))
        rows = self.store.nfo_due(time.time(), 10)
        self.assertEqual([r["body"]["file"].rsplit("/", 1)[1] for r in rows], ["a.mkv", "b.mkv"])
        self.assertEqual(len(self.store.nfo_due(time.time(), 1)), 1)

    def test_waiting_rows_come_back_when_due(self):
        self.store.nfo_enqueue(*arrival_for(1, 1))
        now = time.time()
        rid = self.store.nfo_due(now, 10)[0]["id"]
        self.store.nfo_mark([rid], "waiting", due=now + 60)
        self.assertEqual(self.store.nfo_due(now, 10), [])
        back = self.store.nfo_due(now + 61, 10)
        self.assertEqual((back[0]["id"], back[0]["state"], back[0]["tries"]), (rid, "waiting", 1))

    def test_prune_keeps_queued_and_failed_rows(self):
        rows = [arrival_for(1, 1, name=n) for n in ("w.mkv", "f.mkv", "q.mkv")]
        for r in rows:
            self.store.nfo_enqueue(*r)
        due = {r["body"]["file"].rsplit("/", 1)[1]: r["id"] for r in self.store.nfo_due(time.time(), 10)}
        self.store.nfo_mark([due["w.mkv"]], "written")
        self.store.nfo_mark([due["f.mkv"]], "failed")
        self.assertEqual(self.store.nfo_prune(time.time() + 3600), 1)
        self.assertEqual([r["id"] for r in self.store.nfo_due(time.time(), 10)], [due["q.mkv"]])
        self.assertFalse(self.store.nfo_enqueue(*rows[1]))    # the failed row is still there
        self.assertTrue(self.store.nfo_enqueue(*rows[0]))     # the written one was pruned


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(os.path.join(tempfile.mkdtemp(), "s.db"))
        self.addCleanup(self.store.close)

    def test_items_index_upserts_and_filters_by_kind(self):
        self.store.nfo_index(f"{MOVIE}/movie.nfo", "movie", None, "", 100, 1.0)
        self.store.nfo_index(f"{MOVIE}/movie.nfo", "movie", 80, "scored", 120, 2.0)
        self.store.nfo_index(f"{SHOW}/tvshow.nfo", "show", 40, "", 900, 3.0)
        item = self.store.nfo_item(f"{MOVIE}/movie.nfo")
        self.assertEqual((item["redownload"], item["reason"], item["size"], item["mtime"]), (80, "scored", 120, 2.0))
        self.assertIsNone(self.store.nfo_item(f"{SHOW}/absent.nfo"))
        self.assertEqual([i["path"] for i in self.store.nfo_items("show")], [f"{SHOW}/tvshow.nfo"])
        self.assertEqual(len(self.store.nfo_items()), 2)

    def test_links_index_is_replaced_per_target(self):
        three = [{"link_id": f"L{i}", "kind": "season-pack", "covers": f"S0{i}", "infohash": H, "uri": "magnet:",
                  "name": "n", "size": 10, "status": "alive", "odds": 0.5, "checked": "", "since": "",
                  "recheck_until": ""} for i in (1, 2, 3)]
        self.store.nfo_links_set(SHOW, three)
        self.store.nfo_links_set(MOVIE, [dict(three[0], kind="movie", covers="")])
        self.store.nfo_links_set(SHOW, three[:1])
        self.assertEqual([(r["target"], r["link_id"]) for r in self.store.nfo_links(target=SHOW)], [(SHOW, "L1")])
        self.assertEqual(len(self.store.nfo_links(kind="movie")), 1)
        self.assertEqual(self.store.nfo_links(target=MOVIE)[0]["odds"], 0.5)

    def test_check_log_keeps_every_result_and_prune_never_touches_it(self):
        checks = [Check(f"2026-12-{d:02d}T10:00:00-07:00", d, 1, 100 + d, 3, "scrape", d % 3) for d in (1, 8, 15)]
        for c in checks:
            self.store.nfo_check_log(SHOW, "L1", H, ["S01", "S02"], c)
        self.store.nfo_enqueue(*arrival_for(1, 1))
        rid = self.store.nfo_due(time.time(), 10)[0]["id"]
        self.store.nfo_mark([rid], "written")
        self.store.nfo_prune(time.time() + 10 ** 9)
        rows = self.store.nfo_check_history(SHOW, "L1")
        self.assertEqual([Check(**{f: r[f] for f in Check.__dataclass_fields__}) for r in rows], checks)
        self.assertEqual((rows[0]["infohash"], rows[0]["units"]), (H, ["S01", "S02"]))
        self.assertEqual(self.store.nfo_check_history(SHOW, "L2"), [])


if __name__ == "__main__":
    unittest.main()
