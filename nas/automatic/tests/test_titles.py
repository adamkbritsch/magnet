"""Every title that is on the NAS, once, as Magnet's screens read it (made-up titles only)."""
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

from automatic.api import API, make_handler
from automatic.nfo.doc import Episode, MadeFrom, MovieDoc, Season, ShowDoc, UniqueId, Version, render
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
        self.addCleanup(self.store._db.close)
        self.paths = Paths({f"/queue/{v}": os.path.join(self.tmp, v) for v in ("Disk2", "Disk3")}, {}, LibraryMap(""))
        self.ctx = NfoContext(store=self.store, relay=None, qbit=None, paths=self.paths, roots=lambda: Roots([OWN_FILMS, FILMS], [OWN_SHOWS, SHOWS]),
                              plex=None, log=lambda m: None, streaming=lambda: False, clock=lambda: 1_800_000_000.0)
        real = self.ctx.read
        self.ctx.read = lambda folder: (self.read.append(folder), real(folder))[1]
        self.titles = Titles(self.ctx)

    def add(self, folder, doc):
        kind, name = ("movie", "movie.nfo") if isinstance(doc, MovieDoc) else ("show", "tvshow.nfo")
        disk = self.paths.to_disk(f"{folder}/{name}")
        os.makedirs(os.path.dirname(disk), exist_ok=True)
        with open(disk, "wb") as f:
            f.write(render(doc))
        st = os.stat(disk)
        self.store.nfo_index(folder, kind, None, "", st.st_size, st.st_mtime)
        return folder

    def got(self, *keys):
        rows = self.titles.rows()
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

    def test_a_folder_that_shares_an_id_with_two_others_makes_one_title_of_them(self):
        a, b, both = a_show(seasons=(1,)), a_show(seasons=(2,)), a_show(seasons=(3,))
        b.ids, both.ids = [UniqueId("imdb", "tt0000019")], [UniqueId("tvdb", "111"), UniqueId("imdb", "tt0000019")]
        for name, doc in (("A", a), ("B", b), ("C", both)):
            self.add(f"{SHOWS}/{name}", doc)
        self.assertEqual(self.got("folders"), ([f"{SHOWS}/{name}" for name in "ABC"],))

    def test_two_editions_of_a_film_are_two(self):
        self.add(f"{FILMS}/{BAY}", a_film())
        self.add(f"{FILMS}/{BAY} {{edition-Harbour Cut}}", a_film(edition="Harbour Cut"))
        self.assertEqual([r["edition"] for r in self.titles.rows()], ["", "Harbour Cut"])

    def test_titles_without_ids_are_never_taken_for_one(self):
        self.add(f"{FILMS}/{BAY}", a_film(imdb=""))
        self.add(f"{FILMS}/Gullwing (2022)", a_film(imdb="", title="Gullwing", year=2022))
        self.assertEqual([r["title"] for r in self.titles.rows()], ["Gullwing", "Quiet Bay"], "by name")

    def test_a_nfo_that_cannot_be_read_leaves_its_title_in_the_list(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        with open(self.paths.to_disk(f"{folder}/movie.nfo"), "w") as f:
            f.write("<movie")
        self.assertEqual(self.got("id", "title", "year", "size", "home"), (folder, "Quiet Bay", 2015, None, "visiting"))

    def test_a_nfo_without_a_file_here_is_no_title_of_the_nas(self):
        self.add(f"{SHOWS}/{SHOW}", a_show(on_nas=False, file=""))
        self.assertEqual(self.titles.rows(), [])

    def test_a_nfo_is_read_again_only_after_it_changed(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.titles.rows(), self.titles.rows()
        self.assertEqual(self.read, [folder])
        self.add(folder, a_film(size=30 * GB, edition="Harbour Cut"))
        self.assertEqual(self.got("size"), (30 * GB,))
        self.assertEqual(self.read, [folder] * 2)

    def test_a_folder_that_is_gone_is_forgotten(self):
        folder = self.add(f"{FILMS}/{BAY}", a_film())
        self.titles.rows()
        self.store.nfo_unindex(folder)
        self.assertEqual((self.titles.rows(), self.titles._read), ([], {}))


class Route(Library):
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

    def test_only_with_the_token(self):
        self.api.titles = self.titles
        self.assertEqual(self.get("/v1/titles", token="no")[0], 401)

    def test_without_nfo_files_there_is_no_such_list(self):
        self.assertEqual(self.get("/v1/titles")[0], 404)
