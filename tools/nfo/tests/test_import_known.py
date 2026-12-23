"""W4 Task 13 (tools part): the known-links import, run on the Mac. Synthetic rows only."""
import contextlib
import io
import os
import tempfile
import unittest

import import_known

HEADER = "infohash\tname\tsources\tfirst_seen\tnas_path\ttrackers\tmagnet\n"


def tsv_row(n, name="Example.Film.2017.1080p.BluRay.x264-GRP", trackers="udp://a.example.invalid:1337/announce udp://b.example.invalid:80/announce",
            sources="choice-log,nas-activity", magnet=""):
    return f"{n:040x}\t{name}\t{sources}\t2026-07-18T05:35:43Z\t/queue/Vol/Movies/Example Film (2017)/x.mkv\t{trackers}\t{magnet}\n"


class ImportKnownTest(unittest.TestCase):
    def write(self, rows):
        fd, path = tempfile.mkstemp(suffix=".tsv")
        with os.fdopen(fd, "w") as f:
            f.write(HEADER + "".join(rows))
        self.addCleanup(os.remove, path)
        return path

    def test_load_and_payload_from_synthetic_tsv(self):
        path = self.write([tsv_row(1), tsv_row(2, trackers="", sources="qb", magnet="magnet:?xt=urn:btih:" + "%040x" % 2)])
        rows = import_known.load_rows(path)
        self.assertEqual(len(rows), 2)
        out = import_known.payload(rows)
        self.assertEqual(set(out[0]), {"infohash", "name", "nas_path", "trackers", "magnet", "first_seen", "sources"})
        self.assertEqual(out[0]["trackers"], ["udp://a.example.invalid:1337/announce", "udp://b.example.invalid:80/announce"])
        self.assertEqual(out[0]["sources"], ["choice-log", "nas-activity"])
        self.assertEqual((out[1]["trackers"], out[1]["sources"]), ([], ["qb"]))
        self.assertEqual(out[0]["magnet"], "")

    def test_bad_hashes_are_left_out(self):
        path = self.write([tsv_row(1), "nothex\tX\tqb\t\t\t\t\n", tsv_row(3)])
        self.assertEqual([r["infohash"] for r in import_known.payload(import_known.load_rows(path))],
                         ["%040x" % 1, "%040x" % 3])

    def run_main(self, argv, post):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = import_known.main(argv, post=post)
        return rc, buf.getvalue()

    def test_dry_run_asks_what_would_happen_and_prints_counts_only(self):
        path = self.write([tsv_row(n) for n in range(5)])
        bodies = []

        def post(body):
            bodies.append(body)
            return {"attached": 1, "original": 1, "unmatched": len(body["dry_run"]) - 1,
                    "why": {"resolution": 1, "not in the library": len(body["dry_run"]) - 2}}
        rc, out = self.run_main([path, "--dry-run", "--chunk", "3"], post)
        self.assertEqual((rc, [list(b) for b in bodies]), (0, [["dry_run"], ["dry_run"]]), "never rows: nothing is imported")
        self.assertEqual(out, "dry run, nothing imported: rows 5, attached 2 (2 original downloads), unmatched 3\n"
                              "  resolution 2\n  not in the library 1\n")

    def test_a_dry_run_on_an_older_service_says_so_and_imports_nothing(self):
        path = self.write([tsv_row(n) for n in range(5)])

        def post(body):
            self.assertNotIn("rows", body)
            raise RuntimeError("400: rows must be a list")
        rc, out = self.run_main([path, "--dry-run"], post)
        self.assertEqual(rc, 1)
        self.assertIn("stopped after 0 of 5 rows", out)

    def test_chunks_of_200(self):
        path = self.write([tsv_row(n) for n in range(450)])
        sent = []

        def post(body):
            sent.append(len(body["rows"]))
            return {"attached": len(body["rows"]) - 1, "unmatched": 1}

        rc, out = self.run_main([path], post)
        self.assertEqual((rc, sent), (0, [200, 200, 50]))
        self.assertIn("rows 450, attached 447, unmatched 3", out)
        sent.clear()
        self.run_main([path, "--chunk", "100"], post)
        self.assertEqual(sent, [100, 100, 100, 100, 50])

    def test_a_failed_post_stops_and_says_how_far_it_got(self):
        path = self.write([tsv_row(n) for n in range(450)])
        calls = []

        def post(body):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("the NAS did not answer")
            return {"attached": 200, "unmatched": 0}

        rc, out = self.run_main([path], post)
        self.assertEqual((rc, len(calls)), (1, 2))
        self.assertIn("stopped after 200 of 450 rows", out)


if __name__ == "__main__":
    unittest.main()
