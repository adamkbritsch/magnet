"""The episode lists: kept, refreshed weekly, and applied by the writer (made-up titles only)."""
import datetime
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from dataclasses import replace

from automatic.nfo import queue, search
from automatic.nfo.doc import Episode, Link, Quality, Season, ShowDoc, UniqueId, read_doc, render
from automatic.nfo.episodes import ListUnavailable
from automatic.nfo.lists import FILLED_KEY, Lists
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.release import parse_release
from automatic.nfo.service import NfoContext
from automatic.nfo.writer import NfoWriter
from automatic.seasons import LibraryMap
from automatic.sonarr import SonarrError
from automatic.store import Store

TV, AUTO, TV3 = "/queue/Disk2/TV-Shows", "/queue/Disk2/tv-automated", "/queue/Disk3/TV-Shows"
AWAY = "/queue/Disk2/tv-offloaded"
SHOW = f"{TV}/Example Show"
HD = Quality.from_release(parse_release("Example.Show.S01E01.1080p.BluRay.x264.DTS.5.1-GRP"))
DAY = 86400


class FakeSonarr:
    """Sonarr's series, and each one's episodes as (season, number)."""

    def __init__(self):
        self.series, self.episodes, self.calls, self.down = [], {}, [], set()
        self.files, self.aired = {}, {}         # {(season, number): its file's path}, {(season, number): its air date}
        self.titles = {}                        # {(season, number): its title}

    def add(self, id, tvdb, path, *episodes):
        self.series.append({"id": id, "tvdbId": tvdb, "title": "Example Show", "year": 2009, "path": path, "runtime": 44,
                            "status": "ended"})
        self.episodes[id] = list(episodes)

    def get(self, path, **params):
        self.calls.append((path, params.get("seriesId")))
        if path in self.down:
            raise SonarrError("Sonarr unreachable: timed out")
        if path == "series":
            return self.series
        if path == "episodefile":
            return [{"id": 100 * s + n, "path": f} for (s, n), f in self.files.items()]
        return [{"seasonNumber": s, "episodeNumber": n, "title": self.titles.get((s, n), f"T {s}x{n}"), "airDate": self.aired.get((s, n), "2011-01-03"),
                 "runtime": 44, "episodeFileId": 100 * s + n if (s, n) in self.files else 0}
                for s, n in self.episodes[params["seriesId"]]]


class FakeTVMaze:
    """{tvdb id: [(season, number)]}, or an exception for every call."""

    def __init__(self):
        self.shows, self.calls, self.error, self.status = {}, [], None, "Ended"

    def show(self, tvdb, imdb):
        self.calls.append((tvdb, imdb))
        if self.error:
            raise self.error
        return {"id": int(tvdb), "averageRuntime": 44, "status": self.status} if tvdb in self.shows else None

    def episodes(self, show_id):
        return [{"name": f"T {s}x{n}", "season": s, "number": n, "type": "regular", "airdate": "2011-01-03", "runtime": 44}
                for s, n in self.shows[str(show_id)]]


class FakePlex:
    def __init__(self):
        self.titles, self.error = {}, None

    def episodes(self, folder):
        if self.error:
            raise self.error
        return {f: v for f, v in self.titles.items() if f.startswith(folder + "/")}


def ep(key, on_nas=True, **kw):
    return Episode(**{**dict(key=key, on_nas=on_nas, quality=HD if on_nas else replace(HD, group=""), size=500 if on_nas else None,
                             file=f"Season {key[1:3]}/Example Show - {key} [1080p BluRay x264 DTS 5.1]-GRP.mkv" if on_nas else "",
                             release=f"Example.Show.{key}.1080p.BluRay.x264.DTS.5.1-GRP" if on_nas else ""), **kw})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        disks = {d: os.path.join(self.tmp, d) for d in ("Disk2", "Disk3")}
        for r in (TV, AUTO, TV3, AWAY):
            os.makedirs(r.replace("/queue", self.tmp))
        lib = LibraryMap(f"{disks['Disk2']}/TV-Shows>/tv>/data/tv|{disks['Disk2']}/tv-automated>/auto>/data/auto")
        self.paths = Paths({f"/queue/{d}": p for d, p in disks.items()}, {}, lib)
        self.now, self.watching, self.log = 1_800_000_000.0, False, []
        self.sonarr, self.tvmaze, self.plex = FakeSonarr(), FakeTVMaze(), FakePlex()
        roots = lambda: Roots([], [TV, AUTO, TV3, AWAY])
        self.ctx = NfoContext(store=self.store, relay=None, qbit=None, paths=self.paths, roots=roots, plex=self.plex,
                              log=self.log.append, streaming=lambda: self.watching, clock=lambda: self.now)
        self.lists = self.ctx.lists = Lists(self.ctx, self.sonarr, self.tvmaze)
        self.writer = NfoWriter(self.store, roots, None, None, self.log.append, clock=lambda: self.now, paths=self.paths,
                                streaming=lambda: self.watching, lists=self.lists)

    def nfo(self, target):
        return os.path.join(self.paths.to_host(target), "tvshow.nfo")

    def put(self, target, *episodes, tvdb="100001", links=(), **kw):
        """A show's folder with its tvshow.nfo, in the index as the writer leaves it."""
        doc = ShowDoc(title="Example Show", year=2009, ids=[UniqueId("tvdb", tvdb, "true")] if tvdb else [],
                      links=list(links), **kw)
        for e in episodes:
            n = int(e.key[1:3])
            if not doc.seasons or doc.seasons[-1].number != n:
                doc.seasons.append(Season(number=n, folder=f"Season {n:02d}"))
            doc.seasons[-1].episodes.append(e)
        os.makedirs(os.path.dirname(self.nfo(target)), exist_ok=True)
        self.save(target, doc)
        self.store.nfo_index(target, "show", None, "", 1, 1)
        self.store.nfo_ids_set(target, [f"tvdb://{tvdb}"] if tvdb else [])
        return target

    def save(self, target, doc):
        with open(self.nfo(target), "wb") as f:
            f.write(render(doc))

    def doc(self, target=SHOW):
        return read_doc(self.nfo(target))

    def off(self, target=SHOW):
        return {e.key: e.missing for s in self.doc(target).seasons for e in s.episodes if not e.on_nas}

    def counts(self, target=SHOW):
        return json.loads(self.store.nfo_item(target)["missing"] or "{}")

    def pending(self, kind="episodes"):
        return [r["target"] for r in self.store.nfo_due(self.now, 100) if r["kind"] == kind]

    def refresh(self):
        """One refresh, then the writer until nothing is due."""
        self.lists.tick()
        for _ in range(5):
            self.now += 1
            self.writer.tick()

    def edit(self, target, key, missing):
        """The owner changes one entry by hand."""
        doc = self.doc(target)
        next(e for s in doc.seasons for e in s.episodes if e.key == key).missing = missing
        self.save(target, doc)


class Refresh(Base):
    def test_sonarr_shows_use_sonarr_and_others_tvmaze(self):
        self.put(SHOW, ep("S01E01"))
        self.put(f"{TV}/Other Show", ep("S01E01"), tvdb="100002")
        self.put(f"{TV}/Unknown Show", ep("S01E01"), tvdb="100003")
        self.sonarr.add(7, 100001, "/tv/Example Show", (1, 1), (1, 2))
        self.tvmaze.shows["100002"] = [(1, 1), (1, 2), (1, 3)]
        self.refresh()
        self.assertEqual([(self.doc(t).episode_list, self.off(t)) for t in (SHOW, f"{TV}/Other Show", f"{TV}/Unknown Show")],
                         [("sonarr", {"S01E02": ""}), ("tvmaze", {"S01E02": "", "S01E03": ""}), ("none", {})])
        self.assertEqual(self.sonarr.calls.count(("series", None)), 1, "read once a tick")

    def test_a_show_sonarr_knows_in_another_root_uses_its_list(self):
        self.put(SHOW, ep("S01E01"))
        self.sonarr.add(7, 100001, "/auto/Example Show", (1, 1), (1, 2))
        self.refresh()
        self.assertEqual((self.doc().episode_list, self.tvmaze.calls), ("sonarr", []))

    def test_another_show_sonarr_has_in_the_folder_is_not_its_list(self):
        self.put(SHOW, ep("S01E01"))
        self.sonarr.add(7, 999, "/tv/Example Show", (1, 1), (1, 2), (1, 3))         # the same name, another show
        self.sonarr.series[0]["imdbId"] = "tt9900009"
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        self.assertEqual((self.doc().episode_list, self.off()), ("tvmaze", {"S01E02": ""}))
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual([m for m in self.log if "another show" in m],
                         [f"nfo: Sonarr has another show in {SHOW}: Example Show (2009), tvdb 999 and not 100001"], "said once")
        self.sonarr.add(8, 100001, "/auto/Example Show", (1, 1))
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual((self.doc().episode_list, self.off()), ("sonarr", {}), "the right one, wherever Sonarr has it")

    def test_a_show_with_no_id_to_compare_takes_sonarrs_list_only_when_title_and_year_agree(self):
        for ids, theirs, source in (([], {}, "sonarr"), ([], {"year": 2001}, "none"), ([], {"title": "Another Show"}, "none"),
                                    ([UniqueId("imdb", "tt9900001")], {}, "sonarr"),
                                    ([UniqueId("imdb", "tt9900001")], {"imdbId": "tt9900002"}, "none")):
            with self.subTest(ids=ids, theirs=theirs):
                self.put(SHOW, ep("S01E01"), tvdb="")
                doc = self.doc()
                doc.ids = ids
                self.save(SHOW, doc)
                self.sonarr.series.clear()
                self.sonarr.add(7, 999, "/tv/Example Show", (1, 1), (1, 2))
                self.sonarr.series[0].update(theirs)
                self.now += 8 * DAY
                self.refresh()
                self.assertEqual(self.store.nfo_list(SHOW)["source"], source)
        self.assertEqual([m.split(": ", 2)[2] for m in self.log if "another show" in m],
                         ["Example Show (2001), with no id to compare"], "once a folder")

    def test_what_another_shows_list_wrote_goes_once_the_right_one_is_in(self):
        self.put(SHOW, ep("S01E01"), tvdb="100001")
        self.sonarr.add(7, 100001, "/tv/Example Show", (1, 1), (1, 2), (1, 3))
        self.sonarr.titles[1, 1], self.sonarr.aired[1, 1] = "Of the other show", "2010-05-05"
        self.refresh()
        said = lambda: next((e.title, e.aired) for s in self.doc().seasons for e in s.episodes if e.on_nas)
        self.assertEqual((said(), sorted(self.off())), (("Of the other show", "2010-05-05"), ["S01E02", "S01E03"]))
        self.sonarr.series[0]["tvdbId"] = 999
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual((said(), self.off(), self.counts()["n"]), (("T 1x1", "2011-01-03"), {"S01E02": ""}, 1))
        body = self.store.nfo_list(SHOW)["body"]
        self.now += 8 * DAY
        self.lists.tick()
        self.writer.tick()
        self.assertEqual(json.loads(self.store.nfo_list(SHOW)["body"])["was"], json.loads(body)["was"],
                         "kept while nothing changes: the writer may not have come to it yet")

    def test_stale_lists_refresh_and_queue_an_episodes_row(self):
        self.put(SHOW, ep("S01E01"))
        self.sonarr.add(7, 100001, "/tv/Example Show", (1, 1))
        self.assertEqual((self.lists.tick(), self.pending()), (1, [SHOW]))
        self.writer.tick()
        self.now += 6 * DAY
        self.assertEqual((self.lists.tick(), self.pending()), (0, []), "a week, not less")
        self.sonarr.episodes[7].append((1, 2))
        self.now += DAY
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": ""})

    def test_a_running_show_is_asked_for_every_day_an_ended_one_every_week(self):
        self.put(SHOW, ep("S01E01"))
        self.put(f"{TV}/Other Show", ep("S01E01"), tvdb="100002")
        self.put(f"{TV}/Unknown Show", ep("S01E01"), tvdb="100003")
        self.sonarr.add(7, 100001, "/tv/Example Show", (1, 1))
        self.sonarr.series[0]["status"] = "continuing"
        self.tvmaze.shows["100002"] = [(1, 1)]
        self.assertEqual(self.lists.tick(), 3)
        self.assertEqual([self.lists.get(t)[0].ended for t in (SHOW, f"{TV}/Other Show")], [False, True])
        self.now += DAY - 1
        self.assertEqual(self.lists.tick(), 0, "a day, not less")
        self.now += 1
        self.tvmaze.calls.clear()
        self.assertEqual((self.lists.tick(), self.tvmaze.calls), (1, []), "the one that runs")
        self.now += 6 * DAY
        self.assertEqual(self.lists.tick(), 3)

    def test_an_ended_show_that_gets_a_date_is_asked_for_daily_until_it_has_aired(self):
        day = lambda ago: datetime.datetime.fromtimestamp(self.now - ago * DAY, datetime.timezone.utc).strftime("%Y-%m-%d")
        self.put(SHOW, ep("S01E01"))
        self.sonarr.add(7, 100001, "/tv/Example Show", (1, 1), (1, 2))
        self.sonarr.aired[1, 2] = day(-1)
        got = []
        for _ in range(4):
            self.refresh()
            got.append((self.lists.get(SHOW)[0].ended, self.off()))
            self.now += DAY
        self.assertEqual(got, [(False, {}), (False, {}), (False, {}), (True, {"S01E02": ""})],
                         "its last episode is listed as missing before the show is left for a week")
        self.assertEqual(self.lists.tick(), 0)

    def test_lists_kept_before_they_said_so_are_all_asked_for_again_once(self):
        shows = [self.put(f"{TV}/Show {i:02d}", ep("S01E01"), tvdb=str(200000 + i)) for i in range(25)]
        self.tvmaze.shows.update({str(200000 + i): [(1, 1)] for i in range(24)})        # the last is in neither source
        self.lists.tick()
        self.lists.tick()
        for t in shows[:24]:                    # as they were kept before
            body = json.loads(self.store.nfo_list(t)["body"])
            del body["ended"]
            self.store.nfo_list_set(t, body=json.dumps(body))
        self.store.put(FILLED_KEY, None)
        self.now += 60
        self.assertIsNone(self.lists.get(shows[0])[0].ended, "not known yet")
        self.assertEqual([self.lists.tick() for _ in range(3)], [20, 5, 0], "at the usual pace, then weekly again")
        self.assertEqual({self.lists.get(t)[0].ended for t in shows[:24]}, {True})

    def test_a_list_that_fails_while_all_are_asked_for_again_waits_its_hour(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1)]
        self.lists.tick()
        self.store.put(FILLED_KEY, None)
        self.tvmaze.error = ListUnavailable("TVmaze answered 429")
        self.assertEqual(self.lists.tick(), 0)
        calls = len(self.tvmaze.calls)
        self.lists.tick()
        self.assertEqual(len(self.tvmaze.calls), calls)
        self.now += 3601
        self.tvmaze.error = None
        self.assertEqual(self.lists.tick(), 1)

    def test_never_fetched_shows_come_first_and_twenty_a_tick(self):
        self.put(SHOW, ep("S01E01"))
        self.lists.tick()
        self.now += 8 * DAY
        for i in range(25):
            self.put(f"{TV}/Show {i:02d}", ep("S01E01"), tvdb=str(200000 + i))
        self.assertEqual(self.lists.tick(), 20)
        self.assertNotIn(("100001", ""), self.tvmaze.calls[1:])
        self.lists.tick()
        self.assertIn(("100001", ""), self.tvmaze.calls[1:])

    def test_a_failed_lookup_keeps_the_last_list(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        self.now += 8 * DAY
        self.tvmaze.error = ListUnavailable("TVmaze answered 429")
        self.assertEqual((self.lists.tick(), self.pending()), (0, []))
        self.assertEqual([r.key for r in self.lists.get(SHOW)[0].episodes], ["S01E01", "S01E02"])
        self.assertEqual(self.off(), {"S01E02": ""})
        calls = len(self.tvmaze.calls)
        self.lists.tick()
        self.assertEqual(len(self.tvmaze.calls), calls, "not asked again within the hour")
        self.now += 3601
        self.tvmaze.error = None
        self.assertEqual(self.lists.tick(), 1)

    def test_one_failure_leaves_that_source_alone_for_the_tick(self):
        for i in range(3):
            self.put(f"{TV}/Maze {i}", ep("S01E01"), tvdb=str(200000 + i))
            self.put(f"{TV}/Sonarr {i}", ep("S01E01"), tvdb=str(300000 + i))
            self.sonarr.add(i, 300000 + i, f"/tv/Sonarr {i}", (1, 1))
        self.tvmaze.error = ListUnavailable("TVmaze answered 429")
        self.assertEqual((self.lists.tick(), len(self.tvmaze.calls)), (3, 1), "Sonarr's three still come")
        self.sonarr.down, self.sonarr.calls, self.tvmaze.error = {"series"}, [], None
        self.now += 8 * DAY
        self.assertEqual((self.lists.tick(), self.sonarr.calls), (0, [("series", None)]), "whose show it is, is unknown")

    def test_plex_down_keeps_the_last_list(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1)]
        self.plex.error = OSError("refused")
        self.assertEqual((self.lists.tick(), self.pending(), self.lists.get(SHOW)[0]), (0, [], None))

    def test_nothing_is_refreshed_while_streaming(self):
        self.put(SHOW, ep("S01E01"))
        self.watching = True
        self.assertEqual((self.lists.tick(), self.sonarr.calls, self.tvmaze.calls), (0, [], []))

    def test_the_list_is_matched_to_plexs_titles(self):
        self.put(SHOW, ep("S01E01"), ep("S02E00"))
        self.tvmaze.shows["100001"] = [(1, 1), (0, 3)]
        name = "Example Show - %s [1080p BluRay x264 DTS 5.1]-GRP.mkv"
        self.plex.titles = {f"{SHOW}/Season 02/{name % 'S02E00'}": ((2, 0, "T 0x3", "2011-01-03"),)}
        self.refresh()
        self.assertEqual((self.off(), self.doc().seasons[1].episodes[0].listed), ({}, "S00E03"))

    def test_an_arrival_off_the_list_makes_its_show_due_once_a_day(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1)]
        self.refresh()

        def arrive(key):
            doc = self.doc()
            doc.seasons[0].episodes.append(ep(key))
            self.save(SHOW, doc)
            self.store.nfo_enqueue(*queue.mark(SHOW, self.now))
            self.writer.tick()
        arrive("S01E02")
        self.assertEqual(self.lists.tick(), 0, "asked less than a day ago")
        self.now += DAY + 1
        arrive("S01E03")
        self.assertEqual(self.lists.tick(), 1)
        self.writer.tick()
        self.assertEqual(self.lists.tick(), 0)


class Written(Base):
    def test_a_hand_confirmed_entry_survives_a_refresh(self):
        self.put(SHOW, ep("S01E01"), ep("S01E09"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (1, 3)]
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": "unconfirmed", "S01E03": "unconfirmed"})
        self.edit(SHOW, "S01E02", "")
        self.store.nfo_enqueue(*queue.reread(SHOW, f"{SHOW}/tvshow.nfo", size=1))
        self.writer.tick()
        self.assertEqual((self.off(), self.counts()["n"], self.doc().summary.missing),
                         ({"S01E02": "", "S01E03": "unconfirmed"}, 1, 1), "and it counts at once")
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": "", "S01E03": "unconfirmed"})

    def test_a_write_before_the_reread_keeps_the_hand_edit(self):
        self.put(SHOW, ep("S01E01"), ep("S01E09"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        self.edit(SHOW, "S01E02", "")
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": ""})

    def test_a_pin_goes_when_its_episode_lands(self):
        self.put(SHOW, ep("S01E01"), ep("S01E09"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        self.edit(SHOW, "S01E02", "")
        self.store.nfo_enqueue(*queue.episodes(SHOW, "a"))
        self.writer.tick()
        self.assertEqual(self.lists.get(SHOW)[1], {"S01E02": ""})
        self.put(SHOW, ep("S01E01"), ep("S01E02"), ep("S01E09"))
        self.store.nfo_enqueue(*queue.episodes(SHOW, "b"))
        self.writer.tick()
        self.assertEqual(self.lists.get(SHOW)[1], {})

    def test_a_mark_made_by_hand_is_followed_at_the_reread(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        doc = self.doc()
        doc.cuts = "kept"
        self.save(SHOW, doc)
        self.store.nfo_enqueue(*queue.reread(SHOW, f"{SHOW}/tvshow.nfo", size=1))
        self.writer.tick()
        self.assertEqual((self.off(), self.counts()["n"]), ({}, 0))

    def test_a_hand_confirmed_entry_survives_while_another_folder_cannot_be_read(self):
        self.put(SHOW, ep("S01E01"), ep("S01E09"))
        auto = self.put(f"{AUTO}/Example Show", ep("S01E08"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (1, 3)]
        self.refresh()
        good = self.doc(auto)
        with open(self.nfo(auto), "w") as f:
            f.write("<tvshow><broken")
        self.edit(SHOW, "S01E02", "")
        self.store.nfo_enqueue(*queue.mark(SHOW, self.now))
        self.writer.tick()
        self.save(auto, good)
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": "", "S01E03": "unconfirmed"})

    def test_a_mark_waits_for_its_shows_first_file(self):
        new = f"{TV}/New Show"
        self.store.nfo_enqueue(*queue.mark(new, self.now, wanted="S01"))
        for days in range(4):                       # its folder isn't there yet
            self.now += DAY
            self.writer.tick()
        os.makedirs(os.path.dirname(self.nfo(new)))
        self.now += DAY
        self.writer.tick()                          # there, and empty
        file = f"{new}/Season 01/Example Show - S01E01 [1080p BluRay x264 DTS 5.1]-GRP.mkv"
        os.makedirs(os.path.dirname(self.paths.to_host(file)))
        with open(self.paths.to_host(file), "wb") as f:
            f.write(b"x")
        self.now += DAY
        self.store.nfo_enqueue(*queue.process(new, file, "arrived"))
        self.writer.tick()
        self.assertEqual((self.doc(new).wanted, [e.key for e in self.doc(new).seasons[0].episodes]), ("S01", ["S01E01"]))

    def test_a_mark_for_a_show_that_never_comes_fails_after_a_month_and_says_so(self):
        for name, folder in (("No Folder", False), ("Empty Folder", True)):
            with self.subTest(name):
                new = f"{TV}/{name}"
                if folder:
                    os.makedirs(os.path.dirname(self.nfo(new)))
                self.store.nfo_enqueue(*queue.mark(new, self.now, wanted="S01"))
                states = []
                for days in (0, 29, 2):
                    self.now += days * DAY
                    self.writer.tick()
                    states.append(self.store._rows("SELECT state FROM nfo_queue WHERE target=?", (new,))[0]["state"])
                self.assertEqual(states, ["waiting", "waiting", "failed"])
                self.assertEqual(len([line for line in self.log if new in line and "30 days" in line]), 1, self.log)

    def test_a_mark_row_sets_wanted_and_cuts(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (2, 1)]
        self.refresh()
        self.store.nfo_enqueue(*queue.mark(SHOW, self.now, wanted="S01"))
        self.writer.tick()
        self.assertEqual((self.doc().wanted, self.off()), ("S01", {"S01E02": ""}))
        self.now += 1
        self.store.nfo_enqueue(*queue.mark(SHOW, self.now, cuts="kept"))
        self.writer.tick()
        self.assertEqual((self.doc().wanted, self.doc().cuts, self.off()), ("S01", "kept", {}))

    def test_the_index_carries_missing_counts_and_bytes(self):
        name = "Example.Show.%s.1080p.BluRay.x264.DTS.5.1-GRP"

        def link(i, covers, size, kind):
            return Link(id=f"L{i}", kind=kind, covers=covers, infohash=str(i) * 40, name=name % covers, size=size,
                        status="alive", match="exact", quality=Quality.from_release(parse_release(name % covers)))
        self.put(SHOW, ep("S01E01"), ep("S02E01", file="Season 02/Example Show S02 Film Cut.mkv"),
                 links=[link(1, "S01", 4000, "season-pack"), link(2, "S01E02", 900, "episode")])
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (1, 3), (1, 4), (2, 1), (2, 2), (3, 1)]
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": "", "S01E03": "", "S01E04": "", "S02E02": "unconfirmed", "S03E01": ""})
        self.assertEqual(self.counts(), {"n": 4, "linked": 3, "bytes": 900 + 1000 + 1000, "unconfirmed": 1})

    def test_a_link_found_for_a_missing_episode_is_saved_for_its_key_and_counts(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (1, 3)]
        self.refresh()
        self.assertEqual(self.counts(), {"n": 2, "linked": 0, "bytes": 0, "unconfirmed": 0})
        name = "Example.Show.S01E02.1080p.BluRay.x264.DTS.5.1-AAA"
        rows = [{"query": "Example Show S01E02", "site": "apibay", "error": "", "results": [
            {"name": name, "infohash": "a" * 40, "seeders": 9, "leechers": 1, "size": 700}]}]
        found, now = {}, datetime.datetime.fromtimestamp(self.now, datetime.timezone.utc)
        search._handle(self.ctx, "Example Show S01E02", rows, [[SHOW, "S01E02", "episode", ""]], now, False, found)
        self.assertEqual({k: v["matched"] for k, v in found.items() if k[0] == SHOW}, {(SHOW, "S01E02"): True})
        search._flush(self.ctx, found, now)
        self.writer.tick()
        doc = self.doc()
        self.assertEqual([(ln.name, ln.covers, ln.match) for ln in doc.links], [(name, "S01E02", "exact")])
        e = doc.seasons[0].episodes[1]
        self.assertEqual((e.key, e.on_nas, e.covered_by), ("S01E02", False, doc.links[0].id))
        self.assertEqual(self.counts(), {"n": 2, "linked": 1, "bytes": 700, "unconfirmed": 0})
        self.assertIsNotNone(self.store.nfo_item(SHOW)["redownload"], "scored, the missing ones with the rest")

    def test_a_show_in_both_tv_roots_is_matched_by_its_ids(self):
        self.put(SHOW, ep("S01E01"), ep("S01E02"))
        auto = self.put(f"{AUTO}/Example Show (2009)", ep("S01E03"))
        self.put(f"{AUTO}/Other Show", ep("S01E01"), tvdb="100002")
        self.assertEqual(self.lists.siblings(SHOW, self.doc()), (auto,))
        self.assertEqual(self.lists.siblings(auto, self.doc(auto)), (SHOW,))
        self.tvmaze.shows["100001"] = [(1, n) for n in range(1, 5)]
        self.refresh()
        self.assertEqual((self.off(), self.off(auto)), ({"S01E04": ""}, {}))
        # it lands in the automated root: the manual folder's entry goes without another refresh
        self.put(auto, ep("S01E03"), ep("S01E04"))
        self.store.nfo_enqueue(*queue.mark(auto, self.now))
        for _ in range(3):
            self.now += 1
            self.writer.tick()
        self.assertEqual((self.off(), self.pending()), ({}, []), "and the two do not wake each other for ever")

    def test_a_removed_file_with_no_release_name_keeps_its_quality(self):
        old = Quality(resolution="480p", source="DVDRip", source_from="name")       # Plex never listed it
        self.put(SHOW, ep("S01E01"), ep("S01E02", quality=old, release=""))
        file = self.doc().seasons[0].episodes[1].file
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        self.store.nfo_enqueue(*queue.removed(SHOW, f"{SHOW}/{file}"))
        self.refresh()
        e = self.doc().seasons[0].episodes[1]
        self.assertEqual((e.on_nas, e.missing, e.quality, e.release),
                         (False, "", old, "Example Show - S01E02 [1080p BluRay x264 DTS 5.1]-GRP"))

    def test_two_folders_under_one_root_are_one_show(self):
        self.put(SHOW, ep("S01E01"))
        second = self.put(f"{TV}/Example Show Season 2", ep("S02E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (2, 1)]
        self.refresh()
        self.assertEqual((self.off(), self.off(second)), ({"S01E02": ""}, {}))

    def test_a_special_version_of_a_show_is_a_show_of_its_own(self):
        self.put(SHOW, ep("S01E01"))
        longer = self.put(f"{AUTO}/Example Show Extended", ep("S01E01"), ep("S01E02"), edition="Extended Episodes")
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (1, 3)]
        self.refresh()
        self.assertEqual((self.off(), self.off(longer)), ({"S01E02": "", "S01E03": ""}, {"S01E03": "unconfirmed"}))

    def test_a_folder_that_only_knows_the_shows_imdb_id_is_the_same_show(self):
        self.put(SHOW, ep("S01E01"))
        auto = self.put(f"{AUTO}/Example Show", ep("S01E02"), tvdb="")
        for target, ids in ((SHOW, [UniqueId("tvdb", "100001"), UniqueId("imdb", "tt9900001")]), (auto, [UniqueId("imdb", "tt9900001")])):
            doc = self.doc(target)
            doc.ids = ids
            self.save(target, doc)
            self.store.nfo_ids_set(target, [f"{i.type}://{i.value}" for i in ids])
        self.assertEqual((self.lists.siblings(SHOW, self.doc()), self.lists.siblings(auto, self.doc(auto))), ((auto,), (SHOW,)))

    def test_files_whose_names_number_nothing_are_what_plex_says(self):
        loose = [ep("", file=f"Season 01/[Group] Example Show - 0{n} [1080p].mkv", quality=replace(HD, runtime="2640")) for n in (2, 3)]
        self.put(SHOW, ep("S01E01"), extras=loose)
        self.tvmaze.shows["100001"] = [(1, n) for n in (1, 2, 3, 4)]
        self.refresh()
        self.assertEqual(self.off(), dict.fromkeys(("S01E02", "S01E03", "S01E04"), "unconfirmed"), "Plex says nothing")
        self.plex.titles = {f"{SHOW}/{e.file}": ((1, n, f"T 1x{n}", "2011-01-03"),) for n, e in zip((2, 3), loose)}
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual((self.off(), [e.file for e in self.doc().extras]), ({"S01E04": ""}, [e.file for e in loose]))

    def test_a_new_file_with_no_number_makes_its_show_due_once(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1)]
        self.refresh()
        doc = self.doc()
        doc.extras.append(ep("", file="Season 01/[Group] Example Show - 02 [1080p].mkv"))
        self.save(SHOW, doc)
        self.now += DAY + 1
        self.store.nfo_enqueue(*queue.mark(SHOW, self.now))
        self.writer.tick()
        self.assertEqual(self.lists.tick(), 1)
        self.now += DAY + 1
        self.writer.tick()
        self.assertEqual(self.lists.tick(), 0, "asked about it already")

    def test_an_episode_sonarr_has_a_file_for_is_not_missing_before_the_nfo_has_it(self):
        self.put(SHOW, ep("S01E01"))
        self.sonarr.add(7, 100001, "/tv/Example Show", (1, 1), (1, 2), (1, 3))
        self.sonarr.files[1, 2] = "/data/tv/Example Show/Season 01/just arrived.mkv"
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": "unconfirmed", "S01E03": ""})

    def test_an_episode_is_missing_only_once_its_air_date_is_over_everywhere(self):
        self.put(SHOW, ep("S01E01"))
        self.sonarr.add(7, 100001, "/tv/Example Show", (1, 1), (1, 2), (1, 3), (1, 4))
        day = lambda ago: datetime.datetime.fromtimestamp(self.now - ago * DAY, datetime.timezone.utc).strftime("%Y-%m-%d")
        self.sonarr.aired.update({(1, 2): day(2), (1, 3): day(1), (1, 4): day(0)})      # the NAS's day starts hours before
        self.refresh()
        self.assertEqual(self.off(), {"S01E02": ""})

    def test_two_manual_roots_hold_the_missing_entries_once(self):
        self.put(SHOW, ep("S01E01"))
        third = self.put(f"{TV3}/Example Show", ep("S02E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (2, 1)]
        self.refresh()
        self.assertEqual((self.off(), self.off(third)), ({"S01E02": ""}, {}))

    def test_an_unreadable_sibling_stops_the_check(self):
        self.put(SHOW, ep("S01E01"))
        auto = self.put(f"{AUTO}/Example Show", ep("S01E02"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        with open(self.nfo(auto), "w") as f:
            f.write("<tvshow><broken")
        self.refresh()
        self.assertEqual(self.off(), {}, "what it holds is unknown")

    def test_a_show_being_brought_back_has_nothing_missing(self):
        self.put(SHOW, ep("S01E01", on_nas=False), ep("S01E02", on_nas=False))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (1, 3)]
        self.ctx.bringing = lambda: {SHOW}
        self.refresh()
        self.assertEqual((self.off(), self.counts()["n"]), ({"S01E01": "offloaded", "S01E02": "offloaded"}, 0))

    def test_a_show_under_an_offloaded_root_has_nothing_missing(self):
        away = self.put(f"{AWAY}/Example Show", ep("S01E01", on_nas=False))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        self.assertEqual(self.off(away), {"S01E01": "offloaded"})

    def test_a_moved_show_keeps_its_list_and_counts(self):
        self.put(SHOW, ep("S01E01"), ep("S01E09"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2), (1, 3)]
        self.refresh()
        self.edit(SHOW, "S01E02", "")
        self.store.nfo_enqueue(*queue.episodes(SHOW, "a"))
        self.writer.tick()
        new = f"{TV3}/Example Show"
        os.rename(self.paths.to_host(SHOW), self.paths.to_host(new))
        self.store.nfo_enqueue(*queue.moved(SHOW, SHOW, new, True))
        self.writer.tick()
        self.assertEqual((len(self.lists.get(new)[0].episodes), self.lists.get(new)[1]), (3, {"S01E02": ""}))
        self.assertEqual((self.counts(new)["n"], self.lists.get(SHOW)), (1, (None, {})))

    def test_an_unchanged_show_is_not_written_again(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.refresh()
        before = os.stat(self.nfo(SHOW)).st_mtime_ns
        self.now += 8 * DAY
        self.refresh()
        self.assertEqual((self.doc().episode_list, os.stat(self.nfo(SHOW)).st_mtime_ns), ("tvmaze", before))

    def test_a_show_with_no_list_yet_is_left_as_it_is(self):
        self.put(SHOW, ep("S01E01"), ep("S01E05", on_nas=False))
        self.store.nfo_enqueue(*queue.mark(SHOW, self.now))
        self.writer.tick()
        self.assertEqual((self.doc().episode_list, self.off()), ("", {"S01E05": ""}))

    def test_episode_rows_wait_during_a_stream(self):
        self.put(SHOW, ep("S01E01"))
        self.tvmaze.shows["100001"] = [(1, 1), (1, 2)]
        self.lists.tick()
        self.watching = True
        self.assertEqual((self.writer.tick(), self.off()), (0, {}), "each write makes Plex scan the folder")
        self.watching = False
        self.writer.tick()
        self.assertEqual(self.off(), {"S01E02": ""})

    def test_a_list_that_breaks_never_stops_the_writer(self):
        self.put(SHOW, ep("S01E01"))

        def broken(*a):
            raise RuntimeError("no")
        self.lists.apply = self.lists.saved = broken
        self.store.nfo_enqueue(*queue.mark(SHOW, self.now, wanted="S01"))
        self.writer.tick()
        self.assertEqual((self.doc().wanted, self.store.nfo_due(self.now, 10)), ("S01", []))
        self.assertTrue(any("RuntimeError" in line for line in self.log))


class Database(unittest.TestCase):
    def test_an_older_database_gains_the_column_once(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        path = os.path.join(tmp, "s.db")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE nfo_items (path TEXT PRIMARY KEY, kind TEXT NOT NULL, redownload INTEGER, "
                   "reason TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0, mtime REAL NOT NULL DEFAULT 0, "
                   "written REAL NOT NULL DEFAULT 0)")
        db.execute("INSERT INTO nfo_items (path, kind) VALUES ('/queue/Disk2/TV-Shows/Example Show', 'show')")
        db.commit()
        db.close()
        for _ in range(2):
            store = Store(path)
            self.assertEqual([i["missing"] for i in store.nfo_items()], [""])
        store.nfo_index("/queue/Disk2/TV-Shows/Example Show", "show", None, "", 1, 1, '{"n": 1}')
        self.assertEqual(Store(path).nfo_items()[0]["missing"], '{"n": 1}')


if __name__ == "__main__":
    unittest.main()
