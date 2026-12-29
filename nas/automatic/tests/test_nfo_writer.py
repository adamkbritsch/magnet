"""The single .nfo writer: one thread, per folder, never blocking on Plex (made-up titles only)."""
import copy
import dataclasses
import datetime as dt
import json
import os
import re
import shutil
import socket
import tempfile
import time
import unittest
from unittest import mock

from automatic.nfo import check, levers, queue, search
from automatic.nfo.check import FULL_KEY, META_FILES_PREFIX
from automatic.nfo.doc import Keep, read_doc, render
from automatic.nfo.match import RULES
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.magnets import public_magnet
from automatic.nfo.plexinfo import PlexStreams
from automatic.nfo.search import SCAN_IDLE_KEY
from automatic.nfo.service import NfoContext
from automatic.nfo.step1 import describe
from automatic.nfo.types import Check
from automatic.nfo.watch import NfoHooks, Sweep
from automatic.nfo.writer import READY_WAITS_MIN, NfoWriter
from automatic.store import Store
from test_nfo_runners import FakeChecker, FakeRelay

H1 = "1" * 40
H2 = "2" * 40
H3, H4 = "3" * 40, "4" * 40
MOVIES, TV = "/queue/Disk2/Movies", "/queue/Disk2/TV-Shows"
QB_NAME = "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.TrueHD.Atmos-GRP"
UHD_FILE = "Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv"
HD_FILE = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"


def streams(res="1080", codec="h264", profile="high", title="1080p (H.264)", dovi=False, audio="dca", ch=6,
            width=1920, bitrate=13000, ready=True, plex_title="Quiet Bay", year=2015, fps="23.976",
            scan="progressive", folders=(), guids=("imdb://tt0000001",), language=""):
    return PlexStreams(rating_key="7", title=plex_title, year=year, edition="", guids=tuple(guids),
                       width=width, video_resolution=res, video_codec=codec, video_profile=profile, bitrate=bitrate,
                       audio_codec=audio, audio_channels=ch, dovi=dovi, display_title=title, color_trc="",
                       ready=ready, frame_rate=fps, scan_type=scan, folders=tuple(folders), audio_language=language)


UHD = streams(res="4k", codec="hevc", profile="main 10", title="4K DoVi/HDR10 (HEVC Main 10)", dovi=True,
              audio="truehd", ch=8, width=3840, bitrate=70000)


def _base_name(path):
    return path.rsplit("/", 1)[-1]


class FakeLibrary:
    """PlexLibrary's find(): a file name -> streams, None (not listed yet) or an exception."""

    def __init__(self, answers=None):
        self.answers, self.calls, self.absent = dict(answers or {}), [], set()

    def known_absent(self, relay_file, kind):
        return os.path.basename(relay_file) in self.absent

    def listed(self, relay_file, kind):
        name = os.path.basename(relay_file)
        return name not in self.absent and self.answers.get(name) is not None

    def at_hand(self, relay_file, kind):
        return False

    def find(self, relay_file, kind):
        self.calls.append(relay_file)
        a = self.answers.get(os.path.basename(relay_file))
        if isinstance(a, Exception):
            raise a
        return a


class FakeQB:
    def __init__(self, torrents=None):
        self.torrents = torrents or {}

    def get_json(self, path, params=None):
        assert path == "/api/v2/torrents/info"
        t = self.torrents.get((params or {}).get("hashes"))
        return [t] if t else []


class WriterFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.disk = os.path.join(self.tmp, "Disk2")
        os.makedirs(os.path.join(self.disk, "Movies"))
        os.makedirs(os.path.join(self.disk, "TV-Shows"))
        self.paths = Paths({"/queue/Disk2": self.disk}, {}, None)
        self.lib = FakeLibrary()
        self.qb = FakeQB({H1: {"hash": H1, "name": QB_NAME, "magnet_uri": f"magnet:?xt=urn:btih:{H1}&dn=x",
                               "size": 61203004000}})
        self.now = 1_800_000_000.0
        self.events = []
        self.w = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), self.lib, self.qb, self.events.append,
                           clock=lambda: self.now, paths=self.paths)

    # -- helpers ---------------------------------------------------------------------------
    def put(self, relay, data=b"x" * 10):
        p = self.paths.to_host(relay)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return relay

    def arrive(self, relay, infohash="", magnet="", release="", data=b"x" * 10):
        self.put(relay, data)
        st = os.stat(self.paths.to_host(relay))
        target = Roots([MOVIES], [TV]).target(relay)[0]
        self.store.nfo_enqueue(*queue.arrival(target, relay, infohash, magnet, release, "sorter",
                                              size=st.st_size, mtime=int(st.st_mtime)))
        return target

    def bytes_of(self, target):
        with open(self.nfo(target), "rb") as f:
            return f.read()

    def nfo(self, target, name="movie.nfo"):
        return os.path.join(self.paths.to_host(target), name)

    def rows(self):
        return {r["id"]: r for r in self.store._rows("SELECT * FROM nfo_queue")}


class Writer(WriterFixture):
    # -- tests -----------------------------------------------------------------------------
    def test_a_keep_is_put_in_changed_and_taken_out(self):
        ep = f"{TV}/Example Show (2016)/Season 01/Example Show - S01E01 - One [1080p BluRay x264]-GRP.mkv"
        t = f"{TV}/Example Show (2016)"
        self.lib.answers[_base_name(ep)] = streams(plex_title="One")
        self.arrive(ep)
        self.w.tick()
        nfo = os.path.join(self.paths.to_host(t), "tvshow.nfo")
        self.assertEqual(read_doc(nfo).keeps, [])
        hard = Keep("hard to get back", "2027-01-01", "", "magnet")
        steps = [(queue.keep(t, hard, "1"), [hard]),
                 (queue.keep(t, Keep("watching", "2027-04-20", "2027-08-20", "magnet"), "2"),
                  [hard, Keep("watching", "2027-04-20", "2027-08-20", "magnet")]),
                 (queue.keep(t, Keep("watching", "2027-04-20", "2027-10-01", "magnet"), "3"),
                  [hard, Keep("watching", "2027-04-20", "2027-10-01", "magnet")]),
                 (queue.unkeep(t, "watching", "4"), [hard]),
                 (queue.unkeep(t, "watching", "5"), [hard])]
        for row, want in steps:
            self.assertTrue(self.store.nfo_enqueue(*row))
            self.w.tick()
            self.assertEqual(read_doc(nfo).keeps, want)
        before = os.stat(nfo).st_mtime_ns
        self.store.nfo_enqueue(*queue.keep(t, hard, "6"))
        self.w.tick()
        self.assertEqual(os.stat(nfo).st_mtime_ns, before, "nothing changed, nothing written")

    def old_folder(self, relay, plex_title):
        """A title whose folder last changed long ago, with its first .nfo asked for: (target, folder)."""
        self.lib.answers[_base_name(relay)] = streams(plex_title=plex_title)
        target = self.arrive(relay)
        folder = self.paths.to_host(target)
        os.utime(folder, (1_700_000_000, 1_700_000_000))
        return target, folder

    def test_a_folder_keeps_its_time_when_its_nfo_is_written(self):
        """Plex refreshes a title whose folder is newer than its last refresh, and may pick other pictures then."""
        for relay, name in ((f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", "movie.nfo"),
                            (f"{TV}/Example Show (2016)/Season 01/Example Show - S01E01 - One [1080p BluRay x264]-GRP.mkv", "tvshow.nfo")):
            t, folder = self.old_folder(relay, "One")
            for n in range(2):
                self.store.nfo_enqueue(*queue.keep(t, Keep("watching", "2027-04-20", f"2027-08-2{n}", "magnet"), str(n)))
                self.assertEqual(self.w.tick(), 1, "written")
                self.assertEqual(os.stat(folder).st_mtime, 1_700_000_000, (name, n))
                self.assertGreater(os.stat(os.path.join(folder, name)).st_mtime, 1_700_000_000)

    def written_while_a_subtitle_lands(self, late):
        """The time of a film's folder after its .nfo was written, when a subtitle landed before that time was set back or right behind it."""
        replace, utime = os.replace, os.utime
        t, folder = self.old_folder(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", "Quiet Bay")
        subtitle = f"{t}/Quiet Bay.en.srt"

        def replaced(*a):
            replace(*a)
            late or self.put(subtitle)

        def set_back(path, *a, **kw):
            utime(path, *a, **kw)
            if late and not os.path.exists(self.paths.to_host(subtitle)):
                self.put(subtitle)
                utime(folder, (1_700_000_000, 1_700_000_000))           # as if it had landed just before
        with mock.patch("automatic.nfo.writer.os.replace", replaced), mock.patch("automatic.nfo.writer.os.utime", set_back):
            self.assertEqual(self.w.tick(), 1)
        self.assertEqual(sorted(os.listdir(folder)), sorted([HD_FILE, "Quiet Bay.en.srt", "movie.nfo"]))
        return os.stat(folder).st_mtime

    def test_what_came_into_the_folder_meanwhile_stays_new_to_plex(self):
        self.assertGreater(self.written_while_a_subtitle_lands(late=False), 1_700_000_000)

    def test_what_came_in_just_before_the_time_was_set_back_stays_new_too(self):
        self.assertGreater(self.written_while_a_subtitle_lands(late=True), 1_700_000_000)

    def test_a_file_that_leaves_while_the_folder_is_looked_at_stops_no_nfo(self):
        t, _ = self.old_folder(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", "Quiet Bay")
        with mock.patch("automatic.nfo.writer.os.scandir", side_effect=FileNotFoundError(2, "gone")):
            self.assertEqual(self.w.tick(), 1)
        self.assertEqual(read_doc(self.nfo(t)).title, "Quiet Bay")

    def test_a_folder_that_cannot_be_looked_at_again_stays_new(self):
        """Not sure whether something came in: one refresh too many can be put right, a subtitle Plex missed goes unseen."""
        scandir, replace = os.scandir, os.replace
        for fails in (1, 2):                        # the look after the write, and the one after the time was set back
            t, folder = self.old_folder(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", "Quiet Bay")
            self.store.nfo_enqueue(*queue.keep(t, Keep("watching", "2027-04-20", f"2027-08-2{fails}", "magnet"), str(fails)))
            looks = None                            # counted from the write on

            def written(*a):
                nonlocal looks
                replace(*a)
                looks = []

            def look(path):
                if looks is not None:
                    looks.append(path)
                    if len(looks) == fails:
                        raise OSError(5, "no answer")
                return scandir(path)
            with mock.patch("automatic.nfo.writer.os.scandir", look), mock.patch("automatic.nfo.writer.os.replace", written):
                self.assertEqual(self.w.tick(), 1)
            self.assertEqual(looks, [folder] * fails)
            self.assertGreater(os.stat(folder).st_mtime, 1_700_000_000, fails)
        self.assertEqual([e for e in self.events if "keeps no time" in e], [])

    def test_a_folder_whose_time_cannot_be_set_is_named_once(self):
        t, _ = self.old_folder(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", "Quiet Bay")
        with mock.patch("automatic.nfo.writer.os.utime", side_effect=PermissionError(1, "no")):
            for n in range(2):
                self.store.nfo_enqueue(*queue.keep(t, Keep("watching", "2027-04-20", f"2027-08-2{n}", "magnet"), str(n)))
                self.assertEqual(self.w.tick(), 1)
        self.assertEqual([e for e in self.events if "keeps no time" in e], [f"nfo: {t} keeps no time of its own (PermissionError); Plex may refresh it"])
        self.assertEqual(read_doc(self.nfo(t)).keeps[0].until, "2027-08-21")

    def test_a_write_that_fails_leaves_the_folder_as_it_was(self):
        t, folder = self.old_folder(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", "Quiet Bay")
        with mock.patch("automatic.nfo.writer.os.replace", side_effect=OSError(28, "full")):
            self.w.tick()
        self.assertEqual((os.listdir(folder), os.stat(folder).st_mtime), ([HD_FILE], 1_700_000_000))

    def test_a_new_movie_gets_its_movie_nfo_with_the_link_from_qb(self):
        self.lib.answers[UHD_FILE] = UHD
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.assertEqual(self.w.tick(), 1)
        doc = read_doc(self.nfo(t))
        self.assertEqual((doc.title, doc.year, doc.ids[0].type, doc.ids[0].value), ("Quiet Bay", 2015, "imdb",
                                                                                    "tt0000001"))
        v = doc.versions[0]
        self.assertEqual((v.file, v.size, v.quality.resolution, v.quality.source, v.quality.source_from,
                          v.quality.hdr, v.quality.dv, v.quality.width), (UHD_FILE, 10, "2160p", "UHD BluRay REMUX",
                                                                          "name", "HDR10", "true", "3840"))
        ln = doc.links[0]
        self.assertEqual((ln.id, ln.kind, ln.covers, ln.infohash, ln.name, ln.size, ln.uri, ln.found.how,
                          ln.found.via, ln.status, ln.quality.source),
                         ("L1", "movie", "", H1, QB_NAME, 61203004000, public_magnet(H1, QB_NAME),
                          "original-download", "sorter", "unchecked", "UHD BluRay REMUX"))
        self.assertEqual(v.covered_by, "L1")
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})
        self.assertEqual([(r["link_id"], r["infohash"]) for r in self.store.nfo_links(target=t)], [("L1", H1)])
        self.assertEqual(self.store.nfo_item(t)["kind"], "movie")

    def test_two_versions_in_one_folder_are_two_version_sections(self):
        self.lib.answers.update({UHD_FILE: UHD, HD_FILE: streams()})
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H2, magnet=f"magnet:?xt=urn:btih:{H2}",
                    release="Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP")
        self.w.tick()
        doc = read_doc(self.nfo(t))
        self.assertEqual(sorted(v.file for v in doc.versions), sorted([UHD_FILE, HD_FILE]))
        self.assertEqual([ln.infohash for ln in doc.links], [H1, H2])
        self.assertEqual(doc.links[1].name, "Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP")
        self.assertEqual(doc.summary.versions, 2)

    def test_readiness_poll_requeues_without_blocking(self):
        a, b, c = (f"{MOVIES}/Film {n} (2015)/Film {n} (2015).mkv" for n in "ABC")
        self.lib.answers.update({"Film A (2015).mkv": streams(ready=False), "Film B (2015).mkv": socket.timeout(),
                                 "Film C (2015).mkv": streams(plex_title="Film C")})
        for f in (a, b, c):
            self.arrive(f)
        started = time.monotonic()
        self.assertEqual(self.w.tick(), 1)
        self.assertLess(time.monotonic() - started, 1)
        self.assertTrue(os.path.exists(self.nfo(f"{MOVIES}/Film C (2015)")))
        self.assertFalse(os.path.exists(self.nfo(f"{MOVIES}/Film A (2015)")))
        waiting = [r for r in self.rows().values() if r["state"] == "waiting"]
        self.assertEqual(len(waiting), 2)
        self.assertEqual({r["due"] for r in waiting}, {self.now + READY_WAITS_MIN[0] * 60})
        self.assertEqual(self.w.tick(), 0)          # not due yet: nothing is asked of Plex
        self.assertEqual(len(self.lib.calls), 3)

    def test_after_the_last_wait_the_name_alone_describes_the_file(self):
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        for _ in READY_WAITS_MIN:
            self.w.tick()
            self.now += 24 * 3600
        self.assertFalse(os.path.exists(self.nfo(t)))
        self.w.tick()
        v = read_doc(self.nfo(t)).versions[0]
        self.assertEqual((v.quality.resolution, v.quality.source, v.quality.source_from, v.quality.dv, v.quality.hdr),
                         ("1080p", "BluRay", "name", "", ""))
        self.assertIn("nfo_no_plex", [e["kind"] for e in self.store.events()])

    def test_unreadable_nfo_is_left_alone_and_reported(self):
        self.lib.answers[HD_FILE] = streams()
        t = f"{MOVIES}/Quiet Bay (2015)"
        self.put(f"{t}/movie.nfo", b"<movie><title>half")
        self.arrive(f"{t}/{HD_FILE}")
        before = self.bytes_of(t)
        self.assertEqual(self.w.tick(), 0)
        self.assertEqual(self.bytes_of(t), before)
        self.assertEqual({r["state"] for r in self.rows().values()}, {"waiting"}, "parked for the fix")
        self.assertIn("nfo_unreadable", [e["kind"] for e in self.store.events()])
        posted = self.store.get("attention.posted", {})
        self.assertEqual(len([k for k in posted if k.startswith("nfo-unreadable-")]), 1)

    FOREIGN = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<!--created by another tool-->\n'
               b"<tvshow><title>Example Show</title><year>2025</year><plot>Its own words.</plot></tvshow>\n")

    def test_an_nfo_magnet_did_not_write_is_never_rewritten(self):
        # The hub, 12-22: two tvshow.nfo files on the NAS came from another tool. One without
        # Magnet's <magnet> element and not in nfo-created.jsonl is held like an unreadable one.
        ep = "Example Show (2025) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"
        show = f"{TV}/Example Show (2025)"
        self.put(f"{show}/tvshow.nfo", self.FOREIGN)
        self.lib.answers[ep] = streams()
        self.arrive(f"{show}/Season 01/{ep}")
        self.assertEqual(self.w.tick(), 0)
        with open(self.nfo(show, "tvshow.nfo"), "rb") as f:
            self.assertEqual(f.read(), self.FOREIGN, "byte for byte")
        self.assertEqual({r["state"] for r in self.rows().values()}, {"waiting"}, "held, not failed")
        self.assertIn("nfo_foreign", [e["kind"] for e in self.store.events()])
        posted = self.store.get("attention.posted", {})
        self.assertEqual(len([k for k in posted if k.startswith("nfo-foreign-")]), 1)
        os.remove(self.nfo(show, "tvshow.nfo"))         # its owner takes it away: Magnet writes its own
        self.now += 7 * 86400
        self.w.tick()
        self.assertEqual([e.file for s in read_doc(self.nfo(show, "tvshow.nfo")).seasons for e in s.episodes],
                         [f"Season 01/{ep}"])
        self.assertEqual([k for k in self.store.get("attention.posted", {}) if k.startswith("nfo-foreign-")], [])

    def test_an_nfo_in_magnets_created_list_is_its_own_without_the_mark(self):
        created = os.path.join(self.tmp, "nfo-created.jsonl")
        show = f"{TV}/Example Show (2025)"
        with open(created, "w") as f:
            f.write(json.dumps({"at": "2026-12-22T00:00:00Z", "path": f"{show}/tvshow.nfo"}) + "\n")
        self.w = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), self.lib, self.qb, self.events.append,
                           clock=lambda: self.now, paths=self.paths, created_log=created)
        ep = "Example Show (2025) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"
        self.put(f"{show}/tvshow.nfo", self.FOREIGN)
        self.lib.answers[ep] = streams()
        self.arrive(f"{show}/Season 01/{ep}")
        self.assertEqual(self.w.tick(), 1)
        self.assertEqual(len(read_doc(self.nfo(show, "tvshow.nfo")).seasons), 1)

    def test_replaced_file_rebuilds_only_its_entry(self):
        show = f"{TV}/Example Show"
        e1 = "Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        e2 = "Example Show - S01E02 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        self.qb.torrents[H2] = {"hash": H2, "name": "Example.Show.S01.1080p.WEB-DL.x264.AAC2.0-GRP",
                                "magnet_uri": f"magnet:?xt=urn:btih:{H2}", "size": 3000}
        self.lib.answers.update({e1: streams(audio="aac", ch=2), e2: streams(audio="aac", ch=2)})
        self.arrive(f"{show}/Season 01/{e1}", infohash=H2)
        self.arrive(f"{show}/Season 01/{e2}", infohash=H2)
        self.w.tick()
        doc = read_doc(self.nfo(show, "tvshow.nfo"))
        eps = {e.key: e for e in doc.seasons[0].episodes}
        self.assertEqual((eps["S01E01"].covered_by, eps["S01E02"].covered_by), ("L1", "L1"))
        self.assertEqual((doc.links[0].kind, doc.links[0].covers), ("season-pack", "S01"))
        e1_before = eps["S01E01"]
        e2_720 = "Example Show - S01E02 [720p WEB-DL x264 AAC 2.0]-GRP.mkv"
        os.remove(self.paths.to_host(f"{show}/Season 01/{e2}"))
        self.lib.answers[e2_720] = streams(res="720", width=1280, audio="aac", ch=2)
        self.arrive(f"{show}/Season 01/{e2_720}", data=b"y" * 7)
        self.now += 60
        self.w.tick()
        doc = read_doc(self.nfo(show, "tvshow.nfo"))
        eps = {e.key: e for e in doc.seasons[0].episodes}
        self.assertEqual((eps["S01E02"].file, eps["S01E02"].quality.resolution, eps["S01E02"].size),
                         (f"Season 01/{e2_720}", "720p", 7))
        self.assertEqual(eps["S01E02"].covered_by, "L1")       # a better pack still covers the 720p file
        self.assertEqual(eps["S01E01"], e1_before)

    def test_folder_move_rewrites_nothing(self):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        os.makedirs(os.path.join(self.disk, "Movies2"))
        dest = "/queue/Disk2/Movies2/Quiet Bay (2015)"
        shutil.move(self.paths.to_host(t), self.paths.to_host(dest))
        mtime = os.stat(self.nfo(dest)).st_mtime_ns
        w = NfoWriter(self.store, lambda: Roots([MOVIES, "/queue/Disk2/Movies2"], [TV]), self.lib, self.qb,
                      self.events.append, clock=lambda: self.now, paths=self.paths)
        self.store.nfo_enqueue(*queue.moved(t, t, dest, True))
        w.tick()
        self.assertEqual(os.stat(self.nfo(dest)).st_mtime_ns, mtime)
        self.assertIsNone(self.store.nfo_item(t))
        self.assertEqual(self.store.nfo_item(dest)["kind"], "movie")
        self.assertEqual([r["target"] for r in self.store.nfo_links()], [dest])

    def test_the_numbers_follow_a_moved_folder_and_the_folders_in_it(self):
        """They say which folder a title is in, so one that is gone may keep none."""
        self.store.nfo_ids_set(f"{MOVIES}/Set/Example Film (2019)", ["imdb://tt11", "tmdb://5"])
        self.store.nfo_ids_set(f"{MOVIES}/Set 2/Quiet Bay (2015)", ["imdb://tt12"])
        os.makedirs(self.paths.to_host(f"{MOVIES}/Moved"))
        self.store.nfo_enqueue(*queue.moved(f"{MOVIES}/Set", f"{MOVIES}/Set", f"{MOVIES}/Moved", True))
        self.w.tick()
        self.assertEqual(self.store.nfo_ids(f"{MOVIES}/Moved/Example Film (2019)"), ["imdb://tt11", "tmdb://5"])
        self.assertEqual(self.store.nfo_ids_elsewhere(["imdb://tt11", "imdb://tt12"], ""),
                         [f"{MOVIES}/Moved/Example Film (2019)", f"{MOVIES}/Set 2/Quiet Bay (2015)"])

    def test_no_link_ever_carries_a_private_trackers_key(self):
        key = "0123456789abcdef0123456789abcdef"
        private = f"&tr=https%3A%2F%2Ftracker.example%2F{key}%2Fannounce"
        self.lib.answers[HD_FILE] = streams()
        self.qb.torrents[H1]["magnet_uri"] += private
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        self.store.nfo_enqueue(*queue.link(t, "", {"infohash": H2, "uri": f"magnet:?xt=urn:btih:{H2}" + private,
                                                   "name": "Quiet.Bay.2015.1080p.BluRay.x264-OTHER", "kind": "movie"}))
        self.w.tick()
        self.assertEqual([ln.infohash for ln in read_doc(self.nfo(t)).links], [H1, H2])
        self.assertNotIn(key.encode(), self.bytes_of(t))
        self.assertNotIn(key, str(self.store._rows("SELECT * FROM nfo_links") + self.store._rows("SELECT * FROM nfo_kept")))

    # -- links outlive their .nfo -------------------------------------------------------------
    def linked(self, name="Quiet Bay (2015)"):
        """A film with one live link and one in its history, both with everything a link can hold."""
        self.lib.answers[HD_FILE] = streams(guids=(f"imdb://tt{len(self.rows()):07}",))
        t = self.arrive(f"{MOVIES}/{name}/{HD_FILE}", infohash=H1)
        self.w.tick()
        doc = read_doc(self.nfo(t))
        ln = doc.links[0]
        ln.checks = [Check(at="2026-12-20T03:00:00Z", seeders=9, leechers=1, completed=40, trackers=3,
                           method="scrape", confirmed=2)]
        ln.status, ln.ids, ln.header, ln.states = "alive", "imdb://tt0000001", "2026-12-20", "hdr10"
        old = copy.deepcopy(ln)
        old.id, old.infohash, old.reason, old.since = "L2", H2, "dead-a-month", "2026-11-01"
        ln.rules = 1                                    # old was judged before there was a version
        doc.history.append(old)
        with open(self.nfo(t), "wb") as f:
            f.write(render(doc))
        st = os.stat(self.nfo(t))
        self.store.nfo_enqueue(*queue.reread(t, f"{t}/movie.nfo", size=st.st_size, mtime=int(st.st_mtime)))
        self.w.tick()
        return t, read_doc(self.nfo(t))

    def describe_again(self, t):
        self.now += 60
        self.store.nfo_enqueue(*queue.process(t, f"{t}/{HD_FILE}", "manual", size=10, mtime=int(self.now)))
        self.w.tick()
        return read_doc(self.nfo(t))

    def test_links_outlive_a_lost_nfo(self):
        t, before = self.linked()
        os.remove(self.nfo(t))
        after = self.describe_again(t)
        self.assertEqual((after.links, after.history), (before.links, before.history))
        self.assertEqual(len(after.links[0].checks), 1)
        self.assertEqual((after.links[0].rules, after.history[0].rules), (1, None))
        with open(self.nfo(t), "rb") as f:
            self.assertEqual(f.read().count(b"rules="), 1, "none is written for a link that has none")
        self.assertEqual(after.versions[0].covered_by, "L1")
        self.assertEqual([r["link_id"] for r in self.store.nfo_links(target=t)], ["L1"])

    def test_links_outlive_a_folder_that_went_and_came_back(self):
        for how in ("sweep", "delete note"):
            with self.subTest(how):
                t, before = self.linked(f"Quiet Bay {len(how)} (2015)")
                shutil.rmtree(self.paths.to_host(t))
                roots = lambda: Roots([MOVIES], [TV])
                if how == "sweep":
                    self.store.put("nfo.sweep_at", 0)
                    Sweep(self.store, roots, lambda: False, lambda m: None, paths=self.paths).tick()
                else:
                    NfoHooks(self.store, roots, self.paths, lambda m: None).removed(t)
                self.assertIsNone(self.store.nfo_item(t))
                self.assertEqual([bool(r["gone"]) for r in self.store.nfo_kept(t)], [True, True])
                self.put(f"{t}/{HD_FILE}")
                self.assertEqual(self.describe_again(t).links, before.links)
                self.assertEqual([bool(r["gone"]) for r in self.store.nfo_kept(t)], [False, False])

    def test_links_follow_a_moved_folder_whose_nfo_cannot_be_read(self):
        for lost in (True, False):
            with self.subTest(lost=lost):
                t, before = self.linked(f"Quiet Bay {int(lost)} (2015)")
                if lost:
                    os.remove(self.nfo(t))
                else:
                    with open(self.nfo(t), "wb") as f:
                        f.write(b"<movie><title>cut o")
                dest = f"{MOVIES}/Moved {int(lost)} (2015)"
                shutil.move(self.paths.to_host(t), self.paths.to_host(dest))
                self.store.nfo_enqueue(*queue.moved(t, t, dest, True))
                self.w.tick()
                self.assertEqual(self.store.nfo_kept(t), [])
                if not lost:
                    os.remove(self.nfo(dest))
                self.assertEqual(self.describe_again(dest).links, before.links)

    def test_a_link_taken_out_of_the_nfo_stays_out(self):
        t, doc = self.linked()
        doc.links, doc.history = [], []
        with open(self.nfo(t), "wb") as f:
            f.write(render(doc))
        self.describe_again(t)
        os.remove(self.nfo(t))
        self.assertEqual(self.describe_again(t).links, [])

    def test_mac_rename_in_place_reparses_the_new_name(self):
        self.lib.answers[HD_FILE] = streams(bitrate=40000)
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015).mkv")
        self.lib.answers["Quiet Bay (2015).mkv"] = streams(bitrate=40000)
        self.w.tick()
        self.assertEqual(read_doc(self.nfo(t)).versions[0].quality.source_from, "plex")
        new = "Quiet Bay (2015) [1080p WEB-DL x264 DDP 5.1 REPACK]-GRP.mkv"
        shutil.move(self.paths.to_host(f"{t}/Quiet Bay (2015).mkv"), self.paths.to_host(f"{t}/{new}"))
        self.store.nfo_enqueue(*queue.moved(t, f"{t}/Quiet Bay (2015).mkv", f"{t}/{new}", False))
        self.w.tick()
        v = read_doc(self.nfo(t)).versions[0]
        self.assertEqual((v.file, v.quality.source, v.quality.source_from, v.quality.audio, v.quality.group,
                          v.quality.specials, v.quality.codec),
                         (new, "WEB-DL", "name", "DDP", "GRP", "REPACK", "x264"))

    def test_atmos_goes_with_the_name_that_said_it(self):
        """Only a name tells of Atmos. A new one that says the sound without it takes it back; one that says nothing of the sound doesn't."""
        folder, old = f"{MOVIES}/Quiet Bay (2015)", "Quiet Bay (2015) [1080p BluRay x264 DDP 5.1 Atmos].mkv"
        self.lib.answers[old] = streams()
        t = self.arrive(f"{folder}/{old}")
        self.w.tick()
        for new, atmos in (("Quiet Bay (2015) Mine.mkv", True), ("Quiet Bay (2015) [1080p BluRay x264 DDP 5.1].mkv", False)):
            shutil.move(self.paths.to_host(f"{t}/{old}"), self.paths.to_host(f"{t}/{new}"))
            self.store.nfo_enqueue(*queue.moved(t, f"{t}/{old}", f"{t}/{new}", False))
            self.w.tick()
            v = read_doc(self.nfo(t)).versions[0]
            self.assertEqual((v.file, bool(v.quality.atmos)), (new, atmos))
            old = new

    def tv_torrent(self):
        self.qb.torrents[H1] = {"hash": H1, "name": "Example.Show.S01E01.1080p.WEB-DL.x264.AAC2.0-GRP",
                                "magnet_uri": f"magnet:?xt=urn:btih:{H1}", "size": 1000}

    # A new film's name (nfo/rename.py decides what happens with it).
    SCENE = "Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP.mkv"

    def offers(self):
        out = []
        self.w.rename = lambda *a: out.append(a)
        return out

    def test_a_new_film_is_offered_its_name_once_its_nfo_is_written(self):
        folder, seen = f"{MOVIES}/Quiet Bay (2015)", []
        self.lib.answers[self.SCENE] = streams()
        self.arrive(f"{folder}/{self.SCENE}", infohash=H1)
        self.w.rename = lambda *a: seen.append((a, os.path.exists(self.nfo(folder))))
        self.w.tick()
        self.assertEqual(seen, [((folder, self.SCENE, HD_FILE, "rename", None), True)])

    def test_a_name_that_is_right_is_not_offered(self):
        out = self.offers()
        self.lib.answers[HD_FILE] = streams()
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.w.tick()
        self.assertEqual(out, [])

    def test_a_recheck_never_renames(self):
        folder, out = f"{MOVIES}/Quiet Bay (2015)", self.offers()
        self.lib.answers[self.SCENE] = streams()
        path = self.put(f"{folder}/{self.SCENE}")
        for n, reason in enumerate(("sweep", "watcher", "backfill", "manual")):
            self.store.nfo_enqueue(*queue.process(folder, path, reason, 10, n))
        self.store.nfo_enqueue(*queue.again(folder, path, 10, 9))
        self.store.nfo_enqueue(*queue.reread(folder, f"{folder}/movie.nfo"))
        self.w.tick()
        self.assertEqual(len(read_doc(self.nfo(folder)).versions), 1)
        self.assertEqual(out, [])

    def test_masters_extras_episodes_and_what_plex_does_not_know_are_never_offered(self):
        out = self.offers()
        for name in ("Quiet Bay (2015) [2160p UHD BluRay HEVC 10bit] HDR10 DV upscaled.mkv", "Quiet Bay (2015) - Part 1.mkv"):
            self.lib.answers[name] = streams()
            self.arrive(f"{MOVIES}/Quiet Bay (2015)/{name}")
        self.arrive(f"{MOVIES}/Example Film (2001)/Example.Film.2001.1080p.WEB-DL.x264-GRP.mkv")
        episode = "Third.Show.S01E01.1080p.WEB-DL.x264-GRP.mkv"
        self.lib.answers[episode] = streams(plex_title="One")
        self.arrive(f"{TV}/Third Show (2010)/Season 1/{episode}")
        for _ in range(len(READY_WAITS_MIN) + 2):
            self.w.tick()
            self.now += 86400
        self.assertEqual(out, [])

    def sound(self, file, **plex):
        """(audio, channels, atmos, source) in the .nfo of this film, which Plex reads like that."""
        folder = f"{MOVIES}/Quiet Bay (2015)"
        self.lib.answers[file] = dataclasses.replace(streams(**{k: v for k, v in plex.items() if k != "atmos"}), audio_atmos=plex.get("atmos", False))
        self.arrive(f"{folder}/{file}")
        self.w.tick()
        q = next(v.quality for v in read_doc(self.nfo(folder)).versions if v.file == file)
        return q.audio, q.channels, q.atmos, q.source

    def test_five_and_seven_channels_are_in_the_nfo_and_in_no_name(self):
        """The library's names have no word for them; a film that is named right stays so."""
        out = self.offers()
        for ch, said in ((5, "5.0"), (7, "6.1")):
            file = f"Quiet Bay (2015) [1080p BluRay x264 DTS]-G{ch}P.mkv"
            self.assertEqual(self.sound(file, ch=ch)[:2], ("DTS", said))
            d = describe(file, "Quiet Bay (2015)", streams(ch=ch), "movie")
            self.assertEqual((d.release.channels, d.planned_name), (None, file))
        scene = "Quiet.Bay.2015.1080p.BluRay.x264.DTS-LATE.mkv"
        self.assertEqual(self.sound(scene, ch=5)[:2], ("DTS", "5.0"))
        self.assertEqual([a[1:3] for a in out], [(scene, "Quiet Bay (2015) [1080p BluRay x264 DTS]-LATE.mkv")])

    def test_the_sound_a_masters_name_does_not_tell_is_plexs(self):
        """Its source stays unknown: it is a new encode, whatever its old name was made from."""
        out, up = self.offers(), " HDR10 DV upscaled.mkv"
        plex = dict(res="4k", codec="hevc", profile="main 10", dovi=True, width=3840)
        bare = "Quiet.Bay.2015.2160p.WEB.h265-GRP"
        self.assertEqual(self.sound(bare + up, audio="eac3", ch=6, atmos=True, **plex), ("DDP", "5.1", "true", ""))
        self.assertEqual(self.sound(bare + "2" + up, audio="dca-ma", ch=6, **plex), ("DTS-HD MA", "5.1", "", ""),
                         "Plex doesn't always tell of Atmos: not said is not known")
        self.assertEqual(self.sound("Quiet Bay (2015) [2160p BluRay HEVC 10bit AAC]" + up, audio="aac", ch=6, **plex),
                         ("AAC", "5.1", "", "BluRay"))
        self.assertEqual(self.sound("Quiet Bay (2015) [2160p BluRay HEVC 10bit TrueHD 7.1]" + up, audio="ac3", ch=2, atmos=True, **plex),
                         ("TrueHD", "7.1", "", "BluRay"), "what its name tells stays")
        self.assertEqual(self.sound(bare + "3" + up, audio="unheard-of", ch=3, atmos=True, **plex), ("", "", "", ""))
        self.assertEqual(out, [])

    def test_a_filtered_edition_is_named_only_when_the_owner_asks(self):
        """The program that makes it writes it again under the very same name; with another one there would be two."""
        folder, out = f"{MOVIES}/Quiet Bay (2015)", self.offers()
        file = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP {edition-Filtered PG (Theatrical)}.mkv"
        self.lib.answers[file] = streams()
        self.arrive(f"{folder}/{file}")
        self.w.tick()
        self.assertEqual((len(read_doc(self.nfo(folder)).versions), out), (1, []))
        self.store.nfo_enqueue(*queue.name(folder, f"{folder}/{file}", 1))
        self.w.tick()
        self.assertEqual([(a[1], a[3]) for a in out], [(file, "owner")])

    def test_a_film_plex_calls_something_else_keeps_its_name(self):
        out = self.offers()
        self.lib.answers[self.SCENE] = streams(plex_title="Loud Bay")
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/{self.SCENE}")
        self.w.tick()
        self.assertEqual(out, [])

    def test_a_loose_film_that_got_its_folder_is_offered_and_one_the_owner_named_is_not(self):
        out = self.offers()
        for old, new in ((f"{MOVIES}/{self.SCENE}", f"{MOVIES}/Quiet Bay (2015)/{self.SCENE}"),
                         (f"{MOVIES}/Example Film (2001)/a.mkv", f"{MOVIES}/Example Film (2001)/My own cut.mkv")):
            self.put(new)
            target = new.rsplit("/", 1)[0]
            self.lib.answers[_base_name(new)] = streams(plex_title=target.rsplit("/", 1)[1][:-7], year=int(target[-5:-1]))
            self.store.nfo_enqueue(*queue.arrival(target, old, "", "", "", "sorter", size=10))
            self.store.nfo_enqueue(*queue.moved(target, old, new, False))
            self.w.tick()
        self.assertEqual([o[1] for o in out], [self.SCENE])

    def test_the_owners_own_question_is_always_answered(self):
        folder, out = f"{MOVIES}/Quiet Bay (2015)", self.offers()
        for name, plex in ((self.SCENE, streams()), ("Quiet Bay (2015) - Part 1.mkv", streams())):
            self.lib.answers[name] = plex
            self.store.nfo_enqueue(*queue.name(folder, self.put(f"{folder}/{name}"), 5))
        self.w.tick()
        self.assertEqual(sorted(out), sorted([(folder, self.SCENE, HD_FILE, "owner", None),
                                              (folder, "Quiet Bay (2015) - Part 1.mkv", None, "owner", "stack")]))

    def test_a_name_that_cannot_be_asked_for_costs_nothing_else(self):
        folder = f"{MOVIES}/Quiet Bay (2015)"
        self.lib.answers[self.SCENE] = streams()
        self.arrive(f"{folder}/{self.SCENE}")

        def fails(*a):
            raise RuntimeError("no mover")
        self.w.rename = fails
        self.assertEqual(self.w.tick(), 1)
        self.assertEqual([r["state"] for r in self.rows().values()], ["written"])

    def test_a_name_made_from_the_entry_changes_the_file_alone(self):
        folder = f"{MOVIES}/Quiet Bay (2015)"
        self.lib.answers[self.SCENE] = streams(fps="25")
        self.arrive(f"{folder}/{self.SCENE}", infohash=H1, release="Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP")
        self.w.tick()
        before = read_doc(self.nfo(folder)).versions[0]
        again = queue.process(folder, f"{folder}/{self.SCENE}", "sweep", 10, 1)
        self.store.nfo_enqueue(*again)
        new = "Quiet Bay (2015) [720p WEB-DL].mkv"          # its words say something else: they are not read
        os.rename(self.paths.to_host(f"{folder}/{self.SCENE}"), self.paths.to_host(f"{folder}/{new}"))
        hooks = NfoHooks(self.store, lambda: Roots([MOVIES], [TV]), self.paths, print)
        self.assertEqual(hooks.files_named(folder, {self.SCENE: new}, 7), 1)
        self.w.batch_folders = 1
        self.w.tick()
        after = read_doc(self.nfo(folder)).versions[0]
        self.assertEqual(after.file, new)
        after.file = before.file
        self.assertEqual(after, before)
        waits = [r for r in self.rows().values() if r["kind"] == "process"]
        self.assertEqual([json.loads(r["body"])["path"] for r in waits], [f"{folder}/{new}"])

    def test_a_file_described_again_keeps_the_release_it_came_from(self):
        folder, name = f"{MOVIES}/Quiet Bay (2015)", "Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP"
        scene = name + ".mkv"
        self.lib.answers[scene] = streams()
        self.arrive(f"{folder}/{scene}", release=name)
        self.w.tick()
        self.store.nfo_enqueue(*queue.again(folder, f"{folder}/{scene}", 10, 1))
        self.w.tick()
        self.assertEqual(read_doc(self.nfo(folder)).versions[0].release, name)
        self.put(f"{folder}/{scene}", b"another copy")
        self.store.nfo_enqueue(*queue.again(folder, f"{folder}/{scene}", 12, 2))
        self.w.tick()
        self.assertEqual(read_doc(self.nfo(folder)).versions[0].release, "", "another file came from elsewhere")

    def test_an_episode_described_again_keeps_its_release_too(self):
        show, f = f"{TV}/Third Show (2010)", "Season 1/Third.Show.S01E01.1080p.WEB-DL.x264-GRP.mkv"
        self.lib.answers[_base_name(f)] = streams(plex_title="One")
        self.arrive(f"{show}/{f}", release="Third.Show.S01.1080p.WEB-DL.x264-GRP")
        self.w.tick()
        self.store.nfo_enqueue(*queue.again(show, f"{show}/{f}", 10, 1))
        self.w.tick()
        doc = read_doc(self.nfo(show, "tvshow.nfo"))
        self.assertEqual(doc.seasons[0].episodes[0].release, "Third.Show.S01.1080p.WEB-DL.x264-GRP")

    def test_episode_moved_into_a_season_folder_keeps_its_links(self):
        self.tv_torrent()
        show = f"{TV}/Example Show"
        e1 = "Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        self.lib.answers[e1] = streams(audio="aac", ch=2)
        self.arrive(f"{show}/{e1}", infohash=H1)
        self.w.tick()
        shutil.move(self.paths.to_host(f"{show}/{e1}"),
                    self.paths.to_host(self.put(f"{show}/Season 01/.keep") and f"{show}/Season 01/{e1}"))
        self.store.nfo_enqueue(*queue.moved(show, f"{show}/{e1}", f"{show}/Season 01/{e1}", False))
        self.w.tick()
        doc = read_doc(self.nfo(show, "tvshow.nfo"))
        self.assertEqual([(s.number, s.folder) for s in doc.seasons], [(1, "Season 01")])
        ep = doc.seasons[0].episodes[0]
        self.assertEqual((ep.file, ep.covered_by), (f"Season 01/{e1}", "L1"))
        self.assertEqual([ln.infohash for ln in doc.links], [H1])

    def test_an_episode_replaced_under_its_name_follows_the_season_tidy_each_time(self):
        """Sonarr puts it in "Season 01" once more, and the tidy moves it to "Season 1" once more: the same move, of another file."""
        self.qb.torrents.update({h: {"hash": h, "name": f"Example.Show.S01E01.1080p.WEB-DL.x264.AAC2.0-{g}", "magnet_uri": f"magnet:?xt=urn:btih:{h}",
                                     "size": size} for h, g, size in ((H1, "GRP", 10), (H2, "NEW", 12))})
        e1 = "Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0].mkv"
        self.lib.answers[e1] = streams(audio="aac", ch=2)
        hooks = NfoHooks(self.store, lambda: Roots([MOVIES], [TV]), self.paths, self.events.append)
        for show, looks in ((f"{TV}/Example Show", ()), (f"{TV}/Third Show (2010)", ("there",)), (f"{TV}/Other Show (2011)", ("gone", "gone"))):
            came, tidy = f"{show}/Season 01/{e1}", f"{show}/Season 1/{e1}"

            def moved(old, new):
                os.makedirs(os.path.dirname(self.paths.to_host(new)), exist_ok=True)
                os.replace(self.paths.to_host(old), self.paths.to_host(new))

            def tidied():
                hooks.season_moved([(self.paths.to_host(came), self.paths.to_host(tidy))])

            def now():
                self.w.tick()
                doc = read_doc(self.nfo(show, "tvshow.nfo"))
                waits = [r["kind"] for r in self.rows().values() if r["state"] in ("queued", "waiting")]
                return [(e.file, e.size) for s in doc.seasons for e in s.episodes], sorted(ln.infohash for ln in doc.links), waits
            with self.subTest(looks=looks):
                self.arrive(came, infohash=H1)
                moved(came, tidy)
                tidied()
                self.assertEqual(now(), ([(f"Season 1/{e1}", 10)], [H1], []))
                self.arrive(came, infohash=H2, data=b"another copy")
                if "there" in looks:
                    self.w.tick()
                moved(came, tidy)
                for _ in range(looks.count("gone")):            # the writer looks for it before it hears of the move
                    self.w.tick()
                    self.now += 86400
                tidied()
                self.assertEqual(now(), ([(f"Season 1/{e1}", 12)], [H1, H2], []))
                moved(tidy, came)
                hooks.moved(tidy, came, False)
                self.assertEqual(now(), ([(f"Season 01/{e1}", 12)], [H1, H2], []))
                moved(came, tidy)
                tidied()
                self.assertEqual(now(), ([(f"Season 1/{e1}", 12)], [H1, H2], []), "moved back and tidied again")

    def test_removed_episode_stays_as_not_on_nas(self):
        self.tv_torrent()
        show = f"{TV}/Example Show"
        e1 = "Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        self.lib.answers[e1] = streams(audio="aac", ch=2)
        self.arrive(f"{show}/Season 01/{e1}", infohash=H1)
        self.w.tick()
        os.remove(self.paths.to_host(f"{show}/Season 01/{e1}"))
        self.store.nfo_enqueue(*queue.removed(show, f"{show}/Season 01/{e1}"))
        self.w.tick()
        ep = read_doc(self.nfo(show, "tvshow.nfo")).seasons[0].episodes[0]
        self.assertEqual((ep.key, ep.on_nas, ep.file, ep.size, ep.mtime, ep.covered_by),
                         ("S01E01", False, "", None, "", "L1"))

    def test_removed_movie_version_is_dropped(self):
        self.lib.answers.update({UHD_FILE: UHD, HD_FILE: streams()})
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.w.tick()
        self.store.nfo_enqueue(*queue.removed(t, f"{t}/{HD_FILE}"))
        self.w.tick()
        self.assertEqual([v.file for v in read_doc(self.nfo(t)).versions], [UHD_FILE])

    def test_expected_copy_gives_its_arrival_the_link(self):
        self.lib.answers[HD_FILE] = streams()
        t = f"{MOVIES}/Quiet Bay (2015)"
        self.store.nfo_enqueue(*queue.expect(t, f"/seedbox/downloads/Movies/{HD_FILE}", t, "", H1))
        self.arrive(f"{t}/{HD_FILE}")
        self.w.tick()
        self.assertEqual([ln.infohash for ln in read_doc(self.nfo(t)).links], [H1])
        self.now += 8 * 86400
        self.store.nfo_enqueue(*queue.process(t, f"{t}/{HD_FILE}", "check"))
        self.w.tick()
        self.assertEqual(self.store.get("nfo.expect", {}), {})

    def test_the_link_is_kept_while_plex_has_not_read_the_file(self):
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.assertEqual(self.w.tick(), 1)
        doc = read_doc(self.nfo(t))
        self.assertEqual(([ln.infohash for ln in doc.links], doc.versions), ([H1], []))
        self.lib.answers[UHD_FILE] = UHD
        self.now += READY_WAITS_MIN[0] * 60
        self.w.tick()
        doc = read_doc(self.nfo(t))
        self.assertEqual((len(doc.links), doc.links[0].quality.dv, doc.versions[0].covered_by), (1, "true", "L1"))

    def test_a_move_before_plex_has_read_the_file_keeps_its_link(self):
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/Quiet.Bay.2015.1080p.BluRay.x264-GRP.mkv", infohash=H1)
        self.w.tick()
        shutil.move(self.paths.to_host(f"{t}/Quiet.Bay.2015.1080p.BluRay.x264-GRP.mkv"),
                    self.paths.to_host(f"{t}/{HD_FILE}"))
        self.store.nfo_enqueue(*queue.moved(t, f"{t}/Quiet.Bay.2015.1080p.BluRay.x264-GRP.mkv", f"{t}/{HD_FILE}",
                                            False))
        self.lib.answers[HD_FILE] = streams()
        self.now += READY_WAITS_MIN[0] * 60
        self.w.tick()
        doc = read_doc(self.nfo(t))
        self.assertEqual([(v.file, v.covered_by) for v in doc.versions], [(HD_FILE, "L1")])
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})

    def test_a_loose_movie_lands_with_its_link_once_it_is_foldered(self):
        loose = f"{MOVIES}/Quiet Bay (2015).mkv"
        self.put(loose)
        self.store.nfo_enqueue(*queue.arrival(MOVIES, loose, H1, "", "", "sorter", loose=True))
        self.w.tick()
        dest = f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015).mkv"
        os.makedirs(os.path.dirname(self.paths.to_host(dest)))
        shutil.move(self.paths.to_host(loose), self.paths.to_host(dest))
        self.store.nfo_enqueue(*queue.moved(f"{MOVIES}/Quiet Bay (2015)", loose, dest, False))
        self.lib.answers["Quiet Bay (2015).mkv"] = streams()
        self.w.tick()
        doc = read_doc(self.nfo(f"{MOVIES}/Quiet Bay (2015)"))
        self.assertEqual(([v.file for v in doc.versions], [ln.infohash for ln in doc.links]),
                         (["Quiet Bay (2015).mkv"], [H1]))
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})

    # -- the watcher sees every new path, also that of a file that only moved -----------------
    def move(self, src, dest):
        os.makedirs(os.path.dirname(self.paths.to_host(dest)), exist_ok=True)
        shutil.move(self.paths.to_host(src), self.paths.to_host(dest))

    def seen(self, relay, reason="watcher"):
        st = os.stat(self.paths.to_host(relay))
        self.store.nfo_enqueue(*queue.process(Roots([MOVIES], [TV]).target(relay)[0], relay, reason, size=st.st_size, mtime=int(st.st_mtime)))

    def listed_film(self):
        """A film with its link, its .nfo carrying a mark that a new description would lose."""
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        with open(self.nfo(t), encoding="utf-8") as f:
            text = f.read()
        self.lib.calls.clear()
        return t, text

    def test_the_watcher_brings_a_file_that_is_listed_as_it_is(self):
        t, text = self.listed_film()
        self.seen(f"{t}/{HD_FILE}")
        self.w.tick()
        with open(self.nfo(t), encoding="utf-8") as f:
            self.assertEqual((self.lib.calls, f.read()), ([], text))
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})

    def test_a_changed_file_or_another_reason_is_described_again(self):
        t, _ = self.listed_film()
        self.seen(f"{t}/{HD_FILE}", reason="manual")
        self.w.tick()
        self.assertEqual(len(self.lib.calls), 1)
        self.put(f"{t}/{HD_FILE}", b"y" * 99)
        self.seen(f"{t}/{HD_FILE}")
        self.w.tick()
        self.assertEqual((len(self.lib.calls), read_doc(self.nfo(t)).versions[0].size), (2, 99))

    def test_a_file_moved_to_another_folder_is_there_once_whoever_says_it_first(self):
        for first in ("the move", "the watcher"):
            with self.subTest(first):
                self.setUp()
                a, _ = self.listed_film()
                b = f"{MOVIES}/Quiet Bay Redux (2015)"
                self.move(f"{a}/{HD_FILE}", f"{b}/{HD_FILE}")
                told = [lambda: self.store.nfo_enqueue(*queue.moved(b, f"{a}/{HD_FILE}", f"{b}/{HD_FILE}", False)), lambda: self.seen(f"{b}/{HD_FILE}")]
                for say in told if first == "the move" else told[::-1]:
                    say()
                    self.w.tick()
                    self.now += 1
                doc = read_doc(self.nfo(b))
                self.assertEqual([(v.file, v.covered_by) for v in doc.versions], [(HD_FILE, "L1")])
                self.assertEqual([ln.infohash for ln in doc.links], [H1])
                self.assertEqual(len(self.lib.calls), 0 if first == "the move" else 1)

    def test_a_moved_note_about_a_file_that_is_listed_asks_plex_nothing(self):
        t, text = self.listed_film()
        gone = f"{MOVIES}/Quiet Bay Redux (2015)/{HD_FILE}"             # a folder that never had a .nfo
        self.store.nfo_enqueue(*queue.moved(t, gone, f"{t}/{HD_FILE}", False))
        self.w.tick()
        with open(self.nfo(t), encoding="utf-8") as f:
            self.assertEqual((self.lib.calls, f.read()), ([], text))

    def test_an_episode_put_into_its_season_folder_by_hand_keeps_its_entry(self):
        self.tv_torrent()
        show, e1 = f"{TV}/Example Show", "Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        self.lib.answers[e1] = streams(audio="aac", ch=2)
        self.arrive(f"{show}/{e1}", infohash=H1)
        self.w.tick()
        self.lib.calls.clear()
        self.store.put("nfo.name_only", {f"{show}/{e1}": {"target": show, "kind": "show"}})
        self.move(f"{show}/{e1}", f"{show}/Season 01/{e1}")
        self.seen(f"{show}/Season 01/{e1}")
        self.w.tick()
        self.assertEqual(self.store.get("nfo.name_only"), {f"{show}/Season 01/{e1}": {"target": show, "kind": "show"}}, "still to be written again")
        self.store.nfo_enqueue(*queue.moved(show, f"{show}/{e1}", f"{show}/Season 01/{e1}", False))
        self.w.tick()
        doc = read_doc(self.nfo(show, "tvshow.nfo"))
        self.assertEqual([(s.number, s.folder, [(e.file, e.covered_by) for e in s.episodes]) for s in doc.seasons],
                         [(1, "Season 01", [(f"Season 01/{e1}", "L1")])])
        self.assertEqual(self.lib.calls, [])

    def test_a_copy_in_the_same_folder_is_a_file_of_its_own(self):
        self.tv_torrent()
        show, e1 = f"{TV}/Example Show", "Example Show - S01E01 [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        self.lib.answers[e1] = streams(audio="aac", ch=2)
        self.arrive(f"{show}/{e1}")
        self.w.tick()
        os.makedirs(self.paths.to_host(f"{show}/Season 01"))
        shutil.copy2(self.paths.to_host(f"{show}/{e1}"), self.paths.to_host(f"{show}/Season 01/{e1}"))
        self.lib.calls.clear()
        self.seen(f"{show}/Season 01/{e1}")
        self.w.tick()
        self.assertEqual(len(self.lib.calls), 1)

    def test_a_download_that_is_listed_still_gets_its_link(self):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.w.tick()
        self.store.nfo_enqueue(*queue.expect(t, "/seedbox/downloads/x/" + HD_FILE, t, HD_FILE, H1))
        self.seen(f"{t}/{HD_FILE}")
        self.w.tick()
        self.assertEqual([ln.infohash for ln in read_doc(self.nfo(t)).links], [H1])

    def test_a_tick_keeps_to_its_folder_and_plex_limits(self):
        files = [f"{MOVIES}/Film {n} (2015)/Film {n} (2015).mkv" for n in "ABC"]
        for n in "ABC":
            self.lib.answers[f"Film {n} (2015).mkv"] = streams(plex_title=f"Film {n}", guids=(f"imdb://tt100000{n}",))
        for f in files:
            self.arrive(f)
        w = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), self.lib, self.qb, self.events.append,
                      clock=lambda: self.now, paths=self.paths, plex_calls=2)
        self.assertEqual(w.tick(), 2)
        self.assertEqual(len(self.lib.calls), 2)
        left = [r for r in self.rows().values() if r["state"] != "written"]
        self.assertEqual([(r["state"], r["tries"]) for r in left], [("queued", 0)])
        one = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), self.lib, self.qb, self.events.append,
                        clock=lambda: self.now, paths=self.paths, batch_folders=1)
        self.assertEqual(one.tick(), 1)
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})

    def test_a_file_that_costs_plex_one_request_counts_a_fifth(self):
        self.w.plex_calls = 2
        for title, at_hand, looked_up in (("Example Show", False, 2), ("Third Show", True, 10)):
            for n in range(1, 13):
                name = f"{title} - S01E{n:02d} - One [1080p BluRay x264]-GRP.mkv"
                self.lib.answers[name] = streams(plex_title="One")
                self.arrive(f"{TV}/{title} (2016)/Season 01/{name}")
            with mock.patch.object(FakeLibrary, "at_hand", lambda self, path, kind: at_hand):
                self.w.tick()
            self.assertEqual(sum(title in c for c in self.lib.calls), looked_up)
            self.store._exec("DELETE FROM nfo_queue")

    def test_a_lookup_that_fails_counts_in_full(self):
        show = f"{TV}/Example Show (2016)"
        for n in range(1, 13):
            name = f"Example Show - S01E{n:02d} - One [1080p BluRay x264]-GRP.mkv"
            self.lib.answers[name] = OSError("timed out")
            self.arrive(f"{show}/Season 01/{name}")
        with mock.patch.object(FakeLibrary, "at_hand", lambda self, path, kind: True):
            self.w.plex_calls = 2
            self.w.tick()
        self.assertEqual(len(self.lib.calls), 2, "a Plex that is down is not asked ten times")

    def test_a_broken_row_fails_alone_and_the_other_folders_are_written(self):
        bad = f"{MOVIES}/Film A (2015)"
        self.put(f"{bad}/Film A (2015).mkv")
        self.store.nfo_enqueue(bad, "moved", "k1", {"src": f"{bad}/Film A (2015).mkv"})     # no dest
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.assertEqual(self.w.tick(), 1)
        self.assertTrue(os.path.exists(self.nfo(t)))
        self.assertEqual(sorted(r["state"] for r in self.rows().values()), ["failed", "written"])

    def test_paused_writer_writes_nothing(self):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.store.put("paused", True)
        self.assertEqual(self.w.tick(), 0)
        self.assertFalse(os.path.exists(self.nfo(t)))
        self.assertEqual(self.lib.calls, [])
        self.store.put("paused", False)
        self.assertEqual(self.w.tick(), 1)

    def test_writes_are_atomic(self):
        self.lib.answers.update({HD_FILE: streams(), UHD_FILE: UHD})
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.w.tick()
        before = self.bytes_of(t)
        self.arrive(f"{t}/{UHD_FILE}")
        with mock.patch("automatic.nfo.writer.os.replace", side_effect=OSError("crash")):
            self.assertEqual(self.w.tick(), 0)
        self.assertEqual(self.bytes_of(t), before)
        self.assertEqual([n for n in os.listdir(self.paths.to_host(t)) if n.endswith(".magnet-tmp")], [])
        self.assertEqual(self.w.tick(), 0)                     # retried a minute later, not now
        self.now += 61
        self.assertEqual(self.w.tick(), 1)
        self.assertEqual(len(read_doc(self.nfo(t)).versions), 2)

    def test_an_unchanged_doc_is_not_rewritten(self):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        before, mtime = self.bytes_of(t), os.stat(self.nfo(t)).st_mtime_ns
        self.now += 3600
        self.store.nfo_enqueue(*queue.process(t, f"{t}/{HD_FILE}", "nfo-written"))
        self.assertEqual(self.w.tick(), 0)
        self.assertEqual((self.bytes_of(t), os.stat(self.nfo(t)).st_mtime_ns), (before, mtime))
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})
        self.assertEqual(len(self.store.nfo_links(target=t)), 1)

    def test_a_loose_movie_waits_a_day(self):
        self.put(f"{MOVIES}/Quiet Bay (2015).mkv")
        self.store.nfo_enqueue(*queue.arrival(MOVIES, f"{MOVIES}/Quiet Bay (2015).mkv", "", "", "", "sorter",
                                              loose=True))
        self.assertEqual(self.w.tick(), 0)
        (r,) = self.rows().values()
        self.assertEqual((r["state"], r["due"]), ("waiting", self.now + 86400))
        self.assertEqual(self.lib.calls, [])

    # -- one item, one .nfo (hub guards, 12-22) ----------------------------------------------
    def attention(self, prefix):
        return [v for k, v in (self.store.get("attention.posted") or {}).items() if k.startswith(prefix)]

    def test_a_movie_whose_parts_sit_in_two_folders_gets_no_nfo_until_cleared(self):
        here, other = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay Old"
        self.lib.answers[HD_FILE] = streams(folders=(here, other))
        t = self.arrive(f"{here}/{HD_FILE}", infohash=H1)
        self.w.tick()
        self.assertFalse(os.path.exists(self.nfo(t)))
        (a,) = self.attention("nfo-split-")
        self.assertIn("Quiet Bay Old", a["detail"])
        self.assertEqual({r["state"] for r in self.rows().values()}, {"waiting"}, "its magnet waits, not lost")
        self.store.put("nfo.split_ok", [t])
        self.now += 86400
        self.w.tick()
        self.assertEqual(read_doc(self.nfo(t)).links[0].infohash, H1)
        self.assertEqual(self.attention("nfo-split-"), [])

    def test_hdr_and_dv_from_plexs_streams_are_recorded_as_evidenced(self):
        self.lib.answers[UHD_FILE] = UHD
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.w.tick()
        doc = read_doc(self.nfo(t))
        self.assertEqual(doc.versions[0].quality.states, "hdr:evidenced, dv:evidenced")
        self.assertEqual(doc.links[0].quality.states, "", "a link's own quality is its name's")

    def test_the_default_audio_language_from_plex_is_recorded_as_evidenced(self):
        self.lib.answers[HD_FILE] = streams(language="fr")
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        q = read_doc(self.nfo(t)).versions[0].quality
        self.assertEqual((q.language, q.states), ("fr", "hdr:evidenced, dv:evidenced, language:evidenced"))
        self.assertEqual(read_doc(self.nfo(t)).links[0].quality.language, "", "a link's own quality is its name's")

    def test_a_profile_5_file_records_no_hdr10(self):
        from dataclasses import replace
        p5 = replace(UHD, dovi_profile=5, dovi_compat=0, color_trc="smpte2084")
        plain = UHD_FILE.replace(" HDR10", "")
        self.lib.answers[plain] = p5
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{plain}", infohash=H1)
        self.w.tick()
        q = read_doc(self.nfo(t)).versions[0].quality
        self.assertEqual((q.hdr, q.dv, q.states), ("none", "true", "hdr:evidenced, dv:evidenced"))

    def test_a_stated_hdr10_the_streams_do_not_prove_is_kept_but_not_evidenced(self):
        from dataclasses import replace
        self.lib.answers[UHD_FILE] = replace(UHD, dovi_profile=5, dovi_compat=0)
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.w.tick()
        q = read_doc(self.nfo(t)).versions[0].quality
        self.assertEqual((q.hdr, q.states), ("HDR10", "dv:evidenced"))

    def test_a_skipped_folder_gets_no_nfo_and_its_rows_wait(self):
        t = f"{MOVIES}/Quiet Bay (2015)"
        self.store.put("nfo.skip", [t])
        self.lib.answers[HD_FILE] = streams()
        self.arrive(f"{t}/{HD_FILE}", infohash=H1)
        self.w.tick()
        self.assertFalse(os.path.exists(self.nfo(t)))
        self.assertEqual({r["state"] for r in self.rows().values()}, {"waiting"}, "its magnet waits, not lost")
        self.assertEqual(self.lib.calls, [], "a skipped folder costs Plex nothing")
        self.store.put("nfo.skip", [])
        self.now += 86400
        self.w.tick()
        self.assertEqual(read_doc(self.nfo(t)).links[0].infohash, H1)

    def test_a_show_plex_lists_in_two_folders_gets_no_tvshow_nfo(self):
        show = f"{TV}/Example Show"
        ep = "Example Show - S01E01 - Pilot [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        self.lib.answers[ep] = streams(folders=(show, f"{TV}/Example Show Classic"))
        t = self.arrive(f"{show}/Season 01/{ep}")
        self.w.tick()
        self.assertFalse(os.path.exists(self.nfo(t, "tvshow.nfo")))
        self.assertEqual(len(self.attention("nfo-split-")), 1)

    def test_no_second_nfo_for_ids_another_folder_already_has(self):
        first, again = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay Copy (2015)"
        self.lib.answers[HD_FILE] = streams()
        self.arrive(f"{first}/{HD_FILE}")
        self.w.tick()
        self.assertTrue(os.path.exists(self.nfo(first)))
        self.arrive(f"{again}/{HD_FILE}")
        self.w.tick()
        self.assertFalse(os.path.exists(self.nfo(again)))
        (a,) = self.attention("nfo-split-")
        self.assertIn("Quiet Bay (2015)", a["detail"])
        self.store.put("nfo.split_ok", [again])
        self.now += 86400
        self.w.tick()
        self.assertTrue(os.path.exists(self.nfo(again)))

    def test_a_film_and_a_show_with_the_same_number_are_two_titles(self):
        """TMDB counts films and shows apart, so both can have its number 11. Whichever comes first."""
        from dataclasses import replace
        ep = "Example Show (2009) - S01E01 - Pilot [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
        for n, first in enumerate(("film", "show")):
            with self.subTest(first=first):
                film, show = f"{MOVIES}/Quiet Bay {n} (2015)", f"{TV}/Example Show {n} (2009)"
                video = HD_FILE.replace("Quiet Bay", f"Quiet Bay {n}")
                part = ep.replace("Example Show", f"Example Show {n}")
                self.lib.answers[video] = streams(plex_title=f"Quiet Bay {n}", guids=(f"imdb://tt000010{n}", f"tmdb://1{n}"))
                self.lib.answers[part] = replace(streams(guids=()), show_title=f"Example Show {n}", show_year=2009,
                                                 show_guids=(f"imdb://tt000020{n}", f"tmdb://1{n}"))
                todo = [f"{film}/{video}", f"{show}/Season 01/{part}"]
                for path in todo if first == "film" else todo[::-1]:
                    self.arrive(path)
                    self.w.tick()
                self.assertEqual((os.path.exists(self.nfo(film)), os.path.exists(self.nfo(show, "tvshow.nfo"))), (True, True))
                self.assertEqual(self.attention("nfo-split-"), [])

    def test_an_existing_nfo_keeps_updating_whatever_its_ids(self):
        first = f"{MOVIES}/Quiet Bay (2015)"
        self.lib.answers[HD_FILE] = streams()
        self.lib.answers[UHD_FILE] = UHD
        self.arrive(f"{first}/{HD_FILE}")
        self.w.tick()
        self.arrive(f"{first}/{UHD_FILE}")
        self.w.tick()
        self.assertEqual(len(read_doc(self.nfo(first)).versions), 2)
        self.assertEqual(self.attention("nfo-split-"), [])

    # -- evidence (W1 Task 18) -----------------------------------------------------------
    CUT = "Quiet.Bay.2015.1080p.BluRay.x264-OTHER"

    def with_search_link(self, name=CUT, states=None):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        found = {"infohash": H2, "uri": f"magnet:?xt=urn:btih:{H2}", "name": name, "kind": "movie", "covers": "",
                 "size": 9, "found": {"how": "search", "site": "s1", "at": "x"},
                 "states": states or {"resolution": "stated", "audio": "unknown", "atmos": "unknown"}}
        self.store.nfo_enqueue(*queue.link(t, "", found))
        self.w.tick()
        return t

    def evidence(self, t, attrs, name="", h=H2, at="2026-12-22T09:00:00-07:00"):
        payload = {"name": name, "attrs": {a: {"value": v, "source": "mediainfo"} for a, v in attrs.items()}, "at": at}
        self.store.nfo_enqueue(*queue.evidence(t, h, payload))
        self.w.tick()
        return next(ln for ln in read_doc(self.nfo(t)).links if ln.infohash == h)

    def test_a_link_row_records_its_states(self):
        t = self.with_search_link()
        ln = next(ln for ln in read_doc(self.nfo(t)).links if ln.infohash == H2)
        self.assertEqual(ln.states, "resolution:stated, audio:unknown, atmos:unknown")

    def test_evidence_fills_only_unknowns(self):
        t = self.with_search_link()
        ln = self.evidence(t, {"atmos": "true", "resolution": "2160p"})
        self.assertEqual((ln.quality.atmos, ln.quality.resolution), ("true", "1080p"), "a stated value is kept")
        self.assertEqual(ln.states, "resolution:stated, audio:unknown, atmos:evidenced")

    def test_frame_rate_scan_and_language_findings_are_kept_but_never_learned(self):
        # Torrents' Task 21 reader (12-22): MediaInfo's frame rate, scan type and audio languages.
        t = self.with_search_link()
        ln = self.evidence(t, {"fps": "50.000", "scan": "interlaced", "language": "fr,en"})
        self.assertEqual((ln.quality.fps, ln.quality.scan, ln.quality.language), ("50.000", "interlaced", "fr,en"))
        self.assertEqual(ln.states, "resolution:stated, audio:unknown, atmos:unknown, language:evidenced, fps:evidenced")
        self.assertEqual(self.store.get("nfo.learned") or {}, {}, "the learned table is the floor's only")

    def test_a_releases_own_year_and_ids_are_kept_never_learned(self):
        t = self.with_search_link()
        ln = self.evidence(t, {"year": "2016", "imdb": "tt0000001", "tvdb": "100001"})
        self.assertEqual(ln.ids, "year:2016, imdb:tt0000001, tvdb:100001")
        ln = self.evidence(t, {"year": "1985", "tvdb": "100002"}, at="2026-12-22T10:00:00-07:00")
        self.assertEqual(ln.ids, "year:2016, imdb:tt0000001, tvdb:100001", "the first finding stands")
        self.assertEqual(self.store.get("nfo.learned") or {}, {})

    def header(self, t, attrs, at="2026-12-22T11:00:00-07:00"):
        payload = {"name": "", "attrs": {a: {"value": v, "source": "stream-header"} for a, v in attrs.items()}, "at": at}
        self.store.nfo_enqueue(*queue.evidence(t, H2, payload))
        self.w.tick()
        return next(ln for ln in read_doc(self.nfo(t)).links if ln.infohash == H2)

    def test_a_stream_header_is_kept_raw_and_proves_dv_either_way(self):
        t = self.with_search_link()
        ln = self.header(t, {"transfer": "smpte2084", "dv_profile": "8", "dv_compat": "1", "duration": "7260",
                             "runtime": "7260", "fps": "23.976", "audio": "TrueHD"})
        self.assertEqual(ln.header, "transfer:smpte2084, dv_profile:8, dv_compat:1, duration:7260, runtime:7260")
        self.assertEqual((ln.quality.dv, ln.quality.hdr, ln.quality.fps), ("true", "", "23.976"),
                         "hdr waits for match time: a header can't show HDR10+")
        self.assertEqual(ln.states, "resolution:stated, dv:evidenced, audio:evidenced, atmos:unknown, fps:evidenced")

    def test_a_whole_header_with_no_dv_record_proves_no_dv(self):
        t = self.with_search_link()
        self.assertEqual(self.header(t, {"transfer": "bt709", "dv_profile": "none"}).quality.dv, "false")

    def test_metadata_name_replaces_a_cut_site_title(self):
        t = self.with_search_link()
        full = "Quiet.Bay.2015.1080p.BluRay.x264.DTS-HD.MA.7.1-OTHER"
        ln = self.evidence(t, {}, name=full)
        self.assertEqual((ln.name, ln.quality.audio, ln.quality.channels), (full, "DTS-HD MA", "7.1"))
        self.assertEqual(ln.states, "resolution:stated, audio:stated, channels:stated, atmos:unknown")
        other = self.evidence(t, {}, name="Loud.Harbor.2015.1080p.BluRay.x264.DTS-HD.MA.7.1.Atmos-OTHER",
                              at="2026-12-22T10:00:00-07:00")
        self.assertEqual(other.name, full, "another film's name is never taken")

    def test_a_pack_covers_what_its_file_list_holds(self):
        self.tv_torrent()
        t = f"{TV}/Example Show"
        for key in ("S01E01", "S01E02", "S02E01", "S02E02"):
            f = f"Example Show - {key} [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"
            self.lib.answers[f] = streams(audio="aac", ch=2)
            self.arrive(f"{t}/Season {key[1:3]}/{f}", infohash=H1 if key == "S01E01" else "")
        self.w.tick()
        self.store.nfo_enqueue(*queue.link(t, "all", {
            "infohash": H2, "uri": f"magnet:?xt=urn:btih:{H2}", "name": "Example.Show.COMPLETE.1080p.WEB-DL.x264-GRP",
            "kind": "complete-series", "covers": "S01-S02", "covers_from": "name", "size": 9, "found": {"how": "search"}}))
        self.w.tick()

        def covered():
            return ["L2" in e.covered_by.split() for s in read_doc(self.nfo(t, "tvshow.nfo")).seasons for e in s.episodes]
        self.assertEqual(covered(), [True] * 4)
        for h in (H1, H2):
            self.store.nfo_enqueue(*queue.evidence(t, h, {"name": "", "attrs": {}, "at": "2026-12-22T09:00:00-07:00",
                                                          "covers": "S01,S02E02"}))
        self.w.tick()
        own, found = read_doc(self.nfo(t, "tvshow.nfo")).links
        self.assertEqual((found.covers, found.covers_from), ("S01,S02E02", "file-list"))
        self.assertEqual(covered(), [True, True, False, True])
        self.assertEqual((own.covers, own.covers_from), ("S01E01", "name"), "a download of ours says which files came from it")

    def test_a_finding_for_an_unknown_link_is_dropped(self):
        t = self.with_search_link()
        before = read_doc(self.nfo(t))
        self.store.nfo_enqueue(*queue.evidence(t, "3" * 40, {"name": "", "attrs": {"atmos": {"value": "true",
                               "source": "mediainfo"}}, "at": "2026-12-22T09:00:00-07:00"}))
        self.w.tick()
        self.assertEqual(read_doc(self.nfo(t)), before)
        self.assertIn("nfo_evidence_dropped", [e["kind"] for e in self.store.events()])

    def test_learned_table_counts_agree_and_disagree(self):
        from automatic.nfo.evidence import LEARNED_KEY
        from automatic.nfo.match import learned_key
        t = self.with_search_link()
        self.evidence(t, {"atmos": "true", "resolution": "2160p"})
        self.assertEqual(self.store.get(LEARNED_KEY), {learned_key("OTHER", "BluRay", "atmos"): {"true": 1}},
                         "only what the name left out teaches; the stated resolution does not")

    def test_w4_rows_update_links_checks_history_and_search(self):
        from automatic.nfo.types import Check
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        found = {"infohash": H2, "uri": f"magnet:?xt=urn:btih:{H2}", "name": "Quiet.Bay.2015.1080p.BluRay.x264-OTHER",
                 "kind": "movie", "covers": "", "size": 9, "found": {"how": "search", "site": "s1", "at": "x"}}
        rows = [queue.link(t, "", found)]
        for i in range(10):
            rows.append(queue.check(t, H1, Check(f"2026-12-{i + 10:02d}T00:00:00+00:00", i, 0, 0, 3, "scrape", 1),
                                    "alive", 0.5))
        rows += [queue.abandon(t, H2, "dead-a-month", "2026-12-20T00:00:00+00:00", "2027-06-20T00:00:00+00:00"),
                 queue.search(t, "", "2026-12-20T10:00:00+00:00", "no-match", "2026-12-27T10:00:00+00:00")]
        for row in rows:
            self.store.nfo_enqueue(*row)
        self.w.tick()
        doc = read_doc(self.nfo(t))
        self.assertEqual([ln.infohash for ln in doc.links], [H1])
        self.assertEqual(len(doc.links[0].checks), 8)
        self.assertEqual(doc.links[0].checks[0].seeders, 9)
        self.assertEqual((doc.links[0].status, doc.links[0].odds), ("alive", 0.5))
        self.assertEqual([(h.infohash, h.status, h.reason, h.id) for h in doc.history],
                         [(H2, "abandoned", "dead-a-month", "L2")])
        self.assertEqual((doc.versions[0].search.result, doc.versions[0].search.next),
                         ("no-match", "2026-12-27T10:00:00+00:00"))
        self.assertEqual([(r["link_id"], r["status"]) for r in self.store.nfo_links(target=t)],
                         [("L1", "alive"), ("L2", "dead-a-month")], "kept for the monthly recheck")

    def test_the_rules_that_judged_a_search_and_a_link_are_kept_and_renewed(self):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        found = {"infohash": H2, "uri": f"magnet:?xt=urn:btih:{H2}", "name": "Quiet.Bay.2015.1080p.BluRay.x264-OTHER",
                 "kind": "movie", "covers": "", "size": 9, "match": "exact", "rules": 1, "found": {"how": "search"}}
        self.store.nfo_enqueue(*queue.link(t, "", found))
        self.store.nfo_enqueue(*queue.search(t, "", "2026-12-20T10:00:00+00:00", "matched", "", 1))
        self.w.tick()
        doc = read_doc(self.nfo(t))
        self.assertEqual((doc.links[1].rules, doc.versions[0].search.rules), (1, 1))
        doc.links[1].states = "source:unknown, audio:evidenced, edition:unknown"
        with open(self.nfo(t), "wb") as f:
            f.write(render(doc))
        st = os.stat(self.nfo(t))
        self.store.nfo_enqueue(*queue.reread(t, f"{t}/movie.nfo", size=st.st_size, mtime=int(st.st_mtime)))
        self.store.nfo_enqueue(*queue.rejudge(t, H2, "better", 2, {"source": "stated", "audio": "stated", "hdr": "unknown"}))
        self.w.tick()
        ln = read_doc(self.nfo(t)).links[1]
        self.assertEqual((ln.match, ln.rules), ("better", 2))
        self.assertEqual(set(ln.states.split(", ")), {"source:stated", "audio:evidenced", "hdr:unknown"},
                         "what was proved stays, the older rules' other words go")
        self.store.nfo_enqueue(*queue.rejudge(t, H2, "exact", 3))
        self.w.tick()
        self.assertEqual(read_doc(self.nfo(t)).links[1].states, ln.states, "a row with none leaves them")

    def test_fps_is_plexs_frame_rate_and_scan_is_separate(self):
        for fps, scan, want in (("23.976", "progressive", ("23.976", "progressive")),
                                ("29.970", "interlaced", ("29.970", "interlaced")),
                                ("25", "mbaff", ("25", "")), ("", "", ("", ""))):
            self.setUp()
            self.lib.answers[HD_FILE] = streams(fps=fps, scan=scan)
            t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
            self.w.tick()
            q = read_doc(self.nfo(t)).versions[0].quality
            self.assertEqual((q.fps, q.scan), want)

    # -- files Plex will never list ----------------------------------------------------------------
    def test_tv_extras_folder_file_is_listed_without_waiting(self):
        rel = "Season 01/Deleted Scenes/Example Show - S01E01 - Cut Scene.mkv"
        t = self.arrive(f"{TV}/Example Show/{rel}")
        self.assertEqual(self.w.tick(), 1)
        doc = read_doc(self.nfo(t, "tvshow.nfo"))
        self.assertEqual(([e.file for e in doc.extras], [s.episodes for s in doc.seasons]), ([rel], []))
        self.assertEqual(self.lib.calls, [], "Plex is not asked about an extras folder")

    def test_tv_extras_never_become_episodes(self):
        # The hub, 12-22: an "Extras" folder named in words, a Season folder under Featurettes, and a
        # pack's films (no episode number) are all extras, never episodes.
        show = f"{TV}/Example Show"
        rels = ["Book 1b - Extras/Example Show S01E01 Pilot With Commentary (480p).mp4",
                "Featurettes/Season 1/Example Show S01E02 Behind It.mkv",
                "Example Show Season 5 S05 Part 2 Movies WEB-DL-GRP/Movie.1.Example.Show.Big.Score.2007.1080p.mkv"]
        for rel in rels:
            t = self.arrive(f"{show}/{rel}")
        os.utime(self.paths.to_host(f"{show}/{rels[2]}"), (self.now - 2 * 86400,) * 2)    # Plex had its chance
        self.lib.absent = {r.rsplit("/", 1)[-1] for r in rels}
        self.w.tick()
        doc = read_doc(self.nfo(t, "tvshow.nfo"))
        self.assertEqual((sorted(e.file for e in doc.extras), [s.episodes for s in doc.seasons]), (sorted(rels), []))
        self.assertEqual([c for c in self.lib.calls if "Extras" in str(c) or "Featurettes" in str(c)], [],
                         "Plex is not asked about an extras folder")

    def test_a_show_takes_its_title_and_year_from_its_folder(self):
        # Torrents (12-22): the title kept the folder's year ("Example Show (2016)") and the year was empty.
        for folder, want in (("Example Show (2016)", ("Example Show", 2016)), ("Quiet Bay Show", ("Quiet Bay Show", None))):
            ep = "Example Show (2016) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"
            self.lib.answers[ep] = streams()
            t = self.arrive(f"{TV}/{folder}/Season 01/{ep}")
            self.w.tick()
            doc = read_doc(self.nfo(t, "tvshow.nfo"))
            self.assertEqual((doc.title, doc.year), want, folder)

    def test_a_doc_written_with_the_folders_year_in_its_title_is_corrected(self):
        ep = "Example Show (2016) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"
        self.lib.answers[ep] = streams()
        t = self.arrive(f"{TV}/Example Show (2016)/Season 01/{ep}")
        self.w.tick()
        p = self.nfo(t, "tvshow.nfo")
        for title, want in (("Example Show (2016)", ("Example Show", 2016)), ("Example Show: Redux", ("Example Show: Redux", None))):
            doc = read_doc(p)
            doc.title, doc.year = title, None
            with open(p, "wb") as f:
                f.write(render(doc))
            self.store.nfo_enqueue(*queue.reread(t, p))
            self.now += 60
            self.w.tick()
            doc = read_doc(p)
            self.assertEqual((doc.title, doc.year), want, "the old reading is corrected; a title set by hand stays")

    def test_a_cut_numbered_only_by_its_season_folder_is_that_seasons_episode(self):
        # Torrents (12-22): "E01 - <Show> S01 Film Cut" and "02 <Arc> Film Cut" in a Season folder parsed as
        # no episode, so whole-season and arc cuts became extras. Plex's scanner numbers them E01 and E02.
        show = f"{TV}/Example Show (2019)"
        eps = ["Season 01/E01 - Example Show S01 Film Cut - The Whole Story v2 2160p.mkv",
               "Season 03/E01- Example Show S03 Film Cut - The End 2160p.mkv",
               "Season 2/02 The Long Arc Film Cut 2160P.mkv",
               "Season 2/05 - A Single Episode 2160p.mkv"]
        extras = ["Season 2/2016 Reunion Special 1080p.mkv", "01 - Loose Clip.mkv", "Featurettes/01 - Making Of.mkv"]
        for rel in eps + extras:
            self.lib.answers[rel.rsplit("/", 1)[-1]] = streams()
            t = self.arrive(f"{show}/{rel}")
        self.w.tick()
        doc = read_doc(self.nfo(t, "tvshow.nfo"))
        self.assertEqual(sorted((e.key, e.file) for s in doc.seasons for e in s.episodes),
                         sorted(zip(("S01E01", "S03E01", "S02E02", "S02E05"), eps)))
        self.assertEqual(sorted(e.file for e in doc.extras), sorted(extras), "a 4-digit start, a loose file, an extras folder")

    def test_a_cut_written_as_an_extra_before_12_22_moves_into_its_season(self):
        show = f"{TV}/Example Show (2019)"
        rel = "Season 01/E01 - Example Show S01 Film Cut - The Whole Story v2 2160p.mkv"
        self.lib.answers[rel.rsplit("/", 1)[-1]] = streams()
        t = self.arrive(f"{show}/{rel}")
        self.w.tick()
        p = self.nfo(t, "tvshow.nfo")
        doc = read_doc(p)
        doc.extras, doc.seasons = list(doc.seasons[0].episodes), []
        doc.extras[0].key = ""
        with open(p, "wb") as f:
            f.write(render(doc))
        self.store.nfo_enqueue(*queue.process(t, f"{show}/{rel}", "sweep"))
        self.now += 60
        self.w.tick()
        doc = read_doc(p)
        self.assertEqual(([e.key for s in doc.seasons for e in s.episodes], doc.extras), (["S01E01"], []))

    def test_a_season_plus_extras_pack_folder_holds_episodes(self):
        rel = "Example Show (2016) Season 1 S01 + Extras (1080p WEB-DL x265 GRP)/Example Show (2016) - S01E01 - Pilot.mkv"
        self.lib.answers[rel.rsplit("/", 1)[1]] = streams()
        t = self.arrive(f"{TV}/Example Show (2016)/{rel}")
        self.w.tick()
        doc = read_doc(self.nfo(t, "tvshow.nfo"))
        self.assertEqual(([e.file for s in doc.seasons for e in s.episodes], doc.extras), ([rel], []))

    def test_a_name_only_entry_is_rewritten_once_plex_lists_it(self):
        # The hub, 12-22: Plex can miss a file for a day, and a name-only entry kept for good is a
        # silent quality loss. Once Plex's index lists the file, it is written again, with streams.
        ep = "Example Show (2016) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"
        relay = f"{TV}/Example Show (2016)/Season 01/{ep}"
        t = self.arrive(relay)
        self.lib.absent = {ep}
        self.w.tick()
        entry = lambda: read_doc(self.nfo(t, "tvshow.nfo")).seasons[0].episodes[0]
        self.assertEqual((entry().quality.hdr, entry().quality.dv), ("", ""), "from its name: unknown")
        self.assertEqual(list(self.store.get("nfo.name_only", {})), [relay])
        self.lib.absent, self.lib.answers[ep] = set(), streams()
        self.now += 1800
        self.w.tick()
        self.assertEqual(entry().quality.dv, "", "Plex's index is read at most hourly")
        self.now += 1900
        self.w.tick()
        self.assertEqual((entry().quality.hdr, entry().quality.dv), ("none", "false"), "now from Plex's streams")
        self.assertEqual(self.store.get("nfo.name_only", {}), {})
        self.now += 7200
        self.w.tick()
        refresh = [r for r in self.rows().values() if json.loads(r["body"]).get("reason") == "plex-listed"]
        self.assertEqual(len(refresh), 1, "once")

    def test_a_name_only_entry_is_still_rewritten_after_its_file_moved(self):
        a, b = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay Redux (2015)"
        ways = {"a note": (f"{b}/{HD_FILE}", lambda: self.store.nfo_enqueue(*queue.moved(b, f"{a}/{HD_FILE}", f"{b}/{HD_FILE}", False))),
                "its folder": (f"{b}/{HD_FILE}", lambda: self.store.nfo_enqueue(*queue.moved(a, a, b, True)))}
        for way, (dest, say) in ways.items():
            with self.subTest(way):
                self.setUp()
                self.lib.answers[HD_FILE] = streams()
                self.arrive(f"{a}/{HD_FILE}")
                self.w.tick()
                self.store.put("nfo.name_only", {f"{a}/{HD_FILE}": {"target": a, "kind": "movie"}, f"{a} II/x.mkv": {"target": f"{a} II", "kind": "movie"}})
                self.move(*((a, b) if way == "its folder" else (f"{a}/{HD_FILE}", dest)))
                say()
                self.w.tick()
                target = Roots([MOVIES], [TV]).target(dest)[0]
                self.assertEqual(self.store.get("nfo.name_only"), {dest: {"target": target, "kind": "movie"}, f"{a} II/x.mkv": {"target": f"{a} II", "kind": "movie"}})

    def test_a_name_only_entry_waits_while_plex_does_not_list_it(self):
        ep = "Example Show (2016) - S01E02 - Two [WEBDL-1080p][EAC3 5.1][h264]-GRP.mkv"
        relay = f"{TV}/Example Show (2016)/Season 01/{ep}"
        self.arrive(relay)
        self.lib.absent = {ep}
        for _ in range(3):
            self.w.tick()
            self.now += 4000
        self.assertEqual(list(self.store.get("nfo.name_only", {})), [relay])
        self.assertEqual([r for r in self.rows().values() if json.loads(r["body"]).get("reason") == "plex-listed"], [])
        os.remove(self.paths.to_host(relay))
        self.w.tick()
        self.assertEqual(self.store.get("nfo.name_only", {}), {}, "a file gone has its own rows")

    def test_file_missing_from_the_full_index_is_described_from_its_name(self):
        old = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        new = self.arrive(f"{MOVIES}/Sky-Hook (2011)/Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv")
        os.utime(self.paths.to_host(f"{new}/Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv"), (self.now, self.now))
        self.lib.absent = {HD_FILE, "Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv"}
        self.assertEqual(self.w.tick(), 1)
        self.assertEqual([v.file for v in read_doc(self.nfo(old)).versions], [HD_FILE], "Plex had its chance")
        self.assertFalse(os.path.exists(self.nfo(new)), "a new file may still be scanned: it waits")

    def test_a_films_extras_get_no_version(self):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/Featurettes/Making Of.mkv")
        self.w.tick()
        self.assertEqual([v.file for v in read_doc(self.nfo(t)).versions], [HD_FILE])
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})

    # -- someone else's library: collection folders --------------------------------------------
    def test_folder_with_two_films_gets_no_movie_nfo(self):
        t = self.arrive(f"{MOVIES}/Two Films/Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv")
        self.arrive(f"{MOVIES}/Two Films/Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv")
        self.assertEqual(self.w.tick(), 0)
        self.assertFalse(os.path.exists(self.nfo(t)))
        self.assertEqual({(r["state"], r["due"]) for r in self.rows().values()}, {("waiting", self.now + 86400)})
        self.assertEqual(self.store.get("nfo.needs_folder"), {t: self.now})
        self.w.tick()
        self.assertEqual(len([e for e in self.store.events() if e["kind"] == "nfo_needs_folder"]), 1, "said once")

    def test_a_folder_of_one_films_editions_is_one_film(self):
        # The design (hub, 12-22): files Plex matches to one movie are editions of one film, however their
        # names differ ("Quiet Bay" and "Quiet Bay - The Long Cut"), and one movie.nfo holds them as versions.
        a = "Quiet Bay (2015) {edition-Theatrical} [2160p UHD BluRay HEVC 10bit AAC 7.1].mkv"
        b = "Quiet Bay - The Long Cut (2015) {edition-Long Cut} [2160p WEBRip HEVC 10bit AAC 5.1].mkv"
        self.lib.answers[a] = streams(guids=("imdb://tt0000001", "tmdb://11"))
        self.lib.answers[b] = streams(guids=("tmdb://11", "imdb://tt0000001"))
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{a}")
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/{b}")
        self.w.tick()
        self.assertEqual(sorted(v.edition for v in read_doc(self.nfo(t)).versions), ["Long Cut", "Theatrical"])
        self.assertEqual(self.store.get("nfo.needs_folder") or {}, {})

    def test_films_plex_tells_apart_or_has_not_listed_stay_held(self):
        a = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"
        b = "Quiet Bay - The Sequel (2015) [1080p WEB-DL x264 AAC 2.0].mkv"
        for answer in (streams(guids=("imdb://tt0000002", "tmdb://12")), None):
            self.lib.answers[a], self.lib.answers[b] = streams(guids=("imdb://tt0000001", "tmdb://11")), answer
            t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{a}")
            self.arrive(f"{MOVIES}/Quiet Bay (2015)/{b}")
            self.w.tick()
            self.assertFalse(os.path.exists(self.nfo(t)), answer)
            self.assertIn(t, self.store.get("nfo.needs_folder"))

    def test_asking_plex_about_a_folder_waits_for_a_tick_with_calls_left(self):
        a = "Quiet Bay (2015) {edition-Theatrical} [2160p UHD BluRay HEVC 10bit AAC 7.1].mkv"
        b = "Quiet Bay - The Long Cut (2015) {edition-Long Cut} [2160p WEBRip HEVC 10bit AAC 5.1].mkv"
        self.lib.answers[a] = self.lib.answers[b] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{a}")
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/{b}")
        self.w.plex_calls = 1
        self.w.tick()
        self.assertEqual({r["state"] for r in self.rows().values()}, {"queued"}, "not held: asked next tick")
        self.w.plex_calls = 40
        self.w.tick()
        self.assertEqual(len(read_doc(self.nfo(t)).versions), 2)

    def test_film_folder_inside_a_collection_folder_gets_its_nfo(self):
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Bay Collection/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.assertEqual(t, f"{MOVIES}/Bay Collection/Quiet Bay (2015)")
        self.assertEqual(self.w.tick(), 1)
        self.assertEqual([v.file for v in read_doc(self.nfo(t)).versions], [HD_FILE])
        self.assertEqual(self.store.nfo_item(t)["kind"], "movie")

    def test_collection_folder_gets_no_nfo(self):
        self.lib.answers[HD_FILE] = streams()
        self.put(f"{MOVIES}/Bay Collection/Quiet Bay (2015)/{HD_FILE}")
        t = self.arrive(f"{MOVIES}/Bay Collection/Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv")
        self.assertEqual(t, f"{MOVIES}/Bay Collection")
        self.w.tick()
        self.assertFalse(os.path.exists(self.nfo(t)))
        self.assertIn(t, self.store.get("nfo.needs_folder"))

    def test_a_dead_a_month_link_is_rechecked_until_its_date_and_can_come_back(self):
        from automatic.nfo.types import Check
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        self.w.tick()
        until = dt.datetime.fromtimestamp(self.now + 90 * 86400, dt.timezone.utc).isoformat()
        past = dt.datetime.fromtimestamp(self.now - 86400, dt.timezone.utc).isoformat()
        for h, name in ((H2, "OTHER"), (H3, "THIRD"), (H4, "FOURTH")):
            self.store.nfo_enqueue(*queue.link(t, "", {"infohash": h, "uri": f"magnet:?xt=urn:btih:{h}",
                                                      "name": f"Quiet.Bay.2015.1080p.BluRay.x264-{name}",
                                                      "kind": "movie", "covers": "", "size": 9,
                                                      "found": {"how": "search", "site": "s1", "at": "x"}}))
        for row in (queue.abandon(t, H2, "dead-a-month", "2026-12-20T00:00:00+00:00", until),
                    queue.abandon(t, H3, "wrong", "2026-12-20T00:00:00+00:00", ""),
                    queue.abandon(t, H4, "dead-a-month", "2026-06-20T00:00:00+00:00", past)):
            self.store.nfo_enqueue(*row)
        self.w.tick()
        got = {r["infohash"]: (r["status"], r["recheck_until"]) for r in self.store.nfo_links(target=t)}
        self.assertEqual(sorted(got), [H1, H2], "wrong and expired links stay out")
        self.assertEqual(got[H2], ("dead-a-month", until))
        self.store.nfo_enqueue(*queue.check(t, H2, Check("2027-01-20T00:00:00+00:00", 0, 0, 0, 3, "scrape", 1),
                                            "no-seeders", 0.0))
        self.w.tick()
        doc = read_doc(self.nfo(t))
        (h2,) = [h for h in doc.history if h.infohash == H2]
        self.assertEqual((h2.status, len(h2.checks)), ("abandoned", 1), "a recheck is kept on the history link")
        self.store.nfo_enqueue(*queue.check(t, H2, Check("2027-02-20T00:00:00+00:00", 5, 0, 0, 3, "scrape", 1),
                                            "alive", 0.6))
        self.w.tick()
        doc = read_doc(self.nfo(t))
        back = [ln for ln in doc.links if ln.infohash == H2]
        self.assertEqual([(ln.status, ln.reason, ln.since, ln.recheck_until) for ln in back], [("alive", "", "", "")])
        self.assertNotIn(H2, [h.infohash for h in doc.history])
        self.assertEqual({r["infohash"]: r["status"] for r in self.store.nfo_links(target=t)}[H2], "alive")


    # -- the final review's fixes ------------------------------------------------------------
    EP1 = "Example Show - S01E01 - Pilot [1080p WEB-DL x264 AAC 2.0].mkv"
    EP2 = "Example Show - S01E02 - Second [1080p WEB-DL x264 AAC 2.0].mkv"

    def test_a_link_recorded_before_a_plex_wait_reaches_the_existing_nfo(self):
        show = f"{TV}/Example Show"
        self.lib.answers[self.EP1] = streams(plex_title="Pilot", year=None)
        self.arrive(f"{show}/Season 01/{self.EP1}")
        self.w.tick()
        self.arrive(f"{show}/Season 01/{self.EP2}", infohash=H2, magnet=f"magnet:?xt=urn:btih:{H2}",
                    release="Example.Show.S01E02.1080p.WEB-DL.x264-GRP")
        self.w.tick()                      # Plex has nothing for EP2 yet: it waits, its magnet is kept
        on_disk = [ln.infohash for ln in read_doc(self.nfo(show, "tvshow.nfo")).links]
        self.assertEqual(on_disk, [H2], "the magnet is in the file, not only in memory")
        self.assertEqual([r["infohash"] for r in self.store.nfo_links(target=show)], on_disk)

    def test_an_arrival_whose_file_moved_before_it_was_written_keeps_its_magnet(self):
        a, b = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay Redux (2015)"
        self.arrive(f"{a}/{HD_FILE}", infohash=H1)
        os.makedirs(self.paths.to_host(b))
        shutil.move(self.paths.to_host(f"{a}/{HD_FILE}"), self.paths.to_host(f"{b}/{HD_FILE}"))
        self.store.nfo_enqueue(*queue.moved(b, f"{a}/{HD_FILE}", f"{b}/{HD_FILE}", False))
        self.lib.answers[HD_FILE] = streams()
        self.now += 1
        self.w.tick()
        self.assertEqual([ln.infohash for ln in read_doc(self.nfo(b)).links], [H1])

    def test_a_move_that_absorbs_an_arrival_first_leaves_it_written(self):
        a, b = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay Redux (2015)"
        self.lib.answers[HD_FILE] = streams()
        self.store.nfo_enqueue(*queue.reread(b, f"{b}/movie.nfo"))        # folder b's rows come first
        self.arrive(f"{a}/{HD_FILE}", infohash=H1)
        os.makedirs(self.paths.to_host(b), exist_ok=True)
        shutil.move(self.paths.to_host(f"{a}/{HD_FILE}"), self.paths.to_host(f"{b}/{HD_FILE}"))
        self.store.nfo_enqueue(*queue.moved(b, f"{a}/{HD_FILE}", f"{b}/{HD_FILE}", False))
        self.w.tick()
        self.assertEqual([ln.infohash for ln in read_doc(self.nfo(b)).links], [H1])
        self.assertEqual({r["kind"]: r["state"] for r in self.rows().values()}["arrival"], "written",
                         "the folder it left does not apply it again")

    def test_while_someone_streams_only_the_backlog_waits(self):
        playing = [True]
        self.w = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), self.lib, self.qb, self.events.append,
                           clock=lambda: self.now, paths=self.paths, streaming=lambda: playing[0])
        self.lib.answers.update({HD_FILE: streams(), UHD_FILE: UHD})
        old = self.put(f"{MOVIES}/Sky-Hook (2011)/{HD_FILE.replace('Quiet Bay (2015)', 'Sky-Hook (2011)')}")
        self.lib.answers[_base_name(old)] = streams(guids=("imdb://tt0000002",))
        self.store.nfo_enqueue(*queue.process(f"{MOVIES}/Sky-Hook (2011)", old, "sweep"))
        new = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.w.tick()
        states = {r["target"]: r["state"] for r in self.rows().values()}
        self.assertEqual(states, {f"{MOVIES}/Sky-Hook (2011)": "queued", new: "written"},
                         "a new arrival is written; the sweep's backlog waits for the stream to end")
        playing[0] = False
        self.w.tick()
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})

    def test_a_long_backlog_never_hides_an_arrival_during_a_stream(self):
        self.w = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), self.lib, self.qb, self.events.append,
                           clock=lambda: self.now, paths=self.paths, streaming=lambda: True, batch_folders=1)
        for n in range(60):                            # more than one tick looks at
            t = f"{MOVIES}/Sky-Hook {n} (2011)"
            self.store.nfo_enqueue(*queue.process(t, f"{t}/a.mkv", ("sweep", "again")[n % 2]))
        self.lib.answers[UHD_FILE] = UHD
        new = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}", infohash=H1)
        self.assertEqual(self.w.tick(), 1)
        self.assertEqual({r["target"] for r in self.rows().values() if r["state"] == "written"}, {new})

    def test_a_new_nfo_is_listed_before_it_is_created(self):
        created = os.path.join(self.tmp, "nfo-created.jsonl")
        self.w = NfoWriter(self.store, lambda: Roots([MOVIES], [TV]), self.lib, self.qb, self.events.append,
                           clock=lambda: self.now, paths=self.paths, created_log=created)
        self.lib.answers.update({HD_FILE: streams(), UHD_FILE: UHD})
        replace, seen = os.replace, []

        def watched(src, dst):                         # what the list holds as each .nfo lands
            with open(created) as f:
                seen.append((dst, [json.loads(line)["path"] for line in f]))
            replace(src, dst)
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        with mock.patch("automatic.nfo.writer.os.replace", watched):
            self.w.tick()
        self.assertEqual(seen, [(self.nfo(t), [f"{t}/movie.nfo"])], "listed before it was made")
        self.arrive(f"{MOVIES}/Quiet Bay (2015)/{UHD_FILE}")
        self.w.tick()                                  # the same movie.nfo again: no second line
        sky = "Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv"
        self.lib.answers[sky] = streams(plex_title="Sky-Hook", year=2011, guids=("imdb://tt0000002",))
        t2 = self.arrive(f"{MOVIES}/Sky-Hook (2011)/{sky}")
        with mock.patch("automatic.nfo.writer.os.replace", side_effect=OSError("disk full")):
            self.w.tick()                              # the write fails after its line
        self.assertFalse(os.path.exists(self.nfo(t2)))
        with open(created) as f:
            lines = [json.loads(line) for line in f]
        self.assertEqual([x["path"] for x in lines], [f"{t}/movie.nfo", f"{t2}/movie.nfo"])
        self.assertEqual(lines[0]["at"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now)))

    def test_a_missing_file_waits_before_its_arrival_fails(self):
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}", infohash=H1)
        os.remove(self.paths.to_host(f"{t}/{HD_FILE}"))
        self.w.tick()
        self.assertEqual({r["state"] for r in self.rows().values()}, {"waiting"}, "a move may still claim it")
        for _ in range(len(READY_WAITS_MIN)):
            self.now += 86400
            self.w.tick()
        self.assertEqual({r["state"] for r in self.rows().values()}, {"failed"})

    def test_a_folder_moved_while_an_arrival_waits_keeps_its_magnet(self):
        show, moved_to = f"{TV}/Example Show", f"{TV}/Example Show (2019)"
        self.lib.answers[self.EP1] = streams(plex_title="Pilot", year=None)
        self.arrive(f"{show}/Season 01/{self.EP1}")
        self.w.tick()
        self.arrive(f"{show}/Season 01/{self.EP2}", release="Example.Show.S01E02.1080p.WEB-DL.x264-GRP")
        self.w.tick()                                   # EP2 waits for Plex
        shutil.move(self.paths.to_host(show), self.paths.to_host(moved_to))
        self.store.nfo_enqueue(*queue.moved(show, show, moved_to, True))
        self.w.tick()
        waiting = [r for r in self.rows().values() if r["state"] == "waiting"]
        self.assertEqual([(r["target"], r["body"].count(moved_to) > 0) for r in waiting], [(moved_to, True)],
                         "the waiting row follows its folder")
        self.lib.answers[self.EP2] = streams(plex_title="Second", year=None)
        self.now += 3 * 3600
        self.w.tick()
        doc = read_doc(self.nfo(moved_to, "tvshow.nfo"))
        self.assertEqual(sorted(e.key for s in doc.seasons for e in s.episodes), ["S01E01", "S01E02"])

    def test_a_file_plex_did_not_match_claims_no_sdr(self):
        f = "Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv"
        self.lib.answers[f] = streams(year=None, title="1080p HDR10 (HEVC Main 10)", codec="hevc")
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{f}")
        self.w.tick()
        q = read_doc(self.nfo(t)).versions[0].quality
        self.assertEqual((q.hdr, q.dv), ("", ""), "its streams were not used, so HDR and DV are unknown")

    def test_a_sample_folder_or_file_does_not_take_the_films_nfo(self):
        film = f"{MOVIES}/Quiet Bay (2015)"
        self.lib.answers[HD_FILE] = streams()
        t = self.arrive(f"{film}/{HD_FILE}")
        self.put(f"{film}/Sample/quiet.bay.2015.1080p-sample.mkv")
        self.put(f"{film}/Trailer.mkv")
        self.put(f"{film}/quiet.bay.2015.1080p-sample.mkv")
        self.w.tick()
        self.assertTrue(os.path.exists(self.nfo(t)), "one film, its sample and trailer aside")
        self.assertEqual([v.file for v in read_doc(self.nfo(t)).versions], [HD_FILE])
        self.assertEqual(Roots([MOVIES], [TV]).target(f"{film}/Sample/quiet.bay.2015.1080p-sample.mkv"),
                         (film, "movie"), "a Sample folder is the film's, not a film folder")

    def test_a_long_folder_wait_does_not_use_up_the_plex_tries(self):
        t = self.arrive(f"{MOVIES}/Two Films/{HD_FILE}")
        other = self.put(f"{MOVIES}/Two Films/Sky-Hook (2011) [1080p WEB-DL x264 AAC 2.0].mkv")
        for _ in range(10):                # ten days with two films in the folder
            self.w.tick()
            self.now += 86400
        self.assertEqual({r["tries"] for r in self.rows().values()}, {0})
        os.remove(self.paths.to_host(other))
        self.lib.answers[HD_FILE] = streams()
        self.w.tick()
        self.assertTrue(self.lib.calls, "Plex is asked once the folder is one film")
        self.assertEqual(read_doc(self.nfo(t)).versions[0].quality.width, "1920")

    def test_a_fresh_copy_keeping_an_old_mtime_waits_for_plex(self):
        self.now = time.time() + 60        # the copy landed a minute ago
        rel = self.put(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        host = self.paths.to_host(rel)
        os.utime(host, (self.now - 400 * 86400, self.now - 400 * 86400))     # the mover keeps mtimes
        st = os.stat(host)
        self.store.nfo_enqueue(*queue.arrival(f"{MOVIES}/Quiet Bay (2015)", rel, "", "", "", "relay",
                                              size=st.st_size, mtime=int(st.st_mtime)))
        self.lib.absent.add(HD_FILE)       # the hour-old full index does not list it yet
        self.w.tick()
        self.assertEqual({r["state"] for r in self.rows().values()}, {"waiting"})

    def test_an_unreadable_nfo_parks_its_rows_and_its_warning_clears_once_fixed(self):
        film = f"{MOVIES}/Quiet Bay (2015)"
        self.put(f"{film}/movie.nfo", b"<movie><title>broken")
        self.lib.answers[HD_FILE] = streams()
        self.arrive(f"{film}/{HD_FILE}", infohash=H1)
        self.w.tick()
        self.assertEqual({(r["state"], r["tries"]) for r in self.rows().values()}, {("waiting", 0)})
        self.assertTrue(any(k.startswith("nfo-unreadable-") for k in self.store.get("attention.posted") or {}))
        self.assertEqual(self.bytes_of(film), b"<movie><title>broken", "left alone")
        os.remove(self.nfo(film))          # the owner removes it
        self.now += 3600
        self.w.tick()
        self.assertEqual([ln.infohash for ln in read_doc(self.nfo(film)).links], [H1], "its magnet was kept")
        self.assertFalse(any(k.startswith("nfo-unreadable-") for k in self.store.get("attention.posted") or {}))

    def test_a_row_for_a_folder_that_is_gone_fails_and_makes_no_folder(self):
        gone = f"{MOVIES}/Quiet Bay (2015)"
        self.store.nfo_enqueue(*queue.link(gone, "", {"infohash": H1, "name": "Quiet.Bay.2015.1080p.BluRay.x264-GRP",
                                                      "kind": "movie", "covers": ""}))
        self.w.tick()
        self.assertEqual([r["state"] for r in self.rows().values()], ["waiting"], "a move may still say where")
        for _ in range(len(READY_WAITS_MIN)):
            self.now += 86400
            self.w.tick()
        self.assertEqual([r["state"] for r in self.rows().values()], ["failed"])
        self.assertFalse(os.path.exists(self.paths.to_host(gone)))


class DoneOver(WriterFixture):
    """A title done over by hand (POST /v1/nfo/process, reason manual): described again, its links left as they are."""
    MASTER = "Quiet Bay (2015) [2160p BluRay AI-Enhanced x265 10bit HDR10 DTS 5.1].mkv"
    SOURCE = "Quiet.Bay.2015.1080p.BluRay.x264.DTS.5.1-GRP"
    EPISODE = "Example Show - S01E01 - One [1080p BluRay x264 DTS 5.1]-GRP.mkv"

    def setUp(self):
        super().setUp()
        self.relay, self.checker = FakeRelay(), FakeChecker()
        roots = lambda: Roots([MOVIES], [TV])
        self.hooks = NfoHooks(self.store, roots, self.paths, self.events.append)
        self.ctx = NfoContext(store=self.store, relay=self.relay, qbit=None, paths=self.paths, roots=roots, plex=None,
                              log=self.events.append, streaming=lambda: False, clock=lambda: self.now)

    def day(self, ago):
        return dt.datetime.fromtimestamp(self.now - ago * 86400, dt.timezone.utc).isoformat(timespec="seconds")

    def film(self, french=False):
        """A master, with a known record's link to what it was made from. french: its sound, which only Plex and the link tell."""
        source = self.SOURCE.replace(".1080p", ".FRENCH.1080p") if french else self.SOURCE
        return self.title(f"{MOVIES}/Quiet Bay (2015)", self.MASTER, "", "movie.nfo",
                          streams(res="4k", codec="hevc", width=3840, language="fr" * french),
                          {"name": source, "kind": "movie", "covers": "", "found": {"how": "known-record", "at": self.day(20)},
                           "for_file": self.MASTER, "made_from": {"release": source, "by": "ai"}})

    def episode(self, french=False):
        seen = dataclasses.replace(streams(plex_title="One", language="fr" * french), show_title="Example Show", show_year=2016,
                                   show_guids=("tvdb://100001",))
        return self.title(f"{TV}/Example Show (2016)", f"Season 01/{self.EPISODE}", "S01E01", "tvshow.nfo", seen,
                          {"name": f"Example.Show.S01E01{'.FRENCH' * french}.1080p.BluRay.x264.DTS.5.1-GRP", "kind": "episode", "covers": "S01E01",
                           "found": {"how": "original-download", "at": self.day(20)}})

    def title(self, t, rel, unit, nfo, seen, link):
        """A title that needs nothing: its link was checked yesterday, and it was searched for ten days ago."""
        self.lib.answers[_base_name(rel)] = seen
        self.arrive(f"{t}/{rel}")
        self.w.tick()
        self.store.nfo_enqueue(*queue.link(t, unit, {**link, "infohash": H2, "uri": f"magnet:?xt=urn:btih:{H2}", "size": 9_000_000_000}))
        for ago in (3, 2, 1):
            self.store.nfo_enqueue(*queue.check(t, H2, Check(self.day(ago), 90, 3, 500, 3, "scrape", 3), "alive", 0.99))
        self.store.nfo_enqueue(*queue.search(t, unit, self.day(10), "matched", "", RULES))
        self.store.put(META_FILES_PREFIX + H2, {"at": self.day(3), "verdict": "ok", "files": [[link["name"] + ".mkv", 9_000_000_000]]})
        self.w.tick()
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})
        self.assertEqual([e.covered_by for e in self.entries(t, nfo)], ["L1"])
        self.assertEqual(self.asked(), ([], []), "nothing is due before")
        self.store.put("nfo.expect", {f"{t}/{rel}": {"infohash": H1, "at": self.now}})      # its copy's torrent, noted late
        return t, rel, nfo

    def entries(self, t, nfo):
        doc = read_doc(self.nfo(t, nfo))
        return doc.versions if nfo == "movie.nfo" else [e for s in doc.seasons for e in s.episodes]

    def links(self, t, nfo):
        with open(self.nfo(t, nfo), encoding="utf-8") as f:
            return re.search(r"<links>[\s\S]+</links>[\s\S]+?(<history */>|</history>)", f.read())[0]

    def asked(self):
        """What the search and the check ask for at their next full looks."""
        for key in (SCAN_IDLE_KEY, FULL_KEY):
            self.store.put(key, "")
        self.store.put("nfo.search.recent", {})
        search.tick(self.ctx)
        check.tick(self.ctx, self.checker)
        return [c for c in self.relay.calls if c[0] == "upload"], self.checker.queued

    def do_over(self, t):
        self.now += 60
        self.assertEqual(self.hooks.process(t, "manual"), 1)
        before = set(self.rows())
        self.w.tick()
        self.assertEqual(set(self.rows()), before, "it queues nothing more")
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})

    def test_a_title_done_over_asks_for_no_search_and_no_check(self):
        for title in (self.film, self.episode):
            with self.subTest(title.__name__):
                self.setUp()
                t, _, nfo = title()
                score = self.store.nfo_item(t)["redownload"]
                self.do_over(t)
                self.assertEqual(self.asked(), ([], []))
                self.assertEqual([self.store.get(k) for k in levers.ASK_KEYS.values()], [None, None])
                self.assertEqual([e.covered_by for e in self.entries(t, nfo)], ["L1"])
                self.assertEqual(self.store.nfo_item(t)["redownload"], score, "a lower one would have it searched for again")

    def test_a_title_done_over_keeps_its_links_byte_for_byte(self):
        for title in (self.film, self.episode):
            with self.subTest(title.__name__):
                self.setUp()
                t, rel, nfo = title()
                links = self.links(t, nfo)
                self.assertIn(H2, links)
                name = _base_name(rel)
                self.lib.answers[name] = dataclasses.replace(self.lib.answers[name], audio_codec="eac3", audio_channels=8)
                self.do_over(t)
                self.assertEqual([(e.quality.audio, e.quality.channels) for e in self.entries(t, nfo)], [("DDP", "7.1")], "it is described again")
                self.assertEqual(self.links(t, nfo), links)

    def unlisted(self, t, rel):
        """Done over while Plex doesn't list the file, though it is on the NAS for long."""
        self.lib.absent = {_base_name(rel)}
        os.utime(self.paths.to_host(f"{t}/{rel}"), (1_700_000_000, 1_700_000_000))
        with mock.patch.object(self.w, "_plex_had_its_chance", return_value=True), mock.patch.object(self.lib, "find", return_value=None):
            self.do_over(t)

    def test_while_plex_does_not_list_the_file_its_entry_stays_as_it_is(self):
        for title in (self.film, self.episode):
            with self.subTest(title.__name__):
                self.setUp()
                t, rel, nfo = title(french=True)
                name = _base_name(rel)
                os.utime(self.paths.to_host(f"{t}/{rel}"), (1_700_000_000, 1_700_000_000))
                self.do_over(t)
                links, score = self.links(t, nfo), self.store.nfo_item(t)["redownload"]
                for fps in ("24", "25"):
                    was = self.entries(t, nfo)
                    self.assertEqual(was[0].quality.language, "fr")
                    self.unlisted(t, rel)
                    self.assertEqual(self.entries(t, nfo), was, "its name alone says less")
                    self.assertEqual(self.store.nfo_item(t)["redownload"], score, "a lower one would have it searched for again")
                    self.assertEqual(self.asked(), ([], []))
                    self.lib.absent, self.lib.answers[name] = set(), dataclasses.replace(self.lib.answers[name], frame_rate=fps)
                    self.now += 4000
                    self.w.tick()
                    self.assertNotEqual(self.entries(t, nfo), was, "once Plex lists it")
                    self.assertEqual(self.links(t, nfo), links)
                    self.assertEqual(self.asked(), ([], []))

    def test_a_file_plex_never_finishes_reading_is_looked_at_again_once(self):
        t, rel, nfo = self.film()
        links = self.links(t, nfo)
        self.unlisted(t, rel)
        self.lib.absent, self.lib.answers[_base_name(rel)] = set(), streams(ready=False)
        self.lib.calls.clear()
        self.events.clear()
        for _ in range(24 * 20):
            self.now += 3700
            self.w.tick()
        self.assertEqual(len(self.lib.calls), len(READY_WAITS_MIN))
        self.assertEqual(self.store.get("nfo.name_only"), {})
        self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})
        self.assertEqual(self.links(t, nfo), links)

    def test_a_copy_just_landed_gets_its_link_when_the_click_comes_first(self):
        for title, rel in ((self.film, HD_FILE), (self.episode, "Season 01/Example Show - S01E02 - Two [1080p BluRay x264 DTS 5.1]-GRP.mkv")):
            with self.subTest(title.__name__):
                self.setUp()
                t, old, nfo = title()
                self.lib.answers[_base_name(rel)] = streams(plex_title="Two") if title == self.episode else streams()
                self.put(f"{t}/{rel}")
                self.store.put("nfo.expect", {f"{t}/{old}": {"infohash": H3, "at": self.now}, f"{t}/{rel}": {"infohash": H1, "at": self.now}})
                self.assertEqual(self.hooks.process(t, "manual"), 2)
                self.w.tick()
                st = os.stat(self.paths.to_host(f"{t}/{rel}"))
                self.store.nfo_enqueue(*queue.process(t, f"{t}/{rel}", "watcher", size=st.st_size, mtime=int(st.st_mtime)))
                self.w.tick()
                self.assertEqual({r["state"] for r in self.rows().values()}, {"written"})
                self.assertEqual([ln.infohash for ln in read_doc(self.nfo(t, nfo)).links], [H2, H1], "the old copy's stay as they are")

    def test_what_a_file_was_made_from_goes_with_the_file(self):
        t, rel, nfo = self.film()
        self.assertEqual(self.entries(t, nfo)[0].made_from.release, self.SOURCE)
        self.do_over(t)
        self.assertEqual(self.entries(t, nfo)[0].made_from.release, self.SOURCE)
        self.put(f"{t}/{rel}", b"y" * 20)               # another file under its name
        self.do_over(t)
        self.assertNotEqual(getattr(self.entries(t, nfo)[0].made_from, "release", ""), self.SOURCE)

    def test_an_arrival_keeps_its_own_second_look_when_the_title_is_done_over(self):
        t = self.arrive(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.lib.absent = {HD_FILE}
        os.utime(self.paths.to_host(f"{t}/{HD_FILE}"), (1_700_000_000, 1_700_000_000))
        with mock.patch.object(self.w, "_plex_had_its_chance", return_value=True):
            self.w.tick()
            self.do_over(t)
        self.lib.absent, self.lib.answers[HD_FILE] = set(), streams()
        self.now += 4000
        self.w.tick()
        self.assertEqual([json.loads(r["body"])["reason"] for r in self.rows().values() if r["kind"] == "process"], ["manual", "plex-listed"])

    def test_a_click_while_the_writer_works_on_it_makes_no_second_job(self):
        t, rel, nfo = self.film()
        clicks, find = [], self.lib.find
        self.lib.find = lambda path, kind: clicks.append(self.hooks.process(t, "manual")) or find(path, kind)
        self.do_over(t)
        self.assertEqual(clicks, [0])

    def test_the_other_reasons_still_add_the_link_a_copy_came_from(self):
        t, _, nfo = self.film()
        self.assertEqual(self.hooks.process(t, "again"), 1)
        self.w.tick()
        self.assertEqual([ln.infohash for ln in read_doc(self.nfo(t, nfo)).links], [H2, H1])


if __name__ == "__main__":
    unittest.main()
