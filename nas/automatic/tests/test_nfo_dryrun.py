"""W1 Task 12: the dry run over the library (writes nothing) and the golden-set runner."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from dataclasses import asdict

from automatic.nfo import dryrun
from automatic.nfo.paths import Paths
from test_nfo_writer import HD_FILE, MOVIES, TV, UHD, UHD_FILE, streams

HERE = os.path.dirname(os.path.abspath(__file__))
SCENE = "Sky.Hook.2011.1080p.BluRay.x264.DTS-GRP.mkv"
SKY = "Sky-Hook (2011) [1080p BluRay x264 DTS 5.1]-GRP.mkv"
OTHER = "Other Film (2001).mkv"


def _golden():
    spec = importlib.util.spec_from_file_location("nfo_golden", os.path.join(HERE, "..", "nfo_golden.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Clock:
    def __init__(self):
        self.t, self.slept = 1000.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(round(s, 3))
        self.t += s


class DryRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.disk = os.path.join(self.tmp, "Disk2")
        os.makedirs(os.path.join(self.disk, "Movies"))
        self.paths = Paths({"/queue/Disk2": self.disk}, {}, None)

    def put(self, relay, data=b"x" * 10):
        p = self.paths.to_host(relay)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return relay

    def snapshot(self):
        out = {}
        for here, _, files in os.walk(self.tmp):
            for f in files:
                st = os.stat(os.path.join(here, f))
                out[os.path.relpath(os.path.join(here, f), self.tmp)] = (st.st_size, st.st_mtime_ns)
        return out

    def library(self):
        self.put(f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}")
        self.put(f"{MOVIES}/Quiet Bay (2015)/Sample/quiet.bay.2015-sample.mkv")
        self.put(f"{MOVIES}/Quiet Bay (2015)/Trailers/Quiet Bay.mkv")
        self.put(f"{MOVIES}/Quiet Bay (2015)/movie.nfo")
        self.put(f"{MOVIES}/Quiet Bay (2015)/Quiet Bay (2015)-trailer.mkv")
        self.put(f"{MOVIES}/Sky-Hook (2011)/sample.mkv")
        self.put(f"{MOVIES}/Sky-Hook (2011)/{SCENE}")
        self.put(f"{MOVIES}/Other Film (2001)/{OTHER}")
        self.put(f"{MOVIES}/.hidden/x.mkv")
        self.put(f"{MOVIES}/Quiet Bay (2015)/._{HD_FILE}")      # a Mac's metadata twin
        return {HD_FILE: streams(), SCENE: streams(plex_title="Sky-Hook", year=2011)}

    def test_dryrun_counts_and_writes_nothing(self):
        answers = self.library()
        before = self.snapshot()
        files = dryrun.movie_files([MOVIES], self.paths)
        self.assertEqual(files, [f"{MOVIES}/Other Film (2001)/{OTHER}", f"{MOVIES}/Quiet Bay (2015)/{HD_FILE}",
                                 f"{MOVIES}/Sky-Hook (2011)/{SCENE}"], "no samples, extras, .nfo or hidden folders")
        clock = Clock()
        summary, plan = dryrun.run(files, lambda f: answers.get(f.rsplit("/", 1)[-1]), lambda: False,
                                   sleep=clock.sleep, clock=clock)
        self.assertEqual(summary, {"files": 3, "would_rename": 1, "renames": {"scene": 1}, "keep_name": {"no-plex": 1},
                                   "no_plex": 1})
        self.assertEqual(plan, [{"file": f"{MOVIES}/Sky-Hook (2011)/{SCENE}", "planned": SKY, "why": "scene"}])
        self.assertEqual(self.snapshot(), before, "nothing in the library changed")

    def on_disk(self, relay):
        return os.path.lexists(self.paths.to_host(relay))

    def test_a_name_already_in_the_folder_is_a_collision_not_a_rename(self):
        folder = f"{MOVIES}/Sky-Hook (2011)"
        self.put(f"{folder}/{SCENE}")
        self.put(f"{folder}/{SKY}")             # an identical copy already has the planned name
        clock = Clock()
        summary, plan = dryrun.run([f"{folder}/{SCENE}"], lambda f: streams(plex_title="Sky-Hook", year=2011),
                                   lambda: False, sleep=clock.sleep, clock=clock, exists=self.on_disk)
        self.assertEqual(summary, {"files": 1, "would_rename": 0, "renames": {}, "keep_name": {"collision": 1},
                                   "no_plex": 0})
        self.assertEqual(plan, [])

    def test_two_files_planned_to_one_name_rename_once(self):
        folder = f"{MOVIES}/Sky-Hook (2011)"
        second = "Sky Hook 2011 1080p BluRay x264 DTS-GRP.mkv"
        files = [self.put(f"{folder}/{SCENE}"), self.put(f"{folder}/{second}")]
        clock = Clock()
        summary, plan = dryrun.run(files, lambda f: streams(plex_title="Sky-Hook", year=2011),
                                   lambda: False, sleep=clock.sleep, clock=clock, exists=self.on_disk)
        self.assertEqual(summary, {"files": 2, "would_rename": 1, "renames": {"scene": 1}, "keep_name": {"collision": 1},
                                   "no_plex": 0})
        self.assertEqual(plan, [{"file": f"{folder}/{SCENE}", "planned": SKY, "why": "scene"}])

    def test_renames_are_split_into_hdr_dv_scene_and_parse(self):
        # G1's gate (hub, 12-22): only "parse" renames count, and they must be 0.
        lacking = UHD_FILE.replace(" HDR10 DV", "")              # a canonical name, silent on HDR and DV
        reordered = "Quiet Bay (2015) [1080p BluRay DTS 5.1 x264]-GRP.mkv"
        answers = {lacking: UHD, reordered: streams(), SCENE: streams(plex_title="Sky-Hook", year=2011)}
        files = [f"{MOVIES}/Quiet Bay (2015)/{lacking}", f"{MOVIES}/Quiet Bay (2015)/{reordered}",
                 f"{MOVIES}/Sky-Hook (2011)/{SCENE}"]
        clock = Clock()
        summary, plan = dryrun.run(files, lambda f: answers[f.rsplit("/", 1)[-1]], lambda: False,
                                   sleep=clock.sleep, clock=clock, exists=lambda p: False,
                                   header=lambda f: {"transfer": "smpte2084", "dv_profile": "8", "dv_compat": "1"})
        self.assertEqual(summary["renames"], {"hdr-dv": 1, "parse": 1, "scene": 1})
        self.assertEqual([(e["planned"], e["why"]) for e in plan],
                         [(UHD_FILE, "hdr-dv"), (HD_FILE, "parse"), (SKY, "scene")])

    def test_a_name_that_would_lose_a_stated_word_is_a_parse_rename(self):
        self.assertEqual(dryrun.rename_kind(UHD_FILE, UHD_FILE.replace(" HDR10 DV", "")), "parse")
        self.assertEqual(dryrun.rename_kind(UHD_FILE.replace("HDR10", "HDR"), UHD_FILE), "hdr-dv",
                         "a more specific HDR word, proven by the streams, is a correction")
        self.assertEqual(dryrun.rename_kind(UHD_FILE, UHD_FILE.replace("HDR10", "HDR")), "parse")

    def test_a_name_is_planned_as_the_renamer_would_give_it(self):
        plain = UHD_FILE.replace(" HDR10 DV", "")
        scene = "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HEVC.TrueHD.Atmos.7.1-GRP.mkv"
        says = "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.HEVC.TrueHD.Atmos.7.1-GRP.mkv"
        p8 = {"transfer": "smpte2084", "dv_profile": "8", "dv_compat": "1"}
        files = [f"{MOVIES}/{n} (2015)/{f}" for n, f in (("A", scene), ("B", scene), ("C", plain), ("D", says), ("E", scene))]
        headers = {files[0]: p8, files[3]: {"transfer": "bt709", "dv_profile": "none"}, files[4]: p8}
        kept = []
        summary, plan = dryrun.run(files, lambda f: UHD, lambda: False, sleep=lambda s: None, exists=lambda p: False,
                                   header=lambda f: headers.get(f, {}), kept=kept,
                                   trouble=lambda folder: "a.idx holds several subtitle tracks"
                                   if folder.endswith("/E (2015)") else "")
        self.assertEqual([p["planned"] for p in plan], [UHD_FILE, plain], "B's header proves nothing")
        self.assertEqual(summary["keep_name"], {"unproven": 1, "contradicted": 1, "idx": 1})
        self.assertEqual([(k["file"], k["why"]) for k in kept],
                         [(files[3], "its name says HDR10, and its video is not HDR"), (files[4], "a.idx holds several subtitle tracks")])

    def test_a_tv_dry_run_plans_no_episode_renames(self):
        os.makedirs(os.path.join(self.disk, "TV-Shows"))
        ep = self.put(f"{TV}/Example Show/Season 01/Example Show - S01E01 - Pilot [1080p WEB-DL x264 AAC 2.0]-GRP.mkv")
        self.put(f"{TV}/Example Show/Season 01/sample.mkv")
        files = dryrun.movie_files([TV], self.paths)
        self.assertEqual(files, [ep])
        clock = Clock()
        summary, plan = dryrun.run(files, lambda f: streams(), lambda: False, sleep=clock.sleep, clock=clock,
                                   kind="show")
        self.assertEqual((summary["would_rename"], summary["keep_name"], plan), (0, {"tv": 1}, []))

    def test_dryrun_paces_plex_and_waits_while_someone_streams(self):
        answers = self.library()
        files = dryrun.movie_files([MOVIES], self.paths)
        clock, playing = Clock(), [True, True]
        calls = []

        def find(f):
            calls.append(clock())
            return answers.get(f.rsplit("/", 1)[-1])
        dryrun.run(files, find, lambda: playing.pop(0) if playing else False, sleep=clock.sleep, clock=clock)
        self.assertEqual(clock.slept[:2], [dryrun.STREAM_WAIT_S] * 2, "it waits out the stream first")
        self.assertTrue(all(b - a >= 1 / dryrun.PLEX_PER_S - 1e-9 for a, b in zip(calls, calls[1:])),
                        "at most 4 Plex calls a second")

    def test_report_writes_the_plan_and_the_capture_in_the_data_folder(self):
        answers = self.library()
        files = dryrun.movie_files([MOVIES], self.paths)
        data, cap = os.path.join(self.tmp, "data"), os.path.join(self.tmp, "data", "cap.json")
        os.makedirs(data)
        clock = Clock()
        line = dryrun.report(files, lambda f: answers.get(f.rsplit("/", 1)[-1]), lambda: False, data, cap,
                             "20261221", sleep=clock.sleep, clock=clock)
        self.assertEqual(json.loads(line)["would_rename"], 1)
        with open(os.path.join(data, "nfo-dryrun-20261221.json")) as f:
            self.assertEqual(json.load(f)["plan"], [{"file": f"{MOVIES}/Sky-Hook (2011)/{SCENE}", "planned": SKY,
                                                       "why": "scene"}])
        with open(cap) as f:
            got = json.load(f)
        self.assertEqual(sorted(got), sorted([HD_FILE, SCENE]))
        self.assertEqual((got[SCENE]["folder"], got[SCENE]["streams"]["title"]), ("Sky-Hook (2011)", "Sky-Hook"))


class FromEnv(unittest.TestCase):
    def test_it_reads_the_services_movies_folders_and_plex_without_writing(self):
        from unittest import mock
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        disk = os.path.join(tmp, "Disk2")
        os.makedirs(os.path.join(disk, "Movies", "Quiet Bay (2015)"))
        open(os.path.join(disk, "Movies", "Quiet Bay (2015)", HD_FILE), "w").close()
        db = os.path.join(tmp, "automatic.db")
        # The container mounts each volume at its relay path: here the relay path is the temp folder.
        # The database is the running (older) service's: only its kv table, which nothing may add to.
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("INSERT INTO kv VALUES ('sorter.categories', ?)", (json.dumps(
            [{"name": "Movies", "kind": "movies", "folders": [f"{disk}/Movies"]},
             {"name": "TV", "kind": "tv", "folders": [f"{disk}/TV"]}]),))
        con.commit()
        con.close()
        with open(db, "rb") as f:
            before = f.read()
        asked = []

        class Library:
            def __init__(self, plex, paths):
                self.paths = paths

            def find(self, f, kind):
                asked.append((self.paths.to_plex(f), kind))
        # Plex's path from PLEX_MAP, or else from LIBRARY_MAP ("host>here>plex"), as the service finds it.
        for maps, plex_root in ((("/vol/Disk2=/data/Disk2", ""), "/data/Disk2"),
                                (("", "/vol/Disk2>/here/Disk2>/plexlib/Disk2"), "/plexlib/Disk2")):
            env = {"DATA_DIR": tmp, "RELAY_MAP": f"{disk}=/vol/Disk2", "PLEX_MAP": maps[0], "LIBRARY_MAP": maps[1]}
            asked.clear()
            with mock.patch.dict(os.environ, env), \
                    mock.patch("automatic.__main__.plex_access", lambda: ("http://plex", "t")), \
                    mock.patch("automatic.nfo.plexinfo.PlexLibrary", Library):
                data, files, find, streaming, looks = dryrun._from_env()
                find(files[0])
                self.assertEqual((looks["header"](files[0]), looks["header"]("/gone.mkv")), ({}, {}))
                self.assertEqual(looks["trouble"](os.path.dirname(files[0])), "")
            self.assertEqual((data, files), (tmp, [f"{disk}/Movies/Quiet Bay (2015)/{HD_FILE}"]))
            self.assertEqual(asked, [(f"{plex_root}/Movies/Quiet Bay (2015)/{HD_FILE}", "movie")])
        with open(db, "rb") as f:
            self.assertEqual(f.read(), before, "the service's database is only read")
        self.assertEqual(sorted(os.listdir(tmp)), ["Disk2", "automatic.db"])


class Golden(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.golden = _golden()

    def tsv(self, rows, name="golden.tsv", header=("category", "step", "old_name", "new_name", "outcome", "source",
                                                     "note")):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as f:
            f.write("\t".join(header) + "\n")
            for r in rows:
                f.write("\t".join(r) + "\n")
        return path

    def capture(self):
        cap = os.path.join(self.tmp, "cap.json")
        with open(cap, "w") as f:
            sky = asdict(streams(plex_title="Sky-Hook", year=2011))       # a 1080p file
            json.dump({SKY: {"folder": "Sky-Hook (2011)", "streams": sky},
                       SKY.replace("1080p", "720p"): {"folder": "Sky-Hook (2011)", "streams": sky},
                       HD_FILE: {"folder": "Quiet Bay (2015)", "streams": asdict(streams())}}, f)
        return cap

    def files(self, rows):
        return ["--tsv", self.tsv(rows), "--capture", self.capture()]

    def run_golden(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = self.golden.main(argv)
        return code, out.getvalue()

    def test_golden_runner_exits_nonzero_on_a_mismatch(self):
        good = ("rvm", "rvm", SCENE, SKY, "renamed", "made-up", "[golden: name-side] made up")
        kept = ("collision", "rvm", HD_FILE, "Quiet Bay (2015).mkv", "skipped-other", "made-up", "[golden: full] kept")
        bad = ("rvm", "rvm", SCENE, SKY.replace("1080p", "720p"), "renamed", "made-up", "[golden: full] made up")
        old = ("x", "rvm", "a.mkv", "b.mkv", "renamed", "made-up", "[golden: history only] gone")
        unstable = ("rvm", "rvm", SCENE, "Sky-Hook (2011) [BluRay 1080p].mkv", "renamed", "made-up", "[golden: full] x")
        renamed_after_all = ("collision", "rvm", SKY.replace("1080p", "720p"), "Sky-Hook (2011).mkv", "skipped-other",
                             "made-up", "[golden: full] step 1 would rename this one")
        master_name = "Sky-Hook (2011) [1080p BluRay x264 DTS 5.1]-GRP HDR10 DV upscaled.mkv"
        master = ("current", "current", master_name, master_name, "renamed", "made-up", "")   # step 1 keeps it
        code, out = self.run_golden(self.files([good, kept, old, master]))
        self.assertEqual((code, json.loads(out)), (0, {"golden.tsv": {"rows": 4, "pass": 3, "fail": 0, "skipped": 1}}))
        for row in (bad, unstable, renamed_after_all):
            code, out = self.run_golden(self.files([good, row]))
            self.assertEqual((code, json.loads(out)["golden.tsv"]["fail"]), (1, 1), row[3])
            self.assertNotIn("Sky", out, "counts only, unless --show")

    def test_golden_runner_reads_columns_by_header(self):
        seven = self.tsv([("rvm", "rvm", SCENE, SKY, "renamed", "made-up", "[golden: full] made up")])
        three = self.tsv([(SKY, SCENE, "made-up"), ("Quiet Bay 2015.mkv", "Quiet Bay (2015).mkv", "made-up")],
                         name="w1-pairs.tsv", header=("new_name", "old_name", "source"))
        code, out = self.run_golden(["--tsv", three, "--tsv", seven, "--capture", self.capture()])
        self.assertEqual(json.loads(out), {"golden.tsv": {"rows": 1, "pass": 1, "fail": 0, "skipped": 0},
                                           "w1-pairs.tsv": {"rows": 2, "pass": 1, "fail": 1, "skipped": 0}})
        self.assertEqual(code, 1, "the swapped pair fails (its new name is the scene name), though the last file passes")


if __name__ == "__main__":
    unittest.main()
