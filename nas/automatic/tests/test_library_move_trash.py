"""The mover's two ways for the Trash: a title's folder into its volume's magnet-trash, and home again with what Plex had
forgotten (made-up titles only)."""
import json
import os
import sys
import unittest
import urllib.parse

from automatic.library_move import HOLDER, TRIES, Wait, exact_files
from automatic.nfo.paths import Roots
from automatic.nfo.writer import SKIP_KEY
from automatic.removals import Removals
from automatic.trash import DAY, DAYS, Trash
from test_library_move import FILM, SHOW, VIDEO, Base, FakePlex, Q, idx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "remover"))
import remover as rm    # noqa: E402

BIN = f"{Q}/magnet-trash"


class ForgetfulPlex(FakePlex):
    """An item whose last file is gone goes, and so do its season and show. A file it doesn't list becomes a new item, with
    the plays of its guid and nothing else of the old one."""

    def __init__(self, paths):
        super().__init__(paths)
        self.known, self.plays, self.takes_for = {}, True, {}       # takes_for: {title: the guid it gives it by itself}
        self.late = False                                           # True: it doesn't take another added date

    def empty(self):
        old = {rk: json.loads(json.dumps(i)) for rk, i in self.items.items()}
        super().empty()
        for rk, i in old.items():
            if rk in self.items and i["files"] == self.items[rk]["files"]:
                continue
            season = next((s for s in old.values() if s["type"] == "season" and s["show"] == i["show"]
                           and s["index"] == i["parent"]), None)
            for f in i["files"]:
                if not os.path.exists(self.disk(f)):
                    self.known.setdefault(f, []).append((i, season, old.get(i["show"])))
        if old.keys() - self.items.keys():
            left = {(i["show"], i["parent"]) for i in self.items.values() if i["type"] == "episode"}
            for rk, i in list(self.items.items()):
                if i["type"] == "season" and (i["show"], i["index"]) not in left or (
                        i["type"] == "show" and rk not in {s for s, _ in left}):
                    del self.items[rk]

    def refresh(self, section, path):
        super().refresh(section, path)
        listed = {f for i in self.items.values() for f in i["files"]}
        for d, _, names in os.walk(self.disk(path) if self.scans else ""):
            for n in sorted(names):
                f = path + os.path.join(d, n)[len(self.disk(path)):]
                if n.endswith(VIDEO) and f not in listed:
                    for i, season, show in self.known.get(f, []):
                        self._new(i, [f], season, show)

    def _new(self, old, files=(), season=None, show=None):
        guid = self.takes_for.get(old["title"], old["guid"])
        have = next((k for k, i in self.items.items() if (i["type"], i["guid"], i["index"], i["edition"])
                     == (old["type"], guid, old["index"], old["edition"])), None)
        if have:
            self.items[have]["files"] += [f for f in files if f not in self.items[have]["files"]]
            return have
        of = self._new(show) if show else old["show"]
        if season:
            season = {**season, "show": of}
            if not any(i["type"] == "season" and (i["show"], i["index"]) == (of, season["index"]) for i in self.items.values()):
                self._new(season)
        self.next_rk += 1
        self.add(self.next_rk, old["type"], old.get("found", old["title"]), list(files), guid=guid, index=old["index"],
                 parent=old["parent"], show=of, edition=old["edition"], subs=old["subs"], extras=old["extras"],
                 views=old["views"] if self.plays else 0, offset=old["offset"] if self.plays else 0,
                 added=2000, images={k: v if v.startswith("metadata") else f"metadata://{k}/new" for k, v in old["images"].items() if v})
        return str(self.next_rk)

    def _meta(self, it, extras=False):
        return {**super()._meta(it, extras), "titleSort": it.get("sort", ""), "addedAt": it.get("added", 1000)}

    def put(self, path):
        p = urllib.parse.urlsplit(path)
        q, bits = dict(urllib.parse.parse_qsl(p.query)), p.path.strip("/").split("/")
        if bits[-1] == "match":
            self.calls.append(("put", path))
            self.items[bits[2]]["guid"] = q["guid"]
            for i in self.items.values():
                if i["type"] == "episode" and i["show"] == bits[2]:
                    i["guid"] = next(k["guid"] for ks in self.known.values() for k, _, _ in ks if k["title"] == i["title"])
            return
        super().put(path)
        for rk in q["id"].split(",") if bits[:2] == ["library", "sections"] else ():
            it = self.items[rk]
            for field, tags in (("label", "labels"), ("collection", "collections")):
                got = [v for k, v in q.items() if k.startswith(field + "[")]
                it[tags] = got or it[tags]
            if "addedAt.value" in q and not self.late:
                it["added"] = int(q["addedAt.value"])
            it.update({name: q[f"{k}.value"] for k, name in (("title", "title"), ("titleSort", "sort")) if f"{k}.value" in q})

    def scrobble(self, rk):
        self.calls.append(("scrobble", rk))
        if rk not in self.items:
            return super().scrobble(rk)
        self.items[rk]["views"] += 1

    def progress(self, rk, ms):
        if rk not in self.items:
            return super().progress(rk, ms)
        self.items[rk]["offset"] = ms


class TrashBase(Base):
    PLEX = ForgetfulPlex

    def setUp(self):
        super().setUp()
        os.mkdir(os.path.join(self.disk, "magnet-trash"))
        self.home, self.bin = self.src, f"{BIN}/{SHOW} #1"
        self.film = f"{Q}/Movies/{FILM}"
        self.put(f"Movies/{FILM}/{FILM}.mkv")
        self.put(f"Movies/{FILM}/movie.nfo", b"<movie/>")
        self.plex.add(20, "movie", "Example Film", [f"/media/movies/{FILM}/{FILM}.mkv"], labels=["Kept"], views=3)

    def away(self, path=None, files=None, end="moved"):
        """Into the Trash. Returns the move."""
        path = path or self.home
        got = self.move(path, to="trash", name=os.path.basename(path) + " #1",
                        files=exact_files(self.paths.to_disk(path)) if files is None else files)
        self.assertEqual(got["state"], end, got)
        return got

    def back(self, got, end="moved"):
        self.now += 5 * DAY
        got = self.move(got["dest"], to="back", journal=got["id"])
        self.assertEqual(got["state"], end, got)
        return got

    def item(self, title):
        return next((i for i in self.plex.items.values() if i["title"] == title), None)

    def kept(self):
        return sorted(os.listdir(self.journal)) if os.path.isdir(self.journal) else []


class IntoTheTrash(TrashBase):
    def test_a_show_goes_and_plex_forgets_it(self):
        self.put(f"tv-automated/{SHOW}/tvshow.nfo", b"<tvshow/>")
        self.store.nfo_index(self.home, "show", "", "", 9, 1.0)
        got = self.away()
        self.assertEqual((got["src"], got["dest"], got["error"], got["note"]), (self.home, self.bin, None, None))
        self.assertEqual((self.there(self.home), self.there(self.bin)), (False, True))
        self.assertEqual([i["title"] for i in self.plex.items.values()], ["Example Film"])
        self.assertEqual((self.sonarr.series["monitored"], self.sonarr.series["path"]), (False, f"/tv1-automated/{SHOW}"))
        self.assertEqual([i["path"] for i in self.store.nfo_items()], [])
        self.assertEqual((self.held(), self.plex.auto, self.store.get(SKIP_KEY), self.attention()), ([], True, [], []))
        self.assertEqual(self.kept(), ["library-move-1-pictures", "library-move-1.json"])
        self.assertEqual(self.recorded, [], "Visionary's own records stay right for the way back")
        self.assertNotIn("files", self.store.get("library.moves")[0], "his list is the Trash's to keep")

    def test_a_film_goes_and_sonarr_is_never_asked(self):
        self.away(self.film)
        self.assertEqual((self.there(self.film), self.there(f"{BIN}/{FILM} #1")), (False, True))
        self.assertIsNone(self.item("Example Film"))
        self.assertEqual(self.sonarr.calls, [])

    def test_only_with_his_list_and_a_name(self):
        files = exact_files(self.paths.to_disk(self.home))
        for more in ({}, {"files": files}, {"name": "x"}, {"name": "x", "files": []}):
            self.assertRaises(ValueError, self.mover.enqueue, self.home, "", to="trash", **more)
        self.assertRaises(ValueError, self.mover.enqueue, self.bin, "", to="back")
        self.assertRaises(ValueError, self.mover.enqueue, self.home, "", to="nowhere")

    def test_only_a_titles_own_folder(self):
        self.put(f"other/{SHOW}/a.mkv")
        for path in (f"{self.home}/Season 1", f"{Q}/other/{SHOW}"):
            self.away(path, end="refused")
        files = exact_files(self.paths.to_disk(self.home))
        for name in ("a/b", "..", ".hidden", " a"):
            self.assertEqual(self.move(self.home, to="trash", name=name, files=files)["state"], "refused", name)
        self.assertUntouched()

    def test_what_is_not_on_his_list_stays_where_it_is(self):
        files, video = exact_files(self.paths.to_disk(self.home)), f"Season 1/{SHOW} - S01E01.mkv"
        for change in ("size", "mtime", "path", "one more", "one less"):
            with self.subTest(change):
                his = json.loads(json.dumps(files))
                if change == "one more":
                    his.append({"path": "gone.srt", "size": 1, "mtime": 1})
                elif change == "one less":
                    his.pop()
                else:
                    his[0][change] = {"size": 11, "mtime": his[0]["mtime"] + 1, "path": "x.mkv"}[change]
                self.assertIn("not as it was", self.away(files=his, end="refused")["error"])
                self.assertUntouched()
        self.assertEqual(files[0]["path"], video)

    def test_a_file_that_comes_while_the_journal_is_written_stops_it(self):
        real = self.mover._snapshot

        def late(job):
            real(job)
            self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E03.mkv")
        self.mover._snapshot = late
        got = self.away(end="failed")
        self.assertIn(f"{SHOW} - S01E03.mkv is not as it was", got["error"])
        self.assertTrue(self.there(self.home))
        self.assertEqual(self.kept(), ["library-move-1.json"], "no picture copies for a way back that is not needed")
        self.assertClean()

    def test_its_nfo_may_be_written_until_then(self):
        files = exact_files(self.paths.to_disk(self.film))
        self.put(f"Movies/{FILM}/movie.nfo", b"<movie>more</movie>")
        self.away(self.film, files=files)

    def test_an_upscale_and_two_tracks_are_no_reason(self):
        self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E02.idx", idx("en", "zh"))
        self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E03.2160p.Upscaled.DV.mkv")
        got = self.away()
        self.back(got)
        self.assertTrue(self.there(self.home))

    def test_it_waits_for_a_stream(self):
        self.watching = True
        self.assertIn("watching", self.away(end="queued")["note"])
        self.assertUntouched()
        self.watching = False
        self.assertEqual(self.go_on(1)["state"], "moved")

    def test_without_a_trash_folder_or_with_its_place_taken_it_stays(self):
        self.put(f"magnet-trash/{SHOW} #1/a.mkv")
        self.assertIn("already", self.away(end="refused")["error"])
        os.rename(os.path.join(self.disk, "magnet-trash"), os.path.join(self.disk, "elsewhere"))
        self.assertIn("no Trash", self.away(end="refused")["error"])
        self.assertUntouched()

    def test_one_plex_does_not_list_goes_all_the_same(self):
        self.plex.items.clear()
        self.away()

    def test_one_plex_keeps_listing_says_so(self):
        self.plex.auto = False
        got = self.away()
        self.assertIn("Plex still lists", got["note"])
        self.assertIn("is in the Trash, with something to check", self.attention()[0]["title"])

    def test_once_it_has_moved_a_plex_that_is_away_only_warns(self):
        def away(section, path):
            raise OSError("no route")
        self.plex.refresh = away
        jid = self.away(end="running")["id"]
        got = self.go_on(jid, 3 * TRIES)
        self.assertEqual((got["state"], self.there(self.bin)), ("moved", True))
        self.assertIn("no route", got["note"])

    def test_a_hold_somebody_left_is_not_let_go(self):
        os.makedirs(self.holds)
        with open(os.path.join(self.holds, HOLDER + ".hold"), "w") as f:
            f.write("{}")
        self.away()
        self.assertEqual(self.held(), [HOLDER + ".hold"])

    def test_one_of_two_folders_goes_and_the_show_stays(self):
        self.put(f"TV-Shows/{SHOW}/Season 1/{SHOW} - S01E09.mkv")
        self.plex.add(19, "episode", "Nine", [f"/media/tv/{SHOW}/Season 1/{SHOW} - S01E09.mkv"], show="10", index=9, parent=1)
        got = self.away()
        self.assertEqual(sorted(i["title"] for i in self.plex.items.values() if i["show"] == "10"), ["Nine", "Season 1"])
        self.plex.items["10"]["labels"] = ["Later"]
        self.assertIsNone(self.back(got)["note"])
        self.assertEqual(self.plex.items["10"]["labels"], ["Keep", "Later"])
        self.assertEqual({i["title"] for i in self.plex.items.values() if i["show"] == "10"}, {"Nine", "Season 1", "One", "Two"})


class BackHome(TrashBase):
    def test_one_of_two_folders_comes_back_and_the_other_stays(self):
        self.put(f"TV-Shows/{SHOW}/Season 1/{SHOW} - S01E01.720p.mkv")
        self.plex.items["12"]["files"].append(f"/media/tv/{SHOW}/Season 1/{SHOW} - S01E01.720p.mkv")
        got = self.away()
        other = self.move(f"{Q}/TV-Shows/{SHOW}", to="trash", name=f"{SHOW} #2",
                          files=exact_files(self.paths.to_disk(f"{Q}/TV-Shows/{SHOW}")))
        self.assertEqual((other["state"], self.item("Example Show")), ("moved", None))
        back = self.back(got)
        self.assertEqual((back["note"], self.item("Example Show")["labels"]), (None, ["Keep"]))

    def test_what_plex_gives_it_differently_is_told_and_not_written_over(self):
        self.plex.items["12"]["subs"] = {self.plex.items["12"]["files"][0]: [("en", "srt", True)]}
        got = self.away()
        for known in self.plex.known.values():
            for episode, _, show in known:
                episode["subs"], show["found"] = {}, "Example Show (US)"
        note = self.back(got)["note"]
        self.assertEqual(self.item("Example Show (US)")["labels"], ["Keep"])
        self.assertIn("Example Show: its title changed (and 1 more)", note)

    def test_a_library_folder_that_is_none_any_more(self):
        got = self.away()
        self.mover.roots = lambda: Roots([], [f"{Q}/TV-Shows"])
        self.assertIn("no library folder any more", self.back(got, end="refused")["error"])

    def test_visionary_has_no_hand_in_it(self):
        got = self.away()
        self.page = None
        self.now += 7 * DAY
        self.back(got)

    def test_a_show_is_as_it_was(self):
        self.plex.items["10"].update(sort="Show, Example", locks=["titleSort", "thumb"],
                                     images={"posters": "upload://posters/mine", "arts": "metadata://art/10"})
        self.plex.items["12"].update(labels=["Pilot"])
        self.plex.items["11"].update(images={"posters": "upload://posters/season", "arts": ""})
        got = self.back(self.away())
        self.assertEqual((got["dest"], got["note"], self.there(self.home), self.there(self.bin)), (self.home, None, True, False))
        show, one, season = self.item("Example Show"), self.item("One"), self.item("Season 1")
        self.assertNotIn("10", self.plex.items, "it is a new item")
        self.assertEqual((show["labels"], show["collections"], show["sort"]), (["Keep"], ["Picks"], "Show, Example"))
        self.assertLessEqual({"label", "collection", "titleSort", "thumb"}, set(show["locks"]))
        self.assertEqual([self.plex.fetch(f"/library/metadata/{i['rk']}/thumb") for i in (show, season)],
                         [b"upload://posters/mine", b"upload://posters/season"])
        self.assertEqual((one["labels"], one["views"], self.item("Two")["offset"]), (["Pilot"], 2, 5000))
        self.assertClean()
        self.assertEqual((self.sonarr.series["path"], self.attention()), (f"/tv1-automated/{SHOW}", []))
        self.assertIn(("POST", "command", None), self.sonarr.calls)

    def test_it_is_no_new_arrival(self):
        self.plex.items["12"]["added"] = 1500
        got = self.away()
        self.back(got)
        self.assertEqual({t: self.item(t).get("added") for t in ("Example Show", "Season 1", "One", "Two")},
                         {"Example Show": 1000, "Season 1": 1000, "One": 1500, "Two": 1000})

    def test_a_date_plex_does_not_take_is_told(self):
        self.plex.late = True
        self.assertIn("Example Film: the date it was added changed",
                      self.back(self.away(self.film))["note"])

    def test_its_nfo_is_read_and_listed_again(self):
        got = self.away(self.film)
        for n in (1, 2):                            # the same .nfo a second time is a new row
            self.back(got)
            self.assertEqual([(r["target"], r["kind"]) for r in self.store.nfo_due(self.now + 1e9, 10)],
                             [(self.film, "reread")] * n)
            got = self.away(self.film)

    def test_a_film_with_two_editions(self):
        name = f"{FILM} {{edition-Fan Cut}}.mkv"
        self.put(f"Movies/{FILM}/{name}")
        self.plex.add(21, "movie", "Example Film", [f"/media/movies/{FILM}/{name}"], edition="Fan Cut", labels=["Fan"])
        self.back(self.away(self.film))
        self.assertEqual({i["edition"]: i["labels"] for i in self.plex.items.values() if i["type"] == "movie"},
                         {"": ["Kept"], "Fan Cut": ["Fan"]})

    def test_two_episodes_in_one_file_get_each_their_own(self):
        f = f"/media/tv-automated/{SHOW}/Season 1/{SHOW} - S01E02.mkv"
        self.plex.add(14, "episode", "Three", [f], show="10", index=3, parent=1, labels=["Third"])
        self.plex.items["13"]["labels"] = ["Second"]
        self.back(self.away())
        self.assertEqual((self.item("Two")["labels"], self.item("Three")["labels"]), (["Second"], ["Third"]))

    def test_plays_that_do_not_come_by_themselves_are_marked(self):
        self.plex.plays = False
        self.plex.items["10"]["views"] = 7                          # what Plex counts for a show: never marked as such
        self.assertIsNone(self.back(self.away())["note"])
        self.assertEqual((self.item("One")["views"], self.item("Two")["views"], self.item("Two")["offset"]), (1, 0, 5000))
        self.assertEqual([c for c in self.plex.calls if c[0] == "scrobble"], [("scrobble", self.item("One")["rk"])])

    def test_one_plex_takes_for_something_else_is_matched_as_before(self):
        self.plex.takes_for = {"Example Film": "plex://movie/other"}
        self.back(self.away(self.film))
        self.assertEqual((self.item("Example Film")["guid"], self.item("Example Film")["labels"]), ("plex://movie/20", ["Kept"]))

    def test_an_extra_keeps_its_mark(self):
        self.put(f"tv-automated/{SHOW}/Season 1/Featurettes/Making It.mkv")
        self.plex.items["11"]["extras"] = [{"rk": "50", "title": "Making It", "views": 1, "offset": 0,
                                            "file": f"/media/tv-automated/{SHOW}/Season 1/Featurettes/Making It.mkv"}]
        got = self.away()
        for known in self.plex.known.values():
            for _, season, _ in known:
                season["extras"][0].update(rk="51", views=0)
        self.back(got)
        self.assertEqual([x["views"] for x in self.item("Season 1")["extras"]], [1])
        self.assertIn(("put", f"/library/metadata/{self.item('Example Show')['rk']}/refresh"), self.plex.calls)

    def test_it_is_home_even_when_plex_does_not_find_it(self):
        got = self.away()
        self.plex.scans = False
        back = self.back(got)
        self.assertTrue(self.there(self.home))
        self.assertIn("not listed", back["note"])
        self.assertIn("is back from the Trash, with something to check", self.attention()[0]["title"])
        self.mover.forget(got["id"])
        self.assertEqual(self.kept(), ["library-move-1-pictures", "library-move-1.json"], "they are still needed")

    def test_the_journal_is_kept_until_it_is_forgotten(self):
        got = self.away()
        self.away(self.film)
        self.back(got)
        self.mover.forget(got["id"])
        self.assertEqual(self.kept(), ["library-move-2-pictures", "library-move-2.json"])
        self.mover.forget(got["id"])

    def test_it_waits_for_a_stream_and_sonarr_waits_with_it(self):
        got = self.away()
        real, calls = self.mover._last_look, []

        def late(job):
            calls.append(1)
            self.watching = len(calls) == 1
            real(job)
        self.mover._last_look = late
        back = self.back(got, end="queued")
        self.assertEqual((self.sonarr.series["monitored"], self.there(self.bin)), (False, True))
        self.watching = False
        self.assertEqual(self.go_on(back["id"])["state"], "moved")
        self.assertTrue(self.sonarr.series["monitored"])

    def test_one_he_follows_again_meanwhile_stays_followed_when_it_has_to_wait(self):
        got = self.away()
        self.sonarr.series["monitored"] = True

        def late(job):
            raise Wait("someone is watching on Plex")
        self.mover._last_look = late
        self.back(got, end="queued")
        self.assertTrue(self.sonarr.series["monitored"])

    def test_a_show_he_did_not_follow_is_not_followed_now(self):
        self.sonarr.series["monitored"] = False
        self.back(self.away())
        self.assertFalse(self.sonarr.series["monitored"])

    def test_one_sonarr_no_longer_has_says_so(self):
        got = self.away()
        self.sonarr.series["path"] = "/tv1/Another Show"
        self.assertIn("Sonarr no longer has it", self.back(got)["note"])

    def test_a_home_that_is_taken_keeps_it_in_the_trash(self):
        got = self.away()
        self.put(f"tv-automated/{SHOW}/new.mkv")
        self.assertIn("already", self.back(got, end="refused")["error"])
        self.assertTrue(self.there(self.bin))

    def test_only_with_its_own_journal(self):
        got, film = self.away(), self.away(self.film)
        self.assertIn("journal", self.back({**got, "id": film["id"]}, end="refused")["error"])
        os.remove(os.path.join(self.journal, "library-move-1.json"))
        self.assertIn("journal", self.back(got, end="refused")["error"])
        self.assertTrue(self.there(self.bin))

    def test_once_it_is_home_a_plex_that_is_away_only_warns(self):
        got = self.away()

        def away(section, path):
            raise OSError("no route")
        self.plex.refresh = away
        back = self.back(got, end="running")
        back = self.go_on(back["id"], 5 * TRIES)
        self.assertEqual((back["state"], self.there(self.home)), ("moved", True))
        self.assertIn("no route", back["note"])
        self.mover.forget(got["id"])
        self.assertEqual(len(self.kept()), 2, "Plex has not got anything back yet")


class CutShort(TrashBase):
    def cut(self, step, path, **how):
        class Stop(BaseException):
            pass

        def stop(job):
            raise Stop
        setattr(self.mover, step, stop)
        jid = self.mover.enqueue(path, "test", **how)["id"]
        with self.assertRaises(Stop):
            self.mover.tick()
        self.make().tick()
        got = self.mover.view(jid)
        self.assertEqual((got["state"], got["note"]), ("moved", None), step)
        return got

    def test_every_step_carries_on_where_it_stopped(self):
        for step in ("_quiet", "_snapshot", "_rename", "_left", "_finish"):
            with self.subTest(step):
                self.setUp()
                got = self.cut(step, self.home, to="trash", name=f"{SHOW} #1", files=exact_files(self.paths.to_disk(self.home)))
                self.assertTrue(self.there(self.bin))
                self.back(got)
        for step in ("_quiet", "_snapshot", "_rename", "_listed", "_extras", "_pictures", "_sonarr", "_finish"):
            with self.subTest(f"back: {step}"):
                self.setUp()
                self.cut(step, self.bin, to="back", journal=self.away()["id"])
                self.assertTrue(self.there(self.home))
                self.assertEqual(self.item("Example Show")["labels"], ["Keep"])
                self.assertClean()


class WithTheTrash(TrashBase):
    """The Trash, the mover and the remover together."""

    def setUp(self):
        super().setUp()
        for d in ("jobs", "state"):
            os.mkdir(os.path.join(self.tmp, d))
        queue = os.path.join(self.tmp, "queue")                     # what the remover's container sees: the trash folder only
        os.makedirs(os.path.join(queue, "Disk2"))
        os.rmdir(os.path.join(self.disk, "magnet-trash"))
        os.mkdir(os.path.join(queue, "Disk2", "magnet-trash"))
        os.symlink(os.path.join(queue, "Disk2", "magnet-trash"), os.path.join(self.disk, "magnet-trash"))
        self.remover = rm.Remover(*(os.path.join(self.tmp, d) for d in ("jobs", "state")), queue, clock=lambda: self.now,
                                  log=lambda m: None)

        def sleep(s):
            self.now += s
            self.remover.tick()
        self.trash = Trash(self.store, self.paths, self.roots, self.mover,
                           Removals(os.path.join(self.tmp, "jobs"), clock=lambda: self.now, sleep=sleep, log=lambda m: None),
                           libraries=self.mover.items.folders, streaming=lambda: self.watching, log=lambda m: None,
                           clock=lambda: self.now)
        plan = self.ask("in", self.home)
        self.ask("in", self.home, plan["confirm"])
        self.mover.tick()
        self.trash.tick()
        self.assertEqual([(i["state"], i["folder"]) for i in self.trash.view()["items"]], [("in", self.bin)])

    def ask(self, do, folder, confirm=None):
        status, got = self.trash.answer("POST", {"do": do, "folder": folder, "confirm": confirm})
        self.assertLess(status, 300, got)
        return got

    def test_after_thirty_days_nothing_of_it_is_left(self):
        self.now += DAYS * DAY - 3600
        self.trash.tick()
        self.assertTrue(self.there(self.bin))
        self.now += 3600
        self.trash.tick()
        self.assertEqual((self.there(self.bin), self.trash.view()["items"], self.kept()), (False, [], []))
        self.assertTrue(self.there(self.film))

    def test_put_back_and_put_in_again(self):
        self.ask("back", self.bin)
        self.mover.tick()
        self.trash.tick()
        self.assertEqual((self.there(self.home), self.trash.view()["items"], self.kept()), (True, [], []))
        self.assertEqual(self.item("Example Show")["labels"], ["Keep"])
        self.ask("in", self.home, self.ask("in", self.home)["confirm"])
        self.mover.tick()
        self.trash.tick()
        self.assertEqual([(i["state"], i["folder"]) for i in self.trash.view()["items"]], [("in", f"{BIN}/{SHOW} #2")])


del Base, TrashBase
if __name__ == "__main__":
    unittest.main()
