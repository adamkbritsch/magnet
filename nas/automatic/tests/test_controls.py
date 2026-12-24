import contextlib
import datetime as dt
import io
import os
import socket
import sqlite3
import struct
import tempfile
import threading
import time
import unittest

from automatic.api import API, Server, make_handler
from automatic.scout import Scout
from automatic.store import Store
from fakes import info_hash, make_torrent
from test_gate import CLEAN, GB, Harness

CLIENT = "Seedbox qBittorrent (via Magnet)"
T0 = 1_800_000_000.0


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat().replace("+00:00", "Z")


class Controls(Harness):
    def setUp(self):
        super().setUp()
        self.now = [T0]
        self.scout = Scout(self.gate, self.sonarr, self.store, log=lambda m: None, clock=lambda: self.now[0])
        self.api = API(self.gate, self.sonarr, self.store, "tok", ("/downloads/", "/seedbox/downloads/"),
                       log=lambda m: None, scout=self.scout)
        self.sn.series[9] = {"id": 9, "title": "Show", "tvdbId": 99, "qualityProfileId": 8, "monitored": True,
                             "status": "continuing", "path": "/tv/Show"}

    def grab(self, ep, h, score=500, at=None, formats=()):
        self.sn.history.append({"episodeId": ep, "seriesId": 9, "date": iso(at or time.time()),
                                "customFormatScore": score, "downloadId": h.upper(), "sourceTitle": "x",
                                "customFormats": [{"name": "Magnet: " + f} for f in formats],
                                "data": {"downloadClientName": CLIENT}})
        self.api._grabs = (0.0, {})

    # -- pause -----------------------------------------------------------------------
    def test_paused_nothing_new_starts_and_it_starts_on_resume(self):
        self.api.set_paused(True)
        self.login()
        self.add([CLEAN])
        h = info_hash(CLEAN)
        self.gate.poll()
        self.assertEqual(self.store.decision(h)["verdict"], "paused")
        self.assertEqual(self.qb.torrents[h]["state"], "stoppedDL", "judged, and left stopped")
        self.gate.poll()
        self.assertEqual(self.store.decision(h)["verdict"], "paused")
        self.api.set_paused(False)
        self.gate.poll()
        self.assertEqual(self.store.decision(h)["verdict"], "approved")
        self.assertEqual(self.qb.torrents[h]["state"], "downloading")

    def test_paused_a_bad_release_is_still_refused(self):
        self.api.set_paused(True)
        self.login()
        bad = make_torrent("Show.S01E05", [("Show.S01E05.exe", 3 * GB)])
        self.add([bad])
        self.gate.poll()
        self.assertEqual(self.store.decision(info_hash(bad))["verdict"], "rejected")

    def test_paused_the_scout_and_the_copy_stand_still(self):
        self.api.set_paused(True)
        self.sn.calendar = [{"id": 5, "seriesId": 9, "airDateUtc": iso(T0 - 3600), "monitored": True,
                             "hasFile": False}]
        self.scout.run_once()
        self.assertEqual(self.sn.searches(), [])
        self.login()
        self.add([CLEAN])
        h = info_hash(CLEAN)
        self.store.decide(h, "approved", "x")
        self.qb.torrents[h].update(progress=1.0, state="stoppedUP", amount_left=0)
        self.grab(5, h)
        self.gate.poll()
        self.api.auto_transfer()
        self.assertEqual([c for c in self.sn.commands if c.get("name") == "DownloadedEpisodesScan"], [])
        self.assertTrue(self.api.overview()["paused"])

    def test_pausing_is_recorded_once(self):
        self.api.set_paused(True)
        self.api.set_paused(True)
        self.api.set_paused(False)
        kinds = [e["kind"] for e in self.store.events(10)]
        self.assertEqual(kinds, ["resumed", "paused"])

    # -- search now ---------------------------------------------------------------------
    def test_search_now_with_no_copy_takes_the_best_release(self):
        self.sn.releases[5] = [{"guid": "a", "indexerId": 1, "approved": True, "customFormatScore": 500, "title": "A"},
                               {"guid": "b", "indexerId": 1, "approved": True, "customFormatScore": 1500, "title": "B"}]
        out = self.api.search_now(5)
        self.assertEqual(out["taken"], "B")
        self.assertEqual(self.sn.taken, [{"guid": "b", "indexerId": 1}])

    def test_search_now_with_a_copy_takes_only_better(self):
        self.store.decide("c" * 40, "approved", "x")
        self.grab(5, "c" * 40, score=1500)
        self.sn.releases[5] = [{"guid": "same", "indexerId": 1, "approved": True, "customFormatScore": 1550}]
        out = self.api.search_now(5)
        self.assertIsNone(out["taken"])
        self.assertIn("better", out["message"])

    def test_search_now_is_refused_while_paused(self):
        self.api.set_paused(True)
        with self.assertRaisesRegex(ValueError, "paused"):
            self.api.search_now(5)

    # -- quality levels -----------------------------------------------------------------
    def test_4k_level_makes_a_profile_that_takes_only_2160p(self):
        show = self.api.set_quality(9, "4k")
        made = next(p for p in self.sn.profiles if p["name"] == "Magnet 4K")
        self.assertEqual(self.sn.series[9]["qualityProfileId"], made["id"])
        self.assertFalse(next(i for i in made["items"] if i["name"] == "HD 720p")["allowed"])
        self.assertEqual(next(f for f in made["formatItems"] if f["name"] == "Magnet: 1080p")["score"], -100000)
        self.assertEqual(show["quality"], "4k")
        self.assertTrue(show["magnetProfile"])

    def test_dv_level_sets_a_minimum_score_and_a_level_is_made_once(self):
        self.api.set_quality(9, "dv")
        self.api.set_quality(9, "first")
        self.api.set_quality(9, "dv")
        made = [p for p in self.sn.profiles if p["name"] == "Magnet Dolby Vision"]
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0]["minFormatScore"], 8000)
        self.assertEqual(self.sn.series[9]["qualityProfileId"], made[0]["id"])

    def test_an_unknown_level_is_refused(self):
        with self.assertRaises(ValueError):
            self.api.set_quality(9, "8k")

    # -- activity -----------------------------------------------------------------------
    def test_activity_names_the_episode_and_spots_an_upgrade(self):
        self.sn.episodes[5] = {"seriesId": 9, "seasonNumber": 1, "episodeNumber": 5, "title": "Firewall"}
        a, b = "a" * 40, "b" * 40
        self.grab(5, a, formats=["1080p"])
        self.grab(5, b, score=13800, formats=["2160p", "DV Boost"])
        self.store.event("transferred", a, "Show.S01E05.1080p: on the NAS")
        self.store.event("transferred", b, "Show.S01E05.2160p.DV: on the NAS")
        out = self.api.activity()
        first, second = out["events"][1], out["events"][0]
        self.assertEqual((second["series"], second["season"], second["episode"], second["episodeTitle"]),
                         ("Show", 1, 5, "Firewall"))
        self.assertFalse(first["upgrade"])
        self.assertTrue(second["upgrade"], "the second arrival of an episode is an upgrade")
        self.assertEqual(second["formats"], ["2160p", "DV Boost"])
        self.assertEqual(second["detail"], "on the NAS")

    def test_a_line_about_a_title_names_its_folder(self):
        self.store.event("move", "", "Quiet Bay (2015): library move moved", folder="/queue/Disk1/Movies/Quiet Bay (2015)")
        self.store.event("paused", "", "paused")
        self.assertEqual([None, "/queue/Disk1/Movies/Quiet Bay (2015)"], [e["folder"] for e in self.api.activity()["events"][:2]])

    def test_a_database_from_before_gets_the_folder_and_keeps_its_lines(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "old.db")
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL, hash TEXT NOT NULL DEFAULT '', message TEXT NOT NULL)")
            db.execute("INSERT INTO events (at, kind, message) VALUES (1, 'move', 'an old line')")
        self.assertEqual([("an old line", "")], [(e["message"], e["folder"]) for e in Store(path).events()])

    def test_activity_since_returns_only_newer(self):
        self.store.event("follow", "", "following Show (new episodes only)")
        latest = self.api.activity()["latest"]
        self.store.event("paused", "", "Automatic paused")
        newer = self.api.activity(since=latest)["events"]
        self.assertEqual([e["kind"] for e in newer], ["paused"])

    def test_a_settled_event_is_tied_to_its_episode(self):
        self.sn.episodes[5] = {"seriesId": 9, "seasonNumber": 1, "episodeNumber": 5, "title": "Firewall"}
        self.grab(6, "d" * 40)                  # any grab, so Sonarr is consulted
        self.store.event("settled", "", "episode 5: kept X (score 500); no longer looking for better")
        e = self.api.activity()["events"][0]
        self.assertEqual((e["seriesId"], e["episode"]), (9, 5))

    def test_attention_lists_a_missing_seedbox_sign_in(self):
        self.api.qbit = type("Q", (), {"configured": False, "blocked": False, "last_error": ""})()
        self.assertEqual([a["key"] for a in self.api.attention()], ["seedbox-login"])

    # -- a show -------------------------------------------------------------------------
    def test_a_show_lists_its_seasons_with_what_the_library_holds(self):
        self.sn.episodes.update({
            5: {"seriesId": 9, "seasonNumber": 1, "episodeNumber": 5, "title": "Firewall", "episodeFileId": 55,
                "airDateUtc": iso(T0)},
            6: {"seriesId": 9, "seasonNumber": 1, "episodeNumber": 6, "title": "Deadlock"},
            1: {"seriesId": 9, "seasonNumber": 2, "episodeNumber": 1, "title": "Next"},
            0: {"seriesId": 9, "seasonNumber": 0, "episodeNumber": 1, "title": "Special"}})
        self.sn.has_file.add(5)
        self.sn.files[55] = {"seriesId": 9, "quality": {"quality": {"name": "WEBDL-2160p"}}, "customFormatScore": 15025,
                             "customFormats": [{"name": "Magnet: DV Boost"}, {"name": "Magnet: 2160p"}],
                             "size": 4 * GB, "relativePath": "Season 01/x.mkv"}
        out = self.api.show(9)
        self.assertEqual([s["season"] for s in out["seasons"]], [2, 1, 0], "newest first, specials last")
        ep5 = next(e for e in out["seasons"][1]["episodes"] if e["episode"] == 5)
        self.assertEqual(ep5["file"]["quality"], "WEBDL-2160p")
        self.assertEqual(ep5["file"]["formats"], ["2160p", "DV Boost"])
        self.assertFalse(next(e for e in out["seasons"][1]["episodes"] if e["episode"] == 6)["hasFile"])
        self.assertEqual(out["show"]["quality"], "first")
        self.assertEqual([l["id"] for l in out["levels"]], ["first", "4k", "dv"])
        self.assertEqual(out["profile"], "Magnet")


class FakeSorter:
    """Files' view of the TV folders: /queue/Disk2/TV-Shows is Sonarr's /tv."""
    def relay_folder(self, path):
        return "/queue/Disk2/TV-Shows" + path[len("/tv"):] if path and path.startswith("/tv") else None

    def sonarr_folder(self, relay):
        base = "/queue/Disk2/TV-Shows"
        return "/tv" + relay[len(base):] if relay.startswith(base + "/") else None

    def automatic_category(self):
        return "tv-sonarr"

    def view(self):
        return {"categories": [{"name": "TV", "kind": "tv", "folders": ["/queue/Disk2/TV-Shows"], "remove_after": True},
                               {"name": "Audiobooks", "kind": "custom", "folders": []},
                               {"name": "tv-automated", "label": "TV - Visiting", "kind": "tv", "automated": True,
                                "folders": ["/queue/Disk2/tv-automated"], "remove_after": True}],
                "free": {"/queue/Disk2": 9}, "floor": 1,
                "torrents": {"a" * 40: {"status": "copying", "name": "x", "category": "TV"}}}


class Library(Controls):
    def setUp(self):
        super().setUp()
        self.api.sorter = FakeSorter()
        self.sn.roots = [{"path": "/tv", "freeSpace": 5, "unmappedFolders": [
            {"name": "Other (2019)", "path": "/tv/Other (2019)"}]}]
        self.sn.lookups["tvdb:77"] = [{"title": "Other", "year": 2019, "tvdbId": 77, "images": []}]

    def test_the_library_names_each_shows_folder_as_files_sees_it(self):
        out = self.api.library()
        self.assertEqual(out["categories"][0]["folders"], ["/queue/Disk2/TV-Shows"])
        self.assertEqual(out["automatic"], "tv-sonarr")
        show = out["shows"][0]
        self.assertEqual((show["title"], show["folder"], show["following"]), ("Show", "/queue/Disk2/TV-Shows/Show", True))
        self.assertEqual(out["torrents"]["a" * 40]["status"], "copying")

    def test_the_library_says_which_categories_are_automated(self):
        cats = {c["name"]: c for c in self.api.library()["categories"]}
        self.assertEqual((cats["TV"]["automated"], cats["tv-automated"]["automated"]), (False, True))

    def test_the_library_passes_on_what_a_category_is_called(self):
        cats = {c["name"]: c for c in self.api.library()["categories"]}
        self.assertEqual(cats["tv-automated"]["label"], "TV - Visiting")
        self.assertNotIn("label", cats["Audiobooks"])

    def test_an_ended_show_is_not_followed_just_as_the_following_tab_says(self):
        next(iter(self.sn.series.values()))["status"] = "ended"
        show = self.api.library()["shows"][0]
        self.assertEqual((show["following"], show["ended"]), (False, True))
        self.assertNotIn(show["title"], [s["title"] for s in self.api.overview()["following"]])

    def test_a_frozen_sonarr_keeps_the_last_shows(self):
        self.api.library()
        self.sn.alive = False
        self.api._library_shows = (0.0, self.api._library_shows[1])
        out = self.api.library()
        self.assertTrue(out["sonarr_error"])
        self.assertEqual([s["title"] for s in out["shows"]], ["Show"])

    def test_following_from_a_folder_uses_that_folder(self):
        added = self.api.follow(77, "/queue/Disk2/TV-Shows/Other (2019) copy")
        self.assertEqual(added["path"], "/tv/Other (2019) copy", "the folder right-clicked, not a name match")

    def test_following_without_a_folder_still_finds_one_by_name(self):
        added = self.api.follow(77)
        self.assertEqual(added["path"], "/tv/Other (2019)")

    def test_a_new_show_never_starts_in_an_automated_folder(self):
        self.sn.roots = [{"path": "/tv-automated", "freeSpace": 9, "unmappedFolders": []},
                         {"path": "/tv", "freeSpace": 5, "unmappedFolders": []}]
        self.assertEqual(self.api.follow(77)["path"], "/tv/Other")

    def test_one_that_is_in_an_automated_folder_already_is_followed_there(self):
        self.sn.roots.append({"path": "/tv-automated", "freeSpace": 9, "unmappedFolders": [
            {"name": "Third Show (2020)", "path": "/tv-automated/Third Show (2020)"}]})
        self.sn.lookups["tvdb:78"] = [{"title": "Third Show", "year": 2020, "tvdbId": 78, "images": []}]
        self.assertEqual(self.api.follow(78)["path"], "/tv-automated/Third Show (2020)")

    def test_a_folder_outside_the_tv_library_is_refused(self):
        with self.assertRaises(ValueError):
            self.api.follow(77, "/queue/Disk2/Movies/Other")


class HangingUp(unittest.TestCase):
    """The Mac app goes away in the middle: that is nothing to look into, so it is one line and no traceback."""
    def setUp(self):
        self.lines, self.ended = [], threading.Event()
        self.server = Server(("127.0.0.1", 0), make_handler(None), self.lines.append)
        end = self.server.shutdown_request
        self.server.shutdown_request = lambda request: (end(request), self.ended.set())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_one_that_hangs_up_is_one_line(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            s = socket.create_connection(self.server.server_address)
            s.sendall(b"GET /v1/")
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))      # a reset, not a goodbye
            s.close()
            self.assertTrue(self.ended.wait(5))
        self.assertEqual((["api: an app hung up in the middle"], ""), (self.lines, err.getvalue()))

    def test_any_other_trouble_keeps_its_traceback(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                raise RuntimeError("made up")
            except RuntimeError:
                self.server.handle_error(None, ("127.0.0.1", 1))
        self.assertEqual([], self.lines)
        self.assertIn("RuntimeError: made up", err.getvalue())
