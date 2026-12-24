"""The library move: a whole show or film folder between a library folder and its "-automated" twin
(made-up titles only). FakePlex scans a real temporary folder the way Plex does."""
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import types
import unittest
import unittest.mock
import urllib.error
import urllib.parse

from automatic.library_move import HOLD_ALARM_S, HOLDER, KEPT, TRIES, Halt, LibraryMove, Refused, Wait, in_flight
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.rename import Renamer
from automatic.nfo.visionary import Visionary
from automatic.nfo.watch import NfoHooks
from automatic.nfo.writer import SKIP_KEY
from automatic.plex_items import PlexItems
from automatic.seasons import LibraryMap
from automatic.sonarr import SonarrError
from automatic.store import Store

Q = "/queue/Disk2"
SHOW, FILM = "Example Show (2016)", "Example Film (2001)"
LONG_AGO = 1_700_000_000        # when a test's files were made
VIDEO = (".mkv", ".mp4")
ONE = {"poster": "posters", "art": "arts", "clearLogo": "clearLogos", "squareArt": "squareArts", "theme": "themes"}


class FakePlex:
    """Section 4 is TV, section 2 is Movies. Items are known by their file's name."""

    def __init__(self, paths):
        self.paths, self.items, self.auto, self.next_rk = paths, {}, True, 900
        self.calls, self.activity, self.history, self.trashed = [], [], {}, []
        self.scans = True               # False: a scan finds nothing (Plex is stuck)
        self.on_scan = None             # called as (self, plex path) after each scan
        self.on_refresh = None          # called as (self, rk) by an item refresh
        self.new_film_items = False     # a moved film is recreated under a new key
        self.watching = lambda: None    # called at the first scan after a rename
        self.pictures = {}              # {ref: its bytes}; one not in here is its own ref's letters
        self.deaf = False               # True: it answers a picture's change and changes nothing
        self.stamp = 1000
        self.seen = {}                  # {file: its inode}: a file that got another name is known by it

    # -- building ----------------------------------------------------------------
    def add(self, rk, kind, title, files=(), **more):
        self.items[str(rk)] = {"rk": str(rk), "type": kind, "title": title, "guid": f"plex://{kind}/{rk}",
                               "files": list(files), "labels": [], "collections": [], "locks": [], "views": 0,
                               "offset": 0, "images": {"posters": f"metadata://posters/{rk}",
                                                       "arts": f"metadata://art/{rk}"},
                               "offered": {}, "extras": [], "index": None, "parent": None, "show": None,
                               "edition": "", "subs": {}, **more}
        self.look()
        return self.items[str(rk)]

    def look(self):
        for it in self.items.values():
            for f in it["files"]:
                if os.path.exists(self.disk(f)):
                    self.seen[f] = os.stat(self.disk(f)).st_ino

    def disk(self, plex_path):
        return self.paths.to_disk(self.paths.from_plex(plex_path))

    # -- the scanner -------------------------------------------------------------
    def refresh(self, section, path):
        self.calls.append(("scan", path))
        self.stamp += 1
        self.watching()
        if self.scans:
            here = self.disk(path)
            found, by_inode = {}, {}
            for d, _, names in os.walk(here):
                for n in names:
                    if n.endswith(VIDEO) and "Featurettes" not in d:
                        found[n] = path + os.path.join(d, n)[len(here):]
                        by_inode[os.stat(os.path.join(d, n)).st_ino] = found[n]
            listed = {f for i in self.items.values() for f in i["files"]}    # a path belongs to one item
            for it in list(self.items.values()):
                for f in list(it["files"]):
                    new = found.get(f.rsplit("/", 1)[1]) or by_inode.get(self.seen.get(f))
                    if not new or new in listed:
                        continue
                    edition = re.search(r"\{edition-([^}]+)\}", new)
                    edition = edition.group(1) if edition else ""
                    if it["type"] == "movie" and new.rsplit("/", 1)[1] != f.rsplit("/", 1)[1] and edition != it["edition"]:
                        self.next_rk += 1       # another edition is an item of its own, and Plex knows nothing about it
                        self.add(self.next_rk, "movie", it["title"], [new], guid=it["guid"], edition=edition,
                                 subs={new: it["subs"].get(f, [])})
                    elif self.new_film_items and it["type"] == "movie":
                        self.next_rk += 1
                        self.items[str(self.next_rk)] = {**json.loads(json.dumps(it)), "rk": str(self.next_rk),
                                                         "files": [new], "images": {**it["images"], "arts": ""}}
                    else:
                        it["files"].append(new)
                        it["subs"][new] = it["subs"].get(f, [])
            self.look()
            if self.auto:
                self.empty()
        if self.on_scan:
            self.on_scan(self, path)

    def empty(self):
        for rk, it in list(self.items.items()):
            gone = [f for f in it["files"] if not os.path.exists(self.disk(f))]
            it["files"] = [f for f in it["files"] if f not in gone]
            if gone and not it["files"]:
                del self.items[rk]

    # -- the web API -------------------------------------------------------------
    def _meta(self, it, extras=False):
        m = {"ratingKey": it["rk"], "type": it["type"], "title": it["title"], "guid": it["guid"],
             "viewCount": it["views"] or None, "viewOffset": it["offset"] or None, "index": it["index"],
             "addedAt": 1000, "Label": [{"tag": t} for t in it["labels"]],
             "Collection": [{"tag": t} for t in it["collections"]],
             **{f.capitalize(): [{"tag": t} for t in tags] for f, tags in it.get("tags", {}).items()},
             "Field": [{"name": n, "locked": True} for n in it["locks"]], "Image": []}
        for field, image in ONE.items():        # what it shows: a season without a background shows its show's
            of = next((i["rk"] for i in (it, self.items.get(it["show"])) if i and i["images"].get(image)), None)
            if of:                              # the number is when Plex last wrote the item
                m["Image"].append({"url": f"/library/metadata/{of}/{'thumb' if field == 'poster' else field}/{self.stamp}"})
        if it["edition"]:
            m["editionTitle"] = it["edition"]
        if it["show"]:
            m["grandparentRatingKey"] = it["show"]
        if it["parent"] is not None:
            m["parentIndex"] = it["parent"]
        m["Media"] = [{"Part": [{"file": f, "exists": os.path.exists(self.disk(f)),
                                 "accessible": os.path.exists(self.disk(f)),
                                 "Stream": [{"streamType": 3, "languageCode": x[0], "codec": x[1],
                                             **({"key": "/library/streams/1"} if x[2] else {})}
                                            for x in it["subs"].get(f, [])]}]} for f in it["files"]]
        if extras:
            m["Extras"] = {"Metadata": [{"ratingKey": x["rk"], "title": x["title"], "viewCount": x["views"] or None,
                                         "viewOffset": x["offset"] or None,
                                         "Media": [{"Part": [{"file": x["file"]}]}]} for x in it["extras"]]}
        return m

    def get(self, path):
        self.calls.append(("get", path))
        p = urllib.parse.urlsplit(path)
        q, bits = dict(urllib.parse.parse_qsl(p.query)), p.path.strip("/").split("/")
        if p.path == "/library/sections":
            return {"Directory": [{"key": "4", "type": "show", "Location": [{"path": "/media/tv"},
                                                                            {"path": "/media/tv-automated"}]},
                                  {"key": "2", "type": "movie", "Location": [{"path": "/media/movies"},
                                                                             {"path": "/media/movies-automated"}]}]}
        if p.path == "/activities":
            return {"Activity": [{"type": t} for t in self.activity]}
        if p.path == "/:/prefs":
            return {"Setting": [{"id": "Other", "value": 1}, {"id": "autoEmptyTrash", "value": self.auto}]}
        if p.path == "/accounts":
            return {"Account": [{"id": 1, "name": "owner"}, {"id": 7, "name": "guest"}]}
        if p.path == "/status/sessions/history/all":
            return {"Metadata": [{"accountID": a} for a in self.history.get(q["metadataItemID"], [])]}
        if bits[:2] == ["library", "sections"]:
            kind = {"4": "episode", "1": "movie", "2": "show"}[q["type"]]
            if q.get("trash"):
                return {"Metadata": [{"ratingKey": rk} for rk in self.trashed]}
            found = [self._meta(i) for i in self.items.values() if i["type"] == kind]
            start, size = int(q["X-Plex-Container-Start"]), int(q["X-Plex-Container-Size"])
            return {"Metadata": found[start:start + size]}
        rks = bits[2].split(",")
        if len(bits) == 3:
            if not self.items.keys() & set(rks):        # it leaves out one that is gone, when it has another of them
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
            return {"Metadata": [self._meta(self.items[r], "includeExtras" in q) for r in rks if r in self.items]}
        it = self.items[rks[0]]
        if bits[3] == "children":
            return {"Metadata": [self._meta(i) for i in self.items.values()
                                 if i["type"] == "season" and i["show"] == it["rk"]]}
        if bits[3] == "allLeaves":
            return {"Metadata": [self._meta(i) for i in self.items.values()
                                 if i["type"] == "episode" and i["show"] == it["rk"]]}
        now = it["images"].get(bits[3], "")
        offered = it["offered"].get(bits[3], [now] if now else [])
        return {"Metadata": [{"ratingKey": r, "selected": r == now} for r in offered]}

    def put(self, path):
        self.calls.append(("put", path))
        p = urllib.parse.urlsplit(path)
        q, bits = dict(urllib.parse.parse_qsl(p.query)), p.path.strip("/").split("/")
        if p.path == "/:/prefs":
            self.auto = q["autoEmptyTrash"] == "1"
        elif bits[:2] == ["library", "sections"]:
            for rk in q["id"].split(","):
                self.items[rk]["locks"] = sorted(set(self.items[rk]["locks"]) |
                                                 {k.split(".")[0] for k, v in q.items() if k.endswith(".locked")})
        elif bits[3] == "refresh":
            for it in self.items.values():
                for x in it["extras"]:
                    new = self.paths.to_plex(self.paths.from_plex(x["file"]))
                    rel = new.split("/", 4)[4]
                    moved = next((m for r in ("/media/tv", "/media/tv-automated") for d in os.listdir(self.disk(r))
                                  if os.path.exists(self.disk(m := f"{r}/{d}/{rel}"))), None)
                    if not os.path.exists(self.disk(new)) and moved:
                        self.next_rk += 1
                        x.update(file=moved, rk=str(self.next_rk), views=0, offset=0)
            if self.on_refresh:
                self.on_refresh(self, bits[2])
        elif bits[3] == "theme":
            raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
        elif not self.deaf:
            self.items[bits[2]]["images"][ONE[bits[3]]] = q["url"]

    def fetch(self, path):
        """A picture as a player gets it: /library/metadata/<item>/<thumb, art, ...>."""
        self.calls.append(("fetch", path))
        _, _, rk, field = path.strip("/").split("/")
        ref = self.items[rk]["images"].get(ONE.get(field, "posters" if field == "thumb" else field), "")
        if not ref or self.pictures.get(ref, b"") is None:
            raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
        return self.pictures.get(ref, ref.encode())

    def post(self, path, data):
        self.calls.append(("post", path))
        _, _, rk, image = path.strip("/").split("/")
        if not self.deaf:
            ref = f"upload://{image}/{hashlib.sha1(data).hexdigest()}"
            self.pictures[ref] = data
            self.items[rk]["images"][image] = ref

    def _extra(self, rk):
        return next(x for i in self.items.values() for x in i["extras"] if x["rk"] == rk)

    def scrobble(self, rk):
        self._extra(rk)["views"] += 1

    def progress(self, rk, ms):
        self._extra(rk)["offset"] = ms


class FakeSonarr:
    def __init__(self):
        self.series = {"id": 5, "title": "Example Show", "path": f"/tv1-automated/{SHOW}", "monitored": True,
                       "statistics": {"episodeFileCount": 2}}
        self.queue, self.calls, self.after_rescan = [], [], 2

    def call(self, method, path, params=None, body=None, timeout=None):
        self.calls.append((method, path, params))
        if method == "GET" and path == "series":
            return [json.loads(json.dumps(self.series))]
        if method == "GET" and path == "series/5":
            return json.loads(json.dumps(self.series))
        if method == "GET" and path == "queue/details":
            return self.queue
        if method == "PUT":
            self.series = {**body, "statistics": self.series["statistics"]}
            return self.series
        if method == "POST":
            self.series["statistics"] = {"episodeFileCount": self.after_rescan}
            return {"id": 77}
        return {"id": 77, "status": "completed"}

    def get(self, path, **params):
        return self.call("GET", path, params or None)


def free(**more):
    """Visionary's state page with nothing in work, and what a test adds."""
    page = {"orchestrator": {"current": None, "finishing": None, "finishing2": None}, "movies": {"selected": {"items": []}},
            "dv_convert": {"queue": []}, "keyed_folders": [], "renames": {"error": None}}
    return {**page, **more}


def uploading(show):
    """The state page while Visionary uploads an episode into this show's folder."""
    return free(orchestrator={"finishing": {"ep": "S01E01", "series": show, "stage": "upload"}})


class Base(unittest.TestCase):
    PLEX = FakePlex

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.disk = os.path.join(self.tmp, "Disk2")
        d = self.disk
        for n in ("Movies", "movies-automated", "TV-Shows", "tv-automated"):
            os.makedirs(os.path.join(d, n))
        self.holds = os.path.join(self.tmp, "holds")
        self.journal = os.path.join(self.tmp, "journal")
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.paths = Paths({Q: d}, {f"{d}/Movies": "/media/movies", f"{d}/movies-automated": "/media/movies-automated"},
                           LibraryMap(f"{d}/TV-Shows>/tv1>/media/tv|{d}/tv-automated>/tv1-automated>/media/tv-automated"))
        self.roots = lambda: Roots([f"{Q}/Movies", f"{Q}/movies-automated"], [f"{Q}/TV-Shows", f"{Q}/tv-automated"])
        self.plex, self.sonarr = self.PLEX(self.paths), FakeSonarr()
        self.now, self.watching, self.copying = 1_800_000_000.0, False, ""
        self.page, self.recorded = free(), []       # Visionary's state page (None: it does not answer)
        self.make()
        for n in ("S01E01", "S01E02"):
            self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - {n}.mkv")
        a = f"/media/tv-automated/{SHOW}/Season 1/{SHOW}"
        self.plex.add(10, "show", "Example Show", labels=["Keep"], collections=["Picks"])
        self.plex.add(11, "season", "Season 1", show="10", index=1)
        self.plex.add(12, "episode", "One", [f"{a} - S01E01.mkv"], show="10", index=1, parent=1, views=2)
        self.plex.add(13, "episode", "Two", [f"{a} - S01E02.mkv"], show="10", index=2, parent=1, offset=5000)
        self.src, self.dest = f"{Q}/tv-automated/{SHOW}", f"{Q}/TV-Shows/{SHOW}"

    def make(self):
        def sleep(s):
            self.now += s
        self.mover = LibraryMove(self.store, self.paths, self.roots, self.plex,
                                 NfoHooks(self.store, self.roots, self.paths, lambda m: None), sonarr=self.sonarr,
                                 streaming=lambda: self.watching, copying=lambda paths: self.copying,
                                 holds_dir=self.holds, journal_dir=self.journal, log=lambda m: None,
                                 clock=lambda: self.now, sleep=sleep, visionary=self.visionary(),
                                 record=lambda old, new, kind: self.recorded.append((old, new)))
        return self.mover

    def visionary(self):
        def fetch(address, headers):
            self.asked = getattr(self, "asked", 0) + 1
            if self.page is None:
                raise OSError("no route")
            return json.dumps(self.page).encode()
        key = os.path.join(tempfile.mkdtemp(), "visionary-look")
        self.addCleanup(shutil.rmtree, os.path.dirname(key))
        with open(key, "w") as f:
            f.write("k\n")
        return Visionary(self.store, "http://mac:1", key, fetch=fetch, clock=lambda: self.now, log=lambda m: None,
                         follows=True)

    def put(self, rel, data=b"x" * 10):
        p = os.path.join(self.disk, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        os.utime(p, (LONG_AGO, LONG_AGO))
        return p

    def there(self, relay):
        return os.path.isdir(self.paths.to_disk(relay))

    def move(self, path=None, **kw):
        jid = self.mover.enqueue(self.src if path is None else path, "test", **kw)["id"]
        self.mover.tick()
        return self.mover.view(jid)

    def go_on(self, jid, ticks=600):
        """The worker's minutes, until the move is no longer running or queued."""
        for _ in range(ticks):
            if self.mover.view(jid)["state"] not in ("queued", "running"):
                break
            self.now += 60
            self.mover.tick()
        return self.mover.view(jid)

    def held(self):
        return sorted(os.listdir(self.holds)) if os.path.isdir(self.holds) else []

    def attention(self):
        return list((self.store.get("attention.posted") or {}).values())

    def assertUntouched(self):
        self.assertTrue(self.there(self.src))
        self.assertFalse(self.there(self.dest))
        self.assertClean()

    def assertClean(self):
        self.assertEqual(self.held(), [])
        self.assertTrue(self.plex.auto)
        self.assertEqual(self.store.get(SKIP_KEY) or [], [])
        self.assertTrue(self.sonarr.series["monitored"])


class Refusals(Base):
    def test_only_a_folder_directly_inside_an_automated_folder_goes_to_the_library(self):
        self.put("TV-Shows/Quiet Bay (2015)/Season 1/Quiet Bay (2015) - S01E01.mkv")
        for path in (f"{Q}/TV-Shows/Quiet Bay (2015)", f"{self.src}/Season 1", f"{Q}/tv-automated", "/etc", ""):
            got = self.move(path)
            self.assertEqual(got["state"], "refused", path)
            self.assertTrue(got["error"], path)
        self.assertUntouched()
        self.assertEqual(self.plex.calls, [], "refused before Plex is asked anything")

    def test_a_name_already_there_is_refused(self):
        self.put(f"TV-Shows/{SHOW}/note.txt")
        got = self.move()
        self.assertEqual(got["state"], "refused")
        self.assertIn("already", got["error"])
        self.assertTrue(self.there(self.src))
        self.assertClean()

    def test_a_folder_that_is_gone_is_refused(self):
        self.assertEqual(self.move(f"{Q}/tv-automated/Nowhere (1999)")["state"], "refused")

    def test_a_folder_plex_does_not_list_is_refused_and_nothing_is_touched(self):
        self.plex.items.clear()
        got = self.move()
        self.assertEqual(got["state"], "refused")
        self.assertIn("Plex", got["error"])
        self.assertUntouched()

    def test_a_folder_plex_files_as_two_shows_is_refused(self):
        self.plex.items["13"]["show"] = "99"
        self.assertEqual(self.move()["state"], "refused")
        self.assertUntouched()

    def test_when_its_folder_cannot_be_read_nothing_is_queued(self):
        """The caller hears of an error, so nothing may begin later that the owner knows nothing of."""
        with unittest.mock.patch("automatic.library_move._listing", side_effect=FileNotFoundError(2, "gone")):
            with self.assertRaises(FileNotFoundError):
                self.mover.enqueue(self.src, "viewer")
        self.assertEqual((self.mover.of(self.src), self.mover.busy([self.src])), (None, ""))
        self.assertEqual(self.move()["state"], "moved")

    def test_the_same_folder_asked_twice_is_one_move(self):
        self.watching = True
        first = self.mover.enqueue(self.src, "test")
        self.assertEqual(self.mover.enqueue(self.src + "/", "test"), first)


def idx(*languages):
    """An .idx file with one subtitle track for each language."""
    return b"# VobSub index file, v7 (do not modify this line!)\r\nsize: 720x576\r\n\r\nlangidx: 0\r\n" + b"".join(
        f"\r\nid: {x}, index: {n}\r\n# alt: {x}\r\ntimestamp: 00:00:0{n}:000, filepos: 000000000\r\n".encode()
        for n, x in enumerate(languages))


class TwoTracks(Base):
    """An .idx with several subtitle tracks: Plex keeps only one after any change to its folder."""
    REL = f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E02.IDX"

    def assertLeftAlone(self, got):
        self.assertEqual(got["state"], "refused", got)
        self.assertIn(f"{SHOW} - S01E02.IDX holds 2 subtitle tracks", got["error"])
        self.assertUntouched()
        self.assertEqual([c for c in self.plex.calls if c[0] != "get"], [])

    def test_a_folder_with_one_is_never_moved(self):
        self.put(self.REL, idx("en", "zh"))
        self.assertLeftAlone(self.move())

    def test_nor_given_another_name(self):
        self.put(self.REL, idx("en", "zh"))
        self.assertLeftAlone(self.move(name="Example Show"))

    def test_a_track_without_a_language_counts(self):
        self.put(self.REL, idx("en", "--"))
        self.assertLeftAlone(self.move())

    def test_one_that_cannot_be_read_is_taken_for_one(self):
        self.put(self.REL, idx("en"))
        path = os.path.join(self.disk, self.REL)
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        got = self.move()
        self.assertEqual(got["state"], "refused", got)
        self.assertIn(f"{SHOW} - S01E02.IDX could not be read, so it may hold several subtitle tracks", got["error"])
        self.assertUntouched()

    def test_one_track_is_no_reason(self):
        self.put(self.REL, idx("en"))
        self.assertEqual(self.move()["state"], "moved")

    def test_one_that_arrives_while_the_journal_is_written_stops_the_move(self):
        others = self.mover.items.others_views
        self.plex.items["11"]["extras"] = [{"rk": "50", "title": "Making It", "views": 0, "offset": 0,
                                            "file": f"/media/tv-automated/{SHOW}/Season 1/Featurettes/Making It.mkv"}]

        def arrives(rk):
            self.put(self.REL, idx("en", "zh"))
            return others(rk)
        self.mover.items.others_views = arrives
        got = self.move()
        self.assertEqual(got["state"], "failed", got)
        self.assertIn("2 subtitle tracks", got["error"])
        self.assertUntouched()


class ShowMoves(Base):
    def test_a_show_moves_and_everything_is_put_back_as_it_was(self):
        got = self.move()
        self.assertEqual((got["state"], got["src"], got["dest"], got["error"]), ("moved", self.src, self.dest, None))
        self.assertTrue(self.there(self.dest))
        self.assertFalse(self.there(self.src))
        self.assertEqual(self.plex.items["12"]["files"][-1], f"/media/tv/{SHOW}/Season 1/{SHOW} - S01E01.mkv")
        self.assertClean()
        self.assertEqual(self.sonarr.series["path"], f"/tv1/{SHOW}")
        self.assertEqual(self.attention(), [])

    def test_while_the_folder_moves_everything_that_could_act_on_it_is_quiet(self):
        seen = {}

        def look():
            if not seen:
                seen.update(auto=self.plex.auto, held=self.held(), skip=self.store.get(SKIP_KEY),
                            monitored=self.sonarr.series["monitored"], moved=self.there(self.dest))
        self.plex.watching = look
        self.move()
        self.assertEqual(seen, {"auto": False, "held": [HOLDER + ".hold"], "skip": [self.src, self.dest],
                                "monitored": False, "moved": True})

    def test_sonarr_is_told_the_path_without_moving_files_and_is_rescanned(self):
        self.move()
        puts = [c for c in self.sonarr.calls if c[0] == "PUT"]
        self.assertTrue(puts and all(c[2] == {"moveFiles": "false"} for c in puts), puts)
        self.assertIn(("POST", "command", None), self.sonarr.calls)

    def test_a_show_sonarr_does_not_follow_needs_no_sonarr(self):
        self.sonarr.series["path"] = "/tv1/Quiet Bay (2015)"
        self.assertEqual(self.move()["state"], "moved")
        self.assertFalse([c for c in self.sonarr.calls if c[0] != "GET"])

    def test_a_show_sonarr_had_unmonitored_stays_unmonitored(self):
        self.sonarr.series["monitored"] = False
        self.assertEqual(self.move()["state"], "moved")
        self.assertFalse(self.sonarr.series["monitored"])

    def test_the_old_folder_is_scanned_only_after_the_new_one_is_verified(self):
        self.move()
        self.assertEqual([c[1] for c in self.plex.calls if c[0] == "scan"],
                         [f"/media/tv/{SHOW}", f"/media/tv-automated/{SHOW}", "/media/tv-automated"])

    def test_no_item_is_refreshed_or_analyzed_without_local_extras(self):
        self.move()
        self.assertFalse([c for c in self.plex.calls if c[1].endswith(("/refresh", "/analyze"))])

    def test_the_writer_gets_a_whole_folder_note_ahead_of_the_folders_other_rows(self):
        self.mover.hooks.process(self.src, "sweep")
        self.move()
        rows = self.store.nfo_due(self.now + 1e9, 10)
        self.assertEqual((rows[0]["kind"], rows[0]["target"], len(rows)), ("moved", self.src, 3))

    def test_a_folder_already_on_the_skip_list_stays_on_it(self):
        self.store.put(SKIP_KEY, [self.src, "/queue/Disk2/TV-Shows/Other (2001)"])
        self.move()
        self.assertEqual(self.store.get(SKIP_KEY), [self.src, "/queue/Disk2/TV-Shows/Other (2001)"])

    def test_the_journal_holds_every_file_and_item_before_the_rename(self):
        got = self.move()
        with open(os.path.join(self.journal, f"library-move-{got['id']}.json")) as f:
            j = json.load(f)
        self.assertEqual((j["src"], j["dest"], len(j["files"])), (self.src, self.dest, 2))
        self.assertEqual({i["rk"] for i in j["plex"]["items"]}, {"10", "11", "12", "13"})

    def test_two_episodes_in_one_file_are_two_items_of_one_file(self):
        both = f"/media/tv-automated/{SHOW}/Season 1/{SHOW} - S01E01.mkv"
        self.plex.items["13"]["files"] = [both]
        got = self.move()
        self.assertEqual(got["state"], "moved", got)

    def test_the_other_way_moves_a_library_folder_into_its_automated_folder(self):
        self.assertEqual(self.move()["state"], "moved")
        got = self.move(self.dest, to="automated")
        self.assertEqual((got["state"], got["dest"]), ("moved", self.src), got)
        self.assertEqual(self.sonarr.series["path"], f"/tv1-automated/{SHOW}")
        self.assertEqual(self.move(self.src, to="automated")["state"], "refused")


class Waits(Base):
    def waits(self, word):
        got = self.move()
        self.assertEqual(got["state"], "queued", got)
        self.assertIn(word, got["note"])
        self.assertUntouched()
        return got["id"]

    def goes(self, jid):
        self.mover.tick()
        self.assertEqual(self.mover.view(jid)["state"], "moved")

    def test_while_someone_watches(self):
        self.watching = True
        jid = self.waits("watching")
        self.watching = False
        self.goes(jid)

    def test_while_a_copy_into_the_folder_is_on_its_way(self):
        self.copying = "a copy into it is on its way"
        jid = self.waits("copy")
        self.copying = ""
        self.goes(jid)

    def test_while_sonarr_has_an_episode_of_it_queued(self):
        self.sonarr.queue = [{"id": 1}]
        jid = self.waits("Sonarr")
        self.sonarr.queue = []
        self.goes(jid)

    def test_while_its_season_folders_are_being_tidied(self):
        busy = {5}
        self.mover.tidying = lambda: busy
        jid = self.waits("tidied")
        busy.clear()
        self.goes(jid)

    def test_one_that_waits_does_not_hold_up_the_next(self):
        self.put("movies-automated/Example Film (2001)/Example Film (2001).mkv")
        self.plex.add(20, "movie", "Example Film",
                      ["/media/movies-automated/Example Film (2001)/Example Film (2001).mkv"])
        self.sonarr.queue = [{"id": 1}]
        jid = self.waits("Sonarr")
        self.assertEqual(self.move(f"{Q}/movies-automated/{FILM}")["state"], "moved")
        self.assertEqual(self.mover.view(jid)["state"], "queued")

    def test_while_plex_scans_but_not_for_its_other_work(self):
        self.plex.activity = ["library.update.section"]
        jid = self.waits("Plex")
        self.plex.activity = ["media.generate.chapter.thumbs"]
        self.goes(jid)

    def test_a_stream_that_starts_before_the_rename_puts_everything_back_and_waits(self):
        real, calls = self.mover._snapshot, []

        def late(job):
            real(job)
            calls.append(1)
            self.watching = len(calls) == 1
        self.mover._snapshot = late
        jid = self.waits("watching")
        self.watching = False
        self.goes(jid)

    def test_a_plex_that_does_not_answer_is_waited_for(self):
        def down(path):
            raise OSError("refused")
        real, self.plex.get = self.plex.get, down
        jid = self.waits("not answering")
        self.plex.get = real
        self.goes(jid)


    def test_a_move_has_a_hand_in_everything_in_its_folder(self):
        self.watching = True
        self.assertEqual(self.move()["state"], "queued")
        said = [bool(self.mover.busy([p])) for p in (self.src, f"{self.src}/Season 1/x.mkv", f"{self.dest}/Season 1",
                                                     f"{self.src} Again")]
        self.assertEqual(said, [True, True, True, False])


class Rollbacks(Base):
    def rolled_back(self):
        got = self.move()
        self.assertEqual(got["state"], "rolled_back", got)
        self.assertUntouched()
        self.assertEqual(self.sonarr.series["path"], f"/tv1-automated/{SHOW}")
        self.assertEqual(len(self.attention()), 1)
        self.assertEqual([r for r in self.store.nfo_due(self.now + 1e9, 10) if r["kind"] == "moved"], [])
        self.assertNotIn(("scan", "/media/tv-automated"), self.plex.calls)
        return got

    def test_a_second_item_for_a_file(self):
        def second(plex, path):
            if path == f"/media/tv/{SHOW}" and "99" not in plex.items:
                f = plex.items["12"]["files"].pop()
                plex.add(99, "episode", "One", [f], show="98", index=1, parent=1)
        self.plex.on_scan = second
        self.assertIn("second item", self.rolled_back()["error"])

    def test_an_old_folder_that_is_back_cannot_be_undone_and_says_so(self):
        def second(plex, path):
            if path == f"/media/tv/{SHOW}":
                plex.items["12"]["labels"] = plex.items["10"]["labels"] = []
                self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E03.mkv")
        self.plex.on_scan = second
        got = self.move()
        self.assertEqual(got["state"], "failed", got)
        self.assertTrue(self.there(self.src) and self.there(self.dest))
        self.assertIn("could not be put back", got["error"])
        self.assertNotIn("renamed back", got["error"])
        self.assertEqual(self.held(), [HOLDER + ".hold"])
        self.assertEqual(len(self.attention()), 1)

    def test_a_second_item_beside_the_right_one(self):
        def second(plex, path):
            if path == f"/media/tv/{SHOW}" and "99" not in plex.items:
                plex.add(99, "episode", "One", [plex.items["12"]["files"][-1]], show="98", index=1, parent=1)
        self.plex.on_scan = second
        self.assertIn("second item", self.rolled_back()["error"])

    def test_a_label_that_did_not_come_across(self):
        def lose(plex, path):
            plex.items["10"]["labels"] = [] if path == f"/media/tv/{SHOW}" and self.there(self.dest) else ["Keep"]
        self.plex.on_scan = lose
        self.assertIn("label", self.rolled_back()["error"])

    def test_a_watched_mark_that_was_lost(self):
        def lose(plex, path):
            plex.items["12"]["views"] = 0 if self.there(self.dest) else 2
        self.plex.on_scan = lose
        self.rolled_back()

    def test_a_scan_that_never_lists_the_new_folder(self):
        self.plex.scans = False
        self.rolled_back()

    def test_a_sidecar_subtitle_that_was_lost(self):
        old = self.plex.items["12"]["files"][0]
        self.plex.items["12"]["subs"][old] = [["eng", "srt", True], ["eng", "pgs", False]]

        def lose(plex, path):
            for f in plex.items["12"]["subs"]:
                if f.startswith("/media/tv/"):
                    plex.items["12"]["subs"][f] = [["eng", "pgs", False]]
        self.plex.on_scan = lose
        self.assertIn("subtitle", self.rolled_back()["error"])

    def test_when_plex_does_not_list_it_again_the_hold_stays_and_says_so(self):
        def broken(plex, path):
            plex.items["12"]["files"] = []
        self.plex.on_scan = broken
        got = self.move()
        self.assertEqual(got["state"], "failed", got)
        self.assertTrue(self.there(self.src), "the folder itself is back")
        self.assertEqual((self.held(), self.plex.auto), ([HOLDER + ".hold"], False))
        self.assertEqual(len(self.attention()), 1)


class Sidecars(Base):
    def test_each_video_with_a_sidecar_gets_one_details_call_that_checks_its_files(self):
        self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E02.en.srt")
        self.move()
        one = [c[1] for c in self.plex.calls if c[0] == "get" and c[1].startswith("/library/metadata/13?")]
        self.assertTrue(one and all("checkFiles=1" in c for c in one), one)
        self.assertFalse([c for c in self.plex.calls if c[1].startswith("/library/metadata/12?")])


class Extras(Base):
    def setUp(self):
        super().setUp()
        rel = "Season 1/Featurettes/Making It.mkv"
        self.put(f"tv-automated/{SHOW}/{rel}")
        self.plex.items["11"]["extras"] = [{"rk": "50", "title": "Making It", "views": 1, "offset": 0,
                                            "file": f"/media/tv-automated/{SHOW}/{rel}"}]

    def test_a_seasons_extras_come_back_at_the_new_path_with_the_owners_watch_state(self):
        self.plex.items["11"]["extras"][0]["offset"] = 9000
        got = self.move()
        self.assertEqual(got["state"], "moved", got)
        x = self.plex.items["11"]["extras"][0]
        self.assertEqual((x["file"], x["views"], x["offset"]),
                         (f"/media/tv/{SHOW}/Season 1/Featurettes/Making It.mkv", 1, 9000))
        self.assertNotEqual(x["rk"], "50", "Plex gives a moved extra a new key: expected, not a failure")
        self.assertEqual(self.attention(), [])
        self.assertClean()

    def test_images_are_locked_before_the_refresh_that_could_change_them(self):
        self.move()
        puts = [c[1] for c in self.plex.calls if c[0] == "put" and "autoEmptyTrash" not in c[1]]
        refresh = puts.index("/library/metadata/10/refresh")
        self.assertTrue(all("thumb.locked=1" in p and "art.locked=1" in p for p in puts[:refresh]) and refresh, puts)
        self.assertEqual({rk: i["locks"] for rk, i in self.plex.items.items()}, dict.fromkeys(
            ("10", "11", "12", "13"), ["art", "thumb"]))

    def test_an_image_the_refresh_changed_is_chosen_again(self):
        def change(plex, rk):
            plex.items["12"]["images"]["posters"] = "metadata://posters/new"
            plex.items["12"]["offered"]["posters"] = ["metadata://posters/new", "metadata://posters/12"]
        self.plex.on_refresh = change
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual(self.plex.items["12"]["images"]["posters"], "metadata://posters/12")
        self.assertEqual(self.attention(), [])

    def test_views_on_other_accounts_are_reported_never_carried(self):
        self.plex.history = {"50": [1, 7, 7]}
        self.assertEqual(self.move()["state"], "moved")
        self.assertIn("Making It", self.attention()[0]["detail"])
        self.assertIn("guest", self.attention()[0]["detail"])

    def test_an_extra_that_does_not_come_back_is_reported_and_the_move_stands(self):
        def lose(plex, rk):
            plex.items["11"]["extras"] = []
        self.plex.on_refresh = lose
        self.assertEqual(self.move()["state"], "moved")
        self.assertIn("Making It", self.attention()[0]["detail"])
        self.assertClean()


class Pictures(Base):
    """Plex can change a picture by itself during a move."""
    NEW = "metadata://posters/new"

    def change(self, when=None, rk="12", image="posters", offered=True):
        """At the first scan of `when` (the new folder), Plex gives the item another picture."""
        when, was = when or f"/media/tv/{SHOW}", self.plex.items[rk]["images"][image]

        def on_scan(plex, path):
            if path == when and not done:
                done.append(path)
                plex.items[rk]["images"][image] = self.NEW
                plex.items[rk]["offered"][image] = [self.NEW] + ([was] if offered else [])
        done = []
        self.plex.on_scan = on_scan
        return done

    def copies(self):
        return sorted(n for _, _, names in os.walk(self.journal) for n in names if not n.endswith(".json"))

    def served(self, rk="12", field="thumb"):
        return self.plex.fetch(f"/library/metadata/{rk}/{field}")

    def assertPutBack(self, rk="12", field="thumb", was=b"metadata://posters/12"):
        self.assertEqual(self.served(rk, field), was)
        self.assertIn(field, self.plex.items[rk]["locks"])
        self.assertEqual(self.attention(), [])
        self.assertClean()

    def test_one_the_scan_changed_is_chosen_again_and_locked_and_the_move_stands(self):
        self.change()
        self.assertEqual(self.move()["state"], "moved")
        self.assertTrue(self.there(self.dest))
        self.assertEqual(self.plex.items["12"]["images"]["posters"], "metadata://posters/12")
        self.assertPutBack()

    def test_one_plex_no_longer_offers_is_uploaded_from_the_copy(self):
        self.change(offered=False)
        self.assertEqual(self.move()["state"], "moved")
        self.assertPutBack()

    def unlisted(self, rk="12", image="posters"):
        """Plex shows it, but it is not among those it offers any more: none of them is the chosen one."""
        self.plex.items[rk]["offered"][image] = [f"metadata://{image}/other"]

    def test_one_plex_shows_but_did_not_offer_before_the_move_is_uploaded_from_the_copy(self):
        self.unlisted()
        self.change(offered=False)
        self.assertEqual(self.move()["state"], "moved")
        self.assertPutBack()

    def test_a_shows_logo_and_theme_it_did_not_offer_too(self):
        for image, field in (("clearLogos", "clearLogo"), ("themes", "theme")):
            with self.subTest(image):
                self.setUp()
                self.plex.items["10"]["images"][image] = f"metadata://{image}/10"
                self.unlisted("10", image)
                self.change(rk="10", image=image, offered=False)
                self.assertEqual(self.move()["state"], "moved")
                self.assertPutBack("10", field, f"metadata://{image}/10".encode())

    def test_one_it_did_not_offer_that_did_not_change_is_left_alone(self):
        self.unlisted()
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual([c for c in self.plex.calls if c[0] == "post" or c[0] == "put" and "autoEmpty" not in c[1]], [])

    def test_one_it_did_not_offer_and_cannot_show_may_be_replaced(self):
        self.plex.pictures["metadata://posters/12"] = None
        self.unlisted()
        self.change(offered=False)
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual((self.served(), self.plex.items["12"]["locks"], self.attention()), (self.NEW.encode(), [], []))

    def test_one_a_season_only_has_from_its_show_is_not_its_own(self):
        self.plex.items["11"]["images"]["arts"] = ""
        self.assertEqual(PlexItems(self.plex).items(["11"])[0]["images"], {"posters": "metadata://posters/11", "arts": ""})

    def test_one_that_changes_only_when_the_old_folder_is_scanned(self):
        done = self.change(when="/media/tv-automated")
        self.assertEqual(self.move()["state"], "moved")
        self.assertTrue(done)
        self.assertPutBack()

    def test_one_chosen_again_that_now_shows_something_else_is_uploaded(self):
        self.change()
        swap = self.plex.put

        def put(path):
            swap(path)
            if "/poster?" in path:
                self.plex.pictures["metadata://posters/12"] = b"another picture under the old name"
        self.plex.put = put
        self.assertEqual(self.move()["state"], "moved")
        self.assertPutBack()

    def test_a_shows_logo_square_background_and_theme_too(self):
        for image, field in (("clearLogos", "clearLogo"), ("squareArts", "squareArt"), ("themes", "theme")):
            with self.subTest(image):
                self.setUp()
                self.plex.items["10"]["images"][image] = f"metadata://{image}/10"
                self.change(rk="10", image=image)
                self.assertEqual(self.move()["state"], "moved")
                self.assertPutBack("10", field, f"metadata://{image}/10".encode())

    def test_one_that_did_not_change_is_left_alone(self):
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual([c for c in self.plex.calls if c[0] == "post" or c[0] == "put" and "autoEmpty" not in c[1]], [])

    def test_a_lock_on_a_seasons_picture_that_is_not_recorded_undoes_the_move(self):
        self.plex.items["11"]["locks"] = ["clearLogo"]
        self.plex.on_scan = lambda plex, path: plex.items["11"].update(locks=[])
        self.assertIn("Season 1: a locked field came unlocked", self.move()["error"] or "")

    def test_the_same_picture_under_another_name_is_no_change(self):
        self.change()
        self.plex.pictures[self.NEW] = b"metadata://posters/12"
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual((self.plex.items["12"]["images"]["posters"], self.plex.items["12"]["locks"]), (self.NEW, []))
        self.assertEqual(self.attention(), [])

    def test_one_that_cannot_be_put_back_is_reported_its_copy_kept_and_the_move_stands(self):
        self.change()
        self.plex.deaf = True
        self.assertEqual(self.move()["state"], "moved")
        self.assertIn("One: its poster", self.attention()[0]["detail"])
        self.assertIn("12-posters", self.copies())
        self.assertClean()

    def at_the_pictures(self, do):
        """Does this right before the pictures are looked at."""
        put_back = self.mover.pictures.put_back

        def first(*args):
            do()
            return put_back(*args)
        self.mover.pictures.put_back = first

    def test_an_episode_that_is_gone_by_then_costs_the_others_nothing_and_is_told(self):
        self.change()
        self.plex.items["11"]["locks"] = ["thumb"]
        self.at_the_pictures(lambda: (self.plex.items.pop("13", None), self.plex.items["11"].update(locks=[])))
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual((self.served(), self.plex.items["12"]["locks"], self.plex.items["11"]["locks"]),
                         (b"metadata://posters/12", ["thumb"], ["thumb"]))
        self.assertEqual(self.attention()[0]["detail"].count("gone from Plex"), 1)
        self.assertIn("Two: it is gone from Plex, so its pictures were not looked at", self.attention()[0]["detail"])
        self.assertIn("13-posters", self.copies())

    def test_one_that_goes_while_they_are_put_back_is_told_too(self):
        self.change()
        self.change(rk="13")
        put = self.plex.put

        def gone(path):
            put(path)
            if "/13/poster?" in path:
                del self.plex.items["13"]
        self.plex.put = gone
        both = self.plex.on_scan
        self.plex.on_scan = lambda plex, path: (both(plex, path), path == f"/media/tv/{SHOW}" and plex.items["12"]["images"].update(posters=self.NEW))
        self.assertEqual(self.move()["state"], "moved")
        self.assertIn("Two: it is gone from Plex, so its pictures were not looked at", self.attention()[0]["detail"])

    def test_one_plex_leaves_out_of_one_answer_is_not_gone(self):
        self.change()
        get, short = self.plex.get, []

        def once(path):
            got = get(path)
            if short and "checkFiles" in path and "13" in path:
                short.pop()
                got["Metadata"] = [m for m in got["Metadata"] if m["ratingKey"] != "13"]
            return got
        self.plex.get = once
        self.at_the_pictures(lambda: short.append(1))
        self.assertEqual((self.move()["state"], short), ("moved", []))
        self.assertPutBack()

    def test_the_only_one_with_a_locked_picture_is_gone_by_then(self):
        self.change()
        self.plex.items["13"]["locks"] = ["thumb"]
        self.at_the_pictures(lambda: self.plex.items.pop("13", None))
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual((self.served(), self.plex.items["12"]["locks"]), (b"metadata://posters/12", ["thumb"]))
        self.assertIn("Two: it is gone from Plex", self.attention()[0]["detail"])

    def test_a_plex_that_has_none_of_them_is_asked_again_later(self):
        self.change()
        get, times, none = self.plex.get, [], []

        def empty(path):
            if none and "checkFiles" in path:
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
            return get(path)

        def first():
            times.append(1)
            none[:] = [1] if len(times) == 1 else []
        self.plex.get = empty
        self.at_the_pictures(first)
        got = self.go_on(self.mover.enqueue(self.src, "test")["id"])
        self.assertEqual((got["state"], len(times)), ("moved", 2), got)
        self.assertEqual((self.served(), self.plex.items["12"]["locks"]), (b"metadata://posters/12", ["thumb"]))

    def test_one_plex_has_after_all_is_not_gone(self):
        """Two answers without it, and the one about all of them has it."""
        self.change()
        self.plex.items["12"]["locks"] = ["thumb"]
        get, none, times = self.plex.get, [], []

        def empty(path):
            if none and "checkFiles" in path:
                none.pop()
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)
            return get(path)

        def first():
            times.append(1)
            none.extend([1, 1] if len(times) == 1 else [])
        self.plex.get = empty
        self.at_the_pictures(first)
        got = self.go_on(self.mover.enqueue(self.src, "test")["id"])
        self.assertEqual((got["state"], got["note"], len(times)), ("moved", None, 2), got)
        self.assertEqual(self.served(), b"metadata://posters/12")

    def test_a_plex_that_is_busy_has_lost_nothing(self):
        self.change()
        get, busy = self.plex.get, []

        def late(path):
            if busy and "checkFiles" in path:
                busy.pop()
                raise urllib.error.HTTPError(path, 503, "Busy", None, None)
            return get(path)
        self.plex.get = late
        self.at_the_pictures(lambda: busy.append(1) if not self.plex.items["12"].get("asked") else None)
        jid = self.mover.enqueue(self.src, "test")["id"]
        self.mover.tick()
        self.assertEqual((self.mover.view(jid)["state"], self.mover.view(jid)["step"], busy), ("running", "pictures", []))
        self.plex.items["12"]["asked"] = True
        self.assertEqual((self.go_on(jid)["state"], self.served()), ("moved", b"metadata://posters/12"))

    def test_one_that_went_is_not_counted_as_put_back(self):
        self.change(rk="13")
        put, said = self.plex.put, []

        def gone(path):
            put(path)
            if "/13/poster?" in path:
                del self.plex.items["13"]
        self.plex.put, self.mover.log = gone, said.append
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual([s for s in said if "put back" in s], [])

    def test_the_copies_go_once_everything_is_right(self):
        self.change()
        seen = []
        self.plex.watching = lambda: seen.extend(self.copies())
        self.assertEqual(self.move()["state"], "moved")
        self.assertIn("12-posters", seen)
        self.assertEqual(self.copies(), [])

    def test_one_plex_cannot_show_before_the_move_does_not_stop_it(self):
        self.plex.pictures["metadata://posters/12"] = None
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual(self.attention(), [])

    def test_a_plex_away_while_they_are_compared_is_asked_again(self):
        self.change()
        fetch, away = self.plex.fetch, [1]

        def once(path):
            if self.plex.items["12"]["images"]["posters"] == self.NEW and away:
                away.pop()
                raise OSError("no route")
            return fetch(path)
        self.plex.fetch = once
        got = self.go_on(self.mover.enqueue(self.src, "test")["id"])
        self.assertEqual((got["state"], away), ("moved", []), got)
        self.assertEqual((self.served(), self.plex.items["12"]["locks"]), (b"metadata://posters/12", ["thumb"]))

    def test_a_plex_away_just_as_one_is_locked_leaves_it_locked_in_the_end(self):
        self.change()
        put, away = self.plex.put, [1]

        def once(path):
            if "thumb.locked" in path and away:
                away.pop()
                raise OSError("no route")
            put(path)
        self.plex.put = once
        got = self.go_on(self.mover.enqueue(self.src, "test")["id"])
        self.assertEqual((got["state"], away), ("moved", []), got)
        self.assertEqual((self.served(), self.plex.items["12"]["locks"]), (b"metadata://posters/12", ["thumb"]))

    def test_after_a_move_is_undone_they_are_put_back_too(self):
        def on_scan(plex, path):
            if self.there(self.dest):
                plex.items["10"]["labels"] = []
                plex.items["12"]["images"]["posters"] = self.NEW
            else:
                plex.items["10"]["labels"] = ["Keep"]
        self.plex.on_scan = on_scan
        self.assertEqual(self.move()["state"], "rolled_back")
        self.assertEqual(self.served(), b"metadata://posters/12")
        self.assertIn("thumb", self.plex.items["12"]["locks"])
        self.assertEqual(self.copies(), [])
        self.assertUntouched()

    def test_the_backup_tool_can_read_the_journal(self):
        self.move()
        path = os.path.join(self.journal, "library-move-1.json")
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o640")


class FilmMoves(Base):
    def setUp(self):
        super().setUp()
        self.src, self.dest = f"{Q}/movies-automated/{FILM}", f"{Q}/Movies/{FILM}"
        for rk, ed in ((20, ""), (21, "Fan Cut")):
            name = f"{FILM}{' {edition-' + ed + '}' if ed else ''}.mkv"
            self.put(f"movies-automated/{FILM}/{name}")
            self.plex.add(rk, "movie", "Example Film", [f"/media/movies-automated/{FILM}/{name}"], edition=ed,
                          guid="plex://movie/1", labels=["Keep"])

    def test_every_edition_moves_and_sonarr_is_never_asked(self):
        got = self.move()
        self.assertEqual((got["state"], got["dest"]), ("moved", self.dest), got)
        self.assertEqual([len(self.plex.items[k]["files"]) for k in ("20", "21")], [2, 2])
        self.assertEqual(self.sonarr.calls, [])
        self.assertClean()

    def test_a_film_plex_recreates_is_the_same_film_and_its_empty_art_is_chosen_again(self):
        self.plex.new_film_items = True
        for rk in ("20", "21"):
            self.plex.items[rk]["offered"]["arts"] = [f"metadata://art/{rk}"]
        got = self.move()
        self.assertEqual(got["state"], "moved", got)
        new = [i for k, i in self.plex.items.items() if k not in ("20", "21") and i["type"] == "movie"]
        self.assertEqual(sorted(i["images"]["arts"] for i in new), ["metadata://art/20", "metadata://art/21"])

    def test_a_film_plex_recreates_without_its_old_art_gets_it_from_the_copy(self):
        self.plex.new_film_items = True
        got = self.move()
        self.assertEqual(got["state"], "moved", got)
        new = [k for k, i in self.plex.items.items() if k not in ("20", "21") and i["type"] == "movie"]
        self.assertEqual(sorted(self.plex.fetch(f"/library/metadata/{k}/art") for k in new),
                         [b"metadata://art/20", b"metadata://art/21"])

    def test_a_film_plex_recreates_keeps_the_locks_on_its_pictures(self):
        self.plex.new_film_items, self.plex.items["20"]["locks"] = True, ["thumb"]
        add = self.plex.refresh

        def without_locks(section, path):
            had = set(self.plex.items)
            add(section, path)
            for k in self.plex.items.keys() - had:
                self.plex.items[k]["locks"] = []
        self.plex.refresh = without_locks
        got = self.move()
        self.assertEqual((got["state"], got["note"]), ("moved", None), got)
        new = {i["images"]["posters"]: "thumb" in i["locks"] for k, i in self.plex.items.items()
               if k not in ("20", "21") and i["type"] == "movie"}
        self.assertEqual(new, {"metadata://posters/20": True, "metadata://posters/21": False})

    def test_a_field_written_over_while_it_moves_is_no_loss(self):
        self.plex.items["20"]["tags"] = {"genre": ["Western"], "director": ["Ann Example"]}
        self.plex.on_scan = lambda plex, path: plex.items["20"].update(tags={"genre": ["Drama"]}, locks=["genre"])
        self.assertEqual(self.move()["state"], "moved")

    def test_a_film_plex_recreates_without_another_lock_is_rolled_back(self):
        self.plex.new_film_items, self.plex.items["20"]["locks"] = True, ["genre"]

        def unlocked(plex, path):
            for k, i in plex.items.items():
                i["locks"] = [] if k not in ("20", "21") else i["locks"]
        self.plex.on_scan = unlocked
        self.assertIn("its genre is no longer locked", self.move()["error"])

    def test_two_editions_that_became_one_are_rolled_back(self):
        def one(plex, path):
            if path == f"/media/movies/{FILM}" and "21" in plex.items:
                plex.items["20"].update(edition="", files=plex.items["20"]["files"] + plex.items.pop("21")["files"])
        for i in ("20", "21"):
            self.plex.items[i].update(edition="", images={"posters": "metadata://posters/x", "arts": ""})
        self.plex.on_scan = one
        self.assertIn(self.move()["state"], ("rolled_back", "failed"))
        self.assertTrue(self.there(self.src))

    def test_a_recreated_film_plex_does_not_know_is_the_same_film(self):
        for form in ("local://", "tv.plex.agents.none://"):         # the second in a library of other videos
            with self.subTest(form):
                self.setUp()
                self.plex.new_film_items = True
                self.plex.items["20"]["guid"] = f"{form}20"

                def its_own_key(plex, path):
                    for k, i in plex.items.items():
                        if i["guid"].startswith(form):
                            i["guid"] = f"{form}{k}"
                self.plex.on_scan = its_own_key
                self.assertEqual(self.move()["state"], "moved")

    def test_a_film_recreated_as_another_film_is_rolled_back(self):
        self.plex.new_film_items = True

        def other(plex, path):
            for k, i in plex.items.items():
                if k not in ("20", "21") and i["type"] == "movie":
                    i["guid"] = "plex://movie/2"
        self.plex.on_scan = other
        self.assertEqual(self.move()["state"], "rolled_back")
        self.assertUntouched()


class SonarrTrouble(Base):
    def test_a_count_that_differs_leaves_the_show_unmonitored_and_says_so(self):
        self.sonarr.after_rescan = 1
        got = self.move()
        self.assertEqual(got["state"], "moved")
        self.assertIn("unmonitored", got["note"])
        self.assertFalse(self.sonarr.series["monitored"])
        self.assertEqual(len(self.attention()), 1)
        self.assertEqual(self.held(), [])


    def test_a_rescan_that_fails_is_not_taken_for_a_good_count(self):
        real = self.sonarr.call
        self.sonarr.call = lambda m, p, *a, **k: ({"id": 77, "status": "failed"} if p == "command/77"
                                                  else real(m, p, *a, **k))
        got = self.move()
        self.assertEqual((got["state"], self.sonarr.series["monitored"]), ("moved", False))
        self.assertIn("failed", self.attention()[0]["detail"])

    def test_a_sonarr_without_the_other_folder_refuses_the_move(self):
        d = self.disk
        self.mover.paths = Paths({Q: d}, {f"{d}/TV-Shows": "/media/tv"},
                                 LibraryMap(f"{d}/tv-automated>/tv1-automated>/media/tv-automated"))
        got = self.move()
        self.assertEqual(got["state"], "refused", got)
        self.assertIn("Sonarr", got["error"])
        self.assertUntouched()


class Holds(Base):
    def test_another_movers_hold_keeps_auto_empty_off(self):
        os.makedirs(self.holds)
        with open(os.path.join(self.holds, "other.hold"), "w") as f:
            json.dump({"holder": "other", "since": "2027-01-15T08:00:00+00:00", "reason": ""}, f)
        self.plex.auto = False
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual((self.held(), self.plex.auto), (["other.hold"], False))

    def test_something_else_gone_from_plex_keeps_the_hold_and_says_so(self):
        def gone(plex, path):
            if path == "/media/tv-automated":
                plex.trashed = ["12", "777"]
        self.plex.on_scan = gone
        got = self.move()
        self.assertEqual(got["state"], "moved")
        self.assertEqual((self.held(), self.plex.auto), ([HOLDER + ".hold"], False))
        self.assertEqual(len(self.attention()), 1)

    def test_auto_empty_the_owner_had_switched_off_stays_off(self):
        self.plex.auto = False
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual((self.held(), self.plex.auto), ([], False))

    def test_a_hold_another_tool_takes_as_this_one_is_released_is_kept(self):
        real = self.plex.put

        def put(path):
            real(path)
            if path.endswith("autoEmptyTrash=1"):
                with open(os.path.join(self.holds, "other.hold"), "w") as f:
                    f.write("{}")
        self.plex.put = put
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual((self.held(), self.plex.auto), (["other.hold"], False))

    def test_what_was_already_gone_before_the_move_is_not_this_moves_news(self):
        self.plex.trashed = ["777"]
        self.assertEqual(self.move()["state"], "moved")
        self.assertClean()

    def test_a_hold_that_plex_does_not_confirm_stops_the_move_before_anything_moves(self):
        real = self.plex.put
        self.plex.put = lambda path: None if "autoEmptyTrash=0" in path else real(path)
        got = self.move()
        self.assertEqual(got["state"], "failed", got)
        self.assertUntouched()

    def test_a_hold_left_open_for_hours_raises_one_alarm_and_is_never_cleared(self):
        os.makedirs(self.holds)
        p = os.path.join(self.holds, "other.hold")
        with open(p, "w") as f:
            f.write("{}")
        os.utime(p, (self.now - HOLD_ALARM_S - 60,) * 2)
        self.mover.tick()
        self.mover.tick()
        self.assertEqual(len(self.attention()), 1)
        self.assertIn("other", self.attention()[0]["detail"])
        self.assertEqual(self.held(), ["other.hold"])
        os.remove(p)
        self.mover.tick()
        self.assertEqual(self.attention(), [])


class Reviewed(Base):
    def test_an_item_plex_leaves_out_of_its_answer_stops_the_move(self):
        real = self.mover.items.details
        self.mover.items.details = lambda rks, extras=False: {k: v for k, v in real(rks, extras).items() if k != "13"}
        got = self.move()
        self.assertEqual(got["state"], "failed", got)
        self.assertUntouched()

    def test_a_copy_that_starts_while_the_journal_is_written_stops_the_rename(self):
        snap = self.mover._snapshot

        def snapshot(job):
            snap(job)
            self.copying = "a copy into it or out of it is on its way"
        self.mover._snapshot = snapshot
        got = self.move()
        self.assertEqual((got["state"], "copy" in got["note"]), ("queued", True), got)
        self.assertUntouched()
        self.mover._snapshot, self.copying = snap, ""
        self.assertEqual(self.go_on(got["id"])["state"], "moved")

    def test_an_answer_without_the_library_folders_leaves_nothing_in_the_queue(self):
        real, self.mover.roots = self.mover.roots, lambda: {}["x"]
        with self.assertRaises(KeyError):
            self.mover.enqueue(self.src, "test")
        self.mover.roots = real
        self.assertEqual(self.move()["state"], "moved")

    def test_an_old_folder_that_is_back_after_a_good_move_is_reported(self):
        def back(plex, path):
            if path == "/media/tv-automated":
                self.put(f"tv-automated/{SHOW}/Season 2/{SHOW} - S02E01.mkv")
        self.plex.on_scan = back
        got = self.move()
        self.assertEqual(got["state"], "moved")
        self.assertIn("back", self.attention()[0]["detail"])


class Retries(Base):
    def test_a_service_away_after_the_move_is_tried_again_and_nothing_is_undone(self):
        real, down = self.mover.hold.release, [1, 1]

        def release():
            if down:
                down.pop()
                raise OSError("refused")
            real()
        self.mover.hold.release = release
        got = self.move()
        self.assertEqual((got["state"], got["step"]), ("running", "finish"), got)
        self.assertIn("trying again", got["note"])
        self.mover.tick()
        self.mover.tick()
        self.assertEqual(self.mover.view(got["id"])["state"], "moved")
        self.assertClean()

    def test_an_error_nobody_expected_before_the_move_ends_it_untouched(self):
        def broken(job):
            raise KeyError("rks")
        self.mover._snapshot = broken
        got = self.move()
        self.assertEqual(got["state"], "failed", got)
        self.assertUntouched()
        self.assertEqual(len(self.attention()), 1)

    def test_an_error_nobody_expected_after_the_move_is_tried_a_while_then_reported(self):
        def broken(job):
            raise KeyError("now")
        self.mover._old_scan = broken
        got = self.move()
        for _ in range(TRIES):
            self.mover.tick()
        got = self.mover.view(got["id"])
        self.assertEqual((got["state"], got["step"]), ("failed", "old_scan"))
        self.assertTrue(any("is left so" in a["detail"] for a in self.attention()), self.attention())
        self.assertTrue(self.there(self.dest), "a verified move stands")
        self.assertEqual(self.held(), [HOLDER + ".hold"])

    def test_an_error_nobody_expected_while_it_verifies_undoes_the_move(self):
        real = self.plex.get

        def get(path):
            if self.there(self.dest) and path.startswith("/library/metadata/"):
                raise TypeError("a shape never seen")
            return real(path)
        self.plex.get = get
        self.assertEqual(self.move()["state"], "rolled_back")
        self.assertUntouched()

    def test_an_error_nobody_expected_while_it_waits_does_not_hold_up_the_next(self):
        self.mover.copying = lambda paths: {}["x"]
        got = self.move()
        self.assertEqual(got["state"], "queued")
        self.assertTrue(got["note"])

    def test_sonarr_is_left_until_a_stream_that_began_meanwhile_ends(self):
        """stream-guard pauses Sonarr while someone watches: that is no reason to leave the show unmonitored."""
        ends = self.now + 3 * 3600
        self.mover.streaming = lambda: self.there(self.dest) and self.now < ends
        real = self.sonarr.call

        def call(m, p, *a, **k):
            if self.mover.streaming():
                raise SonarrError("Sonarr unreachable: timed out")
            return real(m, p, *a, **k)
        self.sonarr.call = call
        got = self.move()
        self.assertEqual((got["state"], got["step"]), ("running", "sonarr"), "it does not sit and wait")
        self.assertEqual(self.go_on(got["id"])["state"], "moved")
        self.assertEqual(self.sonarr.series["path"], f"/tv1/{SHOW}")
        self.assertClean()

    def test_a_stream_that_begins_during_the_rescan_does_not_leave_the_show_unmonitored(self):
        real, ends = self.sonarr.call, []

        def call(m, p, *a, **k):
            if m == "POST" and not ends:
                ends.append(self.now + 3 * 3600)
            if ends and self.now < ends[0]:
                raise SonarrError("Sonarr unreachable: timed out")
            return real(m, p, *a, **k)
        self.sonarr.call = call
        self.mover.streaming = lambda: bool(ends) and self.now < ends[0]
        self.assertEqual(self.go_on(self.move()["id"])["state"], "moved")
        self.assertClean()

    def test_putting_things_back_outlasts_a_stream_that_paused_sonarr(self):
        """The stream that stops a move also pauses Sonarr: the show must still be monitored again after it."""
        real, snap, ends = self.sonarr.call, self.mover._snapshot, []

        def snapshot(job):
            snap(job)
            if not ends:
                ends.append(self.now + 3 * 3600)

        def call(m, p, *a, **k):
            if self.mover.streaming():
                raise SonarrError("Sonarr unreachable: timed out")
            return real(m, p, *a, **k)
        self.mover._snapshot, self.sonarr.call = snapshot, call
        self.mover.streaming = lambda: bool(ends) and self.now < ends[0]
        got = self.move()
        self.assertTrue(self.there(self.src))
        self.assertEqual(self.go_on(got["id"])["state"], "moved")
        self.assertClean()

    def test_a_plex_still_scanning_after_the_move_is_waited_for_before_its_trash_is_let_go(self):
        ends = self.now + 5 * 3600
        real = self.plex.get

        def get(path):
            self.plex.activity = ["library.update.section"] if self.there(self.dest) and self.now < ends else []
            return real(path)
        self.plex.get = get
        got = self.move()
        self.assertEqual((got["state"], got["step"]), ("running", "old_scan"))
        self.assertEqual(self.held(), [HOLDER + ".hold"])
        self.assertEqual(self.go_on(got["id"])["state"], "moved")
        self.assertGreaterEqual(self.now, ends)
        self.assertClean()

    def test_a_plex_away_while_it_verifies_is_waited_for(self):
        real, down = self.plex.get, []

        def get(path):
            if self.there(self.dest) and len(down) < 3:
                down.append(path)
                raise OSError("refused")
            return real(path)
        self.plex.get = get
        self.assertEqual(self.move()["state"], "moved")

    def test_a_sonarr_that_never_finishes_leaves_the_show_unmonitored_and_says_so(self):
        real = self.sonarr.call
        self.sonarr.call = lambda m, p, *a, **k: ({"id": 77, "status": "started"} if p == "command/77"
                                                  else real(m, p, *a, **k))
        got = self.move()
        self.assertEqual((got["state"], self.sonarr.series["monitored"]), ("moved", False))
        self.assertIn("rescan", self.attention()[0]["detail"])


class InFlight(unittest.TestCase):
    def look(self, active=(), moves=()):
        relay = types.SimpleNamespace(call=lambda m, p: {"active": list(active), "recent": [
            {"src": "/x", "dest_dir": f"{Q}/tv-automated", "dest_name": SHOW}]})
        mover = types.SimpleNamespace(view=lambda: {"jobs": list(moves)})
        return in_flight(relay, mover)([f"{Q}/tv-automated/{SHOW}", f"{Q}/TV-Shows/{SHOW}"])

    def test_a_copy_into_the_folder_or_the_folder_itself_counts(self):
        self.assertEqual(self.look(), "", "finished copies do not")
        for d, n in ((f"{Q}/tv-automated/{SHOW}/Season 1", "a.mkv"), (f"{Q}/TV-Shows", SHOW)):
            self.assertTrue(self.look([{"src": "/seedbox/downloads/x", "dest_dir": d, "dest_name": n}]), d)
        self.assertTrue(self.look([{"src": "/seedbox/downloads/" + SHOW, "dest_dir": f"{Q}/tv-automated"}]))

    def test_a_copy_beside_it_does_not(self):
        self.assertEqual(self.look([{"src": "/seedbox/x", "dest_dir": f"{Q}/tv-automated", "dest_name": SHOW + " 2"}]), "")

    def test_a_move_between_volumes_counts_until_it_is_done(self):
        j = {"src": f"{Q}/tv-automated/{SHOW}", "dest_dir": "/queue/Disk3/TV-Shows", "dest_name": SHOW}
        self.assertTrue(self.look(moves=[{**j, "state": "running"}]))
        self.assertEqual(self.look(moves=[{**j, "state": "done"}]), "")


class Restarts(Base):
    def cut(self, step):
        """The service stops as `step` begins."""
        class Stop(BaseException):
            pass

        def stop(job):
            raise Stop
        setattr(self.mover, step, stop)
        jid = self.mover.enqueue(self.src, "test")["id"]
        with self.assertRaises(Stop):
            self.mover.tick()
        self.make().tick()
        return self.mover.view(jid)

    def test_every_step_carries_on_where_it_stopped(self):
        for step in ("_snapshot", "_rename", "_verify", "_record", "_extras", "_old_scan", "_sonarr", "_finish"):
            with self.subTest(step):
                self.setUp()
                self.assertEqual(self.cut(step)["state"], "moved")
                self.assertTrue(self.there(self.dest))
                self.assertClean()
                self.assertEqual(self.sonarr.series["path"], f"/tv1/{SHOW}")

    def test_a_rollback_cut_short_is_finished(self):
        self.plex.scans = False
        real = self.mover._rollback

        class Stop(BaseException):
            pass

        def stop(job):
            raise Stop
        self.mover._rollback = stop
        jid = self.mover.enqueue(self.src, "test")["id"]
        with self.assertRaises(Stop):
            self.mover.tick()
        self.assertTrue(real)
        self.make().tick()
        self.assertEqual(self.mover.view(jid)["state"], "rolled_back")
        self.assertUntouched()


class TakenBack(Base):
    """A move that hasn't begun can be dropped; one that has goes on."""

    def setUp(self):
        super().setUp()
        self.watching = True                        # so it waits

    def ask(self, **kw):
        return self.mover.enqueue(self.src, "viewer", **kw)["id"]

    def told(self):
        return [e["message"] for e in self.store.events() if e["kind"] == "move"]

    def assertDropped(self, jid):
        got = self.mover.view(jid)
        self.assertEqual((got["state"], got["error"], got["note"]), ("refused", "it was taken back", None))
        self.assertEqual(self.told(), [f"{SHOW}: library move refused -- it was taken back"])
        self.assertEqual((self.attention(), self.mover.busy([self.src, self.dest])), ([], ""))
        self.assertUntouched()
        self.assertEqual(os.listdir(self.journal) if os.path.isdir(self.journal) else [], [])

    def test_one_that_waits_is_dropped_and_never_runs(self):
        jid = self.ask()
        self.mover.tick()
        self.assertIn("watching", self.mover.view(jid)["note"])
        self.assertTrue(self.mover.drop(jid))
        self.watching = False
        for _ in range(2):
            self.mover.tick()
            self.assertDropped(jid)
            self.make()                             # a restart
        self.assertFalse([c for c in self.sonarr.calls if c[0] != "GET"])
        self.assertFalse(self.mover.drop(jid), "it is over")
        self.assertFalse(self.mover.drop(99))

    def test_one_that_had_begun_and_was_put_back_leaves_nothing_behind(self):
        self.watching, self.page = False, None      # Visionary never answered: a warning of its own
        real = self.mover._snapshot

        def late(job):
            real(job)
            self.watching = True
        self.mover._snapshot = late
        jid = self.ask()
        self.mover.tick()
        self.assertEqual((self.mover.view(jid)["state"], len(os.listdir(self.journal)) > 0), ("queued", True))
        self.assertTrue(self.mover.drop(jid))
        self.assertDropped(jid)

    def test_one_that_has_begun_goes_on(self):
        self.watching = False
        for step in ("_quiet", "_snapshot", "_rename", "_verify", "_sonarr", "_finish"):
            with self.subTest(step):
                self.setUp()
                self.watching, real, said = False, getattr(self.mover, step), []

                def meanwhile(job):
                    said.append(self.mover.drop(job["id"]))
                    real(job)
                setattr(self.mover, step, meanwhile)
                self.assertEqual((self.move()["state"], said), ("moved", [False]))

    def test_one_on_its_way_back_is_left_alone(self):
        for step, scans in (("_unwind", True), ("_rollback", False)):
            with self.subTest(step):
                self.setUp()
                self.watching, self.plex.scans, real, said = False, scans, getattr(self.mover, step), []

                def meanwhile(job):
                    said.append(self.mover.drop(job["id"]))
                    real(job)
                setattr(self.mover, step, meanwhile)
                if scans:
                    self.mover._last_look = unittest.mock.Mock(side_effect=Wait("someone is watching on Plex"))
                self.assertEqual((self.move()["state"], said), ("queued" if scans else "rolled_back", [False]))
                self.assertUntouched()

    def test_dropped_while_the_worker_asks_whether_it_can_begin(self):
        """tick() has chosen it, and asks Plex, Sonarr and Visionary. Whatever they say, it is over."""
        film = f"{Q}/movies-automated/{FILM}"
        for answer in ("", "Plex is scanning", Refused("Plex does not list anything in it")):
            with self.subTest(str(answer)):
                self.setUp()
                self.put(f"movies-automated/{FILM}/{FILM}.mkv")

                def slow(job):
                    if job["src"] == film:
                        return ""
                    self.assertTrue(self.mover.drop(job["id"]))
                    if isinstance(answer, Refused):
                        raise answer
                    return answer
                self.mover._not_yet, self.mover._work = slow, unittest.mock.Mock()
                jid = self.ask()
                self.mover.enqueue(film, "viewer")
                self.mover.tick()
                self.assertEqual([c.args[0]["src"] for c in self.mover._work.mock_calls], [film], "the next one has its turn")
                self.assertDropped(jid)
                self.make()
                self.assertDropped(jid)

    def test_dropped_before_the_worker_comes_to_it(self):
        films = [f"{Q}/movies-automated/{name}" for name in (FILM, "Quiet Bay (2015)")]
        for f in films:
            self.put(f"{f[len(Q) + 1:]}/a.mkv")

        def slow(job):
            if job["src"] != self.src:
                return ""
            self.assertTrue(self.mover.drop(self.mover.of(films[0])["id"]))
            return "Plex is scanning"
        self.mover._not_yet, self.mover._work = slow, unittest.mock.Mock()
        jids = [self.ask(), *(self.mover.enqueue(f, "viewer")["id"] for f in films)]
        self.mover.tick()
        self.assertEqual([c.args[0]["src"] for c in self.mover._work.mock_calls], [films[1]], "the one after it has its turn")
        self.assertEqual([self.mover.view(j)["state"] for j in jids], ["queued", "refused", "running"])

    def test_one_refused_at_its_turn_is_still_refused_after_a_restart(self):
        self.watching = False
        jid = self.ask()
        self.plex.items.clear()
        self.mover.tick()
        self.assertEqual(self.mover.view(jid)["state"], "refused")
        self.make()
        self.assertEqual(self.mover.view(jid)["state"], "refused", "else it would begin after all, and nobody waits for it")

    def test_only_a_move_between_the_two_folders(self):
        jid = self.ask(name="Example Show Superfan (2016)")
        self.assertFalse(self.mover.drop(jid))
        self.assertEqual(self.mover.view(jid)["state"], "queued")

    def test_one_that_somebody_else_asked_for_too_is_not_taken_back_by_one_of_them(self):
        """enqueue() gives everybody who asks the move that waits already, and each of them follows it."""
        ours = ("viewer", "decider")
        jid = self.ask()
        self.assertEqual([self.mover.enqueue(self.src, by)["id"] for by in ("decider", "viewer", "decider")], [jid] * 3)
        self.assertEqual(self.mover.enqueue(self.src, "visionary")["id"], jid)
        self.make()                                 # a restart
        self.assertFalse(self.mover.drop(jid, by=ours))
        self.assertEqual(self.mover.view(jid)["state"], "queued")
        self.watching = False
        self.assertEqual(self.go_on(jid)["state"], "moved")
        self.setUp()
        jid = self.mover.enqueue(self.src, "visionary")["id"]
        self.ask()
        self.assertFalse(self.mover.drop(jid, by=ours), "whoever was first")
        self.setUp()
        jid = self.ask()
        self.mover.enqueue(self.src, "decider")
        self.assertTrue(self.mover.drop(jid, by=ours))
        self.assertDropped(jid)

    def test_the_worker_never_begins_one_that_is_being_dropped(self):
        jid, real = self.ask(), self.mover.forget
        self.watching = False
        worker = threading.Thread(target=self.mover.tick)

        def meanwhile(job):
            worker.start()
            worker.join(.3)
            self.assertTrue(worker.is_alive(), "it has to wait")
            real(job)
        self.mover.forget = meanwhile
        self.assertTrue(self.mover.drop(jid))
        worker.join(10)
        self.assertDropped(jid)

    def test_what_else_has_a_hand_in_its_folder(self):
        jid = self.ask()
        self.assertEqual((self.mover.busy([self.src]), self.mover.busy([self.src], but=jid)), ("a library move of it is not finished", ""))
        self.mover.enqueue(self.src, "test", name="Example Show Superfan (2016)")
        self.assertEqual(self.mover.busy([self.src], but=jid), "a library move of it is not finished")


class Remembered(Base):
    """The last KEPT that ended, and every one that hasn't."""

    def others(self, n):
        for i in range(n):
            self.mover.enqueue(f"{Q}/Movies/None {i}", "test", to="automated")

    def test_one_that_waited_long_is_not_forgotten_when_it_ends(self):
        self.watching = True
        jid = self.mover.enqueue(self.src, "viewer")["id"]
        self.others(KEPT + 5)
        self.watching = False
        self.assertEqual(self.go_on(jid)["state"], "moved")
        self.make()
        self.assertEqual(self.mover.of(self.src)["id"], jid)
        self.now += 1
        self.others(KEPT - 1)
        self.assertEqual(self.mover.view(jid)["state"], "moved")
        self.others(1)
        self.assertIsNone(self.mover.view(jid), "as many as it remembers have ended since")

    def test_those_from_before_are_the_first_to_be_forgotten(self):
        self.others(KEPT)
        self.store.update("library.moves", lambda jobs: [{k: v for k, v in j.items() if k != "ended"} for j in jobs])
        self.make()
        self.others(1)
        self.assertEqual([j["id"] for j in self.store.get("library.moves")], list(range(2, KEPT + 2)))


class WhereItIs(Base):
    def of(self, what):
        got = self.mover.of(what)
        return got and (got["state"], got["to"], got["by"], got["at"])

    def test_the_newest_move_of_a_folder_and_where_the_title_is_now(self):
        self.assertIsNone(self.mover.of(self.src))
        self.watching = True
        jid = self.mover.enqueue(self.src, "viewer")["id"]
        for what in (jid, self.src, self.dest):
            self.assertEqual(self.of(what), ("queued", "library", "viewer", self.src))
        self.watching = False
        self.mover.tick()
        back = self.mover.enqueue(self.dest, "decider", to="automated")["id"]
        self.assertEqual(self.of(jid), ("moved", "library", "viewer", self.dest))
        self.assertEqual(self.of(back), ("queued", "automated", "decider", self.dest))
        self.assertEqual(self.of(self.src), self.of(back), "the newest one")
        self.assertEqual(self.mover.enqueue(self.src, "another")["id"], back + 1)
        self.assertEqual(self.of(self.dest), self.of(back), "one that was refused doesn't stand before it")

    def test_a_folder_that_is_there_is_where_the_title_is(self):
        """Another title may have come into the old folder since."""
        jid = self.mover.enqueue(self.src, "viewer")["id"]
        self.go_on(jid)
        self.put(f"tv-automated/{SHOW}/a.mkv")
        self.assertEqual([self.of(what)[3] for what in (self.src, self.dest, jid)], [self.src, self.dest, self.dest])

    def test_one_that_failed_is_looked_for_on_the_disk(self):
        for step, scans, at in (("_record", True, self.dest), ("_verify", False, self.src)):
            with self.subTest(step):
                self.setUp()
                self.plex.scans = scans
                if scans:
                    self.mover._record = unittest.mock.Mock(side_effect=KeyError("x"))
                jid = self.mover.enqueue(self.src, "viewer")["id"]
                self.go_on(jid)
                self.assertEqual((self.of(jid)[0], self.of(jid)[3]), ("failed" if scans else "rolled_back", at))
        shutil.rmtree(self.paths.to_disk(self.src))
        self.assertEqual(self.of(jid)[3], "", "nobody can see it now")

    def test_another_title_where_it_would_have_gone_is_not_this_one(self):
        """Two films can have one folder name. One that was refused, or never got as far as the rename, lies where it lay; one that was
        put back lies there again."""
        def refused():
            self.put(f"TV-Shows/{SHOW}/other.mkv")
            return self.mover.enqueue(self.src, "viewer")["id"]

        def halted():
            self.mover._last_look = lambda job: self.put(f"TV-Shows/{SHOW}/other.mkv") and self.fail_with(Halt("a folder of that name is there"))
            return self.go_on(self.mover.enqueue(self.src, "viewer")["id"])["id"]

        def rolled_back():
            self.plex.scans = False
            jid = self.go_on(self.mover.enqueue(self.src, "viewer")["id"])["id"]
            self.put(f"TV-Shows/{SHOW}/other.mkv")
            return jid
        for how, state in ((refused, "refused"), (halted, "failed"), (rolled_back, "rolled_back")):
            with self.subTest(state):
                self.setUp()
                jid = how()
                self.assertEqual((self.of(jid)[0], self.of(jid)[3]), (state, self.src))
                shutil.rmtree(self.paths.to_disk(self.src))
                self.assertEqual(self.of(jid)[3], "", "it never lay in the other one")

    def fail_with(self, e):
        raise e

    def test_one_that_went_on_since_is_followed(self):
        """The first move was refused, or ended long ago: what lies at one of its ends now is another title's."""
        self.put(f"TV-Shows/{SHOW}/other.mkv")
        refused = self.mover.enqueue(self.src, "viewer")["id"]
        shutil.rmtree(self.paths.to_disk(self.dest))
        there = self.go_on(self.mover.enqueue(self.src, "another")["id"])["id"]
        self.put(f"tv-automated/{SHOW}/other.mkv")
        self.assertEqual([self.of(jid)[3] for jid in (refused, there)], [self.dest, self.dest])
        shutil.rmtree(self.paths.to_disk(self.src))
        self.go_on(self.mover.enqueue(self.dest, "another", to="automated")["id"])
        self.put(f"TV-Shows/{SHOW}/other.mkv")
        self.assertEqual([self.of(jid)[3] for jid in (refused, there)], [self.src, self.src])

    def test_one_that_could_not_be_put_back_lies_where_it_went(self):
        self.plex.scans = False
        real = self.mover._rollback
        self.mover._rollback = lambda job: self.put(f"tv-automated/{SHOW}/other.mkv") and real(job)
        jid = self.go_on(self.mover.enqueue(self.src, "viewer")["id"])["id"]
        self.assertEqual((self.of(jid)[0], self.of(jid)[3]), ("failed", self.dest))

    def test_while_it_runs(self):
        seen = []
        for step in ("_quiet", "_rename", "_verify", "_finish"):
            def look(job, real=getattr(self.mover, step)):
                seen.append(self.of(job["id"])[3])
                real(job)
                seen.append(self.of(job["id"])[3])
            setattr(self.mover, step, look)
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual(seen, [self.src] * 3 + [self.dest] * 5)

    def test_another_title_that_comes_where_it_goes_while_it_runs(self):
        """Nothing was renamed yet, so the other one is not it."""
        seen, real = [], self.mover._quiet

        def meanwhile(job):
            self.put(f"TV-Shows/{SHOW}/other.mkv")
            seen.append(self.of(job["id"])[3])
            real(job)
        self.mover._quiet = meanwhile
        self.assertEqual((self.move()["state"], seen), ("failed", [self.src]))


class Upscales(Base):
    """Every upscale stays in the manual folders."""
    def setUp(self):
        super().setUp()
        self.assertEqual(self.move()["state"], "moved")

    def test_a_folder_with_an_upscale_never_goes_into_an_automated_folder(self):
        for name in (f"{SHOW} - S01E03 HDR10 DV upscaled.mkv", f"{SHOW} - S01E03 SDR upscaled.revised.mkv",
                     "Example.Show.S01E03.2160p.AI.Upscaled.x265-GRP.mkv", "Example Show (2016) [2160p AI-Enhanced]-GRP.mkv"):
            p = self.put(f"TV-Shows/{SHOW}/Season 1/{name}")
            got = self.move(self.dest, to="automated")
            self.assertEqual(got["state"], "refused", name)
            self.assertIn(name, got["error"])
            os.remove(p)
        self.assertTrue(self.there(self.dest))
        self.assertClean()
        self.assertEqual(self.move(self.dest, to="automated")["state"], "moved")

    def test_not_even_when_visionary_asks(self):
        self.put(f"TV-Shows/{SHOW}/Season 1/{SHOW} - S01E03 HDR10 DV upscaled.mkv")
        jid = self.mover.enqueue(self.dest, "visionary", to="automated")["id"]
        self.assertEqual(self.mover.view(jid)["state"], "refused")

    def test_an_episode_about_upscaling_is_no_upscale(self):
        self.put(f"TV-Shows/{SHOW}/Season 1/{SHOW} - S01E03 - Upscaled (1080p BluRay x265 GRP).srt")
        self.assertEqual(self.move(self.dest, to="automated")["state"], "moved")

    def test_one_that_turns_up_while_the_journal_is_written_stops_the_move(self):
        real = self.mover._snapshot

        def late(job):
            real(job)
            self.put(f"TV-Shows/{SHOW}/Season 1/{SHOW} - S01E03 HDR10 DV upscaled.mkv")
        self.mover._snapshot = late
        got = self.move(self.dest, to="automated")
        self.assertEqual((got["state"], got["error"].startswith(SHOW)), ("failed", True), got)
        self.assertTrue(self.there(self.dest))
        self.assertClean()

    def test_an_upscale_in_an_automated_folder_may_leave_it(self):
        self.assertEqual(self.move(self.dest, to="automated")["state"], "moved")
        self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E03 HDR10 DV upscaled.mkv")
        self.assertEqual(self.move(self.src)["state"], "moved")


class SharedCheck(Base):
    """What Visionary has a hand in stays where it is, unless Visionary asks."""
    def waits(self, word, **kw):
        got = self.move(**kw)
        self.assertEqual((got["state"], word in (got["note"] or "")), ("queued", True), got)
        self.assertUntouched()
        return got["id"]

    def test_a_show_it_uploads_into_waits_until_that_is_done(self):
        self.page = uploading(SHOW)
        jid = self.waits("Visionary")
        self.page = uploading("Other Show (2001)")
        self.assertEqual(self.go_on(jid)["state"], "moved")

    def test_a_folder_changed_in_the_last_six_hours_waits_but_not_for_its_own_nfo(self):
        self.page = None
        p = self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E02.mkv")
        os.utime(p, (self.now - 3600, self.now - 3600))
        jid = self.waits("6 hours")
        self.now += 5 * 3600
        for name in ("tvshow.nfo", "@eaDir/thumb.jpg"):
            os.utime(self.put(f"tv-automated/{SHOW}/{name}"), (self.now, self.now))
        self.assertEqual(self.go_on(jid, ticks=1)["state"], "moved")

    def test_of_two_files_with_one_name_the_later_change_counts(self):
        for late in ("Season 1", "Season 2"):       # whichever the disk lists first
            self.setUp()
            self.page = None
            for season in ("Season 1", "Season 2"):
                at = self.now - 3600 if season == late else LONG_AGO
                os.utime(self.put(f"tv-automated/{SHOW}/{season}/notes.txt"), (at, at))
            self.waits("6 hours")

    def test_work_that_starts_while_the_journal_is_written_stops_the_rename(self):
        real, calls = self.mover._snapshot, []

        def late(job):
            real(job)
            calls.append(1)
            self.page = uploading(SHOW) if len(calls) == 1 else free()
        self.mover._snapshot = late
        jid = self.waits("Visionary")
        self.page = free()
        self.assertEqual(self.go_on(jid)["state"], "moved")

    def test_a_folder_its_records_are_keyed_on_goes_once_it_can_follow(self):
        self.page = free(keyed_folders=[self.src], renames={"error": "line 3"})
        jid = self.waits("line 3")
        fresh = self.put(f"tv-automated/{SHOW}/Season 1/{SHOW} - S01E02.mkv")
        os.utime(fresh, (self.now, self.now))
        self.page = free(keyed_folders=[self.src])
        self.assertEqual(self.go_on(jid)["state"], "moved")
        self.assertEqual(self.recorded, [(self.src, self.dest)])

    def test_visionarys_own_request_is_not_held_by_its_own_work(self):
        self.page = uploading(SHOW)
        self.asked = 0
        jid = self.mover.enqueue(self.src, "visionary")["id"]
        self.mover.tick()
        self.assertEqual((self.mover.view(jid)["state"], self.asked), ("moved", 0))

    def test_while_the_mac_is_away_its_last_answer_holds(self):
        self.page = uploading(SHOW)
        jid = self.waits("Visionary")
        self.page = None
        self.make().tick()
        self.assertEqual(self.mover.view(jid)["state"], "queued")
        self.assertUntouched()

    def test_never_answered_goes_ahead_and_says_so(self):
        self.page = None
        got = self.move()
        self.assertEqual(got["state"], "moved", got)
        self.assertIn("Visionary", got["note"])
        self.assertEqual(len(self.attention()), 1)

    def test_a_first_answer_that_comes_while_it_waits_takes_the_warning_back(self):
        self.page, real, calls = None, self.mover._snapshot, []

        def late(job):
            real(job)
            calls.append(1)
            self.watching = len(calls) == 1
        self.mover._snapshot = late
        jid = self.waits("watching")
        self.page, self.watching = free(), False
        self.assertEqual(self.go_on(jid)["state"], "moved")
        self.assertEqual((len(calls), self.attention()), (2, []))

    def test_a_mac_that_is_away_with_a_saved_answer_is_no_news(self):
        self.mover.visionary.refresh()
        self.page = None
        self.assertEqual((self.move()["state"], self.attention()), ("moved", []))

    def test_the_journal_says_what_visionary_answered(self):
        got = self.move()
        with open(os.path.join(self.journal, f"library-move-{got['id']}.json")) as f:
            self.assertEqual(json.load(f)["visionary"], {"on": True, "answered": True, "saved_at": self.now_at_ask()})

    def now_at_ask(self):
        return self.store.get("visionary.state")["at"]

    def test_a_mover_without_the_check_still_moves(self):
        self.mover.visionary = None
        self.assertEqual(self.move()["state"], "moved")


class Renames(Base):
    """A show's folder gets another name where it is, by the same steps."""
    TWICE = "Example Show (2016) (2016)"

    def setUp(self):
        super().setUp()
        os.rename(os.path.join(self.disk, "tv-automated", SHOW), os.path.join(self.disk, "TV-Shows", self.TWICE))
        for rk in ("12", "13"):
            it = self.plex.items[rk]
            it["files"] = [f.replace(f"/media/tv-automated/{SHOW}/", f"/media/tv/{self.TWICE}/") for f in it["files"]]
        self.sonarr.series["path"] = f"/tv1/{self.TWICE}"
        self.src, self.dest = f"{Q}/TV-Shows/{self.TWICE}", f"{Q}/TV-Shows/{SHOW}"

    def test_a_show_is_renamed_and_everything_follows(self):
        self.mover.hooks.process(self.src, "sweep")
        got = self.move(name=SHOW)
        self.assertEqual((got["state"], got["src"], got["dest"], got["error"]), ("moved", self.src, self.dest, None))
        self.assertTrue(self.there(self.dest) and not self.there(self.src))
        self.assertEqual(self.plex.items["12"]["files"][-1], f"/media/tv/{SHOW}/Season 1/{SHOW} - S01E01.mkv")
        self.assertEqual(self.sonarr.series["path"], f"/tv1/{SHOW}")
        rows = self.store.nfo_due(self.now + 1e9, 10)
        self.assertEqual((rows[0]["kind"], rows[0]["target"], rows[0]["body"]["dest"]), ("moved", self.src, self.dest))
        self.assertClean()
        self.assertEqual(self.attention(), [])

    def test_its_extras_follow(self):
        rel = "Season 1/Featurettes/Making It.mkv"
        self.put(f"TV-Shows/{self.TWICE}/{rel}")
        self.plex.items["11"]["extras"] = [{"rk": "50", "title": "Making It", "views": 1, "offset": 0,
                                            "file": f"/media/tv/{self.TWICE}/{rel}"}]
        self.assertEqual(self.move(name=SHOW)["state"], "moved")
        x = self.plex.items["11"]["extras"][0]
        self.assertEqual((x["file"], x["views"]), (f"/media/tv/{SHOW}/{rel}", 1))

    def test_one_that_plex_splits_gets_its_old_name_back(self):
        def split(plex, path):
            if path == f"/media/tv/{SHOW}" and "77" not in plex.items:
                f = plex.items["13"]["files"].pop()
                plex.add(77, "episode", "Two", [f], show="70", index=2, parent=1)
        self.plex.on_scan = split
        got = self.move(name=SHOW)
        self.assertEqual(got["state"], "rolled_back", got)
        self.assertUntouched()
        self.assertEqual(self.recorded, [])

    def test_an_upscale_in_it_does_not_matter(self):
        self.put(f"TV-Shows/{self.TWICE}/Season 1/{SHOW} - S01E03 HDR10 DV upscaled.mkv")
        self.assertEqual(self.move(name=SHOW)["state"], "moved")

    def test_a_name_that_is_no_folder_name_is_refused(self):
        for name in ("", " ", ".", "..", ".hidden", "a/b", "/etc", "a\0b", "a\nb", " Example Show", "Example Show ",
                     "x" * 256, self.TWICE):
            got = self.move(name=name)
            self.assertEqual(got["state"], "refused", repr(name))
            self.assertTrue(got["error"])
        self.assertUntouched()
        self.assertEqual(self.plex.calls, [])

    def test_a_name_in_use_is_refused_in_any_library_folder(self):
        for root in ("TV-Shows", "tv-automated"):
            p = self.put(f"{root}/{SHOW}/note.txt")
            got = self.move(name=SHOW)
            self.assertEqual((got["state"], "already" in got["error"]), ("refused", True), root)
            shutil.rmtree(os.path.dirname(p))
        self.assertUntouched()

    def test_only_a_show_is_renamed(self):
        self.put("Movies/Example Film (2001) (2001)/Example Film (2001).mkv")
        got = self.move(f"{Q}/Movies/Example Film (2001) (2001)", name=FILM)
        self.assertEqual((got["state"], "show" in got["error"]), ("refused", True))

    def test_a_show_in_an_automated_folder_is_renamed_there(self):
        self.assertEqual(self.move(to="automated")["state"], "moved")
        self.src = f"{Q}/tv-automated/{self.TWICE}"
        self.assertEqual(self.move(name=SHOW)["dest"], f"{Q}/tv-automated/{SHOW}")
        self.assertTrue(self.there(f"{Q}/tv-automated/{SHOW}"))

    def test_the_same_rename_asked_twice_is_one_and_another_name_is_another(self):
        self.watching = True
        first = self.mover.enqueue(self.src, "test", name=SHOW)
        self.assertEqual(self.mover.enqueue(self.src, "test", name=SHOW), first)
        self.assertNotEqual(self.mover.enqueue(self.src, "test", name="Example Show"), first)
        self.assertNotEqual(self.mover.enqueue(self.src, "test", to="automated"), first)


class Names(Base):
    """A film's file gets another name in its folder, by the same steps."""
    OLD, NEW = "Example.Film.2001.1080p.WEB-DL.x264-GRP", "Example Film (2001) [1080p WEB-DL x264 AAC 2.0]-GRP"
    CUT = "Example Film (2001) {edition-Fan Cut} [1080p WEB-DL x264 AAC 2.0]-GRP"

    def setUp(self):
        super().setUp()
        self.store.put("nfo.rename", True)
        self.src = f"{Q}/Movies/{FILM}"
        for n in (".mkv", ".en.srt", ".nfo", "-poster.jpg"):
            self.put(f"Movies/{FILM}/{self.OLD}{n}")
        self.put(f"Movies/{FILM}/movie.nfo")
        self.film = self.plex.add(30, "movie", "Example Film", [self.in_plex(self.OLD)], labels=["Keep"], views=1,
                                  subs={self.in_plex(self.OLD): [("eng", "srt", True)]})

    def in_plex(self, stem):
        return f"/media/movies/{FILM}/{stem}.mkv"

    def files(self):
        return sorted(os.listdir(os.path.join(self.disk, "Movies", FILM)))

    def ask(self, names=None, by="rename"):
        return self.mover.enqueue_names(self.src, names or {f"{self.OLD}.mkv": f"{self.NEW}.mkv"}, by)["id"]

    def rename(self, names=None, by="rename"):
        jid = self.ask(names, by)
        self.mover.tick()
        return self.mover.view(jid)

    def named(self, stem):
        return sorted([f"{stem}.mkv", f"{stem}.en.srt", f"{stem}.nfo", f"{stem}-poster.jpg", "movie.nfo"])

    def assertKept(self):
        self.assertEqual(self.files(), self.named(self.OLD))
        self.assertEqual(self.recorded, [])
        self.assertEqual(self.store.nfo_due(self.now + 1e9, 10), [])
        self.assertClean()

    def test_a_film_gets_its_name_and_what_is_named_after_it_follows(self):
        got = self.rename()
        self.assertEqual((got["state"], got["error"], got["note"]), ("moved", None, None))
        self.assertEqual(self.files(), self.named(self.NEW))
        self.assertEqual(self.plex.items["30"]["files"][-1], self.in_plex(self.NEW))
        self.assertEqual(sorted(self.recorded), sorted((f"{self.src}/{self.OLD}{n}", f"{self.src}/{self.NEW}{n}")
                                                       for n in (".mkv", ".en.srt", ".nfo", "-poster.jpg")))
        self.assertClean()
        self.assertEqual(self.attention(), [])

    def test_a_name_can_be_taken_back_after_a_whole_library_was_renamed(self):
        self.rename()
        for i in range(150):
            self.mover.enqueue_names(f"{Q}/Movies/Another Film ({i})", {"a.mkv": "b.mkv"}, "the owner")
        Renamer(self.store, self.mover.paths, self.mover).undo(self.src)
        self.mover.tick()
        self.assertEqual(self.files(), self.named(self.OLD))

    def test_only_its_folder_is_scanned(self):
        self.rename()
        self.assertEqual({c[1] for c in self.plex.calls if c[0] == "scan"}, {f"/media/movies/{FILM}"})
        self.assertEqual(self.sonarr.calls, [])

    def test_its_entry_changes_in_the_name_alone_and_before_the_rows_that_wait(self):
        self.mover.hooks.process(f"{self.src}/{self.OLD}.mkv", "sweep")
        self.rename()
        rows = self.store.nfo_due(self.now + 1e9, 10)
        self.assertEqual([(r["kind"], r["target"]) for r in rows], [("moved", self.src), ("process", self.src)])
        self.assertEqual({k: rows[0]["body"].get(k) for k in ("src", "dest", "is_dir", "named")},
                         {"src": f"{self.src}/{self.OLD}.mkv", "dest": f"{self.src}/{self.NEW}.mkv", "is_dir": False,
                          "named": True})

    def test_a_name_that_is_there_already_is_never_taken(self):
        self.put(f"Movies/{FILM}/{self.NEW}.en.srt", b"another")
        got = self.rename()
        self.assertEqual(got["state"], "refused")
        self.assertIn("is already there", got["error"])
        self.assertIn(f"{self.OLD}.mkv", self.files())
        self.assertEqual(self.recorded, [])
        self.assertEqual(self.attention(), [])

    def test_a_folder_with_a_two_track_idx_keeps_its_names(self):
        self.put(f"Movies/{FILM}/{self.OLD}.idx", b"id: en, index: 0\nid: fr, index: 1\n")
        self.assertEqual(self.rename()["state"], "refused")

    def test_what_cannot_be_a_name_for_the_file_is_refused(self):
        for new in ("a/b.mkv", ".hidden.mkv", "Example Film (2001).mp4", "", "x" * 252 + ".mkv", f"{self.OLD}.mkv"):
            self.assertEqual(self.rename({f"{self.OLD}.mkv": new})["state"], "refused", new)
        self.assertEqual(self.rename({"not there.mkv": "x.mkv"})["state"], "refused")
        self.assertKept()

    def test_only_a_films_own_folder(self):
        for folder in (f"{Q}/tv-automated/{SHOW}", f"{Q}/Movies", f"{Q}/Elsewhere"):
            jid = self.mover.enqueue_names(folder, {"a.mkv": "b.mkv"}, "rename")["id"]
            self.assertEqual(self.mover.view(jid)["state"], "refused", folder)

    def test_what_was_lost_puts_every_name_back_and_stops_the_rest(self):
        def lose(plex, path):
            self.film["labels"] = [] if f"{self.NEW}.mkv" in self.files() else ["Keep"]
        self.plex.on_scan = lose
        got = self.rename()
        self.assertEqual(got["state"], "rolled_back", got)
        self.assertIn("labels", got["error"])
        self.assertKept()
        self.assertIn("labels", self.store.get("nfo.rename.halted")["reason"])
        self.assertEqual([a["key"] for a in self.attention()], ["nfo-rename-halted"])

    def test_one_that_waits_is_dropped_when_renaming_is_switched_off(self):
        self.watching = True
        jid = self.ask()
        self.store.put("nfo.rename", False)
        self.watching = False
        self.assertEqual(self.go_on(jid)["state"], "refused")
        self.assertKept()

    def test_after_a_stop_only_the_owners_own_go_on(self):
        self.store.put("nfo.rename.halted", {"reason": "one went wrong", "at": 1})
        self.assertEqual(self.rename()["state"], "refused")
        self.assertKept()
        self.assertEqual(self.rename(by="owner")["state"], "moved")

    def test_a_version_that_becomes_an_edition_leaves_its_item_for_one_of_its_own(self):
        self.put(f"Movies/{FILM}/Other.mkv")
        self.film["files"].append(self.in_plex("Other"))
        self.plex.look()
        got = self.rename({f"{self.OLD}.mkv": f"{self.CUT}.mkv"})
        self.assertEqual(got["state"], "moved", got)
        cut = next(i for i in self.plex.items.values() if i["edition"] == "Fan Cut")
        self.assertEqual((cut["files"], cut["guid"]), ([self.in_plex(self.CUT)], self.film["guid"]))
        self.assertIn(self.in_plex("Other"), self.plex.items["30"]["files"])

    def test_a_film_whose_only_file_becomes_an_edition(self):
        self.film.update(labels=[], views=0)
        got = self.rename({f"{self.OLD}.mkv": f"{self.CUT}.mkv"})
        self.assertEqual(got["state"], "moved", got)

    def test_an_edition_that_lands_in_another_film_is_undone(self):
        self.put(f"Movies/{FILM}/Other.mkv")
        self.film["files"].append(self.in_plex("Other"))
        self.plex.look()

        def other(plex, path):
            for i in plex.items.values():
                if i["edition"] == "Fan Cut":
                    i["guid"] = "plex://movie/another"
        self.plex.on_scan = other
        self.assertEqual(self.rename({f"{self.OLD}.mkv": f"{self.CUT}.mkv"})["state"], "rolled_back")
        self.assertIn(f"{self.OLD}.mkv", self.files())

    def test_an_edition_the_film_has_already_is_not_made_again(self):
        self.put(f"Movies/{FILM}/Other {{edition-Fan Cut}}.mkv")
        self.plex.add(31, "movie", "Example Film", [self.in_plex("Other {edition-Fan Cut}")], edition="Fan Cut",
                      guid=self.film["guid"])
        got = self.rename({f"{self.OLD}.mkv": f"{self.CUT}.mkv"})
        self.assertEqual((got["state"], self.store.get("nfo.rename.halted")), ("refused", None), got)
        self.assertIn(f"{self.OLD}.mkv", self.files())

    def test_a_restart_between_two_names_finishes_them(self):
        real, n = os.rename, []

        def stop(a, b):
            if len(n) == 2:
                raise KeyboardInterrupt
            n.append(a)
            real(a, b)
        jid = self.ask()
        with unittest.mock.patch("os.rename", stop), self.assertRaises(KeyboardInterrupt):
            self.mover.tick()
        self.assertEqual(len(set(self.files()) & set(self.named(self.NEW))), 3)      # movie.nfo and two of the four
        self.make()
        self.assertEqual(self.go_on(jid)["state"], "moved")
        self.assertEqual(self.files(), self.named(self.NEW))
        self.assertEqual(len(self.recorded), 4)

    def test_a_file_that_cannot_be_renamed_puts_the_others_back(self):
        real = os.rename

        def no(a, b):
            if a.endswith("-poster.jpg"):
                raise PermissionError(13, "Permission denied")
            real(a, b)
        with unittest.mock.patch("os.rename", no):
            got = self.rename()
        self.assertEqual(got["state"], "rolled_back", got)
        self.assertIn("Permission denied", self.store.get("nfo.rename.halted")["reason"])
        self.assertKept()

    def test_names_that_cannot_be_put_back_at_once_are_tried_again(self):
        real, calls = os.rename, []

        def no(a, b):
            if "library-move" not in a:             # its own journal
                calls.append(a)
                if len(calls) > 1:
                    raise OSError(30, "Read-only file system")
            real(a, b)
        with unittest.mock.patch("os.rename", no):
            got = self.rename()
        self.assertEqual((got["state"], len(calls)), ("running", 3), got)
        self.assertEqual(self.go_on(got["id"])["state"], "rolled_back")
        self.assertKept()

    def test_a_subtitle_that_comes_meanwhile_is_waited_for(self):
        jid, real = self.ask(), self.mover._rename

        def late(job):
            self.put(f"Movies/{FILM}/{self.OLD}.fr.srt")
            self.mover._rename = real
            real(job)
        self.mover._rename = late
        self.mover.tick()
        self.assertEqual(self.mover.view(jid)["state"], "queued")
        self.assertEqual(self.go_on(jid)["state"], "moved")
        self.assertIn(f"{self.NEW}.fr.srt", self.files())

    def test_it_waits_for_a_stream_and_for_visionary(self):
        self.watching = True
        jid = self.ask()
        self.mover.tick()
        self.assertEqual(self.mover.view(jid)["note"], "someone is watching on Plex")
        self.watching, self.page = False, free(movies={"selected": {"items": [{"name": f"{self.OLD}.mkv"}]}})
        self.mover.tick()
        self.assertIn("in work", self.mover.view(jid)["note"])
        self.page = free()
        self.assertEqual(self.go_on(jid)["state"], "moved")

    def test_the_same_question_twice_is_one(self):
        self.watching = True
        self.assertEqual(self.ask(), self.ask())
        self.assertNotEqual(self.ask(), self.ask({f"{self.OLD}.mkv": "Another.mkv"}))


class Recorded(Base):
    """Every change that stays gets one line in the permanent record."""
    def test_a_move_that_stays_is_recorded_before_it_is_reported(self):
        self.mover._finish = lambda job: self.assertEqual(self.recorded, [(self.src, self.dest)]) or \
            LibraryMove._finish(self.mover, job)
        self.assertEqual(self.move()["state"], "moved")
        self.assertEqual(self.recorded, [(self.src, self.dest)])

    def test_one_that_is_undone_is_not(self):
        self.plex.scans = False
        self.assertEqual(self.move()["state"], "rolled_back")
        self.assertEqual(self.recorded, [])

    def test_a_record_that_cannot_be_written_is_tried_again(self):
        real, fails = self.mover.record, [1, 1]

        def record(old, new, kind):
            if fails:
                fails.pop()
                raise OSError("no space")
            real(old, new, kind)
        self.mover.record = record
        jid = self.mover.enqueue(self.src, "test")["id"]
        self.mover.tick()
        self.assertEqual((self.mover.view(jid)["state"], self.mover.view(jid)["step"]), ("running", "record"))
        self.assertEqual(self.go_on(jid)["state"], "moved")
        self.assertEqual(self.recorded, [(self.src, self.dest)])

    def test_one_that_never_can_be_written_is_reported_and_the_move_still_ends(self):
        def record(old, new, kind):
            raise OSError("not the record")
        self.mover.record = record
        jid = self.mover.enqueue(self.src, "test")["id"]
        for _ in range(40):
            self.mover.tick()
            self.now += 60
        self.assertEqual(self.mover.view(jid)["state"], "moved")
        self.assertEqual(self.sonarr.series["path"], f"/tv1/{SHOW}")
        self.assertClean()
        self.assertIn("not the record", self.attention()[0]["detail"])


class Routes(Base):
    def test_the_call_answers_202_and_the_move_can_be_followed(self):
        from automatic.api import make_handler
        api = types.SimpleNamespace(token="t", library_move=self.mover, log=lambda m: None)
        sent = []
        h = make_handler(api).__new__(make_handler(api))
        h.headers = {"Authorization": "Bearer t"}
        h._json = lambda status, obj: sent.append((status, obj))
        h._body = lambda: {"path": self.src, "by": "a pipeline"}
        h.path = "/v1/library/move"
        h._route("POST")
        jid = sent[-1][1]["id"]
        self.assertEqual(sent[-1], (202, {"id": jid}))
        h.path = f"/v1/library/move/{jid}"
        h._route("GET")
        self.assertEqual(set(sent[-1][1]), {"id", "state", "step", "src", "dest", "note", "error"})
        self.assertEqual((sent[-1][0], sent[-1][1]["state"]), (200, "queued"))
        h.path = "/v1/library/move/999"
        h._route("GET")
        self.assertEqual(sent[-1][0], 404)
        h._body = lambda: {"by": "a pipeline"}
        h.path = "/v1/library/move"
        h._route("POST")
        self.assertEqual(sent[-1][0], 400)
        h._body = lambda: {"path": self.src, "to": "elsewhere"}
        h._route("POST")
        self.assertEqual(sent[-1][0], 400)
        asked = []
        api.library_move = types.SimpleNamespace(enqueue=lambda *a, **kw: asked.append((a, kw)) or {"id": 1})
        for body in ({"path": self.src, "name": SHOW}, {"path": self.src, "by": "x"}):
            h._body = lambda b=body: b
            h._route("POST")
        self.assertEqual(asked, [((self.src, ""), {"to": "library", "name": SHOW}),
                                 ((self.src, "x"), {"to": "library", "name": None})])
        api.library_move = None
        h._route("POST")
        self.assertEqual(sent[-1][0], 404)


if __name__ == "__main__":
    unittest.main()
