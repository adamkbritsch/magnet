import os
import tempfile
import threading
import unittest

from automatic import sorter as so
from automatic.seasons import LibraryMap
from automatic.sonarr import SonarrError
from automatic.nfo.doc import MovieDoc, render
from automatic.nfo.paths import Paths as NfoPaths
from automatic.nfo.watch import NfoHooks
from automatic.store import Store

GB = 1024 ** 3
T0 = 1_800_000_000.0


class FakeQB:
    def __init__(self):
        self.torrents = []          # /torrents/info rows
        self.cats = {}
        self.file_lists = {}        # hash -> [{name, size}]
        self.posts = []
        self.deleted = []

    def get_json(self, path, params=None):
        if path.endswith("/torrents/info"):
            return self.torrents
        if path.endswith("/torrents/categories"):
            return self.cats
        raise AssertionError(path)

    def post(self, path, fields):
        self.posts.append((path, dict(fields)))
        if path.endswith("createCategory"):
            self.cats[fields["category"]] = {}
        if path.endswith("setCategory"):
            for t in self.torrents:
                if t["hash"] == fields["hashes"]:
                    t["category"] = fields["category"]
        if path.endswith("setAutoManagement"):
            # Automatic management: the torrent lives in its category's folder.
            for t in self.torrents:
                if t["hash"] == fields["hashes"] and t.get("category"):
                    t["content_path"] = f"/downloads/{t['category']}/{t['name']}"
        if path.endswith("removeCategories"):
            self.cats.pop(fields["categories"], None)
        return "Ok."

    def files(self, h):
        return self.file_lists[h]

    def delete(self, hashes):
        self.deleted.extend(hashes)
        self.torrents = [t for t in self.torrents if t["hash"] not in hashes]

    def start(self, hashes):
        self.started = getattr(self, "started", []) + list(hashes)
        for t in self.torrents:
            if t["hash"] in hashes and t["state"] == "stoppedDL":
                t["state"] = "downloading"

    def stop(self, hashes):
        self.stopped = getattr(self, "stopped", []) + list(hashes)
        for t in self.torrents:
            if t["hash"] in hashes and t["state"] == "downloading":
                t["state"] = "stoppedDL"


class FakeRelay:
    def __init__(self, free):
        self._free = dict(free)     # "/queue/<name>" -> bytes
        self.dirs = set()
        self.jobs = []              # (id, src, dest)
        self.states = {}
        self.made = []

    def free(self):
        return dict(self._free)

    def exists(self, path):
        return path in self.dirs

    def enqueue(self, src, dest_dir, dest_name=None, on_conflict="skip", replace=None):
        jid = len(self.jobs) + 1
        self.jobs.append((jid, src, dest_dir))
        self.names = getattr(self, "names", {})
        self.names[jid] = (dest_name, on_conflict)
        self.replaces = getattr(self, "replaces", {})
        self.replaces[jid] = replace
        self.states[jid] = {"id": jid, "state": "running"}
        return jid

    def call(self, method, path, params=None, body=None):
        if path == "v1/browse":
            return {"entries": list(getattr(self, "listing", {}).get(params["path"], []))}
        raise AssertionError(path)

    def stat(self, path):
        files = getattr(self, "files", set())
        if path in self.dirs or path in files:
            return {"path": path, "is_dir": path in self.dirs}
        return None

    def job(self, jid):
        return self.states.get(jid)

    def mkdir(self, parent, name):
        self.made.append(f"{parent}/{name}")
        self.dirs.add(f"{parent}/{name}")
        return f"{parent}/{name}"

    def move(self, path, dest_dir):
        listing = self.__dict__.setdefault("listing", {})
        name = path.rsplit("/", 1)[1]
        if any(e["name"] == name for e in listing.get(dest_dir, [])):
            raise so.RelayError(f"POST v1/move: 409 {name} is already there")
        self.__dict__.setdefault("moved", []).append((path, dest_dir))
        moved = f"{dest_dir}/{name}"
        for kind in (self.dirs, self.__dict__.setdefault("files", set())):
            if path in kind:
                kind.discard(path)
                kind.add(moved)
        parent = path.rsplit("/", 1)[0]
        item = next(e for e in listing.get(parent, []) if e["path"] == path)
        listing[parent].remove(item)
        listing.setdefault(dest_dir, []).append(dict(item, path=moved))
        return {"path": moved}


class FakeSonarr:
    def __init__(self):
        self.parsed = {}
        self.lookups = {}
        self.down = False

    def get(self, path, **params):
        if self.down:
            raise SonarrError("frozen")
        if path == "parse":
            return self.parsed.get(params["title"], {})
        if path == "series/lookup":
            return self.lookups.get(params["term"], [])
        return {}


class FakePlex:
    def __init__(self):
        self.refreshed = []

    def get(self, path):
        return {"Directory": [{"key": "2", "Location": [{"path": "/media/Movies"}, {"path": "/media/vol2/Movies"}]},
                              {"key": "4", "Location": [{"path": "/media/TV-Shows"}, {"path": "/media/vol2/TV-Shows"}]}]}

    def refresh(self, section, path):
        self.refreshed.append((section, path))


class FakeMatcher:
    """Plex's search: {kind: [(title, year)]}, and every query asked."""
    def __init__(self, known=None):
        self.known = known or {}
        self.asked = []
        self.down = False

    def find(self, title, year, kind):
        from automatic.plexmatch import MatchUnavailable, pick
        self.asked.append((title, year, kind))
        if self.down:
            raise MatchUnavailable("Plex's search did not answer")
        return pick(self.known.get(kind, []), title, year)


class Names(unittest.TestCase):
    def test_what_a_name_says(self):
        self.assertEqual(so.classify("Winter Lantern 2011 MULTi 1080p WEB H264-GRP"), so.MOVIES)
        self.assertEqual(so.classify("Lantern Season 2013 1080p BluRay x264"), so.MOVIES)
        self.assertEqual(so.classify("Show.S01E05.1080p.WEB.h264"), so.TV)
        self.assertEqual(so.classify("The Otter S03 1080p WEB"), so.TV)
        self.assertEqual(so.classify("Show 1x05 HDTV"), so.TV)
        self.assertIsNone(so.classify("Salt and Timber Nora Quillfeather"))
        self.assertIsNone(so.classify("Some Album 2011 FLAC"), "a year alone is not a movie")

    def test_episode_and_show_from_a_name(self):
        self.assertEqual(so.episode_of("the.otter.s03e04.mkv"), (3, 4))
        self.assertEqual(so.episode_of("Show S02 1080p"), (2, None))
        self.assertEqual(so.show_title("Its.Never.Quiet.in.Bramblewick.S18E10.1080p"), "Its Never Quiet in Bramblewick")
        self.assertEqual(so.show_title("Captain.Why.2005.S14E01"), "Captain Why")
        self.assertEqual(so.norm("It's Never Quiet in Bramblewick (2005)"), so.norm("Its Never Quiet in Bramblewick"))
        self.assertEqual(so.norm("The Workshop (US)"), "workshop us")


class Sorting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.qb = FakeQB()
        self.relay = FakeRelay({"/queue/Media": 500 * GB, "/queue/Disk2": 900 * GB, "/queue/Disk3": 60 * GB})
        for v in ("Media", "Disk2", "Disk3"):
            self.relay.dirs |= {f"/queue/{v}/TV-Shows", f"/queue/{v}/Movies"}
        # The TV folders as this service sees them.
        self.here = {v: os.path.join(self.tmp, v) for v in ("Media", "Disk2", "Disk3")}
        for d in self.here.values():
            os.makedirs(d)
        roots = "|".join(f"/host/{v}/TV-Shows>{self.here[v]}>/media/{v}" for v in self.here)
        self.sonarr = FakeSonarr()
        self.plex = FakePlex()
        self.now = [T0]
        self.s = so.Sorter(self.qb, self.relay, self.store, self.sonarr, LibraryMap(roots),
                           relay_map={f"/queue/{v}": f"/host/{v}" for v in self.here},
                           plex=self.plex, plex_map={"/host/Media/Movies": "/media/Movies",
                                                     "/host/Media/TV-Shows": "/media/TV-Shows"},
                           log=lambda m: None, clock=lambda: self.now[0])
        self.s.tick()          # first pass: categories made, the start time fixed

    def torrent(self, h, name, files, category="", added=None, done=True):
        self.qb.torrents.append({"hash": h, "name": name, "category": category, "added_on": added or T0 + 10,
                                 "progress": 1.0 if done else 0.5, "state": "stoppedUP" if done else "downloading",
                                 "amount_left": 0 if done else 1, "content_path": "/downloads/" + name})
        self.qb.file_lists[h] = [{"name": n, "size": s} for n, s in files]
        if not category and added is None and so.classify(name):
            # The pass that gives it TV or Movies moves it into that folder; copies
            # start from there on the next.
            self.s.tick()

    def kinds(self, n=20):
        return [e["kind"] for e in self.store.events(n)]

    # -- Files' place: Movies (W1 Task 10a) ------------------------------------------------------
    def place_movie(self, name, files, **kw):
        return self.s.place(dict({"category": "Movies", "name": name,
                                  "files": [{"path": p, "size": z} for p, z in files]}, **kw))

    FILM = [("/queue/Media/Inbox/q.mkv", 5 * GB), ("/queue/Media/Inbox/q.en.srt", 1000)]

    def test_place_movies_joins_the_existing_title_year_folder_on_any_volume(self):
        self.relay.listing = {"/queue/Disk3/Movies": [{"name": "Quiet Bay (2015)", "is_dir": True,
                                                       "path": "/queue/Disk3/Movies/Quiet Bay (2015)"}]}
        got = self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM, volume="/queue/Media")
        folder = "/queue/Disk3/Movies/Quiet Bay (2015)"
        self.assertEqual(got, {"folder": folder, "loose": False,
                               "places": [{"path": p, "dest": folder} for p, _ in self.FILM]})
        self.assertEqual(self.relay.made, [], "the folder is there already")

    def test_place_movies_joins_a_film_folder_inside_a_collection_folder(self):
        self.relay.listing = {
            "/queue/Disk2/Movies": [{"name": "Bay Collection", "is_dir": True, "path": "/queue/Disk2/Movies/Bay Collection"}],
            "/queue/Disk2/Movies/Bay Collection": [{"name": "Quiet Bay (2015)", "is_dir": True,
                                                    "path": "/queue/Disk2/Movies/Bay Collection/Quiet Bay (2015)"}]}
        got = self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM)
        self.assertEqual(got["folder"], "/queue/Disk2/Movies/Bay Collection/Quiet Bay (2015)")

    # What a film's folder holds is what its movie.nfo says; its name decides where there is none.
    def nfo(self, folder, title, year):
        """Writes folder's movie.nfo (or, without a title, one that can't be read) where the hooks read it."""
        self.s.nfo = self.s.nfo or NfoHooks(self.store, lambda: None, NfoPaths(
            {f"/queue/{v}": d for v, d in self.here.items()}, {}), lambda m: None)
        host = self.s.nfo.paths.to_disk(folder)
        os.makedirs(host, exist_ok=True)
        with open(os.path.join(host, "movie.nfo"), "wb") as f:
            f.write(render(MovieDoc(title=title, year=year)) if title else b"<movie")

    def test_a_film_folder_is_joined_by_its_nfo_even_when_its_name_differs(self):
        self.entry("/queue/Media/Movies", "Another Film (2001)", True)
        folder = self.entry("/queue/Disk3/Movies", "Quiet Bay Redux (2015)", True)
        self.nfo("/queue/Media/Movies/Another Film (2001)", "Another Film", 2001)
        self.nfo(folder, "Quiet Bay", 2015)
        self.assertEqual(self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM)["folder"], folder)
        self.nfo(folder, "Quiet Bay", 2005)
        os.utime(os.path.join(self.s.nfo.paths.to_disk(folder), "movie.nfo"), (5, 5))
        self.assertEqual(self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM)["folder"],
                         "/queue/Disk2/Movies/Quiet Bay (2015)", "read again once it has changed")

    def test_the_folder_of_the_films_own_name_comes_before_another_its_nfo_names(self):
        other = self.entry("/queue/Media/Movies", "Quiet Bay Redux (2015)", True)
        folder = self.entry("/queue/Disk3/Movies", "Quiet Bay (2015)", True)
        self.nfo(other, "Quiet Bay", 2015)
        self.nfo(folder, "Quiet Bay", 2015)
        self.assertEqual(self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM)["folder"], folder)

    def test_without_an_nfo_the_folder_name_decides_as_before(self):
        folder = self.entry("/queue/Disk3/Movies", "Quiet Bay (2015)", True)
        for title in (None, ""):
            self.assertEqual(self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM)["folder"], folder)
            self.nfo(folder, title, 2015)           # then one that can't be read

    def test_a_folder_whose_nfo_is_another_film_is_never_joined_whatever_its_name(self):
        folder = self.entry("/queue/Disk3/Movies", "Quiet Bay (2015)", True)
        self.nfo(folder, "Loud Bay", 2016)
        self.assertEqual(self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM)["folder"],
                         "/queue/Disk2/Movies/Quiet Bay (2015)")
        with self.assertRaisesRegex(ValueError, "Loud Bay"):    # where a new folder would be that very one
            self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM, volume="/queue/Disk3")

    def test_a_download_never_joins_a_film_folder_under_an_automated_folder(self):
        self.relay.dirs.add("/queue/Disk3/movies-automated")
        folder = self.entry("/queue/Disk3/movies-automated", "Quiet Bay (2015)", True)
        self.nfo(folder, "Quiet Bay", 2015)
        self.assertEqual(self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM)["folder"],
                         "/queue/Disk2/Movies/Quiet Bay (2015)")

    def test_keep_both_refuses_a_folder_whose_nfo_is_another_film(self):
        movies, h = "/queue/Media/Movies", "9" * 40
        folder = self.entry(movies, "Old Film (2011)", True)
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.assertEqual(len(self.s.replace_candidates(h, "Movies")["candidates"]), 1)
        self.s.replace_when_done(h, folder, "beside")
        self.nfo(folder, "Older Film", 2011)
        self.s.nfo.sorter_done = lambda *a, **k: None
        self.s.tick()
        self.assertEqual((self.store.get("sorter.torrents")[h]["status"], self.relay.jobs), ("refused", []))
        self.assertEqual(self.s.replace_candidates(h, "Movies")["candidates"], [], "nor is it offered")

    def test_keep_both_takes_a_folder_whose_film_goes_by_plexs_title(self):
        movies, h = "/queue/Media/Movies", "9" * 40
        folder = self.entry(movies, "Old Film (2011)", True)
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.store.put("sorter.matched", {h: {"category": "Movies", "ok": True, "plex": ["The Old Film", 2011]}})
        self.nfo(folder, "The Old Film", 2011)
        self.s.nfo.sorter_done = lambda *a, **k: None
        self.s.replace_when_done(h, folder, "beside")
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Old.Film.2011.2160p.WEB-GRP", folder)])

    def test_place_movies_makes_a_new_folder_on_the_roomiest_volume_or_the_one_given(self):
        got = self.place_movie("Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0]", self.FILM)
        self.assertEqual((got["folder"], got["loose"]), ("/queue/Disk2/Movies/Sky-Hook (2011)", False))
        self.assertEqual(self.relay.made, ["/queue/Disk2/Movies/Sky-Hook (2011)"])
        got = self.place_movie("Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0]", self.FILM, volume="/queue/Media")
        self.assertEqual(got["folder"], "/queue/Media/Movies/Sky-Hook (2011)")

    def test_place_movies_without_a_year_is_loose_in_the_root(self):
        got = self.place_movie("Untitled Home Video", self.FILM)
        self.assertEqual((got["folder"], got["loose"]), ("/queue/Disk2/Movies", True))
        self.assertEqual(self.place_movie("Untitled Home Video", self.FILM, volume="/queue/Media")["folder"],
                         "/queue/Media/Movies")
        self.assertEqual(self.relay.made, [])

    def test_place_movies_dry_creates_nothing(self):
        got = self.place_movie("Sky-Hook (2011)", self.FILM, dry=True)
        self.assertEqual(got["folder"], "/queue/Disk2/Movies/Sky-Hook (2011)")
        self.assertEqual(self.relay.made, [])
        with self.assertRaises(ValueError):                       # no room anywhere: the sorter's reason
            self.place_movie("Sky-Hook (2011)", [("/queue/Media/Inbox/q.mkv", 2000 * GB)], dry=True)

    def test_place_tv_reply_is_unchanged(self):
        got = self.s.place({"category": "TV", "name": "Example.Show.S01E01.1080p.WEB-DL-GRP", "dry": True,
                            "files": [{"path": "/queue/Media/Inbox/Example.Show.S01E01.1080p.WEB-DL-GRP.mkv",
                                       "size": GB}]})
        self.assertEqual(set(got), {"show", "places"})
        self.qb.cats["Other"] = {"savePath": "/downloads/Other"}
        self.s.tick()
        with self.assertRaisesRegex(ValueError, "is not placed episode by episode"):
            self.s.place({"category": "Other", "name": "x", "files": []})

    # -- W4's reserved category and worker folder ----------------------------------------------
    def test_check_category_is_reserved(self):
        h = "c" * 40
        self.qb.cats["magnet-check"] = {}
        self.qb.torrents.append({"hash": h, "name": "Probe Film 2015 1080p BluRay", "category": "magnet-check",
                                 "added_on": T0 + 10, "progress": 1.0, "state": "stoppedUP", "amount_left": 0,
                                 "content_path": "/downloads/magnet-check/Probe Film 2015 1080p BluRay"})
        self.qb.file_lists[h] = [{"name": "Probe Film 2015 1080p BluRay/p.mkv", "size": GB}]
        for _ in range(3):
            self.s.tick()
        self.assertNotIn("magnet-check", {c["name"] for c in self.s.categories()})
        self.assertEqual(self.relay.jobs, [])
        self.assertEqual([p for p in self.qb.posts if p[1].get("hashes") == h], [], "no superseed, no parking")
        self.assertEqual(self.qb.deleted, [])

    def test_sorter_never_touches_worker_folder(self):
        named = []
        for m in ("exists", "stat", "enqueue", "mkdir", "move"):
            real = getattr(self.relay, m)
            setattr(self.relay, m, lambda *a, _real=real, **k: (named.extend(str(x) for x in a), _real(*a, **k))[1])
        real_call = self.relay.call
        self.relay.call = lambda method, path, params=None, body=None: (
            named.extend([path, str(params), str(body)]), real_call(method, path, params, body))[1]
        self.torrent("d" * 40, "Worker Job 2015 1080p", [("Worker Job 2015 1080p/w.mkv", GB)], category="Movies")
        self.qb.torrents[-1]["content_path"] = "/downloads/.magnet-worker/Worker Job 2015 1080p"
        with self.assertRaises(ValueError):
            self.s.copy_when_done("/seedbox/downloads/.magnet-worker/job.json", "/queue/Disk2/Movies")
        self.store.put("sorter.pending", [{"id": "old", "src": "/seedbox/downloads/.magnet-worker/job.json",
                                           "dest_dir": "/queue/Disk2/Movies", "dest_name": None,
                                           "on_conflict": None, "at": T0}])
        for _ in range(3):
            self.s.tick()
        self.assertEqual([n for n in named if "/.magnet-worker" in n], [])

    # -- will Plex match it? --------------------------------------------------------------
    def test_a_movie_plex_matches_by_its_file_name_is_copied_as_it_is(self):
        self.s.matcher = FakeMatcher({"movie": [("Film", 2011)]})
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film 2011 1080p BluRay/Film.2011.1080p.mkv", 8 * GB)])
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1)
        self.assertIsNone(self.relay.names[1][0], "its own name")
        self.assertEqual(self.s.unmatched_items()["items"], [])

    def test_a_movie_matched_only_by_the_torrents_name_is_copied_under_that_name(self):
        self.s.matcher = FakeMatcher({"movie": [("Old Film", 2011)]})
        self.torrent("a" * 40, "Old Film 2011 1080p BluRay", [("Old Film 2011 1080p BluRay/ofilm-1080p.mkv", 8 * GB),
                                                               ("Old Film 2011 1080p BluRay/ofilm-1080p.en.srt", 9000)])
        self.s.tick()
        self.assertEqual({self.relay.names[j][0] for j, _, _ in self.relay.jobs},
                         {"Old Film (2011).mkv", "Old Film (2011).en.srt"})
        self.assertEqual({dest for _, _, dest in self.relay.jobs}, {"/queue/Disk2/Movies/Old Film (2011)"})
        self.assertIn("renamed", self.kinds())

    def test_a_movie_plex_cannot_match_waits_and_magnet_is_asked(self):
        self.s.matcher = FakeMatcher({"movie": [("Something Else", 2011)]})
        self.torrent("a" * 40, "Qwzx Plorg 2011 1080p WEB", [("Qwzx Plorg 2011 1080p WEB/qwzx.plorg.2011.mkv", 4 * GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [], "nothing copied")
        (item,) = self.s.unmatched_items()["items"]
        self.assertEqual((item["key"], item["category"], item["suggest"]), ("a" * 40, "Movies", "Qwzx Plorg (2011)"))
        self.assertIn("Plex finds no movie called", item["why"])
        self.assertEqual(self.store.get("sorter.torrents")["a" * 40]["status"], "waiting")
        asked = len(self.s.matcher.asked)
        self.s.tick()
        self.assertEqual(len(self.s.matcher.asked), asked, "judged once, not every pass")

    def test_it_is_asked_about_while_it_downloads_before_it_finishes(self):
        self.s.matcher = FakeMatcher()
        self.torrent("a" * 40, "Qwzx Plorg 2011 1080p WEB", [("Qwzx Plorg 2011 1080p WEB/q.mkv", 4 * GB)], done=False)
        self.s.tick()
        self.assertEqual(len(self.s.unmatched_items()["items"]), 1)

    def test_a_rename_plex_matches_lets_it_be_copied_under_the_new_name(self):
        self.s.matcher = FakeMatcher({"movie": [("The Real Title", 2011)]})
        self.torrent("a" * 40, "Qwzx Plorg 2011 1080p WEB", [("Qwzx Plorg 2011 1080p WEB/qwzx.plorg.2011.mkv", 4 * GB)])
        self.s.tick()
        with self.assertRaisesRegex(ValueError, "either"):
            self.s.unmatched_action("a" * 40, "rename", name="Still Wrong (2011)")
        self.assertEqual(self.s.unmatched_action("a" * 40, "rename", name="The Real Title (2011)"), {"items": []})
        self.s.tick()
        ((j, _, dest),) = self.relay.jobs
        self.assertEqual((self.relay.names[j][0], dest),
                         ("The Real Title (2011).mkv", "/queue/Disk2/Movies/The Real Title (2011)"))

    def test_a_rename_names_the_films_folder_as_plex_lists_it(self):
        self.s.matcher = FakeMatcher({"movie": [("The Real Title", 2011)]})
        self.torrent("a" * 40, "Qwzx Plorg 2011 1080p WEB", [("Qwzx Plorg 2011 1080p WEB/qwzx.plorg.2011.mkv", 4 * GB)])
        self.s.tick()
        self.s.unmatched_action("a" * 40, "rename", name="real title (2011)")
        self.s.tick()
        ((j, _, dest),) = self.relay.jobs
        self.assertEqual((self.relay.names[j][0], dest),
                         ("real title (2011).mkv", "/queue/Disk2/Movies/The Real Title (2011)"))

    def test_another_category_takes_it_out_of_the_question(self):
        self.s.matcher = FakeMatcher()
        self.torrent("a" * 40, "Qwzx Plorg 2011 1080p WEB", [("Qwzx Plorg 2011 1080p WEB/q.mkv", 4 * GB)])
        self.s.tick()
        self.s.unmatched_action("a" * 40, "category", category="Videos")
        self.assertEqual(self.qb.torrents[0]["category"], "Videos")
        self.assertEqual(self.s.unmatched_items()["items"], [])

    def test_a_show_the_library_has_needs_no_asking(self):
        self.s.matcher = FakeMatcher()
        os.makedirs(os.path.join(self.here["Media"], "Some Show (2019)", "Season 1"))
        self.relay.listing = {"/queue/Media/TV-Shows": [{"name": "Some Show (2019)", "path": "/queue/Media/TV-Shows/Some Show (2019)", "is_dir": True}]}
        self.torrent("a" * 40, "Some.Show.S01E02.1080p.WEB", [("Some.Show.S01E02.1080p.WEB.mkv", GB)])
        self.s.tick()
        self.assertEqual(self.s.matcher.asked, [])
        self.assertEqual(len(self.relay.jobs), 1)

    def test_a_new_show_plex_does_not_know_is_asked_about_and_a_rename_names_its_folder(self):
        self.s.matcher = FakeMatcher({"show": [("Gullwing", 2022)]})
        self.torrent("a" * 40, "Gulwing.S02E01.2160p.WEB", [("Gulwing.S02E01.2160p.WEB.mkv", 6 * GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [])
        self.assertEqual(self.s.unmatched_items()["items"][0]["suggest"], "Gulwing")
        self.s.unmatched_action("a" * 40, "rename", name="Gullwing (2022)")
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][2], "/queue/Disk2/TV-Shows/Gullwing (2022)/Season 2")

    def test_with_plex_not_answering_it_goes_ahead_as_before(self):
        self.s.matcher = FakeMatcher()
        self.s.matcher.down = True
        self.torrent("a" * 40, "Qwzx Plorg 2011 1080p WEB", [("Qwzx Plorg 2011 1080p WEB/q.mkv", 4 * GB)])
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1)

    def test_renamed_names_parts_and_subtitles_after_the_video(self):
        self.assertEqual(so.renamed(["d/b.mkv", "d/a.mkv"], ["d/a.en.srt", "d/b.srt"], "Film (2011)"),
                         {"d/a.mkv": "Film (2011) - pt1.mkv", "d/b.mkv": "Film (2011) - pt2.mkv",
                          "d/a.en.srt": "Film (2011) - pt1.en.srt", "d/b.srt": "Film (2011) - pt2.srt"})

    def test_a_shows_folder_is_named_both_ways(self):
        here = os.path.join(self.here["Disk2"], "Show (2020)")
        relay = "/queue/Disk2/TV-Shows/Show (2020)"
        self.assertEqual(self.s.relay_folder(here), relay)
        self.assertEqual(self.s.sonarr_folder(relay), here)
        self.assertIsNone(self.s.sonarr_folder("/queue/Disk2/Movies/Film"), "not a TV library folder")

    # -- categories ------------------------------------------------------------------
    def test_tv_and_movies_start_with_every_volumes_folders(self):
        cats = {c["name"]: c for c in self.s.categories()}
        self.assertEqual(sorted(cats["TV"]["folders"]), ["/queue/Disk2/TV-Shows", "/queue/Disk3/TV-Shows",
                                                         "/queue/Media/TV-Shows"])
        self.assertEqual(len(cats["Movies"]["folders"]), 3)
        self.assertIn("TV", self.qb.cats, "the category exists on the seedbox too")

    def test_a_custom_category_is_made_on_the_seedbox_and_removed_with_it(self):
        self.s.change({"action": "add", "name": "Audiobooks", "folders": ["/queue/Disk3/Audiobooks"]})
        self.assertIn("Audiobooks", self.qb.cats)
        self.s.change({"action": "delete", "name": "Audiobooks"})
        self.assertNotIn("Audiobooks", self.qb.cats)
        with self.assertRaises(ValueError):
            self.s.change({"action": "delete", "name": "TV"})
        with self.assertRaises(ValueError):
            self.s.change({"action": "add", "name": "TV"})
        with self.assertRaises(ValueError):
            self.s.change({"action": "add", "name": "X", "folders": ["/somewhere/else"]})

    def test_a_category_is_a_place_the_torrent_moves_into_before_it_is_copied(self):
        self.qb.torrents.append({"hash": "e" * 40, "name": "Film 2011 1080p BluRay", "category": "", "added_on": T0 + 10,
                                 "progress": 1.0, "state": "stoppedUP", "amount_left": 0,
                                 "content_path": "/downloads/Film 2011 1080p BluRay"})
        self.qb.file_lists["e" * 40] = [{"name": "Film.2011.1080p.mkv", "size": 8 * GB}]
        self.s.tick()
        self.assertIn(("/api/v2/torrents/setAutoManagement", {"hashes": "e" * 40, "enable": "true"}), self.qb.posts)
        self.assertEqual(self.relay.jobs, [], "nothing copied from where it was")
        self.s.tick()
        self.assertTrue(self.relay.jobs[0][1].startswith("/seedbox/downloads/Movies/"), self.relay.jobs)

    def test_a_category_made_in_qbittorrent_joins_with_no_folder(self):
        self.qb.cats["Audiobooks"] = {}
        self.qb.cats["tv-sonarr"] = {}
        self.s.tick()
        cats = {c["name"]: c for c in self.s.categories()}
        self.assertEqual(cats["Audiobooks"]["folders"], [])
        self.assertEqual(cats["Audiobooks"]["kind"], so.CUSTOM)
        self.assertNotIn("tv-sonarr", cats, "Automatic's old category does not join as one of yours")
        self.assertNotIn("tv-sonarr", self.qb.cats, "it is removed: Automatic's downloads share TV now")

    # -- the automated categories ----------------------------------------------------------
    def older_store(self, *cats):
        """A store from before the automated categories: TV and Movies (and `cats`) only."""
        self.store.put("sorter.categories", [c for c in self.store.get("sorter.categories")
                                             if not c.get("automated")] + list(cats))

    def test_automated_categories_join_an_older_store_with_their_own_folders(self):
        self.relay.dirs |= {"/queue/Disk2/movies-automated", "/queue/Media/tv-automated"}
        self.older_store({"name": "Audiobooks", "kind": so.CUSTOM, "folders": [], "remove_after": True,
                          "check_files": True})
        cats = self.s.categories()
        self.assertEqual([c["name"] for c in cats], ["TV", "Movies", "movies-automated", "tv-automated", "Audiobooks"])
        by = {c["name"]: c for c in cats}
        self.assertEqual(by["movies-automated"], {"name": "movies-automated", "kind": so.MOVIES, "automated": True,
                                                  "folders": ["/queue/Disk2/movies-automated"],
                                                  "remove_after": True, "check_files": True})
        self.assertEqual((by["tv-automated"]["kind"], by["tv-automated"]["folders"]),
                         (so.TV, ["/queue/Media/tv-automated"]))
        self.assertFalse([f for c in ("TV", "Movies") for f in by[c]["folders"] if "automated" in f],
                         "TV and Movies never list an automated folder")
        self.assertIn("movies-automated", [c["name"] for c in self.store.get("sorter.categories")], "kept")
        with self.assertRaisesRegex(ValueError, "built in"):
            self.s.change({"action": "delete", "name": "movies-automated"})
        self.s.tick()
        self.assertIn("tv-automated", self.qb.cats, "an option on the seedbox too")

    def test_a_movies_automated_category_made_in_qbittorrent_becomes_the_automated_one(self):
        self.relay.dirs.add("/queue/Disk3/movies-automated")
        self.older_store({"name": "movies-automated", "kind": so.CUSTOM, "folders": [], "remove_after": True,
                          "check_files": True})
        cats = [c for c in self.s.categories() if c["name"] == "movies-automated"]
        self.assertEqual(len(cats), 1)
        self.assertEqual((cats[0]["kind"], cats[0].get("automated"), cats[0]["folders"]),
                         (so.MOVIES, True, ["/queue/Disk3/movies-automated"]))

    def test_a_new_torrent_is_never_given_an_automated_category(self):
        self.relay.dirs |= {"/queue/Disk2/movies-automated", "/queue/Disk2/tv-automated"}
        self.older_store()
        self.assertIn("movies-automated", {c["name"] for c in self.s.categories()})
        for h, name in (("e" * 40, "Film 2011 1080p BluRay"), ("d" * 40, "Show.S01E02.1080p.WEB")):
            self.qb.torrents.append({"hash": h, "name": name, "category": "", "added_on": T0 + 10, "progress": 1.0,
                                     "state": "stoppedUP", "amount_left": 0, "content_path": "/downloads/" + name})
            self.qb.file_lists[h] = [{"name": name + ".mkv", "size": GB}]
        self.s.tick()
        given = {p[1]["hashes"]: p[1]["category"] for p in self.qb.posts if p[0].endswith("setCategory")}
        self.assertEqual(given, {"e" * 40: "Movies", "d" * 40: "TV"})

    def test_an_automated_category_finds_its_folder_once_it_is_made(self):
        self.older_store()
        self.assertEqual(next(c for c in self.s.categories() if c["name"] == "tv-automated")["folders"], [])
        self.relay.dirs.add("/queue/Disk2/tv-automated")            # the folder is made later
        self.s._automated_looked = 0                                  # ten minutes on
        self.assertEqual(next(c for c in self.s.categories() if c["name"] == "tv-automated")["folders"],
                         ["/queue/Disk2/tv-automated"])
        self.assertEqual(next(c for c in self.store.get("sorter.categories") if c["name"] == "tv-automated")["folders"],
                         ["/queue/Disk2/tv-automated"], "kept")

    def test_movies_and_tv_never_use_an_automated_folder_even_when_listed(self):
        self.relay.dirs |= {"/queue/Disk2/movies-automated", "/queue/Disk2/tv-automated"}
        self.s._automated_looked = 0                                  # they find their folders now
        cats = self.s.categories()
        for c in cats:
            if c["name"] in ("Movies", "TV"):                  # as if one got into its folder list
                c["folders"] = [f"/queue/Disk2/{c['kind'] == so.MOVIES and 'movies' or 'tv'}-automated"] + c["folders"]
        self.store.put("sorter.categories", cats)
        got = self.place_in("Movies", "Sky-Hook.2011.1080p.BluRay.x264-GRP")
        self.assertNotIn("-automated", got["folder"])
        by = {c["name"]: c for c in self.s.categories()}
        self.assertFalse([f for n in ("Movies", "TV") for f in by[n]["folders"] if f.endswith("-automated")])
        self.assertEqual(by["movies-automated"]["folders"], ["/queue/Disk2/movies-automated"], "its own stays")
        with self.assertRaisesRegex(ValueError, "automated"):
            self.s.change({"action": "update", "name": "TV", "folders": ["/queue/Disk2/tv-automated"]})

    def place_in(self, category, name, files=None, **kw):
        files = files or [("/queue/Media/Inbox/q.mkv", 5 * GB)]
        return self.s.place(dict({"category": category, "name": name,
                                  "files": [{"path": p, "size": z} for p, z in files]}, **kw))

    def test_placing_in_an_automated_category_uses_only_its_own_folders(self):
        self.relay.dirs.add("/queue/Disk3/movies-automated")
        self.older_store()
        self.relay.listing = {"/queue/Disk2/Movies": [{"name": "Quiet Bay (2015)", "is_dir": True,
                                                       "path": "/queue/Disk2/Movies/Quiet Bay (2015)"}]}
        got = self.place_in("movies-automated", "Quiet.Bay.2015.2160p.WEB-DL.x265-GRP")
        self.assertEqual(got["folder"], "/queue/Disk3/movies-automated/Quiet Bay (2015)",
                         "not the Movies folder the library has for it")
        self.assertEqual(self.place_in("Movies", "Quiet.Bay.2015.2160p.WEB-DL.x265-GRP")["folder"],
                         "/queue/Disk2/Movies/Quiet Bay (2015)", "and Movies never picks an automated one")

    def test_an_automated_category_with_no_folder_refuses_with_a_reason(self):
        self.older_store()
        with self.assertRaisesRegex(ValueError, "^the category movies-automated has no NAS folder yet$"):
            self.place_in("movies-automated", "Sky-Hook (2011) 1080p")
        with self.assertRaisesRegex(ValueError, "^the category tv-automated has no NAS folder yet$"):
            self.place_in("tv-automated", "Show.S01E02", [("/queue/Media/Inbox/Show.S01E02.mkv", GB)])

    # -- what a category is called -----------------------------------------------------------
    def labels(self):
        return {c["name"]: c.get("label") for c in self.s.view()["categories"]}

    def test_the_built_in_categories_say_what_stays_and_what_visits(self):
        self.relay.dirs |= {"/queue/Disk2/movies-automated", "/queue/Disk2/tv-automated"}
        self.older_store({"name": "Audiobooks", "kind": so.CUSTOM, "folders": [], "remove_after": True, "check_files": True})
        self.assertEqual(self.labels(), {"TV": "TV - Staying", "Movies": "Movies - Staying", "movies-automated": "Movies - Visiting",
                                         "tv-automated": "TV - Visiting", "Audiobooks": None})
        self.s.change({"action": "update", "name": "TV", "remove_after": False})
        self.assertFalse([c for c in self.store.get("sorter.categories") if "label" in c], "worked out each time, never kept")
        self.assertEqual(self.s.view()["categories"][0]["name"], "TV", "the names stay: each points at its folder")

    def test_without_an_automated_folder_they_are_plain_tv_and_movies(self):
        self.older_store()
        self.assertEqual(set(self.labels().values()), {None})
        self.relay.dirs.add("/queue/Disk2/tv-automated")
        self.s._automated_looked = 0
        self.assertEqual(self.labels(), {"TV": "TV - Staying", "tv-automated": "TV - Visiting", "Movies": None, "movies-automated": None},
                         "each kind by itself")
        self.s.change({"action": "update", "name": "tv-automated", "folders": ["/queue/Disk3/tv-automated"]})
        self.assertEqual(self.labels()["TV"], "TV - Staying")

    def test_what_the_service_says_uses_those_words(self):
        self.relay.dirs |= {"/queue/Disk2/movies-automated", "/queue/Disk2/tv-automated"}
        self.older_store()
        self.s.categories()
        h = "e" * 40
        self.qb.torrents.append({"hash": h, "name": "Film 2011 1080p BluRay", "category": "", "added_on": T0 + 10, "progress": 1.0,
                                 "state": "stoppedUP", "amount_left": 0, "content_path": "/downloads/Film 2011 1080p BluRay"})
        self.qb.file_lists[h] = [{"name": "Film 2011 1080p BluRay.mkv", "size": GB}]
        self.s.tick()
        self.assertIn("Film 2011 1080p BluRay: category Movies - Staying", [e["message"] for e in self.store.events()])
        self.assertIn("Movies", [p[1]["category"] for p in self.qb.posts if p[0].endswith("setCategory")], "qBittorrent gets the name")
        with self.assertRaisesRegex(ValueError, "^Movies - Visiting is built in"):
            self.s.change({"action": "delete", "name": "movies-automated"})
        with self.assertRaisesRegex(ValueError, "^every Movies - Visiting folder would drop below"):
            self.place_in("movies-automated", "Sky-Hook.2011.1080p.BluRay.x264-GRP", [("/queue/Media/Inbox/q.mkv", 10 ** 16)])
        self.s.change({"action": "update", "name": "Movies", "folders": []})
        with self.assertRaisesRegex(ValueError, "^the category Movies - Staying has no NAS folder yet$"):
            self.place_in("Movies", "Sky-Hook.2011.1080p.BluRay.x264-GRP")

    def test_a_visionary_master_never_goes_to_an_automated_category(self):
        self.relay.dirs.add("/queue/Disk2/movies-automated")
        self.older_store()
        master = "Quiet Bay (2015) HDR10 DV upscaled"
        with self.assertRaisesRegex(ValueError, r"^Quiet Bay \(2015\) HDR10 DV upscaled is a Visionary master; "
                                                "masters stay in the manual folders$"):
            self.place_in("movies-automated", master)
        self.assertEqual(self.place_in("Movies", master)["folder"], "/queue/Disk2/Movies/Quiet Bay (2015)")
        h = "c" * 40
        self.torrent(h, "Quiet.Bay.2015.HDR10.DV.upscaled", [("Quiet.Bay.2015.HDR10.DV.upscaled.mkv", 5 * GB)],
                     category="movies-automated")
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.relay.jobs, [], "the sorter never puts one there either")
        self.assertIn("is a Visionary master; masters stay in the manual folders",
                      self.store.get("sorter.torrents")[h].get("why") or "")

    def test_automatics_old_category_is_emptied_into_tv(self):
        self.qb.cats["tv-sonarr"] = {}
        self.qb.torrents.append({"hash": "f" * 40, "name": "Show.S01E01", "category": "tv-sonarr",
                                 "state": "downloading", "progress": 0.5, "amount_left": 1,
                                 "content_path": "/downloads/tv-sonarr/Show.S01E01"})
        self.qb.file_lists["f" * 40] = [{"name": "Show.S01E01/Show.S01E01.mkv", "size": GB}]
        self.s.tick()
        self.assertEqual(self.qb.torrents[0]["category"], "TV")
        self.assertEqual(self.qb.torrents[0]["content_path"], "/downloads/TV/Show.S01E01", "its files move with it")
        self.assertNotIn("tv-sonarr", self.qb.cats)

    def test_a_category_deleted_in_qbittorrent_leaves_but_tv_and_movies_come_back(self):
        self.s.change({"action": "add", "name": "Audiobooks", "folders": ["/queue/Disk3/Audiobooks"]})
        self.s.tick()
        del self.qb.cats["Audiobooks"]
        del self.qb.cats["TV"]
        self.s.tick()
        names = {c["name"] for c in self.s.categories()}
        self.assertNotIn("Audiobooks", names)
        self.assertIn("TV", self.qb.cats, "built in: made again on the seedbox")
        self.assertNotIn("Audiobooks", self.qb.cats, "not made again")

    def test_a_category_made_in_magnet_is_made_in_qbittorrent_and_kept(self):
        self.s.change({"action": "add", "name": "Comics"})
        self.qb.cats.pop("Comics", None)     # not there yet when the pass looks
        self.s.tick()
        self.assertIn("Comics", self.qb.cats)
        self.assertIn("Comics", {c["name"] for c in self.s.categories()}, "new on this side, not deleted on that")

    def test_an_empty_answer_deletes_nothing(self):
        self.s.change({"action": "add", "name": "Audiobooks"})
        self.s.tick()
        self.qb.cats.clear()
        self.s.tick()
        self.assertIn("Audiobooks", {c["name"] for c in self.s.categories()})

    # -- assigning -------------------------------------------------------------------
    def test_new_torrents_are_given_tv_or_movies_by_name_and_nothing_else_is_touched(self):
        self.torrent("a" * 40, "Show.S01E05.1080p.WEB", [("Show.S01E05.1080p.WEB.mkv", 2 * GB)], done=False)
        self.torrent("b" * 40, "Film 2011 1080p BluRay", [("Film 2011 1080p BluRay.mkv", 8 * GB)], done=False)
        self.torrent("c" * 40, "War and Peace", [("War and Peace/01.mp3", GB)], done=False)
        self.torrent("d" * 40, "Old.Show.S01E01.1080p", [("Old.Show.S01E01.1080p.mkv", GB)], added=T0 - 3600, done=False)
        self.torrent("e" * 40, "Show.S01E06.1080p.WEB", [("Show.S01E06.1080p.WEB.mkv", GB)], category="tv-sonarr", done=False)
        self.s.tick()
        cats = {t["hash"][0]: t["category"] for t in self.qb.torrents}
        self.assertEqual(cats, {"a": "TV", "b": "Movies", "c": "", "d": "", "e": "tv-sonarr"},
                         "what was already on the seedbox, and Automatic's own, are left alone")

    # -- movies ----------------------------------------------------------------------
    def test_a_movie_goes_into_a_folder_of_its_own_in_the_roomiest_movies_folder(self):
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film 2011 1080p BluRay/Film.2011.1080p.mkv", 8 * GB),
                                                           ("Film 2011 1080p BluRay/Sample/sample.mkv", 50 * 1024 ** 2),
                                                           ("Film 2011 1080p BluRay/Sample/sample.nfo", 900),
                                                           ("Film 2011 1080p BluRay/Film.2011.1080p.en.srt", 90000),
                                                           ("Film 2011 1080p BluRay/info.nfo", 1000),
                                                           ("Film 2011 1080p BluRay/cover.jpg", 50000)])
        self.s.tick()
        dests = {(src.rsplit("/", 1)[1], dest) for _, src, dest in self.relay.jobs}
        self.assertEqual(dests, {("Film.2011.1080p.mkv", "/queue/Disk2/Movies/Film (2011)"),
                                 ("Film.2011.1080p.en.srt", "/queue/Disk2/Movies/Film (2011)"),
                                 ("info.nfo", "/queue/Disk2/Movies/Film (2011)")},
                         "the film, its subtitles and its .nfo; never the sample's")
        self.assertEqual(self.relay.made, ["/queue/Disk2/Movies/Film (2011)"])
        self.assertTrue(all(src.startswith("/seedbox/downloads/Movies/Film 2011 1080p BluRay/") for _, src, _ in self.relay.jobs))

    def test_a_movies_folder_is_named_as_plex_lists_the_film(self):
        self.s.matcher = FakeMatcher({"movie": [("The Old Film", 2012)]})
        self.torrent("a" * 40, "Old Film 2011 1080p BluRay", [("Old Film 2011 1080p BluRay/Old.Film.2011.1080p.mkv", 8 * GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Movies/Old Film 2011 1080p BluRay/Old.Film.2011.1080p.mkv",
                                            "/queue/Disk2/Movies/The Old Film (2012)")])
        self.assertIsNone(self.relay.names[1][0], "the file keeps its own name")

    def test_a_plex_title_a_folder_cannot_hold_is_written_the_way_the_renamer_writes_it(self):
        self.assertEqual(so.film_folder("Harbour: Unlit", 1996), "Harbour - Unlit (1996)")
        self.assertEqual(so.film_folder("Tic/Tock", 1997), "Tic Tock (1997)")
        self.assertEqual(so.film_folder('What "Is" It? <Cut|1>*', 2005), "What Is It Cut1 (2005)")
        self.assertEqual(so.film_folder("...And Harbour", 1996), "And Harbour (1996)", "a dot first would hide it")
        self.assertEqual(so.film_folder("Untitled", None), "Untitled")
        self.assertEqual(so.film_folder("Example Film (2021)", 2021), "Example Film (2021)", "never twice")

    def test_with_no_word_from_plex_the_folder_is_the_title_and_year_in_its_name(self):
        self.s.matcher = FakeMatcher()
        self.s.matcher.down = True
        self.torrent("a" * 40, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)])
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], ["/queue/Disk2/Movies/Old Film (2011)"])

    def test_another_version_of_a_film_joins_its_folder_on_whichever_volume_it_is(self):
        self.entry("/queue/Media/Movies", "Old Film (2011)", True)
        self.entry("/queue/Disk2/Movies", "Old Film (1998)", True)
        self.torrent("a" * 40, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)])
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], ["/queue/Media/Movies/Old Film (2011)"],
                         "not the 1998 film, and not a second folder on the roomier volume")
        self.assertEqual(self.relay.made, [])

    def test_a_film_folder_written_a_little_differently_takes_the_new_version_too(self):
        folder = self.entry("/queue/Disk3/Movies", "Harbour - Unlit (1996)", True)
        self.torrent("a" * 40, "Harbour.Unlit.1996.2160p.WEB-GRP", [("Harbour.Unlit.1996.2160p.mkv", 5 * GB)])
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], [folder])

    def test_a_folder_under_a_release_name_is_not_a_films_folder(self):
        # The library's renamers only take "Title (Year)" for a film's folder: a copy put
        # in a release-named one would never be renamed or tagged.
        self.entry("/queue/Disk3/Movies", "Old.Film.2011.1080p.BluRay-GRP", True)
        self.torrent("a" * 40, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 5 * GB)])
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], ["/queue/Disk2/Movies/Old Film (2011)"])

    def test_a_film_with_no_year_anywhere_stays_out_of_a_folder(self):
        # A folder without a year is not a film's folder to the renamers, so it lands where
        # they look, as before, for a person to sort out.
        self.s.matcher = FakeMatcher()
        self.s.matcher.down = True
        self.torrent("a" * 40, "Some Home Movie 1080p", [("Some Home Movie 1080p/home.movie.mkv", 5 * GB)], category="Movies")
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], ["/queue/Disk2/Movies"])
        self.assertEqual(self.relay.made, [])

    def test_a_film_whose_folder_is_on_a_full_volume_waits_for_room(self):
        self.entry("/queue/Disk3/Movies", "Old Film (2011)", True)
        h = "a" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [], "60 GB free there less 20 GB is under the 50 GB floor")
        self.assertEqual(self.store.get("sorter.torrents")[h]["status"], "waiting")
        self.relay._free["/queue/Disk3"] = 200 * GB
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], ["/queue/Disk3/Movies/Old Film (2011)"])

    def test_what_has_no_room_asks_the_trash_for_it(self):
        self.entry("/queue/Disk3/Movies", "Old Film (2011)", True)
        asked, coming = [], [True, False]
        self.s.make_room = lambda *a: asked.append(a) or coming.pop(0)
        h = "a" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)])
        self.s.tick()
        self.assertEqual(asked, [(["/queue/Disk3/Movies/Old Film (2011)"], 20 * GB, "Old Film (2011)")])
        entry = self.store.get("sorter.torrents")[h]
        self.assertEqual((entry["status"], entry["why"].endswith("; the Trash makes room for it"), self.relay.jobs), ("waiting", True, []))
        self.s.tick()
        self.assertEqual((len(asked), "the Trash" in self.store.get("sorter.torrents")[h]["why"]), (2, False), "it asks as long as it waits")
        coming += [True, False]
        self.s.tick()
        self.relay._free["/queue/Disk3"] = 200 * GB
        self.s.tick()
        self.assertEqual((asked[3:], len(self.relay.jobs)), ([([], 0, "Old Film (2011)")], 1), "it needs no more, now that its copy begins")

    def test_a_new_show_asks_for_room_on_any_of_its_categorys_volumes(self):
        asked = []
        self.s.make_room = lambda *a: asked.append(a)
        for v in self.relay._free:
            self.relay._free[v] = 55 * GB
        self.torrent("a" * 40, "Quiet.Harbor.S01.2160p.WEB-GRP", [("Quiet.Harbor.S01.2160p.WEB-GRP/Quiet.Harbor.S01E01.mkv", 20 * GB)])
        self.s.tick()
        folders, size, title = asked[-1]
        self.assertEqual((sorted(folders), size, title), ([f"/queue/{v}/TV-Shows" for v in ("Disk2", "Disk3", "Media")], 20 * GB, "Quiet Harbor"))

    def test_a_second_copy_of_a_film_asks_for_room_where_the_first_is(self):
        """It can go nowhere else, also when all of the category's volumes are full."""
        loose = self.entry("/queue/Media/Movies", "Old.Film.2011.1080p.BluRay.mkv", False, 8 * GB)
        for v in self.relay._free:
            self.relay._free[v] = 55 * GB
        asked = []
        self.s.make_room = lambda *a: asked.append(a)
        h = "a" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)])
        self.s.replace_when_done(h, loose, "beside")
        self.s.tick()
        self.assertEqual(asked, [(["/queue/Media/Movies/Old Film (2011)"], 20 * GB, "Old Film (2011)")])

    def test_a_second_copy_needs_room_only_beside_the_first(self):
        """Another cut of the film has its folder on a full volume: this copy doesn't go there."""
        loose = self.entry("/queue/Media/Movies", "Old.Film.2011.1080p.BluRay.mkv", False, 8 * GB)
        self.entry("/queue/Disk3/Movies", "Old Film (2011)", True)
        self.relay._free["/queue/Disk3"] = 55 * GB
        self.s.make_room = lambda *a: self.fail("there is room for it")
        h = "a" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)])
        self.s.replace_when_done(h, loose, "beside")
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], ["/queue/Media/Movies/Old Film (2011)"])

    def test_a_second_copy_of_an_episode_goes_where_tv_goes(self):
        """Also with the category's file check off, when the torrent is copied as it is."""
        self.s.change({"action": "update", "name": "TV", "check_files": False})
        old = self.entry("/queue/Media/TV-Shows/Quiet Harbor (2015)/Season 01", "Quiet.Harbor.S01E01.720p.mkv", False, GB)
        h = "a" * 40
        self.torrent(h, "Quiet.Harbor.S01E01.2160p.WEB-GRP", [("Quiet.Harbor.S01E01.2160p.mkv", 20 * GB)], category="TV")
        self.s.replace_when_done(h, old, "beside")
        self.s.tick()
        self.assertEqual([dest for _, _, dest in self.relay.jobs], ["/queue/Disk2/TV-Shows"])

    def test_only_a_copy_that_begins_now_asks_for_room(self):
        """Not Files' question of where something would go."""
        self.s.make_room = lambda *a: self.fail("nothing may be deleted for a question")
        for v in self.relay._free:
            self.relay._free[v] = 0
        with self.assertRaisesRegex(ValueError, "would drop below"):
            self.place_movie("Quiet.Bay.2015.2160p.WEB-DL.x265-GRP", self.FILM, dry=True)

    def test_one_file_in_a_folder_of_its_own_is_copied_from_where_it_is(self):
        # qBittorrent's content path for a one-file torrent is the FILE, even inside a folder.
        name = "Paper.Harbour.2026.1080p.HDTS.x264-GRP"
        inner = "Paper.Harbour.2026.1080p.HDTS.x264.CHS -GRP.mkv"
        self.torrent("a" * 40, name, [(f"{name}/{inner}", 3 * GB)])
        self.qb.torrents[0]["content_path"] = f"/downloads/Movies/{name}/{inner}"
        self.s.tick()
        ((_, src, dest),) = self.relay.jobs
        self.assertEqual(src, f"/seedbox/downloads/Movies/{name}/{inner}", "not .../file.mkv/file.mkv")
        self.assertEqual(dest, "/queue/Disk2/Movies/Paper Harbour (2026)")

    def test_no_folder_is_filled_past_the_floor(self):
        self.relay._free = {"/queue/Media": 54 * GB, "/queue/Disk2": 52 * GB, "/queue/Disk3": 40 * GB}
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [])
        self.assertEqual(self.kinds(1), ["sort_waiting"])
        self.relay._free["/queue/Disk3"] = 400 * GB
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][2], "/queue/Disk3/Movies/Film (2011)", "it goes once there is room")

    def test_a_fake_with_an_executable_is_never_copied(self):
        self.torrent("a" * 40, "Film 2011 1080p WEB", [("Film 2011 1080p WEB/Film.mkv", 3 * GB),
                                                        ("Film 2011 1080p WEB/Codec.exe", 2 * 1024 ** 2)])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [])
        self.assertIn("held", self.kinds(3), "held for review, not copied")

    # -- TV --------------------------------------------------------------------------
    def test_an_episode_goes_into_its_shows_season_folder_on_the_shows_own_volume(self):
        show = os.path.join(self.here["Media"], "It's Never Quiet in Bramblewick (2005)")
        os.makedirs(os.path.join(show, "Season 18"))
        self.torrent("a" * 40, "Its.Never.Quiet.in.Bramblewick.S18E10.1080p.WEB",
                     [("Its.Never.Quiet.in.Bramblewick.S18E10.1080p.WEB.mkv", 900 * 1024 ** 2)])
        self.s.tick()
        ((_, src, dest),) = self.relay.jobs
        self.assertEqual(dest, "/queue/Media/TV-Shows/It's Never Quiet in Bramblewick (2005)/Season 18",
                         "the show's volume, not the roomiest one")
        self.assertEqual(src, "/seedbox/downloads/TV/Its.Never.Quiet.in.Bramblewick.S18E10.1080p.WEB")

    def test_a_new_season_is_named_like_the_shows_others(self):
        show = os.path.join(self.here["Disk2"], "Show (2019)")
        os.makedirs(os.path.join(show, "Season 01"))
        self.torrent("a" * 40, "Show.S02E01.1080p", [("Show.S02E01.1080p.mkv", GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][2], "/queue/Disk2/TV-Shows/Show (2019)/Season 02")

    def test_sonarr_knows_the_show_by_another_name(self):
        os.makedirs(os.path.join(self.here["Disk3"], "The Workshop (US)", "Season 3"))
        self.sonarr.parsed["Workshop.US.S03E01.720p"] = {"series": {"path": self.here["Disk3"] + "/The Workshop (US)"}}
        self.torrent("a" * 40, "Workshop.US.S03E01.720p", [("Workshop.US.S03E01.720p.mkv", GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][2], "/queue/Disk3/TV-Shows/The Workshop (US)/Season 3")

    def test_a_show_the_library_lacks_is_made_on_the_roomiest_tv_folder(self):
        self.sonarr.lookups["Gullwing"] = [{"title": "Gullwing", "year": 2022}]
        self.torrent("a" * 40, "Gullwing.S02E01.2160p.WEB", [("Gullwing.S02E01.2160p.WEB.mkv", 6 * GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][2], "/queue/Disk2/TV-Shows/Gullwing (2022)/Season 2")

    def test_a_show_whose_sonarr_title_ends_with_its_year_gets_the_year_once(self):
        # Sonarr's {Series TitleYear}: a title already ending in "(year)" is kept as it is.
        self.sonarr.lookups["Example Show"] = [{"title": "Example Show (2021)", "year": 2021}]
        self.torrent("a" * 40, "Example.Show.2021.S01E01.1080p.WEB", [("Example.Show.2021.S01E01.1080p.WEB.mkv", GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][2], "/queue/Disk2/TV-Shows/Example Show (2021)/Season 1")

    def test_a_title_year_that_differs_from_sonarrs_year_is_still_kept(self):
        self.sonarr.lookups["Example Show"] = [{"title": "Example Show (2023)", "year": 2024}]
        self.torrent("a" * 40, "Example.Show.S01E01.1080p.WEB", [("Example.Show.S01E01.1080p.WEB.mkv", GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][2], "/queue/Disk2/TV-Shows/Example Show (2023)/Season 1")

    def test_a_season_pack_is_split_by_episode_and_its_samples_left(self):
        os.makedirs(os.path.join(self.here["Media"], "The Otter (2022)", "Season 3"))
        pack = "The.Otter.S03.1080p.WEB"
        self.torrent("a" * 40, pack, [(f"{pack}/The.Otter.S03E0{i}.mkv", GB) for i in (1, 2)]
                     + [(f"{pack}/The.Otter.S03E01.srt", 5000), (f"{pack}/sample.mkv", 30 * 1024 ** 2)])
        self.s.tick()
        got = sorted(src.rsplit("/", 1)[1] for _, src, _ in self.relay.jobs)
        self.assertEqual(got, ["The.Otter.S03E01.mkv", "The.Otter.S03E01.srt", "The.Otter.S03E02.mkv"])
        self.assertEqual({d for _, _, d in self.relay.jobs}, {"/queue/Media/TV-Shows/The Otter (2022)/Season 3"})

    def test_only_the_episode_files_go_never_the_folder_readmes_or_extras(self):
        os.makedirs(os.path.join(self.here["Media"], "The Otter (2022)", "Season 3"))
        one = "The.Otter.S03E05.1080p.WEB"
        self.torrent("a" * 40, one, [(f"{one}/{one}.mkv", GB), (f"{one}/{one}.nfo", 900),
                                     (f"{one}/README.txt", 900), (f"{one}/Featurette.mkv", 300 * 1024 ** 2),
                                     (f"{one}/{one}.en.srt", 5000), (f"{one}/cover.jpg", 9000)])
        self.s.tick()
        got = sorted(src.rsplit("/", 1)[1] for _, src, _ in self.relay.jobs)
        self.assertEqual(got, [f"{one}.en.srt", f"{one}.mkv"], "an unnamed extra beside the episode stays behind")

    def test_one_episode_taken_from_a_season_pack_is_copied_alone(self):
        os.makedirs(os.path.join(self.here["Media"], "The Otter (2022)", "Season 3"))
        pack = "The.Otter.S03.1080p.WEB"
        self.torrent("a" * 40, pack, [(f"{pack}/The.Otter.S03E0{i}.mkv", GB) for i in (1, 2, 3)])
        for f in self.qb.file_lists["a" * 40]:
            f["priority"] = 1 if "E02" in f["name"] else 0
        self.s.tick()
        self.assertEqual([src.rsplit("/", 1)[1] for _, src, _ in self.relay.jobs], ["The.Otter.S03E02.mkv"],
                         "the episodes set not to download are not copied")

    def test_episode_rules(self):
        ep = so.episodes
        self.assertEqual(ep("Show.S01E05.WEB", [("Show.S01E05.WEB/abc123.mkv", 900), ("Show.S01E05.WEB/bonus.mkv", 100)]),
                         [("Show.S01E05.WEB/abc123.mkv", 900, 1)], "a hidden name: the biggest video is the episode")
        pack = ep("Show.S02.WEB", [("01 - Pilot.mkv", 900), ("02 - Two.mkv", 800), ("Extras/Making Of.mkv", 700),
                                   ("Show - Interview-interview.mkv", 50), ("readme.txt", 1)])
        self.assertEqual([n for n, _, _ in pack], ["01 - Pilot.mkv", "02 - Two.mkv"],
                         "a season's name takes every video but extras")
        mixed = ep("Show.S02.WEB", [("Show.S02E01.mkv", 900), ("Show - Behind it all.mkv", 600)])
        self.assertEqual([n for n, _, _ in mixed], ["Show.S02E01.mkv"],
                         "beside named episodes, an unnamed video is an extra")
        self.assertEqual(ep("Show.S01E01", [("notes.txt", 1), ("poster.jpg", 2)]), [])
        # A season "+ Extras" pack holds the season's episodes (12-22: two of them on the NAS); only a
        # folder whose name ends in "Extras" is an extras folder.
        plus = "Example Show (2016) Season 1 S01 + Extras (1080p WEB-DL x265 GRP)"
        got = ep(plus, [(f"{plus}/Example Show (2016) - S01E01 - Pilot.mkv", 900),
                        (f"{plus}/Example Show (2016) - S01E02 - Two.mkv", 800),
                        (f"{plus}/Book 1 - Extras/Example Show S01E01 Commentary.mkv", 700)])
        self.assertEqual([n.rsplit("/", 1)[1] for n, _, _ in got],
                         ["Example Show (2016) - S01E01 - Pilot.mkv", "Example Show (2016) - S01E02 - Two.mkv"])

    def test_files_places_a_nas_items_episodes_into_its_shows_season_folder(self):
        os.makedirs(os.path.join(self.here["Disk2"], "Gullwing (2022)", "Season 01"))
        item = "/queue/Disk2/Downloads/Gullwing.S02.1080p"
        body = {"category": "TV", "name": "Gullwing.S02.1080p", "volume": "/queue/Disk2",
                "files": [{"path": f"{item}/Gullwing.S02E0{i}.mkv", "size": GB} for i in (1, 2)]
                + [{"path": f"{item}/RARBG.txt", "size": 10}, {"path": f"{item}/Gullwing.S02E01.srt", "size": 10}]}
        dry = self.s.place(dict(body, dry=True))
        self.assertEqual(dry["show"], "/queue/Disk2/TV-Shows/Gullwing (2022)")
        self.assertEqual([p["path"].rsplit("/", 1)[1] for p in dry["places"]],
                         ["Gullwing.S02E01.mkv", "Gullwing.S02E02.mkv", "Gullwing.S02E01.srt"])
        self.assertEqual({p["dest"] for p in dry["places"]}, {"/queue/Disk2/TV-Shows/Gullwing (2022)/Season 02"})
        self.assertEqual(self.relay.made, [], "a dry run makes nothing")
        self.s.place(body)
        self.assertIn("/queue/Disk2/TV-Shows/Gullwing (2022)/Season 02", self.relay.made)

    def test_a_new_show_from_a_nas_item_is_made_on_its_own_volume(self):
        self.sonarr.lookups["Tamsel"] = [{"title": "Tamsel", "year": 2022}]
        got = self.s.place({"category": "TV", "name": "Tamsel.S01E01.2160p", "volume": "/queue/Media", "dry": True,
                            "files": [{"path": "/queue/Media/Downloads/Tamsel.S01E01.2160p.mkv", "size": GB}]})
        self.assertEqual(got["places"][0]["dest"], "/queue/Media/TV-Shows/Tamsel (2022)/Season 1",
                         "same volume, so it moves instead of copying")

    def test_placing_refuses_what_has_no_episode_or_is_not_tv(self):
        with self.assertRaisesRegex(ValueError, "no episode"):
            self.s.place({"category": "TV", "name": "Notes", "files": [{"path": "/queue/Media/x/readme.txt", "size": 1}]})
        with self.assertRaisesRegex(ValueError, "nothing in it to place"):
            self.s.place({"category": "Movies", "name": "Film.2020", "files": []})
        self.s.change({"action": "add", "name": "Audiobooks", "folders": ["/queue/Disk2/Books"]})
        with self.assertRaisesRegex(ValueError, "Audiobooks is not placed episode by episode"):
            self.s.place({"category": "Audiobooks", "name": "Book", "files": []})

    # -- the check every category gets -------------------------------------------------
    def held(self):
        self.s.change({"action": "add", "name": "Audiobooks", "folders": ["/queue/Disk2/Books"]})
        self.torrent("a" * 40, "Book.Audio", [("Book.Audio/Book.m4b", GB), ("Book.Audio/Player.exe", 900)],
                     category="Audiobooks", done=False)
        self.s.tick()

    def test_a_program_in_any_categorys_download_holds_it_on_the_seedbox_for_review(self):
        self.held()
        self.assertNotIn("a" * 40, self.qb.deleted, "kept, not deleted")
        self.assertIn("a" * 40, self.qb.stopped, "stopped before it downloads")
        (item,) = self.s.review_items()["items"]
        self.assertEqual((item["name"], item["category"], item["status"]), ("Book.Audio", "Audiobooks", "held"))
        self.assertEqual(item["files"], ["Book.Audio/Player.exe"])
        self.assertIn("held", self.kinds())
        self.qb.torrents[0].update(state="stoppedUP", progress=1.0, amount_left=0)
        self.s.tick()
        self.assertEqual(self.relay.jobs, [], "a held torrent is never copied")

    def test_an_approved_torrent_downloads_and_is_copied_program_and_all(self):
        self.held()
        self.s.review("a" * 40, "approve")
        self.assertEqual(self.s.review_items()["items"], [])
        self.assertIn("a" * 40, self.qb.started)
        self.qb.torrents[0].update(state="stoppedUP", progress=1.0, amount_left=0)
        self.s.tick()
        ((_, src, dest),) = self.relay.jobs
        self.assertEqual((src.rsplit("/", 1)[1], dest), ("Book.Audio", "/queue/Disk2/Books"))

    def test_a_replacement_is_found_tried_and_one_with_a_program_skipped(self):
        bad, good = "b" * 40, "c" * 40
        searched = []
        self.s.finder = lambda q: searched.append(q) or [
            {"title": "Book Audio m4b", "seeders": 50, "url": f"magnet:?xt=urn:btih:{bad}"},
            {"title": "Book Audio unabridged", "seeders": 9, "url": f"magnet:?xt=urn:btih:{good}"},
            {"title": "Another Book", "seeders": 99, "url": "magnet:?xt=urn:btih:" + "d" * 40},
            {"title": "Book Audio", "seeders": 80, "url": "https://site/book.torrent"},
        ]
        self.held()
        self.s.review("a" * 40, "replace")
        for th in threading.enumerate():
            if th.name == "replace":
                th.join(5)
        self.assertIn("a" * 40, self.qb.deleted, "the held one is removed")
        self.assertEqual(searched, ["Book Audio"])
        add = [f for p, f in self.qb.posts if p.endswith("torrents/add")]
        self.assertEqual((add[0]["urls"][-40:], add[0]["category"], add[0]["stopCondition"]),
                         (bad, "Audiobooks", "MetadataReceived"), "best-seeded matching magnet first, checked before it downloads")
        # The first one turns out to carry a program too: deleted, and the next one tried.
        self.qb.torrents.append({"hash": bad, "name": "Book Audio m4b", "category": "Audiobooks", "state": "stoppedDL",
                                 "progress": 0, "amount_left": 1, "content_path": "/downloads/Audiobooks/x"})
        self.qb.file_lists[bad] = [{"name": "x/Book.m4b", "size": GB}, {"name": "x/Crack.exe", "size": 5}]
        self.s.tick()
        self.assertIn(bad, self.qb.deleted)
        add = [f for p, f in self.qb.posts if p.endswith("torrents/add")]
        self.assertEqual(add[-1]["urls"][-40:], good)
        self.qb.torrents.append({"hash": good, "name": "Book Audio unabridged", "category": "Audiobooks",
                                 "state": "stoppedDL", "progress": 0, "amount_left": 1,
                                 "content_path": "/downloads/Audiobooks/y"})
        self.qb.file_lists[good] = [{"name": "y/Book.m4b", "size": GB}]
        self.s.tick()
        self.assertIn(good, self.qb.started, "a clean one starts downloading")
        self.assertEqual(self.s.review_items()["items"], [], "and nothing is waiting any more")
        self.assertIn("replaced", self.kinds())

    def test_with_no_clean_replacement_it_says_so(self):
        self.s.finder = lambda q: []
        self.held()
        self.s.review("a" * 40, "replace")
        for th in threading.enumerate():
            if th.name == "replace":
                th.join(5)
        (item,) = self.s.review_items()["items"]
        self.assertEqual(item["status"], "unreplaced")
        self.s.review("a" * 40, "dismiss")
        self.assertEqual(self.s.review_items()["items"], [])

    def test_a_held_torrent_cannot_just_be_dismissed(self):
        self.held()
        with self.assertRaisesRegex(ValueError, "approve it or find a replacement"):
            self.s.review("a" * 40, "dismiss")

    def test_a_finished_download_with_a_program_is_held_too(self):
        self.torrent("a" * 40, "Film.2020.1080p", [("Film.2020.1080p/Film.mkv", 2 * GB),
                                                   ("Film.2020.1080p/Codec.scr", 900)], category="Movies")
        self.s.tick()
        self.assertNotIn("a" * 40, self.qb.deleted)
        self.assertEqual(self.relay.jobs, [])
        self.assertEqual(self.store.get("sorter.torrents")["a" * 40]["status"], "held")

    def test_with_the_check_off_the_whole_download_is_copied_as_it_is(self):
        self.s.change({"action": "update", "name": "TV", "check_files": False})
        os.makedirs(os.path.join(self.here["Media"], "The Otter (2022)", "Season 3"))
        pack = "The.Otter.S03.1080p.WEB"
        self.torrent("a" * 40, pack, [(f"{pack}/The.Otter.S03E01.mkv", GB), (f"{pack}/Bonus/Setup.exe", 900),
                                      (f"{pack}/readme.txt", 10)], category="TV")
        self.s.tick()
        self.assertNotIn("a" * 40, self.qb.deleted)
        ((_, src, dest),) = self.relay.jobs
        self.assertEqual(src.rsplit("/", 1)[1], pack, "the torrent's folder, everything in it")
        self.assertEqual(dest, "/queue/Disk2/TV-Shows", "into the category's folder, not a show's season")

    def test_the_check_is_on_for_every_category_until_turned_off(self):
        cats = {c["name"]: c for c in self.s.change({"action": "add", "name": "Apps"})["categories"]}
        self.assertTrue(all(c.get("check_files", True) for c in cats.values()))
        cats = {c["name"]: c for c in self.s.change({"action": "update", "name": "Apps", "check_files": False})["categories"]}
        self.assertFalse(cats["Apps"]["check_files"])

    # -- custom ----------------------------------------------------------------------
    def test_a_custom_category_copies_the_torrent_as_it_is(self):
        self.s.change({"action": "add", "name": "Audiobooks",
                       "folders": ["/queue/Media/Audiobooks", "/queue/Disk3/Audiobooks"]})
        self.torrent("a" * 40, "War and Peace", [("War and Peace/01.mp3", GB), ("War and Peace/02.mp3", GB)],
                     category="Audiobooks")
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/War and Peace", "/queue/Media/Audiobooks")])

    def test_loose_files_are_copied_one_by_one_never_the_whole_download_folder(self):
        self.s.change({"action": "add", "name": "Misc", "folders": ["/queue/Media/Misc"]})
        self.qb.torrents.append({"hash": "a" * 40, "name": "loose", "category": "Misc", "added_on": T0 + 10,
                                 "progress": 1.0, "state": "stoppedUP", "amount_left": 0, "content_path": "/downloads"})
        self.qb.file_lists["a" * 40] = [{"name": "one.bin", "size": 10}, {"name": "two.bin", "size": 10}]
        self.s.tick()
        self.assertEqual(sorted(src for _, src, _ in self.relay.jobs),
                         ["/seedbox/downloads/one.bin", "/seedbox/downloads/two.bin"])

    # -- finishing ---------------------------------------------------------------------
    def test_a_finished_copy_is_shown_to_plex_and_leaves_the_seedbox(self):
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.relay._free["/queue/Media"] = 950 * GB
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.qb.deleted, [], "not while the copy runs")
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.assertEqual(self.plex.refreshed, [("2", "/media/Movies/Film (2011)")], "the film's own folder")
        self.assertEqual(self.qb.deleted, [], "it superseeds first, a week by default")
        self.now[0] += 7 * 86400 + 1
        self.s.tick()
        self.assertEqual(self.qb.deleted, ["a" * 40])
        self.assertEqual(self.kinds(3), ["removed", "superseeded", "sorted"])

    def superseeds(self, value):
        return [f["hashes"] for p, f in self.qb.posts if p.endswith("setSuperSeeding") and f["value"] == value]

    def test_a_superseeding_category_seeds_for_its_time_then_leaves_the_seedbox(self):
        self.s.change({"action": "update", "name": "Movies", "superseed_seconds": 3 * 86400})
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.relay._free["/queue/Media"] = 950 * GB
        self.s.tick()
        self.assertEqual(self.superseeds("true"), ["a" * 40], "superseeding once it has finished downloading")
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.assertEqual(self.qb.deleted, [], "copied, but it stays to seed")
        self.now[0] += 3 * 86400 - 60
        self.s.tick()
        self.assertEqual((self.superseeds("false"), self.qb.deleted), ([], []), "not before its three days")
        self.now[0] += 120
        self.s.tick()
        self.assertEqual(self.superseeds("false"), ["a" * 40])
        self.assertEqual(self.qb.deleted, ["a" * 40], "then removed, as the category removes torrents once copied")
        self.assertIn("superseeding", self.kinds(10))

    def test_superseeding_gives_way_when_the_seedbox_needs_the_room(self):
        class Room:
            def __init__(self, free): self.value = free
            def free(self): return self.value
        self.s.space, self.s.reserve = Room(10 * GB), 20 * GB
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.qb.torrents[0]["completed"] = 8 * GB
        self.relay._free["/queue/Media"] = 950 * GB
        self.s.tick()
        self.assertEqual(self.qb.deleted, [], "not while its copy to the NAS is running")
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.qb.deleted, ["a" * 40], "copied, so it gives way: the room is short")
        self.assertIn("superseeding stopped early", self.store.events(1)[0]["message"])

    def test_superseeding_keeps_its_time_when_there_is_room(self):
        class Room:
            def free(self): return 500 * GB
        self.s.space, self.s.reserve = Room(), 20 * GB
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.relay._free["/queue/Media"] = 950 * GB
        self.s.tick()
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.qb.deleted, [])

    def test_a_torrent_kept_on_purpose_never_gives_way(self):
        class Room:
            def free(self): return 0
        self.s.space = Room()
        self.s.change({"action": "update", "name": "Movies", "remove_after": False})
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.relay._free["/queue/Media"] = 950 * GB
        self.s.tick()
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.qb.deleted, [])

    def test_automatics_own_torrents_superseed_too_and_give_way_by_ending_it(self):
        class Room:
            value = 500 * GB
            def free(self): return self.value
        room = Room()
        self.s.space, self.s.reserve = room, 20 * GB
        # Automatic's: in TV with yours, and known to the gate.
        self.store.decide("e" * 40, "approved", "Show.S01E01.1080p")
        self.qb.torrents.append({"hash": "e" * 40, "name": "Show.S01E01.1080p", "category": "TV",
                                 "state": "stoppedUP", "progress": 1.0, "amount_left": 0, "completed": 2 * GB,
                                 "added_on": T0, "content_path": "/downloads/TV/Show.S01E01.1080p"})
        self.qb.file_lists["e" * 40] = [{"name": "Show.S01E01.1080p.mkv", "size": 2 * GB}]
        self.s.tick()
        self.assertEqual(self.superseeds("true"), ["e" * 40])
        self.assertTrue(self.s.superseeding("e" * 40), "Automatic does not remove it yet")
        self.assertEqual(self.s.superseeding_now(), ["e" * 40], "and Magnet hides it")
        room.value = 1 * GB
        self.s.tick()
        self.assertFalse(self.s.superseeding("e" * 40), "the room was needed: Automatic may remove it now")
        self.assertEqual(self.qb.deleted, [], "Automatic removes its own, once it is in the library")
        self.assertEqual(self.s.superseeding_now(), [])

    # -- out of sight in Hidden ----------------------------------------------------------
    def hide(self, h):
        self.qb.post("/api/v2/torrents/setCategory", {"hashes": h, "category": "Hidden"})
        self.qb.post("/api/v2/torrents/setAutoManagement", {"hashes": h, "enable": "true"})

    def test_a_download_put_in_hidden_is_still_copied_as_its_own_category(self):
        self.assertIn("Hidden", self.qb.cats, "there to pick in qBittorrent's own Category menu")
        h = "f" * 40
        self.torrent(h, "Slow.Film.2011.1080p.BluRay", [("Slow.Film.2011.1080p.mkv", 8 * GB)],
                     category="Movies", done=False)
        self.s.tick()                       # seen in Movies
        self.hide(h)
        self.s.tick()
        self.assertEqual(self.relay.jobs, [], "nothing to copy while it downloads")
        t = next(t for t in self.qb.torrents if t["hash"] == h)
        t.update(progress=1.0, state="stalledUP", amount_left=0)
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Hidden/Slow.Film.2011.1080p.BluRay",
                                            "/queue/Disk2/Movies/Slow Film (2011)")], "copied from Hidden, as a Movies torrent")
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.assertEqual(self.store.get("sorter.torrents")[h]["status"], "done")
        self.assertEqual(t["category"], "Hidden", "it stays out of sight; it is not moved to Seeding")
        with self.assertRaises(ValueError):
            self.s.change({"action": "add", "name": "Hidden"})

    def test_one_hidden_with_no_category_before_is_left_alone(self):
        h = "f" * 40
        self.torrent(h, "Some Archive", [("archive.zip", GB)], category="", done=False)
        self.s.tick()
        self.hide(h)
        next(t for t in self.qb.torrents if t["hash"] == h).update(progress=1.0, state="stalledUP", amount_left=0)
        self.s.tick()
        self.s.tick()
        self.assertEqual((self.relay.jobs, self.store.get("sorter.torrents").get(h)), ([], None))

    def test_automatics_own_cannot_be_hidden_because_sonarr_follows_them_by_category(self):
        self.store.decide("e" * 40, "approved", "Show.S01E01.1080p")
        self.qb.torrents.append({"hash": "e" * 40, "name": "Show.S01E01.1080p", "category": "TV",
                                 "state": "downloading", "progress": 0.5, "amount_left": GB,
                                 "added_on": T0, "content_path": "/downloads/TV/Show.S01E01.1080p"})
        self.qb.file_lists["e" * 40] = [{"name": "Show.S01E01.1080p.mkv", "size": 2 * GB}]
        self.s.tick()
        self.hide("e" * 40)
        self.s.tick()
        self.assertEqual(self.qb.torrents[-1]["category"], "TV")
        self.assertIn("can't be hidden", self.store.events(1)[0]["message"])

    # -- waiting out superseeding in Seeding -------------------------------------------
    def category_of(self, h):
        return next(t["category"] for t in self.qb.torrents if t["hash"] == h)

    def copied_film(self):
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.relay._free["/queue/Media"] = 950 * GB
        self.s.tick()
        self.assertEqual(self.category_of("a" * 40), "Movies", "not moved while its copy runs")
        self.relay.states[1]["state"] = "done"
        self.s.tick()

    def test_a_copied_torrent_waits_out_its_superseeding_in_seeding(self):
        self.copied_film()
        self.s.tick()
        self.assertEqual(self.category_of("a" * 40), so.SEEDING)
        self.assertIn(so.SEEDING, self.qb.cats, "the category is made on the seedbox")
        self.assertEqual(self.qb.torrents[0]["content_path"], "/downloads/Seeding/Film 2011 1080p BluRay",
                         "its files move with it")
        self.assertEqual(self.kinds(1), ["parked"])
        self.assertEqual(self.s.superseeding_now(), ["a" * 40], "still superseeding")
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1, "not copied again from Seeding")
        self.assertEqual(self.qb.deleted, [])
        self.now[0] += 7 * 86400 + 1
        self.s.tick()
        self.assertEqual(self.qb.deleted, ["a" * 40], "removed when its superseeding ends, straight from Seeding")
        self.assertNotIn(("/api/v2/torrents/setCategory", {"hashes": "a" * 40, "category": "Movies"}),
                         self.qb.posts[-3:], "not moved back just to be removed")

    def test_one_kept_on_purpose_goes_back_to_its_category_when_superseeding_ends(self):
        self.s.change({"action": "update", "name": "Movies", "remove_after": False})
        self.copied_film()
        self.s.tick()
        self.assertEqual(self.category_of("a" * 40), so.SEEDING)
        self.now[0] += 7 * 86400 + 1
        self.s.tick()
        self.assertEqual((self.category_of("a" * 40), self.qb.deleted), ("Movies", []))
        self.assertEqual(self.kinds(1), ["unparked"])
        self.s.tick()
        self.assertEqual(self.category_of("a" * 40), "Movies", "and stays there")

    def test_seeding_gives_way_like_any_superseeding_torrent(self):
        class Room:
            value = 500 * GB
            def free(self): return self.value
        room = Room()
        self.s.space, self.s.reserve = room, 20 * GB
        self.copied_film()
        self.qb.torrents[0]["completed"] = 8 * GB
        self.s.tick()
        self.assertEqual(self.category_of("a" * 40), so.SEEDING)
        room.value = 1 * GB
        self.s.tick()
        self.assertEqual(self.qb.deleted, ["a" * 40])

    def test_one_taken_out_of_seeding_by_hand_stays_where_it_was_put(self):
        self.copied_film()
        self.s.tick()
        self.qb.torrents[0]["category"] = "Movies"
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.category_of("a" * 40), "Movies")

    def test_one_put_in_seeding_by_hand_is_left_alone(self):
        self.qb.cats[so.SEEDING] = {}
        self.torrent("b" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)], category=so.SEEDING)
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.category_of("b" * 40), so.SEEDING)
        self.assertEqual((self.relay.jobs, self.superseeds("true")), ([], []), "not copied, not superseeded")

    def test_seeding_is_never_one_of_your_categories(self):
        self.qb.cats[so.SEEDING] = {}
        self.s.tick()
        self.assertNotIn(so.SEEDING, [c["name"] for c in self.s.categories()])
        with self.assertRaisesRegex(ValueError, "superseeding"):
            self.s.change({"action": "add", "name": so.SEEDING})

    def test_a_torrent_given_another_category_is_copied_there_before_it_moves(self):
        self.s.change({"action": "add", "name": "Keep", "folders": ["/queue/Media/Keep"]})
        self.copied_film()
        self.qb.torrents[0]["category"] = "Keep"
        self.s.tick()
        self.assertEqual(self.category_of("a" * 40), "Keep", "its copy to Keep reads it where it is")
        self.assertEqual(self.relay.jobs[-1][2], "/queue/Media/Keep")

    def test_automatics_own_wait_in_seeding_once_automatic_is_done_with_them(self):
        done = {"e" * 40: False}
        self.s.automatic_done = lambda h: done[h]
        self.store.decide("e" * 40, "approved", "Show.S01E01.1080p")
        self.qb.torrents.append({"hash": "e" * 40, "name": "Show.S01E01.1080p", "category": "TV",
                                 "state": "stoppedUP", "progress": 1.0, "amount_left": 0, "completed": 2 * GB,
                                 "added_on": T0, "content_path": "/downloads/TV/Show.S01E01.1080p"})
        self.qb.file_lists["e" * 40] = [{"name": "Show.S01E01.1080p.mkv", "size": 2 * GB}]
        self.s.tick()
        self.s.tick()
        self.assertEqual(self.category_of("e" * 40), "TV", "Sonarr still needs it in TV")
        done["e" * 40] = True
        self.s.tick()
        self.assertEqual(self.category_of("e" * 40), so.SEEDING, "in the library: it waits in Seeding")
        self.now[0] += 7 * 86400 + 1
        self.s.tick()
        self.assertEqual(self.category_of("e" * 40), "TV", "back in TV, where Automatic removes its own")
        self.assertFalse(self.s.superseeding("e" * 40))
        self.assertEqual(self.qb.deleted, [])

    def test_superseeding_lasts_from_an_hour_to_a_year(self):
        with self.assertRaisesRegex(ValueError, "an hour to a year"):
            self.s.change({"action": "update", "name": "Movies", "superseed_seconds": 60})
        movies = next(c for c in self.s.change({"action": "update", "name": "Movies", "superseed_seconds": 7200})
                      ["categories"] if c["name"] == "Movies")
        self.assertEqual(movies["superseed_seconds"], 7200)

    def test_a_category_can_keep_seeding(self):
        self.s.change({"action": "update", "name": "Movies", "remove_after": False})
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.s.tick()
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.assertEqual(self.qb.deleted, [])
        self.assertEqual(self.store.get("sorter.torrents")["a" * 40]["status"], "done")

    def test_a_failed_copy_is_tried_again_later(self):
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.s.tick()
        self.relay.states[1] = {"id": 1, "state": "failed", "error": "disk full"}
        self.s.tick()
        self.assertEqual(self.kinds(1), ["sort_failed"])
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1, "not at once")
        self.now[0] += 31 * 60
        self.s.tick()
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 2)

    def test_a_torrent_given_another_category_is_copied_again(self):
        self.s.change({"action": "update", "name": "Movies", "remove_after": False})
        self.s.change({"action": "add", "name": "Keep", "folders": ["/queue/Media/Keep"], "remove_after": False})
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.s.tick()
        self.relay.states[1]["state"] = "done"
        self.s.tick()
        self.qb.torrents[0]["category"] = "Keep"
        self.s.tick()
        self.assertEqual(self.relay.jobs[-1][2], "/queue/Media/Keep")

    # -- copies that wait for qBittorrent ----------------------------------------------
    def test_an_unfinished_file_is_copied_under_its_finished_name_once_its_torrent_is_done(self):
        self.torrent("a" * 40, "Show.S01E01.1080p", [("Show.S01E01.1080p/ep.mkv.!qB", GB)], category="tv-sonarr",
                     done=False)
        out = self.s.copy_when_done("/seedbox/downloads/Show.S01E01.1080p/ep.mkv.!qB", "/queue/Media/Inbox",
                                    "ep.mkv.!qB", "rename")
        self.assertTrue(out["waiting"])
        self.assertEqual(self.relay.jobs, [])
        self.qb.torrents[0].update(progress=1.0, state="stoppedUP", amount_left=0)
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Show.S01E01.1080p/ep.mkv", "/queue/Media/Inbox")])
        self.assertEqual(self.relay.names[1], ("ep.mkv", "rename"), "the finished name, the conflict choice kept")
        self.assertEqual(self.store.get("sorter.pending"), [])

    def test_a_file_the_listing_showed_unfinished_but_now_done_goes_at_once(self):
        self.torrent("a" * 40, "Film 2011 1080p", [("Film.2011.1080p.mkv", GB)], category="tv-sonarr")
        out = self.s.copy_when_done("/seedbox/downloads/Film 2011 1080p.!qB", "/queue/Media/Movies")
        self.assertFalse(out["waiting"])
        self.assertEqual(self.relay.jobs[0][1], "/seedbox/downloads/Film 2011 1080p")

    def test_with_no_torrent_it_waits_for_the_file_and_gives_up_after_a_week(self):
        self.s.copy_when_done("/seedbox/downloads/loose.mkv.!qB", "/queue/Media/Inbox")
        self.assertEqual(self.relay.jobs, [])
        self.relay.dirs.add("/seedbox/downloads/loose.mkv")
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][1], "/seedbox/downloads/loose.mkv")
        self.s.copy_when_done("/seedbox/downloads/never.mkv.!qB", "/queue/Media/Inbox")
        self.now[0] += 8 * 86400
        self.s.tick()
        self.assertEqual(self.store.get("sorter.pending"), [])
        self.assertIn("gave up", self.store.events(1)[0]["message"])

    def test_only_seedbox_items_can_wait_for_the_nas(self):
        with self.assertRaises(ValueError):
            self.s.copy_when_done("/queue/Media/x.mkv", "/queue/Media/Inbox")

    # -- replacing something on the NAS, chosen when the torrent was added --------------
    OLD = "/queue/Media/Movies/Old Film (2011).mkv"

    def test_a_torrent_chosen_to_replace_a_file_takes_its_place_when_done(self):
        self.relay.files = {self.OLD}
        h = "a" * 40
        self.torrent(h, "New Film 2011 2160p WEB", [("New Film 2011 2160p WEB/New.Film.2011.2160p.mkv", 20 * GB),
                                                   ("New Film 2011 2160p WEB/sample.mkv", GB // 10)],
                     category="Movies", done=False)
        out = self.s.replace_when_done(h.upper(), self.OLD)
        self.assertEqual(out, {"hash": h, "target": self.OLD, "is_dir": False, "mode": "replace", "together": None})
        self.s.tick()
        self.assertEqual(self.relay.jobs, [], "nothing until it finishes")
        self.qb.torrents[0].update(progress=1.0, state="stoppedUP", amount_left=0)
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/New Film 2011 2160p WEB/New.Film.2011.2160p.mkv",
                                            "/queue/Media/Movies")], "its main file, into the old one's folder")
        self.assertEqual(self.relay.replaces[1], self.OLD)
        self.assertEqual(self.relay.names[1], (None, "overwrite"))
        self.relay.states[1] = {"id": 1, "state": "done"}
        self.s.tick()
        e = self.store.events(1)[0]
        self.assertEqual(e["kind"], "sorted")
        self.assertIn("in place of Old Film (2011).mkv", e["message"])
        self.assertEqual(self.store.get("sorter.torrents")[h]["status"], "done")
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1, "copied once, not to Movies as well")

    def test_nothing_is_replaced_while_someone_watches(self):
        """The old file goes when the new one has landed, and it may be the one that plays."""
        self.relay.files = {self.OLD}
        h, watching = "9" * 40, [True]
        self.s.streaming = lambda: watching[0]
        self.torrent(h, "New Film 2011 2160p WEB", [("New.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.torrent("8" * 40, "Other Film 2012 1080p", [("Other.Film.2012.1080p.mkv", 8 * GB)], category="Movies")
        self.s.replace_when_done(h, self.OLD)
        self.s.tick()
        entry = self.store.get("sorter.torrents")[h]
        self.assertEqual((entry["status"], entry["why"]), ("waiting", "someone is watching on Plex"))
        self.assertEqual([j[1] for j in self.relay.jobs], ["/seedbox/downloads/Other Film 2012 1080p"], "a new title has nothing to wait for")
        watching[0] = False
        self.s.tick()
        self.assertEqual(self.relay.replaces[2], self.OLD)

    def test_a_folder_waits_for_the_download_that_will_replace_something_in_it(self):
        self.relay.files = {self.OLD}
        h, folder = "9" * 40, "/queue/Media/Movies"
        self.assertEqual(self.s.will_replace([folder]), "")
        self.torrent(h, "New Film 2011 2160p WEB", [("New.Film.2011.2160p.mkv", 20 * GB)], category="Movies", done=False)
        self.s.replace_when_done(h, self.OLD)
        why = "a download is on its way to replace something in it"
        self.assertEqual([self.s.will_replace([p]) for p in (folder, self.OLD, "/queue/Media/Mov", "/queue/Disk2/Movies")], [why, why, "", ""])
        for state, still in (({"status": "waiting"}, True), ({"status": "copying"}, True), ({"status": "held"}, True),
                             ({"status": "failed", "tries": 2}, True), ({"status": "failed", "tries": 3}, False),
                             ({"status": "refused"}, False), ({"status": "done"}, False), ({"status": "removed"}, False)):
            self.store.put("sorter.torrents", {h: state})
            self.assertEqual(self.s.will_replace([folder]), why if still else "", state)

    def test_a_folder_is_replaced_by_the_whole_torrent_not_its_category_copy(self):
        season = "/queue/Disk2/TV-Shows/Show (2020)/Season 01"
        self.relay.dirs.add(season)
        h = "b" * 40
        self.torrent(h, "Show S01 2160p WEB", [("Show S01 2160p WEB/Show.S01E01.mkv", 3 * GB),
                                              ("Show S01 2160p WEB/Show.S01E02.mkv", 3 * GB)],
                     category="TV", done=False)
        self.s.replace_when_done(h, season + "/")
        self.qb.torrents[0].update(progress=1.0, state="stoppedUP", amount_left=0)
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Show S01 2160p WEB", "/queue/Disk2/TV-Shows/Show (2020)")])
        self.assertEqual(self.relay.replaces[1], season)
        self.relay.states[1] = {"id": 1, "state": "done"}
        self.s.tick()
        self.assertEqual(self.s.store.get("sorter.torrents")[h]["status"], "done")
        self.assertEqual(len(self.relay.jobs), 1, "no TV copy as well")

    def test_a_replace_taken_back_before_its_copy_goes_where_its_category_says(self):
        self.relay.files = {self.OLD}
        h = "c" * 40
        self.torrent(h, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)], category="Movies", done=False)
        self.s.replace_when_done(h, self.OLD)
        self.s.replace_when_done(h, None)
        self.assertEqual(self.store.get("sorter.replace"), {})
        self.qb.torrents[0].update(progress=1.0, state="stoppedUP", amount_left=0)
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1)
        self.assertIsNone(self.relay.replaces[1])
        self.assertNotEqual(self.relay.jobs[0][2], "/queue/Media/Movies/Old Film (2011).mkv")

    def test_a_copy_that_does_not_check_out_keeps_the_old_one_and_says_so(self):
        self.relay.files = {self.OLD}
        h = "d" * 40
        self.torrent(h, "New Film 2011 2160p WEB", [("New.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.s.replace_when_done(h, self.OLD)
        self.s.tick()
        self.assertEqual(self.relay.jobs[0][1], "/seedbox/downloads/New Film 2011 2160p WEB", "a one-file torrent is its file")
        self.relay.states[1] = {"id": 1, "state": "done", "replace_path": self.OLD}
        self.s.tick()
        self.assertIn("Old Film (2011).mkv was kept", self.store.events(1)[0]["message"])

    def test_what_cannot_be_replaced(self):
        self.relay.files = {self.OLD}
        h = "e" * 40
        self.torrent(h, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)], category="Movies")
        with self.assertRaises(ValueError):
            self.s.replace_when_done("nope", self.OLD)
        self.torrent("4" * 40, "Loose Thing", [("thing.mkv", GB)], added=T0 + 10)
        with self.assertRaises(ValueError, msg="a category comes first"):
            self.s.replace_when_done("4" * 40, self.OLD)
        with self.assertRaises(ValueError):
            self.s.replace_when_done(h, "/seedbox/downloads/Film")
        with self.assertRaises(ValueError):
            self.s.replace_when_done(h, "/queue/Media")         # a whole volume
        with self.assertRaises(ValueError):
            self.s.replace_when_done(h, "/queue/Media/Movies/Not There.mkv")
        self.s.tick()                                            # copied by its category
        with self.assertRaises(ValueError):
            self.s.replace_when_done(h, self.OLD)

    def test_a_replacement_carrying_a_program_is_refused(self):
        self.relay.files = {self.OLD}
        h = "f" * 40
        self.torrent(h, "New Film 2011 2160p WEB", [("New Film/New.Film.mkv", 20 * GB), ("New Film/setup.exe", 10 ** 6)],
                     category="Movies")
        self.s.replace_when_done(h, self.OLD)
        self.s.tick()
        self.assertEqual(self.relay.jobs, [])
        self.assertEqual(self.store.get("sorter.torrents")[h]["status"], "held", "held for review, never copied")

    def test_decisions_are_listed_for_magnets_rows_whatever_made_them(self):
        self.relay.files = {self.OLD}
        h = "8" * 40
        self.torrent(h, "New Film 2011 2160p WEB", [("New.Film.2011.2160p.mkv", 20 * GB)], category="Movies", done=False)
        self.s.replace_when_done(h, self.OLD)
        self.assertEqual(self.s.replacements(),
                         {"replaces": {h: {"target": self.OLD, "is_dir": False, "status": "waiting", "mode": "replace",
                                       "together": None}}, "asking": {}})
        self.qb.torrents[0].update(progress=1.0, state="stoppedUP", amount_left=0)
        self.s.tick()
        self.assertEqual(self.s.replacements()["replaces"][h]["status"], "copying")

    def test_files_moving_as_it_finishes_wait_for_the_next_pass_rather_than_fail(self):
        self.relay.files = {self.OLD}
        h = "7" * 40
        self.torrent(h, "New Film 2011 2160p WEB", [("New.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.s.replace_when_done(h, self.OLD)
        real = self.relay.enqueue

        def moved(*a, **k):
            self.relay.enqueue = real
            raise so.RelayError('POST v1/jobs: 400 {"error": "source does not exist"}')
        self.relay.enqueue = moved
        self.s.tick()
        self.assertEqual(self.store.get("sorter.torrents")[h]["status"], "waiting")
        self.assertEqual(self.kinds(1), ["sort_waiting"])
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1, "copied on the next pass")
        self.assertEqual(self.relay.replaces[1], self.OLD)

    def test_a_decision_is_forgotten_with_its_torrent(self):
        self.relay.files = {self.OLD}
        h = "9" * 40
        self.torrent(h, "New Film 2011 2160p WEB", [("New.Film.2011.2160p.mkv", 20 * GB)], category="Movies", done=False)
        self.s.replace_when_done(h, self.OLD)
        self.qb.torrents = []
        self.s.tick()
        self.assertEqual(self.store.get("sorter.replace"), {})

    # -- after a category: does it replace a lookalike already on the NAS? ---------------
    def entry(self, folder, name, is_dir, size=None):
        path = f"{folder}/{name}"
        (self.relay.dirs if is_dir else self.relay.__dict__.setdefault("files", set())).add(path)
        self.relay.__dict__.setdefault("listing", {}).setdefault(folder, []).append(
            {"name": name, "path": path, "is_dir": is_dir, "size": size})
        return path

    def test_a_film_already_in_the_category_is_found_and_its_copy_waits_for_the_answer(self):
        movies = "/queue/Media/Movies"
        folder = self.entry(movies, "Old Film (2011)", True)
        loose = self.entry(movies, "Old.Film.2011.1080p.BluRay.mkv", False, 8 * GB)
        self.entry(movies, "Old Film (1998)", True)
        self.entry(movies, "Other Film (2011)", True)
        h = "1" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        out = self.s.replace_candidates(h, "Movies")
        self.assertEqual([c["path"] for c in out["candidates"]], [folder, loose])
        self.assertEqual(out["candidates"][1]["bytes"], 8 * GB)
        self.assertEqual(self.s.replacements()["asking"], {h: {"category": "Movies", "candidates": out["candidates"]}},
                         "the open question, for Magnet to show")
        self.s.tick()
        self.assertEqual(self.relay.jobs, [], "not copied while you are asked")
        self.s.replace_when_done(h, loose)
        self.assertEqual(self.s.replacements()["asking"], {}, "answered")
        self.s.tick()
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Old.Film.2011.2160p.WEB-GRP", movies)])
        self.assertEqual(self.relay.replaces[1], loose)

    def test_keep_both_lets_the_category_copy_go(self):
        self.entry("/queue/Media/Movies", "Old Film (2011)", True)
        h = "2" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.assertTrue(self.s.replace_candidates(h, "Movies")["candidates"])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [])
        self.s.replace_when_done(h, None)            # Keep Both
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1)
        self.assertIsNone(self.relay.replaces[1])

    def test_keep_both_pools_a_loose_film_and_the_new_one_in_a_folder_named_for_it(self):
        movies = "/queue/Media/Movies"
        loose = self.entry(movies, "Old.Film.2011.1080p.BluRay.mkv", False, 8 * GB)
        subs = self.entry(movies, "Old.Film.2011.1080p.BluRay.en.srt", False, 1000)
        extended = self.entry(movies, "Old.Film.2011.1080p.BluRay.Extended.mkv", False, 9 * GB)
        self.entry(movies, "Other.Film.2011.mkv", False, 8 * GB)
        self.entry(movies, "Old.Film.2011.nfo", False, 1000)
        pool = f"{movies}/Old Film (2011)"
        h = "4" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)],
                     category="Movies", done=False)
        found = self.s.replace_candidates(h, "Movies")["candidates"]
        self.assertEqual([c["path"] for c in found], [loose, extended], "films only, not their subtitles")
        self.assertEqual(found[0]["together"], pool, "Magnet can say where Keep Both pools them")
        out = self.s.replace_when_done(h, loose, "beside")
        self.assertEqual((out["mode"], out["together"]), ("beside", pool))
        self.assertEqual(self.s.replacements()["replaces"][h]["mode"], "beside")
        self.s.tick()
        self.assertEqual((self.relay.made, getattr(self.relay, "moved", [])), ([], []),
                         "nothing moves before it finishes")
        self.qb.torrents[0].update(progress=1.0, state="stoppedUP", amount_left=0)
        self.s.tick()
        self.assertEqual(self.relay.made, [pool])
        self.assertEqual(self.relay.moved, [(loose, pool), (subs, pool)],
                         "the old film and its subtitles; not the other cut beside it")
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Old.Film.2011.2160p.WEB-GRP", pool)])
        self.assertIsNone(self.relay.replaces[1], "both kept: nothing is deleted")
        self.assertEqual(self.relay.names[1], (None, "skip"))

    def test_keep_both_pools_a_film_renamed_for_plex_without_a_second_folder(self):
        movies = "/queue/Media/Movies"
        loose = self.entry(movies, "Old.Film.2011.1080p.BluRay.mkv", False, 8 * GB)
        pool = f"{movies}/Old Film (2011)"
        h = "e" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.WEB-GRP/of-2160p.mkv", 20 * GB)],
                     category="Movies")
        self.store.put("sorter.copy_as", {h: {"category": "Movies", "name": "Old Film (2011)"}})
        self.s.replace_when_done(h, loose, "beside")
        self.s.tick()
        self.assertEqual(self.relay.made, [pool], "the pool only, not a folder of its own on the roomier volume")
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Old.Film.2011.2160p.WEB-GRP/of-2160p.mkv", pool)])
        self.assertEqual(self.relay.names[1][0], "Old Film (2011).mkv")

    def test_keep_both_with_a_film_folder_adds_the_new_one_to_it(self):
        movies = "/queue/Media/Movies"
        folder = self.entry(movies, "Old Film (2011)", True)
        h = "8" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.assertEqual(self.s.replace_candidates(h, "Movies")["candidates"][0]["together"], folder)
        self.s.replace_when_done(h, folder, "beside")
        self.s.tick()
        self.assertEqual((self.relay.made, getattr(self.relay, "moved", [])), ([], []))
        self.assertEqual(self.relay.jobs, [(1, "/seedbox/downloads/Old.Film.2011.2160p.WEB-GRP", folder)])
        self.assertIsNone(self.relay.replaces[1])

    def test_keep_both_never_overwrites_a_same_named_file_in_the_pool(self):
        movies = "/queue/Media/Movies"
        loose = self.entry(movies, "Old.Film.2011.1080p.BluRay.mkv", False, 8 * GB)
        self.entry(f"{movies}/Old Film (2011)", "Old.Film.2011.1080p.BluRay.mkv", False, 8 * GB)
        self.relay.dirs.add(f"{movies}/Old Film (2011)")
        h = "d" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.s.replace_when_done(h, loose, "beside")
        self.s.tick()
        self.assertEqual(self.store.get("sorter.torrents")[h]["status"], "refused")
        self.assertEqual((self.relay.jobs, getattr(self.relay, "moved", [])), ([], []))

    def test_an_unanswered_question_stops_holding_after_an_hour(self):
        self.entry("/queue/Media/Movies", "Old Film (2011)", True)
        h = "3" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.s.replace_candidates(h, "Movies")
        self.now[0] += 3599
        self.s.tick()
        self.assertEqual(self.relay.jobs, [])
        self.now[0] += 2
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1)
        self.assertEqual(self.store.get("sorter.asking"), {})

    def test_with_no_lookalike_nothing_is_held(self):
        self.entry("/queue/Media/Movies", "Other Film (2011)", True)
        h = "5" * 40
        self.torrent(h, "Old.Film.2011.2160p.WEB-GRP", [("Old.Film.2011.2160p.mkv", 20 * GB)], category="Movies")
        self.assertEqual(self.s.replace_candidates(h, "Movies")["candidates"], [])
        self.s.tick()
        self.assertEqual(len(self.relay.jobs), 1)

    def test_a_tv_episode_or_season_finds_the_same_one_in_the_show(self):
        os.makedirs(os.path.join(self.here["Disk2"], "Show (2020)"))
        show = "/queue/Disk2/TV-Shows/Show (2020)"
        season = self.entry(show, "Season 01", True)
        self.entry(show, "Season 02", True)
        ep = self.entry(season, "Show.S01E02.720p.HDTV.mkv", False, GB)
        self.entry(season, "Show.S01E03.720p.HDTV.mkv", False, GB)
        self.torrent("6" * 40, "Show S01E02 1080p WEB", [("Show.S01E02.1080p.mkv", 2 * GB)], category="TV")
        self.assertEqual([c["path"] for c in self.s.replace_candidates("6" * 40, "TV")["candidates"]], [ep])
        self.torrent("c" * 40, "Show S01 1080p WEB", [("Show S01/Show.S01E01.mkv", 2 * GB)], category="TV")
        self.assertEqual([c["path"] for c in self.s.replace_candidates("c" * 40, "TV")["candidates"]], [season])

    def test_titles_and_years_read_from_any_kind_of_name(self):
        self.assertEqual(so.title_year("Old.Film.2011.2160p.WEB-GRP"), ("old film", 2011))
        self.assertEqual(so.title_year("Old Film (2011)"), ("old film", 2011))
        self.assertEqual(so.title_year("Old.Film.2011.1080p.BluRay.mkv"), ("old film", 2011))
        self.assertEqual(so.title_year("2001 A Quiet Voyage (1968)"), ("2001 a quiet voyage", 1968))
        self.assertEqual(so.title_year("2001.A.Quiet.Voyage.1968.2160p.UHD"), ("2001 a quiet voyage", 1968))
        self.assertEqual(so.title_year("Sintel"), ("sintel", None))
        self.assertEqual(so.display_title("Old.Film.2011.1080p.BluRay.mkv"), "Old Film (2011)")
        self.assertEqual(so.display_title("2001.A.Quiet.Voyage.1968.2160p.UHD.mkv"), "2001 A Quiet Voyage (1968)")
        self.assertEqual(so.display_title("Sintel.mkv"), "Sintel")

    def test_paused_nothing_moves(self):
        self.store.put("paused", True)
        self.torrent("a" * 40, "Film 2011 1080p BluRay", [("Film.2011.1080p.mkv", 8 * GB)])
        self.s.tick()
        self.assertEqual(self.relay.jobs, [])
