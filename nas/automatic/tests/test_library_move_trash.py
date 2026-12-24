"""The mover's two ways for the Trash: a title's folder into its volume's magnet-trash, and home again with what Plex had
forgotten (made-up titles only)."""
import json
import os
import re
import shutil
import sys
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from automatic.decider import trashed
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
    """An item whose last file is gone goes, with its season, its show and its places in playlists. A file it doesn't list
    becomes a new item, with the plays of its guid and nothing else of the old one."""

    def __init__(self, paths):
        super().__init__(paths)
        self.known, self.plays, self.takes_for = {}, True, {}       # takes_for: {title: the guid it gives it by itself}
        self.finds = {}                                             # {title: {field: the tags it finds for it}}
        self.keeps = self.sorts = False                             # True: takes no tag away; has them in its own order
        self.late = False                                           # True: it doesn't take another added date
        self.playlists, self.next_entry = {}, 500                   # {its key: {"title", "smart", "items": [[entry, item]]}}
        self.refuses = ()                                           # what a path has in it that it answers with a 400

    def playlist(self, rk, title, *rks, smart=False):
        self.playlists[rk] = {"title": title, "smart": smart, "items": [[100 + n, r] for n, r in enumerate(rks)]}

    def listed(self, rk="70"):
        """The titles in a playlist, in order."""
        return [self.items[r]["title"] for _, r in self.playlists[rk]["items"]]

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
        for p in self.playlists.values():
            p["items"] = [e for e in p["items"] if e[1] in self.items]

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
                 added=2000, tags=self.finds.get(old["title"], {}), images={k: v if v.startswith("metadata") else f"metadata://{k}/new" for k, v in old["images"].items() if v})
        return str(self.next_rk)

    def _meta(self, it, extras=False):
        return {**super()._meta(it, extras), "titleSort": it.get("sort", ""), "addedAt": it.get("added", 1000)}

    def get(self, path):
        bits = urllib.parse.urlsplit(path).path.strip("/").split("/")
        if bits == ["identity"]:
            return {"machineIdentifier": "f00d"}
        if bits == ["playlists"]:
            return {"Metadata": [{"ratingKey": rk, "title": p["title"], "smart": p["smart"], "playlistType": "video"}
                                 for rk, p in self.playlists.items()]}
        if bits[0] == "playlists":
            return {"Metadata": [{"playlistItemID": e, "ratingKey": rk} for e, rk in self.playlists[bits[1]]["items"]]}
        return super().get(path)

    def put(self, path):
        p = urllib.parse.urlsplit(path)
        q, bits = dict(urllib.parse.parse_qsl(p.query)), p.path.strip("/").split("/")
        if any(r in path for r in self.refuses) or bits[-1] == "match" and q["guid"].startswith("local://"):
            self.calls.append(("put", path))
            raise urllib.error.HTTPError(path, 400, "Bad Request", None, None)
        if bits[0] == "playlists":
            self.calls.append(("put", path))
            entries = self.playlists[bits[1]]["items"]
            if bits[-1] == "move":
                one = next(e for e in entries if e[0] == int(bits[3]))
                entries.remove(one)
                entries.insert([e for e, _ in entries].index(int(q["after"])) + 1 if "after" in q else 0, one)
            else:
                root, _, rk = q["uri"].rpartition("/")
                assert root == "server://f00d/com.plexapp.plugins.library/library/metadata", root
                self.next_entry += 1
                entries.append([self.next_entry, self.items[rk]["rk"]])
            return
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
            for field in ("genre", "director", "writer", "producer", "country"):    # it adds them to what is there, in front
                gone = [urllib.parse.unquote(t) for t in q.get(f"{field}[].tag.tag-", "").split(",") if not self.keeps]
                got = [v for k, v in q.items() if re.fullmatch(rf"{field}\[\d+\]\.tag\.tag", k)]
                have = [t for t in it.get("tags", {}).get(field, []) if t not in gone and t not in got]
                it["tags"] = {**it.get("tags", {}), **({field: sorted({*got, *have}) if self.sorts else got + have} if got or have else {})}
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
        self.assertNotIn("files", self.store.get("library.moves")[0], "the owner's list is the Trash's to keep")

    def test_a_film_goes_and_sonarr_is_never_asked(self):
        self.away(self.film)
        self.assertEqual((self.there(self.film), self.there(f"{BIN}/{FILM} #1")), (False, True))
        self.assertIsNone(self.item("Example Film"))
        self.assertEqual(self.sonarr.calls, [])

    def test_only_with_the_owners_list_and_a_name(self):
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

    def test_what_is_not_on_the_owners_list_stays_where_it_is(self):
        files, video = exact_files(self.paths.to_disk(self.home)), f"Season 1/{SHOW} - S01E01.mkv"
        for change in ("size", "mtime", "path", "one more", "one less"):
            with self.subTest(change):
                agreed = json.loads(json.dumps(files))
                if change == "one more":
                    agreed.append({"path": "gone.srt", "size": 1, "mtime": 1})
                elif change == "one less":
                    agreed.pop()
                else:
                    agreed[0][change] = {"size": 11, "mtime": agreed[0]["mtime"] + 1, "path": "x.mkv"}[change]
                self.assertIn("not as it was", self.away(files=agreed, end="refused")["error"])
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

    def test_sonarr_lets_go_of_a_show_before_it_moves_and_has_it_again_only_once_it_is_home(self):
        real, seen = self.mover._rename, []

        def look(job):
            seen.append((self.there(job["src"]), self.sonarr.series["monitored"]))
            real(job)
        self.mover._rename = look
        got = self.away()
        self.assertEqual((seen, self.sonarr.series["monitored"]), ([(True, False)], False))
        self.back(got)
        self.assertEqual((seen, self.sonarr.series["monitored"]), ([(True, False)] * 2, True))

    def test_drop_never_takes_back_a_move_of_the_trash(self):
        """trash.py follows it by its id."""
        self.watching = True
        way = self.away(end="queued")
        self.assertEqual((self.mover.drop(way["id"]), self.mover.view(way["id"])["state"]), (False, "queued"))
        self.watching = False
        self.assertEqual(self.go_on(way["id"])["state"], "moved")
        self.watching = True
        back = self.back(way, end="queued")
        self.assertEqual((self.mover.drop(back["id"]), self.mover.view(back["id"])["state"]), (False, "queued"))
        self.assertIsNone(self.mover.of(self.home), "nor is it a move between the two library folders")

    def test_while_it_is_on_its_way_there_or_home_or_in_it(self):
        """What Keep is refused with. A move between the two library folders is none of these."""
        there, back = "it is on its way to the Trash: once it is there, use Put Back", "it is on its way back from the Trash: ask again once it is home"
        self.assertEqual(self.mover.trashed([self.home]), "")
        self.watching = True
        way = self.away(end="queued")
        self.assertEqual((self.mover.trashed([self.home]), self.mover.trashed([f"{Q}/TV-Shows/Quiet Bay (2015)"])), (there, ""))
        self.watching, real, seen = False, self.mover._left, []
        self.mover._left = lambda job: seen.append(self.mover.trashed([self.home])) or real(job)
        got = self.go_on(way["id"])
        self.assertEqual((seen, self.mover.trashed([self.home])), ([there], "it is in the Trash: use Put Back there"))
        self.watching = True
        home = self.back(got, end="queued")
        self.make()                                 # a restart
        self.assertEqual(self.mover.trashed([self.home]), back)
        self.watching = False
        self.assertEqual(self.go_on(home["id"])["state"], "moved")
        self.assertEqual(self.mover.trashed([self.home]), "")
        self.watching = True
        self.mover.enqueue(self.home, "viewer", to="library" if "automated" in self.home else "automated")
        self.assertEqual(self.mover.trashed([self.home]), "")

    def test_one_that_came_anew_while_the_old_one_is_in_the_trash(self):
        self.away()
        self.put(f"{self.home[len(Q) + 1:]}/new.mkv")
        self.assertEqual(self.mover.trashed([self.home]), "")

    def test_one_that_was_deleted_for_good_has_nothing_to_put_back(self):
        shutil.rmtree(self.paths.to_disk(self.away()["dest"]))
        self.assertEqual(self.mover.trashed([self.home]), "")

    def test_the_place_it_had_is_another_titles_until_it_is_back(self):
        """A move asked for before it went there says so, and says where it is again once it is home."""
        jid = self.mover.enqueue(self.home, "viewer", to="library" if "automated" in self.home else "automated")["id"]
        self.assertTrue(self.mover.drop(jid))
        gone = self.away()
        self.put(f"{self.home[len(Q) + 1:]}/new.mkv")
        self.assertEqual([self.mover.of(what)["at"] for what in (jid, self.home)], ["", self.home])
        shutil.rmtree(self.paths.to_disk(self.home))
        self.go_on(self.mover.enqueue(gone["dest"], "the owner", to="back", journal=gone["id"])["id"])
        self.assertEqual(self.mover.of(jid)["at"], self.home)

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
        self.assertIn("Plex may still show it (not answering: no route)", got["note"])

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
        self.plex.items["10"].update(labels=["Later"], images={"posters": "upload://posters/later", "arts": ""})
        self.assertIsNone(self.back(got)["note"])
        self.assertEqual((self.plex.items["10"]["labels"], self.plex.items["10"]["images"]["posters"]),
                         (["Later"], "upload://posters/later"), "Plex never forgot it: what it has now is the owner's")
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
        self.assertIsNone(self.back(self.away(self.film))["note"])
        self.assertEqual((self.item("Example Film")["guid"], self.item("Example Film")["labels"]), ("plex://movie/20", ["Kept"]))

    def test_one_plex_will_not_match_gets_the_rest_back_all_the_same(self):
        self.plex.takes_for, self.plex.refuses = {"Example Film": "plex://movie/other"}, ("/match?",)
        note = self.back(self.away(self.film))["note"]
        self.assertEqual(self.item("Example Film")["labels"], ["Kept"])
        self.assertIn("Plex takes Example Film for something else", note)
        self.assertEqual(len([c for c in self.plex.calls if "/match?" in c[1]]), 1)

    def test_an_episode_is_never_matched_by_itself(self):
        self.plex.takes_for = {"One": "plex://episode/other"}
        self.assertIn("Plex takes One for something else", self.back(self.away())["note"])
        self.assertFalse([c for c in self.plex.calls if "/match?" in c[1]])

    def test_a_film_plex_does_not_know(self):
        for form in ("local://", "tv.plex.agents.none://"):         # the second in a library of other videos
            with self.subTest(form):
                self.setUp()
                self.plex.items["20"]["guid"], self.plex.takes_for = f"{form}20", {"Example Film": f"{form}77"}
                got = self.away(self.film)
                self.assertIsNone(self.back(got)["note"])
                self.assertEqual(self.item("Example Film")["labels"], ["Kept"])
                self.assertFalse([c for c in self.plex.calls if "/match?" in c[1]])
                self.mover.forget(got["id"])
                self.assertEqual(self.kept(), [])

    def test_a_film_plex_knows_by_now_is_told_and_not_matched_away(self):
        self.plex.items["20"]["guid"], self.plex.takes_for = "local://20", {"Example Film": "plex://movie/5"}
        self.assertIn("Plex takes Example Film for something else", self.back(self.away(self.film))["note"])
        self.assertEqual((self.item("Example Film")["labels"], self.item("Example Film")["guid"]), (["Kept"], "plex://movie/5"))
        self.assertFalse([c for c in self.plex.calls if "/match?" in c[1]])

    def test_an_episode_and_a_season_plex_does_not_know(self):
        self.plex.items["12"]["guid"], self.plex.items["11"]["guid"] = "local://12", "local://11"
        self.plex.takes_for = {"One": "local://88", "Season 1": "local://89"}
        got, at = self.away(), self.now
        self.assertIsNone(self.back(got)["note"])
        self.assertLess(self.now - at - 5 * DAY, 300, "nothing to wait for")
        self.mover.forget(got["id"])
        self.assertEqual(self.kept(), [])

    def test_a_show_that_comes_back_as_two_is_told(self):
        got = self.away()
        for f, known in self.plex.known.items():
            if f.endswith("E02.mkv"):
                known[:] = [(e, season, {**show, "guid": "plex://show/b", "title": "Example Show B"}) for e, season, show in known]
        note = self.back(got)["note"]
        self.assertIn("Example Show: Plex lists it another way now, so what was yours in it was not put back (and 1 more)", note)

    def test_an_episode_that_comes_back_with_another_number_is_told(self):
        self.plex.add(14, "episode", "Three", [f"/media/tv-automated/{SHOW}/Season 1/{SHOW} - S01E02.mkv"], show="10", index=3,
                      parent=1, labels=["Third"])
        got = self.away()
        for known in self.plex.known.values():
            for e, _, _ in known:
                e["index"] = 4 if e["title"] == "Three" else e["index"]
        self.assertIn("Three: Plex lists it another way now", self.back(got)["note"])

    def test_a_season_that_is_only_in_its_other_folder_is_not_missed(self):
        self.put(f"TV-Shows/{SHOW}/Season 2/{SHOW} - S02E01.mkv")
        self.plex.add(15, "season", "Season 2", show="10", index=2)
        self.plex.add(16, "episode", "Later", [f"/media/tv/{SHOW}/Season 2/{SHOW} - S02E01.mkv"], show="10", index=1, parent=2)
        got = self.away()
        del self.plex.items["15"], self.plex.items["16"]
        self.assertIsNone(self.back(got)["note"])

    def test_labels_the_owner_locked_stay_locked(self):
        self.plex.items["20"].update(labels=[], locks=["label"])
        self.assertIsNone(self.back(self.away(self.film))["note"])
        self.assertEqual((self.item("Example Film")["labels"], self.item("Example Film")["locks"]), ([], ["addedAt", "label"]))

    def test_a_lock_that_is_lost_is_told(self):
        self.plex.items["20"]["locks"] = ["genre", "title", "label", "thumb"]
        self.assertIn("Example Film: its genre is no longer locked", self.back(self.away(self.film))["note"])

    def test_the_fields_the_owner_wrote_over_are_as_they_were_and_locked(self):
        owned = {"genre": ["Western", "Drama"], "director": ["Ann Example"], "writer": ["Bo Example"],
                 "producer": ["Cy Example"], "country": ["Norway"]}
        self.plex.items["20"].update(tags={**owned}, locks=sorted(owned))
        self.plex.finds = {"Example Film": {"genre": ["Action"], "director": ["Dee Example"], "country": ["Norway"]}}
        self.assertIsNone(self.back(self.away(self.film))["note"])
        film = self.item("Example Film")
        self.assertEqual((film["tags"], film["locks"]), (owned, sorted([*owned, "addedAt", "label"])))

    def test_the_fields_of_a_show_and_an_episode_too(self):
        self.plex.items["10"].update(tags={"genre": ["Western"]}, locks=["genre"])
        self.plex.items["12"].update(tags={"director": ["Ann Example"]}, locks=["director"])
        self.plex.finds = {"Example Show": {"genre": ["Action"]}, "One": {"director": ["Dee Example"]}, "Two": {"director": ["Dee Example"]}}
        self.assertIsNone(self.back(self.away())["note"])
        self.assertEqual([self.item(t)["tags"] for t in ("Example Show", "One", "Two")],
                         [{"genre": ["Western"]}, {"director": ["Ann Example"]}, {"director": ["Dee Example"]}])

    def test_one_put_in_the_trash_before_these_were_recorded(self):
        self.plex.items["20"].update(tags={"genre": ["Western"]}, locks=["genre"])
        self.plex.finds = {"Example Film": {"genre": ["Action"]}}
        got = self.away(self.film)
        path = os.path.join(self.journal, f"library-move-{got['id']}.json")
        with open(path) as f:
            journal = json.load(f)
        for i in journal["plex"]["items"]:
            del i["tags"]
        with open(path, "w") as f:
            json.dump(journal, f)
        self.assertEqual(self.back(got)["note"], "Example Film: its genre is no longer locked")
        self.assertEqual(self.item("Example Film")["tags"], {"genre": ["Action"]})

    def test_a_list_that_is_another_in_the_end_is_told(self):
        self.plex.items["20"].update(tags={"genre": ["Western"]}, locks=["genre"])
        self.plex.finds, self.plex.keeps = {"Example Film": {"genre": ["Action"]}}, True
        self.assertEqual(self.back(self.away(self.film))["note"], "Example Film: its genre changed")

    def test_a_plex_with_an_order_of_its_own_and_no_name_twice_is_no_change(self):
        self.plex.items["20"].update(tags={"genre": ["Western", "Drama", "Western"]}, locks=["genre"])
        self.plex.sorts = True
        self.assertIsNone(self.back(self.away(self.film))["note"])
        self.assertEqual(self.item("Example Film")["tags"], {"genre": ["Drama", "Western"]})

    def test_a_plex_that_is_busy_or_away_is_asked_again(self):
        for late in (OSError("no route"), urllib.error.HTTPError("", 503, "Busy", None, None)):
            with self.subTest(late):
                self.setUp()
                self.plex.items["20"].update(tags={"genre": ["Western"]}, locks=["genre"])
                got, put, away = self.away(self.film), self.plex.put, [late]

                def once(path):
                    if "genre" in path and away:
                        raise away.pop()
                    put(path)
                self.plex.put = once
                back = self.go_on(self.mover.enqueue(got["dest"], "test", to="back", journal=got["id"])["id"])
                self.assertEqual((back["state"], back["note"], away), ("moved", None, []))
                self.assertEqual(self.item("Example Film")["tags"], {"genre": ["Western"]})

    def test_one_that_gets_another_key_just_before_gets_everything_back_all_the_same(self):
        """Plex joined it with another copy, or split it off."""
        for title, path in (("Example Film", self.film), ("One", self.home)):
            with self.subTest(title):
                self.setUp()
                self.plex.items["20" if path == self.film else "12"].update(labels=["Kept"])
                got, items, once = self.away(path), self.mover.items.items, [1]

                def late(rks):
                    if once and got["state"] == "moved" and not self.there(got["dest"]):
                        once.pop()
                        old = self.item(title)
                        del self.plex.items[old["rk"]]
                        self.plex.items["950"] = {**old, "rk": "950"}
                    return items(rks)
                self.mover.items.items = late
                back = self.go_on(self.mover.enqueue(got["dest"], "test", to="back", journal=got["id"])["id"])
                self.assertEqual((back["state"], back["note"], once), ("moved", None, []))
                self.assertEqual((self.item(title)["rk"], self.item(title)["labels"]), ("950", ["Kept"]))

    def test_a_field_plex_fails_at_every_time_costs_the_others_nothing(self):
        self.plex.items["10"].update(tags={"genre": ["Western"]}, locks=["genre"])
        self.plex.items["12"].update(tags={"director": ["Ann Example"]}, locks=["director"])
        self.plex.items["13"]["labels"] = ["Second"]
        got, put = self.away(), self.plex.put

        def broken(path):
            if "genre" in path:
                raise urllib.error.HTTPError(path, 500, "Internal Server Error", None, None)
            put(path)
        self.plex.put = broken
        back = self.go_on(self.mover.enqueue(got["dest"], "test", to="back", journal=got["id"])["id"], 60)
        self.assertEqual(back["state"], "moved", back)
        self.assertEqual((self.item("One")["tags"], self.item("Two")["labels"]), ({"director": ["Ann Example"]}, ["Second"]))

    def test_a_field_plex_fails_at_once_or_twice_is_given_again(self):
        self.plex.items["20"].update(tags={"genre": ["Western"]}, locks=["genre"])
        got, put, late = self.away(self.film), self.plex.put, [1]

        def busy(path):
            if "genre" in path and late:
                late.pop()
                raise urllib.error.HTTPError(path, 503, "Busy", None, None)
            put(path)
        self.plex.put = busy
        self.assertIsNone(self.back(got)["note"])       # in one tick
        self.assertEqual((self.item("Example Film")["tags"], late), ({"genre": ["Western"]}, []))
        got = self.away(self.film)
        late += [1, 1]
        back = self.go_on(self.mover.enqueue(got["dest"], "test", to="back", journal=got["id"])["id"])    # and later
        self.assertEqual((back["note"], self.item("Example Film")["tags"], late), (None, {"genre": ["Western"]}, []))

    def test_one_that_gets_another_key_while_its_fields_are_given_gets_them_all_the_same(self):
        self.plex.items["20"].update(tags={"genre": ["Western"]}, locks=["genre"])
        got, put, before = self.away(self.film), self.plex.put, []

        def late(path):
            if "genre" in path:
                old = self.item("Example Film")
                if not before:
                    before.append(old["rk"])
                    del self.plex.items[old["rk"]]
                    self.plex.items["950"] = {**old, "rk": "950"}
                if f"id={before[0]}&" in path:
                    raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
            put(path)
        self.plex.put = late
        back = self.go_on(self.mover.enqueue(got["dest"], "test", to="back", journal=got["id"])["id"])
        self.assertEqual((back["note"], self.item("Example Film")["tags"]), (None, {"genre": ["Western"]}))

    def test_one_that_gets_another_key_before_the_second_look_gives_its_fields_is_tried_again(self):
        self.plex.items["20"].update(tags={"genre": ["Western"]}, locks=["genre"])
        got, put, times = self.away(self.film), self.plex.put, []

        def late(path):
            if "genre" in path:
                old = self.item("Example Film")
                times.append(old["rk"])
                if len(times) == 1:                     # Plex finds more just before the first lock,
                    old["tags"] = {"genre": ["Action"]}
                elif len(times) == 2:                   # and has another key for it before the second
                    del self.plex.items[old["rk"]]
                    self.plex.items["950"] = {**old, "rk": "950"}
                if f"id={self.item('Example Film')['rk']}&" not in path:
                    raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
            put(path)
        self.plex.put = late
        back = self.go_on(self.mover.enqueue(got["dest"], "test", to="back", journal=got["id"])["id"])
        self.assertEqual((back["note"], self.item("Example Film")["tags"], times[2:]), (None, {"genre": ["Western"]}, ["950"]))

    def test_what_plex_finds_just_before_the_lock_is_taken_away_again(self):
        self.plex.items["20"].update(tags={"genre": ["Western"]}, locks=["genre"])
        got, put, once = self.away(self.film), self.plex.put, [1]

        def late(path):
            if "genre" in path and once:
                once.pop()
                self.item("Example Film")["tags"] = {"genre": ["Action"]}
            put(path)
        self.plex.put = late
        self.assertIsNone(self.back(got)["note"])
        self.assertEqual((self.item("Example Film")["tags"], once), ({"genre": ["Western"]}, []))

    def test_a_film_with_another_key_just_before_its_records_are_written_waits(self):
        snapshot, once = self.mover._snapshot, [1]

        def late(job):
            if once and once.pop():
                self.plex.items["820"] = {**self.plex.items.pop("20"), "rk": "820"}
            snapshot(job)
        self.mover._snapshot = late
        jid = self.mover.enqueue(self.film, "test", to="trash", name=f"{FILM} #1", files=exact_files(self.paths.to_disk(self.film)))["id"]
        self.assertEqual(self.go_on(jid)["state"], "moved")

    def test_a_name_with_a_comma_in_it_is_one_name(self):
        self.plex.items["20"].update(tags={"writer": ["Bo Example, Jr."]}, locks=["writer"])
        self.plex.finds = {"Example Film": {"writer": ["Cy Example, Sr.", "Dee & Co", "100% Example"]}}
        self.assertIsNone(self.back(self.away(self.film))["note"])
        self.assertEqual(self.item("Example Film")["tags"], {"writer": ["Bo Example, Jr."]})

    def test_the_same_names_in_another_order_are_put_in_the_owners(self):
        self.plex.items["20"].update(tags={"genre": ["Western", "Drama"]}, locks=["genre"])
        self.plex.finds = {"Example Film": {"genre": ["Drama", "Western"]}}
        self.assertIsNone(self.back(self.away(self.film))["note"])
        self.assertEqual(self.item("Example Film")["tags"], {"genre": ["Western", "Drama"]})

    def test_a_field_that_was_not_locked_is_left_to_plex(self):
        self.plex.items["20"].update(tags={"genre": ["Western"]})
        self.plex.finds = {"Example Film": {"genre": ["Action"]}}
        self.assertIsNone(self.back(self.away(self.film))["note"])
        self.assertEqual((self.item("Example Film")["tags"], "genre" in self.item("Example Film")["locks"]), ({"genre": ["Action"]}, False))

    def test_a_field_locked_with_nothing_in_it_is_never_locked_with_something(self):
        self.plex.items["20"].update(tags={"genre": []}, locks=["genre"])
        self.plex.finds = {"Example Film": {"genre": ["Action"]}}
        self.assertEqual(self.back(self.away(self.film))["note"], "Example Film: its genre is no longer locked")
        self.assertNotIn("genre", self.item("Example Film")["locks"])

    def test_a_field_plex_does_not_take_is_told_and_costs_the_others_nothing(self):
        self.plex.items["20"].update(tags={"genre": ["Western"], "director": ["Ann Example"]}, locks=["director", "genre", "label"])
        self.plex.finds = {"Example Film": {"genre": ["Action"]}}
        self.plex.refuses = ("genre",)
        self.assertEqual(self.back(self.away(self.film))["note"], "Example Film: its genre is no longer locked")
        film = self.item("Example Film")
        self.assertEqual((film["labels"], film["tags"], "director" in film["locks"]), (["Kept"], {"genre": ["Action"], "director": ["Ann Example"]}, True))

    def test_a_picture_the_owner_locked_stays_locked_when_plex_shows_the_same_by_itself(self):
        logo = {"clearLogos": "metadata://clearLogos/20"}
        self.plex.items["20"].update(locks=["clearLogo", "thumb"], images={**self.plex.items["20"]["images"], **logo})
        self.assertIsNone(self.back(self.away(self.film))["note"])
        film = self.item("Example Film")
        self.assertNotEqual(film["rk"], "20")
        self.assertEqual(film["images"], {"posters": "metadata://posters/20", "arts": "metadata://art/20", **logo})
        self.assertEqual(film["locks"], ["addedAt", "clearLogo", "label", "thumb"], "and nothing the owner had not locked")

    def test_pictures_locked_in_a_show_a_season_and_an_episode_stay_locked(self):
        for rk, field in (("10", "art"), ("11", "thumb"), ("12", "thumb")):
            self.plex.items[rk]["locks"] = [field]
        self.assertIsNone(self.back(self.away())["note"])
        self.assertEqual([[x for x in self.item(t)["locks"] if x in ("art", "thumb")] for t in ("Example Show", "Season 1", "One", "Two")],
                         [["art"], ["thumb"], ["thumb"], []])

    def test_a_lock_on_a_seasons_picture_that_is_not_recorded_is_told(self):
        self.plex.items["11"]["locks"] = ["clearLogo"]
        self.assertIn("Season 1: a locked field came unlocked", self.back(self.away())["note"] or "")

    def test_a_picture_plex_changes_just_before_it_is_locked_is_put_back(self):
        self.plex.items["20"]["locks"] = ["thumb"]
        got, put, late = self.away(self.film), self.plex.put, [1]

        def refreshed(path):
            if "thumb.locked" in path and late:
                late.pop()
                self.item("Example Film")["images"]["posters"] = "metadata://posters/other"
            put(path)
        self.plex.put = refreshed
        self.assertEqual((self.back(got)["note"], late), (None, []))
        film = self.item("Example Film")
        self.assertEqual(self.plex.fetch(f"/library/metadata/{film['rk']}/thumb"), b"metadata://posters/20")
        self.assertIn("thumb", film["locks"])

    def test_a_picture_lock_plex_does_not_take_is_told(self):
        self.plex.items["20"]["locks"], self.plex.refuses = ["thumb"], ("thumb.locked",)
        self.assertEqual(self.back(self.away(self.film))["note"], "Example Film: its poster is no longer locked")

    def test_a_picture_lock_plex_does_not_take_costs_the_others_nothing(self):
        self.plex.items["20"]["locks"], self.plex.refuses = ["art", "thumb"], ("art.locked",)
        self.assertEqual(self.back(self.away(self.film))["note"], "Example Film: its background is no longer locked")
        self.assertIn("thumb", self.item("Example Film")["locks"])

    def test_a_picture_locked_away_stays_away_or_is_told(self):
        for now, locked, note in (("", True, None), ("metadata://clearLogos/new", False, "Example Film: its logo is no longer locked")):
            with self.subTest(now):
                self.setUp()
                self.plex.items["20"]["locks"] = ["clearLogo"]
                got = self.away(self.film)
                for known in self.plex.known.values():
                    for film, _, _ in known:
                        film["images"]["clearLogos"] = now
                self.assertEqual(self.back(got)["note"], note)
                self.assertEqual("clearLogo" in self.item("Example Film")["locks"], locked)

    def test_the_date_the_owner_locked_stays_locked_when_plex_gives_it_the_same(self):
        self.plex.items["20"].update(labels=[], locks=["addedAt"], added=2000)
        self.assertIsNone(self.back(self.away(self.film))["note"])
        self.assertEqual(self.item("Example Film")["locks"], ["addedAt"])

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

    def test_one_the_owner_follows_again_meanwhile_stays_followed_when_it_has_to_wait(self):
        got = self.away()
        self.sonarr.series["monitored"] = True

        def late(job):
            raise Wait("someone is watching on Plex")
        self.mover._last_look = late
        self.back(got, end="queued")
        self.assertTrue(self.sonarr.series["monitored"])

    def test_a_show_the_owner_did_not_follow_is_not_followed_now(self):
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
        self.assertIn("what was yours in it was not put back in Plex (not answering: no route)", back["note"])
        self.mover.forget(got["id"])
        self.assertEqual(len(self.kept()), 2, "Plex has not got anything back yet")


class HisPlaylists(TrashBase):
    def setUp(self):
        super().setUp()
        for rk, title in ((30, "Before"), (31, "After")):
            self.put(f"Movies/{title}/{title}.mkv")
            self.plex.add(rk, "movie", title, [f"/media/movies/{title}/{title}.mkv"])

    def moves(self):
        return [c for c in self.plex.calls if c[0] == "put" and "/playlists/" in c[1]]

    def test_it_is_back_where_it_was(self):
        self.plex.playlist("70", "Evening", "30", "20", "31")
        got = self.away(self.film)
        self.assertEqual(self.plex.listed(), ["Before", "After"])
        self.assertIsNone(self.back(got)["note"])
        self.assertEqual(self.plex.listed(), ["Before", "Example Film", "After"])

    def test_the_first_one_is_first_again(self):
        self.plex.playlist("70", "Evening", "20", "30")
        self.back(self.away(self.film))
        self.assertEqual(self.plex.listed(), ["Example Film", "Before"])

    def test_a_show_and_one_that_is_in_it_twice(self):
        self.plex.playlist("70", "Evening", "13", "30", "12", "13", "31", "12")
        self.plex.playlist("71", "Late", "30", "13")
        self.assertIsNone(self.back(self.away())["note"])
        self.assertEqual(self.plex.listed(), ["Two", "Before", "One", "Two", "After", "One"])
        self.assertEqual(self.plex.listed("71"), ["Before", "Two"])

    def test_what_the_owner_changed_meanwhile_stays(self):
        self.plex.playlist("70", "Evening", "30", "31", "20")
        self.plex.playlist("71", "Late", "20", "30")
        got = self.away(self.film)
        self.plex.playlists["70"]["items"] = [[300, "13"], [100, "30"], [301, "12"]]    # the owner took After out
        del self.plex.playlists["71"]
        self.assertIsNone(self.back(got)["note"])
        self.assertEqual(self.plex.listed(), ["Two", "Before", "Example Film", "One"])
        self.assertEqual(sorted(self.plex.playlists), ["70"], "one the owner deleted stays deleted")

    def test_one_the_owner_took_out_that_never_left_plex_stays_out(self):
        self.put(f"TV-Shows/{SHOW}/Season 1/{SHOW} - S01E01.720p.mkv")
        self.plex.items["12"]["files"].append(f"/media/tv/{SHOW}/Season 1/{SHOW} - S01E01.720p.mkv")
        self.plex.playlist("70", "Evening", "12", "30", "13")
        got = self.away()
        self.assertEqual(self.plex.listed(), ["One", "Before"])
        self.plex.playlists["70"]["items"].pop(0)
        self.back(got)
        self.assertEqual(self.plex.listed(), ["Before", "Two"])

    def test_one_the_owner_took_out_that_is_in_the_other_folder_stays_out(self):
        self.put(f"TV-Shows/{SHOW}/Season 1/{SHOW} - S01E09.mkv")
        self.plex.add(19, "episode", "Nine", [f"/media/tv/{SHOW}/Season 1/{SHOW} - S01E09.mkv"], show="10", index=9, parent=1)
        self.plex.playlist("70", "Evening", "19", "30", "13")
        got = self.away()
        self.plex.playlists["70"]["items"].pop(0)
        self.assertIsNone(self.back(got)["note"])
        self.assertEqual(self.plex.listed(), ["Before", "Two"])

    def test_the_others_are_not_touched(self):
        self.plex.playlist("70", "Smart", "30", "20", smart=True)
        self.plex.playlist("71", "Without it", "30", "31")
        got = self.away(self.film)
        with open(os.path.join(self.journal, f"library-move-{got['id']}.json")) as f:
            self.assertEqual(json.load(f)["plex"]["playlists"], [])
        self.assertIsNone(self.back(got)["note"])
        self.assertEqual(self.moves(), [])

    def test_one_that_is_not_as_it_was_is_named(self):
        for refused in ("/items?uri=", "/move"):
            with self.subTest(refused):
                self.setUp()
                self.plex.playlist("70", "Evening", "30", "20", "31")
                self.plex.refuses = (refused,)
                got = self.away(self.film)
                self.assertEqual(self.back(got)["note"], "the playlist Evening is not as it was")
                self.mover.forget(got["id"])
                self.assertEqual(len(self.kept()), 2, "its order is still in the journal")

    def test_one_plex_does_not_list_is_named(self):
        self.plex.playlist("70", "Evening", "30", "20")
        got = self.away(self.film)
        self.plex.scans = False
        self.assertIn("the playlist Evening is not as it was", self.back(got)["note"])

    def test_done_again_nothing_is_in_it_twice(self):
        self.plex.playlist("70", "Evening", "30", "20", "31")
        got, real, broke = self.away(self.film), self.plex.put, []

        def put(path):
            if path.startswith("/playlists/70/items/") and not broke:
                broke.append(path)
                raise OSError("no route")
            real(path)
        self.plex.put = put
        back = self.go_on(self.back(got, end="running")["id"])
        self.assertEqual((back["state"], back["note"], len(broke)), ("moved", None, 1))
        self.assertEqual(self.plex.listed(), ["Before", "Example Film", "After"])

    def test_playlists_that_cannot_be_read_keep_it_from_going(self):
        self.plex.playlist("70", "Evening", "20")
        real = self.plex.get

        def get(path):
            if path.startswith("/playlists"):
                raise OSError("no route")
            return real(path)
        self.plex.get = get
        self.assertIn("no route", self.away(self.film, end="queued")["note"])
        self.assertTrue(self.there(self.film))


class GivenUp(TrashBase):
    def test_every_step_that_is_given_up_says_what_is_missing(self):
        for step, words in (("_playlists", "playlists"), ("_extras", "extras"), ("_pictures", "pictures"), ("_sonarr", "Sonarr")):
            with self.subTest(step):
                self.setUp()
                got = self.away()

                def broken(job):
                    raise OSError("no route")
                setattr(self.mover, step, broken)
                back = self.go_on(self.back(got, end="running")["id"], 2 * TRIES)
                self.assertEqual(back["state"], "moved")
                self.assertRegex(back["note"], rf"{words}.* \(not answering: no route\)")

    def test_a_way_back_to_how_it_was_that_fails_ends_it_with_a_notice(self):
        def broken(job):
            raise OSError("no route")

        def stops(job):
            raise Wait("someone is watching on Plex")
        for step in ("_unwind", "_rollback"):
            for to in ("trash", "back"):
                with self.subTest(f"{to}: {step}"):
                    self.setUp()
                    more = {"name": f"{SHOW} #1", "files": exact_files(self.paths.to_disk(self.home))}
                    if to == "back":
                        got = self.away()
                        more = {"journal": got["id"]}
                    setattr(self.mover, step, broken)
                    if step == "_unwind":
                        self.mover._snapshot = stops
                    else:                                   # it had been moved already
                        def moved(job):
                            job["touched"] = True
                            stops(job)
                        self.mover._rename = moved
                    jid = self.mover.enqueue(self.home if to == "trash" else self.bin, "test", to=to, **more)["id"]
                    got = self.go_on(jid, 2 * TRIES)
                    self.assertEqual(got["state"], "failed", got)
                    self.assertIn(f"stopped at {step[1:]}", got["error"])
                    self.assertIn("stopped", self.attention()[0]["title"])
                    for whole in (step, "_snapshot", "_rename"):
                        vars(self.mover).pop(whole, None)
                    self.assertEqual(self.move(self.film, to="automated")["state"], "moved", "the next one has its turn")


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
        for step in ("_quiet", "_snapshot", "_rename", "_listed", "_playlists", "_extras", "_pictures", "_sonarr", "_finish"):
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
        for _ in range(DAYS * 24 - 1):                              # only days in which the service runs count
            self.now += 3600
            self.trash.tick()
        self.assertTrue(self.there(self.bin))
        self.now += 3600
        self.trash.tick()
        self.assertEqual((self.there(self.bin), self.trash.view()["items"], self.kept()), (False, [], []))
        self.assertTrue(self.there(self.film))

    def week_says_yes(self):
        """The week's yes while somebody is watching: (whether the title is still there, what the week hears of it), as a function."""
        self.ask("back", self.bin)
        self.minute()
        door = trashed.IntoTheTrash(self.trash)
        plan = door.ask({"folder": self.home})
        self.watching = True
        got = door.ask({"folder": self.home, "confirm": True, "files": plan["files"], "title": plan["title"], "by": "you", "why": ""})
        self.assertEqual(got["state"], "waiting", got["why"])
        self.minute()
        return lambda: (self.there(self.home), [(r["state"], r["why"]) for r in door.rows()])

    def minute(self):
        self.now += 600
        self.mover.tick()
        self.trash.tick()

    def test_the_weeks_yes_waits_for_the_end_of_a_stream(self):
        heard = self.week_says_yes()
        self.assertEqual(heard(), (True, [("waiting", [])]))
        self.assertIn("watching", self.trash.view()["items"][0]["why"])
        self.watching = False
        self.minute()
        self.assertEqual(heard(), (False, [("offloaded", [])]))

    def test_a_file_that_comes_while_the_weeks_yes_waits(self):
        heard = self.week_says_yes()
        with open(self.paths.to_disk(self.home) + "/late.mkv", "w") as f:
            f.write("x")
        self.watching = False
        self.minute()
        there, ((state, why),) = heard()
        self.assertEqual((there, state), (True, "refused"))
        self.assertIn("late.mkv", why[0])

    def test_a_restart_just_after_the_mover_heard_of_the_owners_yes(self):
        self.ask("back", self.bin)
        self.mover.tick()
        self.trash.tick()
        plan, enqueue = self.ask("in", self.home), self.mover.enqueue

        def stops(*a, **k):
            enqueue(*a, **k)
            raise KeyboardInterrupt
        with mock.patch.object(self.mover, "enqueue", stops), self.assertRaises(KeyboardInterrupt):
            self.ask("in", self.home, plan["confirm"])
        t = self.trash
        self.trash = Trash(t.store, t.paths, t.roots, t.mover, t.remove, libraries=t.libraries, streaming=t.streaming, log=t.log, clock=t.clock)
        self.mover.tick()                                           # it may move before the Trash looks
        self.trash.tick()
        self.assertEqual([(i["state"], i["folder"]) for i in self.trash.view()["items"]], [("in", f"{BIN}/{SHOW} #2")])
        self.ask("back", f"{BIN}/{SHOW} #2")
        self.mover.tick()
        self.trash.tick()
        self.assertEqual((self.there(self.home), self.trash.view()["items"]), (True, []))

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
