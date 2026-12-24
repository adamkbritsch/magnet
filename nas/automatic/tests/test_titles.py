"""Every title that is on the NAS, once, as Magnet's screens read it (made-up titles only)."""
import datetime as dt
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
from automatic.decider.goal import Goals
from automatic.nfo.doc import Episode, Keep, MadeFrom, MovieDoc, Season, ShowDoc, UniqueId, Version, render
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.service import NfoContext
from automatic.seasons import LibraryMap
from automatic.store import Store
from automatic.titles import Titles

GB = 10 ** 9
OWN_FILMS, FILMS, OWN_SHOWS, SHOWS = (f"/queue/Disk2/{d}" for d in ("Movies", "movies-automated", "TV-Shows", "tv-automated"))
BAY, SHOW = "Quiet Bay (2015)", "Made Up Show (2019)"


def a_film(title="Quiet Bay", year=2015, imdb="tt0000015", **version):
    return MovieDoc(title=title, year=year, ids=[UniqueId("imdb", imdb)] if imdb else [],
                    versions=[Version(**{"file": f"{title} ({year}).mkv", "size": 20 * GB, **version})])


def a_show(seasons=(1, 2), **episode):
    eps = lambda n: [Episode(**{"key": f"S{n:02d}E{e:02d}", "file": f"Season {n:02d}/{e}.mkv", "size": 2 * GB, **episode}) for e in (1, 2)]
    return ShowDoc(title="Made Up Show", year=2019, ids=[UniqueId("tvdb", "111")], seasons=[Season(n, f"Season {n:02d}", eps(n)) for n in seasons])


class Library(unittest.TestCase):
    """Made-up titles in each kind of folder, indexed as the writer does it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store, self.read = Store(os.path.join(self.tmp, "s.db")), []
        self.addCleanup(self.store.close)
        self.addCleanup(self.store._db.close)
        self.paths = Paths({f"/queue/{v}": os.path.join(self.tmp, v) for v in ("Disk2", "Disk3")}, {}, LibraryMap(""))
        self.ctx = NfoContext(store=self.store, relay=None, qbit=None, paths=self.paths, roots=lambda: Roots([OWN_FILMS, FILMS], [OWN_SHOWS, SHOWS]),
                              plex=None, log=lambda m: None, streaming=lambda: False, clock=lambda: 1_800_000_000.0)
        real = self.ctx.read
        self.ctx.read = lambda folder: (self.read.append(folder), real(folder))[1]
        self.day = dt.date(2027, 1, 15)
        self.titles = Titles(self.ctx, today=lambda: self.day)
        self.titles.warm()                                  # nothing to read yet

    def add(self, folder, doc):
        kind, name = ("movie", "movie.nfo") if isinstance(doc, MovieDoc) else ("show", "tvshow.nfo")
        disk = self.paths.to_disk(f"{folder}/{name}")
        os.makedirs(os.path.dirname(disk), exist_ok=True)
        with open(disk, "wb") as f:
            f.write(render(doc))
        st = os.stat(disk)
        self.store.nfo_index(folder, kind, None, "", st.st_size, st.st_mtime)
        return folder

    def rows(self):
        return self.titles.listed()["titles"]

    def room(self):
        return self.titles.room()["volumes"]

    def got(self, *keys):
        rows = self.rows()
        self.assertEqual(len(rows), 1, rows)
        return tuple(rows[0][k] for k in keys)


class Rows(Library):
    def test_a_film_in_the_owners_own_folder_stays(self):
        folder = self.add(f"{OWN_FILMS}/{BAY}", a_film())
        self.assertEqual(self.got("id", "folders", "kind", "title", "year", "edition", "home", "volume", "size", "made"),
                         (folder, [folder], "movie", "Quiet Bay", 2015, "", "staying", "/queue/Disk2", 20 * GB, False))

    def test_a_show_in_an_automated_folder_visits(self):
        self.add(f"{SHOWS}/{SHOW}", a_show())
        self.assertEqual(self.got("kind", "home", "size"), ("show", "visiting", 8 * GB))

    def test_a_file_with_two_episodes_counts_once(self):
        self.add(f"{SHOWS}/{SHOW}", a_show(seasons=(1,), file="Season 01/both.mkv"))
        self.assertEqual(self.got("size"), (2 * GB,))

    def test_an_episode_that_is_missing_takes_no_room(self):
        doc = a_show(seasons=(1,))
        doc.seasons[0].episodes[1].on_nas = False
        self.add(f"{SHOWS}/{SHOW}", doc)
        self.assertEqual(self.got("size"), (2 * GB,))

    def test_one_made_here_says_so(self):
        self.add(f"{OWN_FILMS}/{BAY}", a_film(made_from=MadeFrom("Release.1", "visionary")))
        self.assertEqual(self.got("made"), (True,))

    def test_one_title_in_two_folders_is_one_row(self):
        visits, own = self.add(f"{SHOWS}/{SHOW}", a_show(seasons=(2,))), self.add(f"/queue/Disk3/TV-Shows/{SHOW}", a_show(seasons=(1,)))
        self.assertEqual(self.got("id", "folders", "home", "volume", "size"), (own, [own, visits], "staying", "/queue/Disk3", 8 * GB))

    def test_it_says_how_much_lies_in_each_folder(self):
        two, one = self.add(f"{SHOWS}/{SHOW}", a_show(seasons=(1, 2))), self.add(f"/queue/Disk3/TV-Shows/{SHOW}", a_show(seasons=(3,)))
        self.assertEqual(self.got("folders", "sizes"), ([one, two], [4 * GB, 8 * GB]))

    def test_a_folder_whose_size_is_not_known_says_so_in_its_place(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        with open(self.paths.to_disk(f"{folder}/movie.nfo"), "w") as f:
            f.write("<movie")
        self.assertEqual(self.got("sizes", "size"), ([None], None))

    def test_a_folder_that_shares_an_id_with_two_others_makes_one_title_of_them(self):
        a, b, both = a_show(seasons=(1,)), a_show(seasons=(2,)), a_show(seasons=(3,))
        b.ids, both.ids = [UniqueId("imdb", "tt0000019")], [UniqueId("tvdb", "111"), UniqueId("imdb", "tt0000019")]
        for name, doc in (("A", a), ("B", b), ("C", both)):
            self.add(f"{SHOWS}/{name}", doc)
        self.assertEqual(self.got("folders"), ([f"{SHOWS}/{name}" for name in "ABC"],))

    def test_two_editions_of_a_film_are_two(self):
        self.add(f"{FILMS}/{BAY}", a_film())
        self.add(f"{FILMS}/{BAY} {{edition-Harbour Cut}}", a_film(edition="Harbour Cut"))
        self.assertEqual([r["edition"] for r in self.rows()], ["", "Harbour Cut"])

    def test_titles_without_ids_are_never_taken_for_one(self):
        self.add(f"{FILMS}/{BAY}", a_film(imdb=""))
        self.add(f"{FILMS}/Gullwing (2022)", a_film(imdb="", title="Gullwing", year=2022))
        self.assertEqual([r["title"] for r in self.rows()], ["Gullwing", "Quiet Bay"], "by name")

    def test_a_nfo_that_cannot_be_read_leaves_its_title_in_the_list(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        with open(self.paths.to_disk(f"{folder}/movie.nfo"), "w") as f:
            f.write("<movie")
        self.assertEqual(self.got("id", "title", "year", "size", "home"), (folder, "Quiet Bay", 2015, None, "visiting"))

    def test_a_nfo_without_a_file_here_is_no_title_of_the_nas(self):
        self.add(f"{SHOWS}/{SHOW}", a_show(on_nas=False, file=""))
        self.assertEqual(self.rows(), [])

    def test_one_the_owner_is_watching_says_until_when(self):
        doc = a_show()
        doc.keeps = [Keep("another", "2026-01-01", "2026-05-01", "magnet"), Keep("watching", "2026-09-15", "2027-01-15", "magnet")]
        self.add(f"{SHOWS}/{SHOW}", doc)
        self.assertEqual(self.got("keep"), ({"why": "watching", "until": "2027-01-15"},), "its last day still counts")
        self.day = dt.date(2027, 1, 16)
        self.assertEqual(self.got("keep"), (None,), "over, though the .nfo didn't change")

    def test_a_reason_in_either_folder_holds_for_the_title(self):
        doc = a_show(seasons=(2,))
        doc.keeps = [Keep("watching", "2026-09-15", "", "magnet")]
        self.add(f"{SHOWS}/{SHOW}", doc), self.add(f"{OWN_SHOWS}/{SHOW}", a_show(seasons=(1,)))
        self.assertEqual(self.got("keep"), ({"why": "watching", "until": ""},))

    def test_a_nfo_is_read_again_only_after_it_changed(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.rows(), self.rows()
        self.assertEqual(self.read, [folder])
        self.add(folder, a_film(size=30 * GB, edition="Harbour Cut"))
        self.assertEqual(self.got("size"), (30 * GB,))
        self.assertEqual(self.read, [folder] * 2)

    def test_the_first_read_waits_before_each_title_while_somebody_streams(self):
        for name in "ABC":
            self.add(f"{FILMS}/{name}", a_film(title=name, imdb=""))
        self.titles, watching, waited = Titles(self.ctx), [False, True, True, False, False], []
        self.ctx.streaming = lambda: watching.pop(0)
        self.titles.warm(wait=lambda: waited.append(len(self.read)))
        self.assertEqual((waited, len(self.read), watching), ([1, 1], 3, []))
        self.rows()
        self.assertEqual(len(self.read), 3, "the first question finds them read")

    def test_until_the_first_read_is_done_a_question_gets_what_was_read_so_far_and_reads_nothing(self):
        for name in "ABC":
            self.add(f"{FILMS}/{name}", a_film(title=name, imdb=""))
        self.titles, asked = Titles(self.ctx), []
        self.ctx.streaming = lambda: asked.append(1)
        self.assertEqual((self.titles.listed(), self.read, asked), ({"titles": [], "reading": True}, [], []), "nor does it ask who streams")
        self.ctx.streaming, seen = lambda: len(self.read) == 1 and not seen, []
        self.titles.warm(wait=lambda: seen.append((self.titles.listed(), self.titles.room())))
        (listed, room), = seen
        self.assertEqual(([r["title"] for r in listed["titles"]], listed["reading"], room["reading"]), (["A"], True, True))
        listed = self.titles.listed()
        self.assertEqual(([r["title"] for r in listed["titles"]], listed["reading"], self.titles.room()["reading"]), (["A", "B", "C"], False, False))

    def test_a_first_read_that_breaks_off_goes_on_where_it_stopped(self):
        for name in "ABC":
            self.add(f"{FILMS}/{name}", a_film(title=name, imdb=""))
        index, streams, asked, said, waits, listed = ["locked", "locked"], ["odd"], [], [], [], self.store.nfo_items

        def items(kind=None):
            if index and not kind:
                raise RuntimeError(index.pop())
            return listed(kind)

        def streaming():
            asked.append(len(self.read))
            if len(self.read) == 1 and streams:
                raise ValueError(streams.pop())
            return False

        def wait():
            with mock.patch.object(self.store, "nfo_items", listed):
                got = self.titles.listed()
            waits.append((len(self.read), [r["title"] for r in got["titles"]], got["reading"]))
        self.titles, self.ctx.streaming, self.ctx.log = Titles(self.ctx), streaming, said.append
        with mock.patch.object(self.store, "nfo_items", items):
            self.titles.warm(wait)
        self.assertEqual(waits, [(0, [], True), (0, [], True), (1, ["A"], True)], "a question in between reads nothing")
        self.assertEqual((len(self.read), asked), (3, [0, 1, 1, 2]), "each once, and what is read isn't gone through again")
        self.assertEqual(["RuntimeError" in said[0], "ValueError" in said[-1], len(said)], [True, True, 2], "each trouble once")
        self.assertEqual((len(self.rows()), self.titles.listed()["reading"]), (3, False))

    def test_one_odd_nfo_ends_neither_the_first_read_nor_the_list(self):
        for name in "ABC":
            self.add(f"{FILMS}/{name}", a_film(title=f"Film {name}", imdb=""))
        said, real = [], self.ctx.read
        self.ctx.log = said.append

        def read(folder):
            if folder.endswith("/B"):
                raise TypeError("odd")
            return real(folder)
        self.ctx.read, self.titles = read, Titles(self.ctx)
        self.titles.warm()
        self.assertEqual([r["title"] for r in self.rows()], ["B", "Film A", "Film C"], "that one by its folder's name")
        self.assertEqual((len(said), "TypeError" in said[0]), (1, True))

    def test_a_volume_that_was_away_for_a_moment_is_read_at_the_next_question(self):
        self.add(f"{FILMS}/{BAY}", a_film())
        real = self.ctx.read
        for away in (mock.Mock(side_effect=OSError("stale")), mock.Mock(return_value=None)):
            self.ctx.read = away
            self.assertEqual(self.got("title", "size"), ("Quiet Bay", None))
        self.ctx.read = real
        self.assertEqual(self.got("title", "size"), ("Quiet Bay", 20 * GB))

    def test_a_title_that_changed_on_a_volume_that_is_away_keeps_what_was_known(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.rows()
        self.add(folder, a_film(size=30 * GB, edition="Harbour Cut"))
        real, self.ctx.read = self.ctx.read, mock.Mock(side_effect=OSError("stale"))
        self.assertEqual(self.got("size", "edition"), (20 * GB, ""))
        self.ctx.read = real
        self.assertEqual(self.got("size", "edition"), (30 * GB, "Harbour Cut"))

    def test_once_all_was_read_a_change_is_read_during_a_stream_too(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.titles.warm()
        self.ctx.streaming = lambda: True
        self.add(folder, a_film(size=30 * GB, edition="Harbour Cut"))
        self.assertEqual((self.got("size"), self.titles.listed()["reading"]), ((30 * GB,), False), "one file, not a thousand")

    def test_once_all_was_read_a_new_title_is_read_during_a_stream_too(self):
        self.titles.warm()
        self.ctx.streaming = lambda: True
        self.add(f"{FILMS}/{BAY}", a_film())
        self.assertEqual((self.got("title"), self.titles.listed()["reading"]), (("Quiet Bay",), False))

    def test_a_folder_that_is_gone_is_forgotten(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.rows()
        self.store.nfo_unindex(folder)
        self.assertEqual((self.rows(), self.titles._read), ([], {}))


class Room(Library):
    """What fills each volume."""

    def setUp(self):
        super().setUp()
        self.disks = {"/queue/Disk2": (1, 1000 * GB, 400 * GB), "/queue/Disk3": (2, 500 * GB, 500 * GB)}     # device, size, free
        self.titles.disk = lambda path: self.disks[path]

    def test_each_volume_says_what_fills_it(self):
        self.add(f"{OWN_FILMS}/{BAY}", a_film())
        self.add(f"{OWN_SHOWS}/{SHOW}", a_show())
        self.add(f"{FILMS}/Gullwing (2022)", a_film(title="Gullwing", year=2022, imdb="tt0000022", size=30 * GB))
        self.assertEqual(self.room(), [
            {"path": "/queue/Disk2", "size": 1000 * GB, "free": 400 * GB, "goal": 90, "episodes": None, "movies": 20 * GB, "shows": 8 * GB, "visiting": 30 * GB, "other": 542 * GB},
            {"path": "/queue/Disk3", "size": 500 * GB, "free": 500 * GB, "goal": 90, "episodes": None, "movies": 0, "shows": 0, "visiting": 0, "other": 0}])

    def test_a_volume_has_the_goal_the_owner_set(self):
        Goals(self.store, self.disks, print).set("/queue/Disk3", 80)
        self.assertEqual([v["goal"] for v in self.room()], [90, 80])

    def test_a_volume_has_the_coming_episodes_as_they_were_last_counted(self):
        Goals(self.store, self.disks, print).expect({"/queue/Disk3": 12 * GB})
        self.assertEqual([v["episodes"] for v in self.room()], [0, 12 * GB], "counted, and none come to the first")

    def test_a_title_on_two_volumes_counts_on_each_for_what_lies_there(self):
        self.add(f"{SHOWS}/{SHOW}", a_show(seasons=(2,)))
        self.add(f"/queue/Disk3/TV-Shows/{SHOW}", a_show(seasons=(1,)))
        self.disks["/queue/Disk3"] = (2, 500 * GB, 400 * GB)
        self.assertEqual([(v["shows"], v["visiting"]) for v in self.room()], [(0, 4 * GB), (4 * GB, 0)])

    def test_a_disk_that_was_changed_just_now_never_shows_less_than_nothing(self):
        self.add(f"{OWN_FILMS}/{BAY}", a_film())
        self.disks["/queue/Disk2"] = (1, 1000 * GB, 990 * GB)
        self.assertEqual(self.room()[0]["other"], 0)

    def test_a_volume_that_cannot_be_read_is_left_out(self):
        def disk(path):
            if path == "/queue/Disk2":
                raise OSError("not mounted")
            return self.disks[path]
        self.titles.disk = disk
        self.assertEqual([v["path"] for v in self.room()], ["/queue/Disk3"])

    def test_two_paths_on_one_disk_are_one_volume(self):
        self.disks["/queue/Disk3"] = self.disks["/queue/Disk2"]
        self.assertEqual([v["path"] for v in self.room()], ["/queue/Disk2"])

    def test_the_real_disk_is_asked_where_the_volume_is_seen_here(self):
        os.makedirs(self.paths.to_disk("/queue/Disk2"))
        got = Titles(self.ctx).room()["volumes"]
        self.assertEqual([v["path"] for v in got], ["/queue/Disk2"], "the other one isn't there")
        self.assertGreater(got[0]["size"], got[0]["free"])


class Switch(Library):
    """Only Magnet's screens ask for all this, so it is off until TITLES=true says otherwise."""

    def started(self, plex=("http://plex.invalid", "t"), **env):
        threads = []
        api = types.SimpleNamespace(titles=None, library_move=None)
        with mock.patch.dict(os.environ, {"TITLES": "", "DECIDER_LIBRARIES": "", **env}), mock.patch.object(service, "plex_access", lambda: plex), \
                mock.patch.object(service.threading, "Thread", lambda target, name, daemon: types.SimpleNamespace(start=lambda: threads.append(name))):
            service.start_titles(self.ctx, api, self.tmp)
        return api.titles, threads

    def test_off_reads_nothing_and_has_no_routes(self):
        for value in ("", "false", "yes", "1"):
            self.assertEqual(self.started(TITLES=value), (None, []), value)
        with mock.patch.dict(os.environ):
            os.environ.pop("TITLES", None)
            self.assertFalse(service.titles_enabled())

    def test_on_reads_the_nfo_files_and_the_named_libraries(self):
        titles, threads = self.started(TITLES="True", DECIDER_LIBRARIES="Films | Shows")
        self.assertEqual((sorted(threads), titles.posters.libraries.names), (["posters", "titles"], ("Films", "Shows")))

    def test_on_without_plex_there_is_the_list_without_pictures(self):
        titles, threads = self.started(TITLES="true", plex=None)
        self.assertEqual((threads, titles.posters, titles.listed()["titles"]), (["titles"], None, []))


class Served(Library):
    """The real handler on a free port."""

    def setUp(self):
        super().setUp()
        gate = types.SimpleNamespace(qbit=types.SimpleNamespace(configured=True, blocked=False, last_error=""), known={})
        self.api = API(gate, None, self.store, "tok", ("/downloads/", "/seedbox/downloads/"), log=lambda m: None)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.api))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def get(self, path, token="tok", **headers):
        r = urllib.request.Request(self.url + path, headers={"Authorization": f"Bearer {token}", **headers})
        try:
            with urllib.request.urlopen(r) as a:
                return a.status, a.headers, a.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()


class Route(Served):
    def test_the_list_is_sent_again_only_when_it_changed(self):
        self.api.titles = self.titles
        self.add(f"{FILMS}/{BAY}", a_film())
        status, headers, body = self.get("/v1/titles")
        self.assertEqual((status, [t["title"] for t in json.loads(body)["titles"]]), (200, ["Quiet Bay"]))
        again = self.get("/v1/titles", **{"If-None-Match": headers["ETag"]})
        self.assertEqual((again[0], again[2], again[1]["ETag"]), (304, b"", headers["ETag"]))
        self.add(f"{FILMS}/Gullwing (2022)", a_film(title="Gullwing", year=2022, imdb="tt0000022"))
        status, new, body = self.get("/v1/titles", **{"If-None-Match": headers["ETag"]})
        self.assertEqual((status, len(json.loads(body)["titles"])), (200, 2))
        self.assertNotEqual(new["ETag"], headers["ETag"])

    def test_the_room_has_a_route_of_its_own(self):
        self.api.titles = self.titles
        self.titles.disk = lambda path: (path, 100 * GB, 40 * GB)
        status, _, body = self.get("/v1/room")
        self.assertEqual((status, [(v["path"], v["free"]) for v in json.loads(body)["volumes"]]),
                         (200, [("/queue/Disk2", 40 * GB), ("/queue/Disk3", 40 * GB)]))

    def test_only_with_the_token(self):
        self.api.titles = self.titles
        self.assertEqual(self.get("/v1/titles", token="no")[0], 401)

    def test_without_nfo_files_there_is_no_such_list(self):
        self.assertEqual([self.get(path)[0] for path in ("/v1/titles", "/v1/room", "/v1/poster/15-17", "/v1/title?id=x")], [404] * 4)
