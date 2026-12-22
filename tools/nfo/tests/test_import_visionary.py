"""W4 Task 14: Visionary masters' source links from its history file. Made-up names only."""
import contextlib
import io
import json
import os
import tempfile
import unittest

import import_visionary as iv

SRC = "Example Film (2001) [1080p WEB-DL x264 DDP 5.1]-GRP"
MASTER = "Example Film (2001) [2160p WEB-DL x265 DDP 5.1]-GRP HDR10 DV upscaled.mkv"
SDR_MASTER = "Other Film (1999) [2160p BluRay x265 10bit AC3 2.0]-ABC SDR upscaled.mkv"


def hrow(kind, master, ep, at=1766300000):
    return {"nas_path": f"/Share/{'Movies' if kind == 'movie' else 'TV'}/X/{master}", "kind": kind, "title": "X",
            "series": "X", "ep": ep, "gain": None, "note": "", "at": at, "revised": 0}


class ImportVisionaryTest(unittest.TestCase):
    def history(self, rows):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(rows, f)
        self.addCleanup(os.remove, path)
        return path

    def test_is_master_matches_w1s_markers(self):
        self.assertTrue(iv.is_master(MASTER))
        self.assertTrue(iv.is_master(SDR_MASTER))
        self.assertTrue(iv.is_master("Example.Film.2001.HDR10.DV.Upscaled.mkv"))
        self.assertFalse(iv.is_master(SRC + ".mkv"))
        self.assertFalse(iv.is_master("Example Film (2001) [2160p UHD BluRay REMUX DV HDR10 HEVC]-GRP.mkv"))

    def test_movie_rows_pair_master_with_source_stem(self):
        path = self.history([hrow("movie", MASTER, SRC),
                             hrow("movie", SDR_MASTER, "Other Film (1999) [1080p BluRay x264 AC3 2.0]-ABC")])
        self.assertEqual(iv.pairs(path)[0], (MASTER, SRC))
        self.assertEqual(len(iv.pairs(path)), 2)

    def test_episode_and_youtube_rows_give_no_pair(self):
        ep = "Example Show (2010) - S01E02 - Pilot [2160p WEB-DL x265]-GRP HDR10 DV upscaled.mkv"
        path = self.history([hrow("episode", ep, "S01E02"), hrow("youtube", "Some Clip [abc123].mkv", "Some Clip [abc123]"),
                             hrow("movie", "Not A Master.mkv", "Not A Master"), hrow("movie", MASTER, "")])
        self.assertEqual(iv.pairs(path), [])

    def test_newest_row_wins_for_the_same_master(self):
        path = self.history([hrow("movie", MASTER, "Example.Film.2001.720p.WEB-DL.x264-OLD", at=1),
                             hrow("movie", MASTER, SRC, at=2)])
        self.assertEqual(iv.pairs(path), [(MASTER, SRC)])

    def test_rows_carry_made_from(self):
        [r] = iv.rows([(MASTER, SRC)])
        self.assertEqual(r["made_from"], {"release": SRC, "by": "visionary"})
        self.assertEqual((r["name"], r["nas_path"], r["infohash"], r["sources"]), (SRC, MASTER, "", ["visionary"]))
        self.assertNotIn("/", r["nas_path"])                     # the basename only, never Visionary's FTP path

    def run_main(self, argv, post=None):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iv.main(argv, post=post)
        return rc, buf.getvalue()

    def test_master_name_alone_never_gives_a_source(self):
        path = self.history([hrow("movie", MASTER, SRC)])
        fd, masters = tempfile.mkstemp(suffix=".txt")
        with os.fdopen(fd, "w") as f:
            f.write(MASTER + "\n" + SDR_MASTER + "\n" + SRC + ".mkv\n")
        self.addCleanup(os.remove, masters)
        sent = []
        rc, out = self.run_main(["--history", path, "--masters", masters],
                                lambda body: sent.append(body) or {"attached": len(body["rows"]), "unmatched": 0})
        self.assertEqual(rc, 0)
        self.assertEqual([r["nas_path"] for b in sent for r in b["rows"]], [MASTER])
        self.assertIn("masters 2, with a source 1, source unknown 1", out)

    def test_dry_run_posts_nothing_and_prints_counts_only(self):
        path = self.history([hrow("movie", MASTER, SRC), hrow("episode", "E HDR10 DV upscaled.mkv", "S01E01"),
                             hrow("youtube", "Clip.mkv", "Clip")])
        sent = []
        rc, out = self.run_main(["--history", path, "--dry-run"], sent.append)
        self.assertEqual((rc, sent), (0, []))
        self.assertIn("history rows 3: movie pairs 1, episodes without a source 1, other 1", out)
        self.assertNotIn("Example", out)


if __name__ == "__main__":
    unittest.main()
