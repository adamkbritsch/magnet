"""The pictures of the titles, from Plex through the service (made-up titles only)."""
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
from unittest import mock

from automatic.plays import Libraries
from automatic.posters import PAGE, Posters
from automatic.titles import Titles
from test_titles import BAY, FILMS, SHOW, SHOWS, Served, a_film, a_show

JPEG = b"\xff\xd8\xff\xe0 a picture"


class Plex:
    """Its lists and its pictures; down: it gives no answer."""

    def __init__(self):
        self.asked, self.down, self.picture = [], False, JPEG
        self.sections = [{"key": key, "type": kind, "title": name} for key, kind, name in
                         (("7", "movie", "Not Named"), ("2", "movie", "Films"), ("4", "show", "Shows"), ("9", "artist", "Songs"))]
        self.items = {"7": [self.item(77, "imdb://tt0000015")], "2": [self.item(15, "imdb://tt0000015")], "4": [self.item(111, "tvdb://111")]}

    @staticmethod
    def item(rk, *ids, stamp=1700000000, **kw):
        return {"ratingKey": str(rk), "guid": f"plex://x/{rk}", "Guid": [{"id": i} for i in ids], "addedAt": 1690000000 + rk,
                "thumb": f"/library/metadata/{rk}/thumb/{stamp}", **kw}

    def get(self, path):
        self.asked.append(path)
        if self.down:
            raise OSError("no answer")
        if path == "/library/sections":
            return {"Directory": self.sections}
        q = dict(urllib.parse.parse_qsl(path.partition("?")[2]))
        start = int(q["X-Plex-Container-Start"])
        return {"Metadata": self.items[path.split("/")[3]][start:start + int(q["X-Plex-Container-Size"])]}

    def fetch(self, path):
        self.asked.append(path)
        if self.down:
            raise urllib.error.URLError("no answer")
        return self.picture


def named(plex, *names):
    return Libraries(names, lambda: {d["title"]: d["key"] for d in plex.get("/library/sections")["Directory"]})


class Base(Served):
    def setUp(self):
        super().setUp()
        self.plex, self.folder = Plex(), os.path.join(self.tmp, "posters")
        self.posters = Posters(self.plex, self.folder, named(self.plex, "Films", "Shows", "Songs"), log=lambda m: None)
        self.titles = self.api.titles = Titles(self.ctx, self.posters)
        self.titles.warm()
        self.bay = self.add(f"{FILMS}/{BAY}", a_film())

    def kept(self):
        return sorted(os.listdir(self.folder)) if os.path.isdir(self.folder) else []


class Which(Base):
    def test_a_title_has_plexs_picture_and_the_day_it_came(self):
        self.add(f"{SHOWS}/{SHOW}", a_show())
        self.assertEqual([(r["poster"], r["since"]) for r in self.rows()], [("", None)] * 2, "Plex wasn't asked yet, and nobody waits")
        self.posters.look()
        self.assertEqual({r["title"]: (r["poster"], r["since"]) for r in self.rows()},
                         {"Quiet Bay": ("15-1700000000", 1690000015), "Made Up Show": ("111-1700000000", 1690000111)})
        self.assertFalse([p for p in self.plex.asked if "/sections/9/" in p], "music has no title here")

    def test_a_library_the_owner_did_not_name_is_not_read_kept_or_shown(self):
        self.posters.look()
        self.assertFalse([p for p in self.plex.asked if "/sections/7/" in p], "not even asked for its list")
        self.assertEqual(self.got("poster"), ("15-1700000000",), "though the film is in both")
        self.assertNotIn("77", repr((self.posters._of, self.posters._keys)))
        self.plex.asked.clear()
        self.assertEqual((self.get("/v1/poster/77-1700000000")[0], self.plex.asked), (404, []))

    def test_without_a_named_library_none_is_read(self):
        self.posters.look()
        self.get("/v1/poster/15-1700000000")
        self.posters.libraries = named(self.plex)
        self.plex.asked.clear()
        self.posters.look()
        self.assertFalse([p for p in self.plex.asked if "/all" in p])
        self.assertEqual((self.got("poster"), self.get("/v1/poster/15-1700000000")[0], self.kept()), (("",), 404, []), "what was kept goes too")

    def test_a_long_list_is_read_in_pages_and_episodes_never(self):
        self.plex.items["2"] = [Plex.item(n, f"imdb://tt{n:07d}") for n in range(1000, 1000 + 2 * PAGE)] + [Plex.item(15, "imdb://tt0000015")]
        self.posters.look()
        self.assertEqual(self.got("poster"), ("15-1700000000",), "on the third page")
        self.assertEqual(len([p for p in self.plex.asked if "/sections/2/" in p]), 3)
        self.assertFalse([p for p in self.plex.asked if "type=" in p or "Leaves" in p])

    def test_half_a_list_changes_nothing(self):
        self.posters.look()
        real = self.plex.get
        self.plex.items["2"] = [Plex.item(n, f"imdb://tt{n:07d}") for n in range(1000, 1000 + PAGE)]
        self.plex.get = lambda path: real(path) if f"Start={PAGE}" not in path else real("/library/sections/none/all")
        self.posters.look()
        self.assertEqual(self.got("poster"), ("15-1700000000",))

    def test_a_film_and_a_show_with_one_id_are_told_apart(self):
        self.plex.items = {"2": [], "4": [Plex.item(7, "imdb://tt0000015")]}
        self.posters.look()
        self.assertEqual(self.got("poster"), ("",))

    def test_each_edition_has_its_own(self):
        self.add(f"{FILMS}/{BAY} {{edition-Harbour Cut}}", a_film(edition="Harbour Cut"))
        self.plex.items["2"].append(Plex.item(16, "imdb://tt0000015", editionTitle="Harbour Cut"))
        self.posters.look()
        self.assertEqual([r["poster"] for r in self.rows()], ["15-1700000000", "16-1700000000"])

    def test_an_edition_plex_does_not_name_has_the_films_picture(self):
        self.add(self.bay, a_film(edition="Harbour Cut"))
        self.posters.look()
        self.assertEqual(self.got("poster"), ("15-1700000000",))

    def test_a_folder_with_two_editions_has_the_first_ones_picture_and_the_plays_of_both(self):
        """Its page is the film's, of no edition, and Plex knows both by their names alone."""
        self.plex.items["2"] = [Plex.item(15, "imdb://tt0000015", editionTitle="60 FPS", viewCount=2, lastViewedAt=1700000500, addedAt=1690000090),
                                Plex.item(16, "imdb://tt0000015", editionTitle="Theatrical", viewCount=1, lastViewedAt=1700000100)]
        self.posters.look()
        self.assertEqual(self.got("poster", "since", "last"), ("15-1700000000", 1690000016, 1700000500))
        self.assertEqual(self.posters.played("movie", ["imdb://tt0000015"]), {"times": 3, "seen": None, "of": None, "last": 1700000500})
        self.assertEqual(self.posters.of("movie", ["imdb://tt0000015"], "Theatrical"), ("16-1700000000", 1690000016), "one by its name has its own")
        self.assertEqual(self.posters.of("movie", ["imdb://tt0000015"], "Harbour Cut"), ("", None), "and one that Plex doesn't have has none")
        self.plex.items["2"][0].update(thumb="", viewCount=0, lastViewedAt=None)
        self.posters.look()
        self.assertEqual(self.got("poster", "last"), ("16-1700000000", 1700000100))

    def test_one_plex_has_no_picture_for_has_none(self):
        for thumb in (None, "/somewhere/else", "/library/metadata/15/thumb/../../x", "/library/metadata/15/thumb/17/x"):
            self.plex.items["2"][0]["thumb"] = thumb
            self.posters.look()
            self.assertEqual(self.got("poster", "since"), ("", 1690000015), thumb)

    def test_what_was_known_stays_while_plex_is_silent(self):
        self.posters.look()
        self.plex.down = True
        self.posters.look()
        self.assertEqual(self.got("poster"), ("15-1700000000",))


    def test_nothing_ends_the_looking_for_good(self):
        breaks = [http.client.IncompleteRead(b"half"), RuntimeError("anything"), RuntimeError("again"), None, RuntimeError("later")]
        said = []
        self.posters.log = said.append

        def look():
            if (e := breaks.pop(0)) is not None:
                raise e

        def wait():
            if not breaks:
                raise KeyboardInterrupt
        with mock.patch.object(self.posters, "look", look), self.assertRaises(KeyboardInterrupt):
            self.posters.run(wait)
        self.assertEqual([line.rsplit(" ", 1)[1] for line in said], ["IncompleteRead", "RuntimeError", "RuntimeError"], "each trouble once, until it is over")

    def test_an_answer_that_breaks_off_changes_nothing(self):
        self.posters.look()
        self.plex.get = mock.Mock(side_effect=http.client.IncompleteRead(b"half"))
        self.posters.look()
        self.assertEqual(self.got("poster"), ("15-1700000000",))

    def test_the_new_list_holds_though_the_old_pictures_cannot_be_deleted(self):
        with mock.patch.object(self.posters, "_tidy", side_effect=PermissionError("no")), self.assertRaises(PermissionError):
            self.posters.look()
        self.assertEqual(self.got("poster"), ("15-1700000000",))


class Pictures(Base):
    def setUp(self):
        super().setUp()
        self.posters.look()
        self.plex.asked.clear()

    def test_the_picture_comes_through_the_service_and_is_asked_for_once(self):
        status, headers, body = self.get("/v1/poster/15-1700000000?w=320")
        self.assertEqual((status, headers["Content-Type"], body), (200, "image/jpeg", JPEG))
        self.assertIn("immutable", headers["Cache-Control"], "another picture has another key")
        self.assertEqual(self.get("/v1/poster/15-1700000000?w=320")[2], JPEG)
        self.assertEqual((len(self.plex.asked), self.kept()), (1, ["15-1700000000-320.jpg"]))
        q = dict(urllib.parse.parse_qsl(self.plex.asked[0].partition("?")[2]))
        self.assertEqual((q["url"], q["width"], q["height"]), ("/library/metadata/15/thumb/1700000000", "320", "480"))

    def test_only_a_few_widths_are_made(self):
        for w in ("w=1", "w=160", "w=161", "w=99999", "w=x", ""):
            self.assertEqual(self.get(f"/v1/poster/15-1700000000?{w}")[0], 200, w)
        self.assertEqual(self.kept(), [f"15-1700000000-{w}.jpg" for w in (160, 320, 640)])

    def test_only_a_picture_of_the_list_is_fetched(self):
        for key in ("16-1700000000", "15-1", "..%2F..%2Fsecrets", "15-1700000000%2F..", ""):
            self.assertEqual(self.get(f"/v1/poster/{key}")[0], 404, key)
        self.assertEqual((self.plex.asked, self.kept()), ([], []))

    def test_without_plex_a_kept_picture_is_still_there_and_another_is_not(self):
        self.get("/v1/poster/15-1700000000?w=160")
        self.plex.down = True
        self.assertEqual(self.get("/v1/poster/15-1700000000?w=160")[0], 200)
        status, _, body = self.get("/v1/poster/15-1700000000?w=640")
        self.assertEqual((status, json.loads(body)["error"]), (502, "Plex gave no picture"))

    def test_a_picture_that_breaks_off_is_none(self):
        self.plex.fetch = mock.Mock(side_effect=http.client.IncompleteRead(b"half"))
        self.assertEqual((self.get("/v1/poster/15-1700000000")[0], self.kept()), (502, []))

    def test_plex_scales_two_at_a_time_and_the_same_one_once(self):
        self.plex.items["2"] = [Plex.item(n, f"imdb://tt{n}") for n in range(20, 25)]
        self.posters.look()
        now, most, asked, lock, go = [0], [0], [], threading.Lock(), threading.Event()

        def fetch(path):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
                asked.append(path)
            go.wait(5)
            with lock:
                now[0] -= 1
            return JPEG
        self.plex.fetch, got = fetch, []
        askers = [threading.Thread(target=lambda key=key: got.append(self.posters.picture(key, 160)))
                  for key in [f"{n}-1700000000" for n in range(20, 25)] + ["20-1700000000"] * 3]
        for t in askers:
            t.start()
        time.sleep(.2)
        self.assertEqual(most, [2])
        go.set()
        for t in askers:
            t.join(5)
        self.assertEqual((most, got, len(asked)), ([2], [JPEG] * 8, 5))

    def test_one_asked_for_again_while_plex_scales_it_waits_and_holds_up_no_other(self):
        self.plex.items["2"] = [Plex.item(n, f"imdb://tt{n}") for n in (20, 21)]
        self.posters.look()
        asked, inside, go = [], threading.Semaphore(0), threading.Event()

        def fetch(path):
            asked.append(path)
            inside.release()
            go.wait(5)
            return JPEG
        self.plex.fetch, got = fetch, []

        def ask(n):
            t = threading.Thread(target=lambda: got.append(self.posters.picture(f"{n}-1700000000", 160)))
            t.start()
            return t
        askers = [ask(20)]
        self.assertTrue(inside.acquire(timeout=5))
        askers.append(ask(20))
        self.assertFalse(inside.acquire(timeout=.2))        # Plex isn't asked for the same one twice
        askers.append(ask(21))
        self.assertTrue(inside.acquire(timeout=5))          # and the other one has the second place
        go.set()
        for t in askers:
            t.join(5)
        self.assertEqual((got, len(asked)), ([JPEG] * 3, 2))

    def test_what_is_no_picture_is_never_kept(self):
        self.plex.picture = b"<html>busy</html>"
        self.assertEqual((self.get("/v1/poster/15-1700000000")[0], self.kept()), (502, []))

    def test_the_picture_plex_changed_goes_and_only_after_plex_answered(self):
        self.get("/v1/poster/15-1700000000?w=160")
        self.plex.items["2"] = [Plex.item(15, "imdb://tt0000015", stamp=1800000000)]
        self.plex.down = True
        self.posters.look()
        self.assertEqual(len(self.kept()), 1)
        self.plex.down = False
        self.posters.look()
        self.assertEqual((self.kept(), self.got("poster")), ([], ("15-1800000000",)))

    def test_the_token_is_needed_here_too(self):
        self.assertEqual(self.get("/v1/poster/15-1700000000", token="no")[0], 401)
