"""The link a file came from is taken off by hand: the next best one downloads and takes the file's place (made-up titles only)."""
import datetime
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import test_nfo_whole_show as W
from automatic.nfo import check, levers, redo, search
from automatic.nfo.doc import Found
from test_nfo_levers import AT, BLURAY, film, film_link
from test_nfo_runners import FakeChecker, MOVIE, SearchFixture, ago, hx, row
from test_nfo_writer import HD_FILE, UHD_FILE

SHOW, GB = W.SHOW, 10 ** 9
NEW = "Quiet.Bay.2015.1080p.BluRay.x264.DTS-NEXT.mkv"


class FakeSorter:
    def __init__(self, store):
        self.store, self.calls, self.no = store, [], ""

    def categories(self):
        return [{"name": "TV", "kind": "tv", "folders": ["/queue/Vol/TV-Shows"]}, {"name": "Movies", "kind": "movies", "folders": ["/queue/Vol/Movies"]},
                {"name": "movies-automated", "kind": "movies", "automated": True, "folders": ["/queue/Vol/movies-automated"]}]

    def replace_when_done(self, h, target):
        if self.no:
            raise ValueError(self.no)
        self.calls.append((h, target))


class Redo(SearchFixture):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.done, self.there = [], {}                      # what qBittorrent was told, and holds
        self.ctx.paths = SimpleNamespace(to_disk=lambda p: self.tmp + p)
        self.ctx.sorter = FakeSorter(self.ctx.store)
        self.ctx.qbit = SimpleNamespace(start=lambda hs: self.done.append(("start", *hs)), delete=self.delete,
                                        get_json=lambda path, p=None: [r for h, r in self.there.items() if h == (p or {}).get("hashes")])
        self.ctx.torrents = SimpleNamespace(add=self.add)
        self.first = film_link("L1", 1, BLURAY.format("FIRST"), found=Found(how="original-download"))
        self.nfo(self.first, film_link("L2", 2, NEW[:-4]))
        self.proved = mock.patch.object(check, "link_unknowns", lambda doc, ln, *a, **k: self.unknown.get(ln.infohash, []))
        self.unknown = {}
        self.proved.start()
        self.addCleanup(self.proved.stop)

    def nfo(self, *links, files=(HD_FILE,), target=MOVIE, doc=None):
        self.ctx.docs[target] = doc or film(*links, files=files)
        for f in files if doc is None else ():
            os.makedirs(self.tmp + target, exist_ok=True)
            open(f"{self.tmp}{target}/{f}", "wb").close()

    def add(self, uri, category=None, paused=False):
        h = search._hex_hash(search._btih(uri))
        self.done.append(("add", h, category, "stopped" if paused else "running"))
        self.there[h] = {"hash": h, "category": category, "name": "x"}

    def delete(self, hs, files=True):
        self.done.append(("delete" if files else "delete, its files stay", *hs))
        for h in hs:
            self.there.pop(h, None)

    def read(self, n, *files, **kw):
        self.ctx.store.put(check.META_FILES_PREFIX + hx(n), {"at": AT, "verdict": "ok", "files": [list(f) for f in files or ((NEW, 9 * GB),)], **kw})

    def take_off(self, n=1, target=MOVIE):
        """The owner takes it off, and the writer has done so."""
        got = levers.remove(self.ctx, target, hx(n), again=True)
        doc = self.ctx.docs[target]
        for ln in [ln for ln in doc.links if ln.infohash == hx(n)]:
            doc.links.remove(ln)
            ln.removed, ln.status = AT, "abandoned"
            doc.history.append(ln)
        return got

    def tick(self, times=1, **later):
        for _ in range(times):
            self.ctx.now += datetime.timedelta(**(later or {"minutes": 1}))
            redo.tick(self.ctx, FakeChecker())

    def sorter_says(self, status, **more):
        self.ctx.store.put("sorter.torrents", {hx(2): {"status": status, **more}})

    def downloading(self):
        self.read(2)
        self.take_off()
        self.tick(2)
        self.assertEqual(self.job()["state"], "downloading")

    def job(self, target=MOVIE):
        [got] = levers.links(self.ctx, target)["again"]
        return got


class Film(Redo):
    def test_the_next_best_link_takes_the_files_place(self):
        self.read(2)
        self.assertEqual(self.take_off(), {"again": [HD_FILE], "stays": ""})
        self.assertEqual((self.job()["state"], self.job()["file"]), ("looking", HD_FILE))
        self.tick()
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")])
        self.assertEqual(self.ctx.sorter.calls, [], "the sorter forgets one whose torrent it doesn't see")
        self.tick()
        self.assertEqual(self.ctx.sorter.calls, [(hx(2), f"{MOVIE}/{HD_FILE}")])
        self.assertEqual(self.done[1:], [("start", hx(2))])
        self.assertEqual((self.job()["state"], self.job()["infohash"]), ("downloading", hx(2)))
        self.tick(3)
        self.assertEqual(len(self.done), 2, "once")
        self.sorter_says("copying")
        self.tick()
        self.assertEqual((self.job()["state"], self.job()["why"]), ("downloading", ""))
        os.remove(f"{self.tmp}{MOVIE}/{HD_FILE}")
        self.sorter_says("done")
        self.tick()
        self.assertEqual(levers.links(self.ctx, MOVIE)["again"], [])

    def test_without_the_owners_word_or_for_another_link_nothing_is_replaced(self):
        self.read(2)
        levers.remove(self.ctx, MOVIE, hx(1))
        self.assertEqual(levers.links(self.ctx, MOVIE)["again"], [])
        self.assertEqual(self.take_off(2), {"again": [], "stays": "Nothing on the NAS came from it."})
        self.tick(3)
        self.assertEqual(self.done, [])

    def test_nothing_happens_before_the_link_is_off(self):
        self.read(2)
        levers.remove(self.ctx, MOVIE, hx(1), again=True)
        self.tick()
        self.assertEqual(self.done, [])

    def test_one_that_is_not_read_yet_is_waited_for_and_read_first(self):
        self.take_off()
        self.tick()
        self.assertEqual((self.done, self.job()["state"]), ([], "looking"))
        self.assertEqual(redo.targets(self.ctx.store), {MOVIE}, "all its links are read, before the rest")
        self.read(2)
        self.tick()
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")])

    def test_what_is_no_match_or_no_single_file_is_passed_over(self):
        good = film_link("L9", 9, BLURAY.format("GOOD"), seeders=2)
        for files in (((NEW, 9 * GB), ("Setup.exe", 5)), ((NEW, 9 * GB), ("Quiet Bay Featurette.mkv", GB)), (("a.txt", 5),), ((HD_FILE, 9 * GB),)):
            self.done.clear()
            self.there.clear()
            self.ctx.store.kv.clear()
            self.nfo(film_link("L1", 1, BLURAY.format("FIRST"), found=Found(how="original-download")), film_link("L2", 2, NEW[:-4], seeders=90), good)
            self.read(2, *files)
            self.read(9, ("Good.mkv", 9 * GB))
            self.take_off()
            self.tick()
            self.assertEqual(self.done, [("add", hx(9), "Movies", "stopped")], files)

    def test_a_link_that_is_worse_than_the_copy_is_never_taken(self):
        self.nfo(self.first, film_link("L2", 2, "Quiet.Bay.2015.720p.WEB-DL.x264.AAC-LOW"))
        self.read(2)
        self.take_off()
        self.tick(3)
        self.assertEqual(self.done, [])

    def test_with_no_other_link_it_searches_and_the_file_stays_until_one_turns_up(self):
        self.nfo(self.first)
        self.take_off()
        self.tick(3)
        self.assertEqual((self.done, self.job()["state"]), ([], "searching"))
        self.assertEqual(levers.asked(self.ctx, "find"), [{"target": MOVIE, "unit": ""}], "asked once")
        self.ctx.docs[MOVIE].links.append(film_link("L2", 2, NEW[:-4]))
        self.read(2)
        self.tick(days=3)
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")])

    def test_what_nobody_can_confirm_waits_for_the_owner_and_their_choice_settles_it(self):
        self.read(2)
        self.unknown[hx(2)] = ["language"]
        self.take_off()
        self.tick(3, hours=1)
        self.assertEqual((self.done, self.job()["state"]), ([], "unsure"))
        self.assertEqual(self.job()["why"], "Nobody could confirm its English audio. Use it first to take it anyway.")
        self.assertEqual(self.job()["infohash"], hx(2))
        self.ctx.docs[MOVIE].links[0].chosen = "movie"
        self.tick()
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")])

    def test_one_nobody_shares_or_nobody_counted_is_not_downloaded(self):
        self.nfo(self.first, film_link("L2", 2, NEW[:-4], status="unchecked"))
        self.read(2)
        self.take_off()
        self.tick(2)
        self.assertEqual(self.done, [])
        self.assertEqual(levers.asked(self.ctx, "check"), [], "no index row in this test")

    def test_an_upscale_or_a_master_made_here_stays(self):
        for master in ("Quiet Bay (2015) [2160p BluRay AI-Enhanced x265 10bit HDR10 DTS 5.1].mkv",
                       "Quiet Bay (2015) [2160p BluRay HEVC 10bit DTS 5.1]-GRP HDR10 DV upscaled.mkv"):
            self.nfo(film_link("L1", 1, BLURAY.format("FIRST"), found=Found(how="original-download")), film_link("L2", 2, NEW[:-4]), files=(master,))
            got = self.take_off()
            self.assertEqual(got["again"], [])
            self.assertRegex(got["stays"], r"^This one was (upscaled|made) here, and no link has that version, so it stays\.$")

    def test_the_very_same_file_from_elsewhere_is_no_other_copy(self):
        self.read(2, (NEW, 10 ** 10))
        self.take_off()
        self.tick(3)
        self.assertEqual((self.done, self.job()["state"]), ([], "searching"))

    def test_with_two_copies_only_the_one_that_came_from_it(self):
        self.nfo(self.first, film_link("L2", 2, NEW[:-4]), files=(HD_FILE, UHD_FILE))
        for v, i in zip(self.ctx.docs[MOVIE].versions, ("L1 L2", "")):
            v.covered_by = i
        self.assertEqual(self.take_off()["again"], [HD_FILE])
        self.ctx.store.kv.clear()
        self.nfo(film_link("L1", 1, BLURAY.format("FIRST"), found=Found(how="original-download")), files=(HD_FILE, UHD_FILE))
        got = self.take_off()
        self.assertEqual(got["again"], [])
        self.assertEqual(got["stays"], "There are several copies here, and nothing says which one came from this link, so they stay.")

    def test_put_back_calls_it_off_until_the_other_one_downloads(self):
        self.take_off()
        levers.put_back(self.ctx, MOVIE, hx(1))
        self.assertEqual(levers.links(self.ctx, MOVIE)["again"], [])
        self.nfo(self.first, film_link("L2", 2, NEW[:-4]))
        self.first.removed = ""
        self.read(2)
        self.take_off()
        self.tick()
        with self.assertRaisesRegex(ValueError, "downloading"):
            levers.put_back(self.ctx, MOVIE, hx(1))

    def test_one_that_is_in_qbittorrent_already_is_left_alone(self):
        self.read(2)
        self.there[hx(2)] = {"hash": hx(2), "category": "Movies", "name": "x"}
        self.take_off()
        self.tick(2)
        self.assertEqual(self.done, [])
        self.there[hx(2)]["category"] = check.CHECK_CATEGORY
        self.tick()
        self.assertEqual(self.done, [], "its own check runs")
        del self.there[hx(2)]
        self.tick()
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")])

    def test_when_the_sorter_refuses_the_torrent_goes_again_and_it_says_why(self):
        self.read(2)
        self.ctx.sorter.no = "Quiet Bay is not on the NAS"
        self.take_off()
        self.tick(2)
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped"), ("delete, its files stay", hx(2))],
                         "it never started: what lies at its place is another torrent's")
        self.assertEqual((self.job()["state"], self.job()["why"]), ("stopped", "Quiet Bay is not on the NAS"))
        self.tick(3)
        self.assertEqual(len(self.done), 2)

    def test_a_copy_that_failed_says_so_and_a_torrent_the_owner_deletes_ends_it(self):
        self.read(2)
        self.take_off()
        self.tick(2)
        self.ctx.store.put("sorter.torrents", {hx(2): {"status": "refused", "why": "refused: a program"}})
        self.tick()
        self.assertEqual((self.job()["state"], self.job()["why"]), ("stopped", "refused: a program"))
        self.ctx.store.kv.clear()
        self.nfo(self.first, film_link("L2", 2, NEW[:-4]))
        self.first.removed = ""
        self.there.clear()
        self.read(2)
        self.take_off()
        self.tick(2)
        self.there.clear()
        self.tick()
        self.assertEqual(levers.links(self.ctx, MOVIE)["again"], [])

    def test_a_category_that_cannot_be_read_uses_up_no_link(self):
        self.read(2)
        self.take_off()
        with mock.patch.object(self.ctx.sorter, "categories", lambda: []):
            self.tick(20)
        self.assertEqual((self.done, self.job()["state"]), ([], "looking"))
        self.tick()
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")])

    def test_a_removal_that_was_not_queued_starts_nothing(self):
        with mock.patch.object(levers, "_send", side_effect=RuntimeError("the database is locked")):
            with self.assertRaises(RuntimeError):
                levers.remove(self.ctx, MOVIE, hx(1), again=True)
        self.assertEqual(levers.links(self.ctx, MOVIE)["again"], [])

    def test_the_proof_is_the_one_a_delete_needs(self):
        self.proved.stop()
        self.addCleanup(self.proved.start)      # the fixture stops it once more
        self.read(2)
        self.take_off()
        self.tick(3, hours=1)
        self.assertEqual((self.done, self.job()["state"]), ([], "unsure"), "its name says nothing of its channels, frame rate or language")
        self.assertIn("English audio", self.job()["why"])
        ln = self.ctx.docs[MOVIE].links[0]
        ln.states = "channels:evidenced, fps:evidenced, language:evidenced"
        ln.quality.channels, ln.quality.fps, ln.quality.language = "5.1", "23.976", "en"
        self.tick()
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")], self.job())

    def test_a_torrent_the_owner_deletes_ends_it_whatever_the_sorter_still_remembers(self):
        for status in ("new", "waiting", "held", "failed"):
            with self.subTest(status):
                self.ctx.store.kv.clear()
                self.there.clear()
                self.nfo(film_link("L1", 1, BLURAY.format("FIRST"), found=Found(how="original-download")), film_link("L2", 2, NEW[:-4]))
                self.downloading()
                self.sorter_says(status, why="no room on the volume")
                self.tick()
                self.assertEqual((self.job()["state"], self.job()["why"]), ("downloading", "" if status == "new" else "no room on the volume"))
                self.there.clear()
                self.tick()
                self.assertEqual(levers.links(self.ctx, MOVIE)["again"], [])

    def test_a_copy_that_is_under_way_goes_on_without_its_torrent(self):
        self.downloading()
        self.sorter_says("copying")
        self.there.clear()
        self.tick(3)
        self.assertEqual(self.job()["state"], "downloading")

    def test_when_the_old_file_is_still_there_afterwards_it_says_so(self):
        for status in ("done", "removed"):
            with self.subTest(status):
                self.ctx.store.kv.clear()
                self.there.clear()
                self.nfo(film_link("L1", 1, BLURAY.format("FIRST"), found=Found(how="original-download")), film_link("L2", 2, NEW[:-4]))
                self.downloading()
                self.sorter_says(status)
                self.tick()
                self.assertEqual(self.job()["state"], "stopped")
                self.assertEqual(self.job()["why"], "The new copy didn't check out, so both are here.")

    def test_a_file_that_went_ends_it(self):
        self.read(2)
        self.take_off()
        self.ctx.docs[MOVIE].versions.clear()
        self.tick()
        self.assertEqual((self.done, levers.links(self.ctx, MOVIE)["again"]), ([], []))


class InUse(Redo):
    """The link whose files are the copy on the NAS, never for one that was made here from it."""
    def came(self, n, at, **kw):
        return film_link(f"L{n}", n, BLURAY.format(f"G{n}"), found=Found(how="original-download", at=at), **kw)

    def used(self, target=MOVIE):
        return [x["id"] for x in levers.links(self.ctx, target)["links"] if x["used"]]

    def test_of_two_downloads_the_later_one_is_in_use(self):
        self.nfo(self.came(1, "2026-12-01T10:00:00-07:00"), self.came(2, "2026-12-05T10:00:00-07:00"), film_link("L3", 3, NEW[:-4]))
        self.assertEqual(self.used(), ["L2"])
        self.assertEqual(self.take_off(1), {"again": [], "stays": "Nothing on the NAS came from it."})
        self.assertEqual(self.take_off(2)["again"], [HD_FILE])

    def test_the_one_that_holds_our_very_file_is_whatever_the_dates_say(self):
        self.nfo(self.came(1, "2026-12-01T10:00:00-07:00"), self.came(2, "2026-12-05T10:00:00-07:00"), film_link("L3", 3, NEW[:-4]))
        self.read(1, ("Quiet Bay.mkv", 10 ** 10))
        self.assertEqual(self.used(), ["L1"])
        self.nfo(film_link("L3", 3, NEW[:-4]))
        self.read(3, ("Quiet Bay.mkv", 10 ** 10))
        self.assertEqual(self.used(), ["L3"], "found by a search, and the same file")

    def test_none_is_for_an_upscale(self):
        self.nfo(self.came(1, "2026-12-01T10:00:00-07:00"), files=("Quiet Bay (2015) [2160p BluRay HEVC 10bit DTS 5.1]-GRP HDR10 DV upscaled.mkv",))
        self.assertEqual(self.used(), [])

    def test_a_seasons_link_is_while_one_file_here_came_from_it(self):
        pack = W.link("L1", 1, "S01", "season-pack", found=Found(how="original-download", at="2026-12-01T10:00:00-07:00"))
        one = W.link("L2", 2, "S01E01", "episode", group="BBB", found=Found(how="original-download", at="2026-12-05T10:00:00-07:00"))
        doc = W.three(links=[pack, one, W.link("L3", 3, "S01E02", "episode", group="CCC")])
        self.nfo(target=SHOW, doc=doc)
        self.assertEqual(self.used(SHOW), ["L1", "L2"])
        doc.seasons[0].episodes = doc.seasons[0].episodes[:1]
        self.assertEqual(self.used(SHOW), ["L2"])


class Loop(Redo):
    """The check loop does the work."""
    def test_it_looks_every_minute_while_a_file_is_under_way_and_reads_its_links_first(self):
        self.ctx.store.put(check.LAST_SUBMIT_KEY, ago())
        self.assertEqual(check.tick(self.ctx, checker=FakeChecker()), check.TICK_S)
        self.ctx.store.links = [row(MOVIE, "L2", 2)]
        self.take_off()
        checker = FakeChecker()
        self.assertEqual(check.tick(self.ctx, checker=checker), redo.TICK_S)
        self.assertEqual((checker.firsts, self.done), ([hx(2)], []))
        self.read(2)
        check.tick(self.ctx, checker=FakeChecker())
        self.assertEqual(self.done, [("add", hx(2), "Movies", "stopped")])

    def test_not_while_someone_streams(self):
        self.read(2)
        self.take_off()
        self.ctx.watching = True
        check.tick(self.ctx, checker=FakeChecker())
        self.assertEqual(self.done, [])

    def test_a_loop_without_a_sorter_does_nothing(self):
        self.read(2)
        self.take_off()
        self.ctx.sorter = None
        check.tick(self.ctx, checker=FakeChecker())
        self.assertEqual(self.done, [])


class Show(Redo):
    def episode(self, *links, covers="S01E01", kind="episode"):
        first = W.link("L1", 1, covers, kind, found=Found(how="original-download"))
        doc = W.three(links=[first, *links])
        self.nfo(target=SHOW, doc=doc)
        os.makedirs(f"{self.tmp}{SHOW}/Season 01")
        return doc

    def test_an_episode_is_replaced_by_a_link_with_just_that_episode(self):
        doc = self.episode(W.link("L2", 2, "S01", "season-pack", group="BBB", seeders=99), W.link("L3", 3, "S01E01", "episode", group="CCC"))
        f = doc.seasons[0].episodes[0].file
        self.read(2, *[(W.name(f"S01E{n:02d}", "BBB") + ".mkv", 2 * GB) for n in (1, 2)])       # and one of them would be the owner's own file again
        self.read(3, (W.name("S01E01", "CCC") + ".mkv", 3 * GB))
        self.assertEqual(self.take_off(target=SHOW)["again"], [f])
        self.tick(2)
        self.assertEqual((self.done[0], self.ctx.sorter.calls), (("add", hx(3), "TV", "stopped"), [(hx(3), f"{SHOW}/{f}")]))

    def test_a_file_with_another_episode_in_it_is_not_taken(self):
        self.episode(W.link("L3", 3, "S01E01", "episode", group="CCC"))
        self.read(3, (W.name("S01E02", "CCC") + ".mkv", 3 * GB))
        self.take_off(target=SHOW)
        self.tick(2)
        self.assertEqual(self.done, [])

    def test_the_files_of_a_season_stay(self):
        self.episode(W.link("L2", 2, "S01", "season-pack", group="BBB"), covers="S01", kind="season-pack")
        got = self.take_off(target=SHOW)
        self.assertEqual(got["again"], [])
        self.assertEqual(got["stays"], "It holds more than one episode, so the files here stay.")


if __name__ == "__main__":
    unittest.main()
