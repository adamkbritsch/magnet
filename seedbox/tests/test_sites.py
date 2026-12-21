"""Site search: per-site parsers, 3 s pacing, and the fail-closed reply check.

A localhost HTTP server stands in for every site (SITES' base URLs are pointed at it), so
no test reaches the internet. Fixture names and hashes are made up; only the shapes are real.
"""
import http.server
import json
import os
import threading
import unittest
import urllib.parse
from unittest import mock

import magnet_worker

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


class FakeSites:
    """Answers every site path from a table: site -> (status, headers, body) or a list of them."""

    def __init__(self):
        self.replies = {}
        self.hits = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                site = self.path.strip("/").split("/", 1)[0]
                n = int(self.headers.get("Content-Length") or 0)
                body_in = self.rfile.read(n) if n else b""
                fake.hits.append((site, self.command, self.path, body_in))
                reply = fake.replies.get(site, (404, {}, b""))
                if isinstance(reply, list):
                    reply = reply.pop(0) if len(reply) > 1 else reply[0]
                status, headers, body = reply
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _answer

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


JSON = {"Content-Type": "application/json"}
HTML = {"Content-Type": "text/html; charset=UTF-8"}

GIB = 1 << 30
HALF_HUNDREDTH_GIB = round(0.005 * GIB)     # "2.00 GB": half a unit of the last shown digit
N1 = "Example Film 2017 2160p UHD BluRay REMUX DV HDR10 TrueHD 7.1 Atmos-GROUP"
N2 = "Example Film 2017 1080p BluRay x264-OTHER"
SITE_FIXTURES = {           # site -> (results fixture, no-results fixture, headers)
    "apibay": ("apibay-results.json", "apibay-none.json", JSON),
    "torrents-csv": ("torrentscsv-results.json", "torrentscsv-none.json", JSON),
    "limetorrents": ("limetorrents-results.html", "limetorrents-none.html", HTML),
    "knaben": ("knaben-results.json", "knaben-none.json", JSON),
}


class FakeClock:
    def __init__(self):
        self.t = 1_000_000.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class SitesTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSites()
        self.addCleanup(self.fake.close)
        sites = {name: dict(spec, base=self.fake.base + "/" + name) for name, spec in magnet_worker.SITES.items()}
        p = mock.patch.object(magnet_worker, "SITES", sites)
        p.start()
        self.addCleanup(p.stop)
        self.clock = FakeClock()

    def run_search(self, items, deadline_s=600):
        return magnet_worker.search(items, self.clock.now() + deadline_s, sleep=self.clock.sleep, now=self.clock.now)

    def serve(self, which):
        for site, (res, none, headers) in SITE_FIXTURES.items():
            self.fake.replies[site] = (200, headers, fixture(res if which == "results" else none))

    def test_each_site_parser_reads_name_hash_seeders_size(self):
        self.serve("results")
        out = self.run_search([{"query": "Example Film 2017", "site": s} for s in SITE_FIXTURES])
        pages = {"apibay": "https://thepiratebay.org/description.php?id=10000001", "torrents-csv": "",
                 "limetorrents": magnet_worker.SITES["limetorrents"]["base"]
                 + "/Example-Film-2017-2160p-UHD-BluRay-REMUX-DV-HDR10-TrueHD-7-1-Atmos-GROUP-torrent-10000001.html",
                 "knaben": "https://example.invalid/torrent/10000001"}
        for o in out:
            with self.subTest(site=o["site"]):
                self.assertEqual(o["error"], "")
                rows = sorted(o["results"], key=lambda r: -r["seeders"])
                self.assertEqual([r["infohash"] for r in rows], ["ab" * 20, "cd" * 20])
                self.assertEqual(set(rows[0]), {"name", "infohash", "magnet", "seeders", "leechers", "size", "size_tol", "page"})
                tol = {"apibay": 0, "torrents-csv": 0}.get(o["site"], HALF_HUNDREDTH_GIB)   # exact sizes vs rounded ones
                self.assertEqual(rows[1]["size_tol"], tol)
                self.assertEqual((rows[1]["name"], rows[1]["seeders"], rows[1]["leechers"], rows[1]["size"]),
                                 (N2, 15, 2, 2147483648))
                self.assertEqual((rows[0]["leechers"], rows[0]["size"], rows[0]["page"]), (7, 64424509440, pages[o["site"]]))
                if o["site"] == "limetorrents":      # its list cuts long names: the download link's title is used
                    self.assertEqual((rows[0]["name"], rows[0]["seeders"]),
                                     ("Example Film 2017 2160p UHD BluRay REMUX DV HDR10 TrueHD 7.1 Atmos GROUP", 1042))
                else:
                    self.assertEqual((rows[0]["name"], rows[0]["seeders"]), (N1, 42))
                if o["site"] == "knaben":
                    self.assertTrue(rows[0]["magnet"].startswith("magnet:?xt=urn:btih:" + "AB" * 20))
                else:
                    self.assertEqual(rows[0]["magnet"], "")

    def test_no_results_page_is_empty_not_error(self):
        self.serve("none")
        out = self.run_search([{"query": "Nothing Here 1999", "site": s} for s in SITE_FIXTURES])
        self.assertEqual({o["site"]: (o["error"], o["results"]) for o in out}, {s: ("", []) for s in SITE_FIXTURES})

    def test_apibay_placeholder_row_means_no_results(self):
        self.fake.replies["apibay"] = (200, JSON, fixture("apibay-none.json"))
        out = self.run_search([{"query": "Nothing Here 1999", "site": "apibay"}])
        self.assertEqual((out[0]["error"], out[0]["results"]), ("", []))

    def test_cloudflare_jsd_script_on_normal_page_is_not_challenge(self):
        page = fixture("limetorrents-results.html")
        self.assertIn(b"/cdn-cgi/challenge-platform/scripts/jsd/main.js", page)
        self.fake.replies["limetorrents"] = (200, HTML, page)
        out = self.run_search([{"query": "Example Film 2017", "site": "limetorrents"}])
        self.assertEqual((out[0]["error"], len(out[0]["results"])), ("", 2))

    def knaben_one(self, **hit):
        doc = json.loads(fixture("knaben-results.json"))
        doc["hits"] = [dict(doc["hits"][1], **hit)]
        self.fake.replies["knaben"] = (200, JSON, json.dumps(doc).encode())
        return self.run_search([{"query": "Example Film 2017", "site": "knaben"}])[0]["results"][0]

    def test_knaben_size_rebuilt_from_a_rounded_display_gets_a_tolerance(self):
        r = self.knaben_one(bytes=round(9.85 * GIB), tracker="The Pirate Bay")
        self.assertEqual((r["size"], r["size_tol"]), (round(9.85 * GIB), HALF_HUNDREDTH_GIB))
        r = self.knaben_one(bytes=int(1.62 * GIB), tracker="The Pirate Bay")  # Knaben truncates as often as it rounds
        self.assertEqual((r["size"], r["size_tol"]), (int(1.62 * GIB), HALF_HUNDREDTH_GIB))
        r = self.knaben_one(bytes=10575236092, tracker="The Pirate Bay")      # a real byte count
        self.assertEqual((r["size"], r["size_tol"]), (10575236092, 0))

    def test_knaben_1337x_size_is_rescaled_to_binary_units(self):
        r = self.knaben_one(bytes=40700000000, tracker="1337x")              # its "40.7 GB" is GiB, scaled by 1000
        self.assertEqual((r["size"], r["size_tol"]), (round(40.7 * GIB), round(0.05 * GIB)))

    def test_limetorrents_tolerance_follows_the_shown_decimals(self):
        page = fixture("limetorrents-results.html").replace(b">2.00 GB<", b">5.8 GB<")
        self.fake.replies["limetorrents"] = (200, HTML, page)
        rows = self.run_search([{"query": "Example Film 2017", "site": "limetorrents"}])[0]["results"]
        self.assertEqual({(r["size"], r["size_tol"]) for r in rows},
                         {(60 * GIB, HALF_HUNDREDTH_GIB), (round(5.8 * GIB), round(0.05 * GIB))})

    def test_rows_without_a_valid_hash_are_dropped(self):
        rows = json.loads(fixture("apibay-results.json"))
        rows[1]["info_hash"] = "not-a-hash"
        self.fake.replies["apibay"] = (200, JSON, json.dumps(rows).encode())
        out = self.run_search([{"query": "Example Film 2017", "site": "apibay"}])
        self.assertEqual([r["infohash"] for r in out[0]["results"]], ["ab" * 20])

    def test_challenge_page_stops_site_and_reports_error(self):
        self.fake.replies["apibay"] = (403, dict(HTML, **{"cf-mitigated": "challenge"}), fixture("challenge.html"))
        out = self.run_search([{"query": "Example Film 2017", "site": "apibay"},
                               {"query": "Other Film 2019", "site": "apibay"}])
        self.assertEqual([(o["site"], o["error"], o["results"]) for o in out],
                         [("apibay", "challenge", []), ("apibay", "challenge", [])])
        self.assertEqual(len([h for h in self.fake.hits if h[0] == "apibay"]), 1)   # stopped after the first

    def test_challenge_markers_without_header_are_caught(self):
        self.fake.replies["apibay"] = (200, HTML, fixture("challenge.html"))
        out = self.run_search([{"query": "Example Film 2017", "site": "apibay"}])
        self.assertEqual(out[0]["error"], "challenge")

    def test_429_stops_site_as_rate_limited(self):
        self.fake.replies["apibay"] = (429, dict(JSON, **{"Retry-After": "60"}), b"{}")
        out = self.run_search([{"query": "Example Film 2017", "site": "apibay"},
                               {"query": "Other Film 2019", "site": "apibay"}])
        self.assertEqual([o["error"] for o in out], ["rate-limited", "rate-limited"])
        self.assertEqual(len([h for h in self.fake.hits if h[0] == "apibay"]), 1)

    def test_unparseable_reply_is_error_not_empty(self):
        for site in ("apibay", "torrents-csv", "knaben"):
            self.fake.replies[site] = (200, HTML, fixture("blank.html"))
        self.fake.replies["limetorrents"] = (200, HTML, b"")
        out = self.run_search([{"query": "Example Film 2017", "site": s} for s in
                               ("apibay", "torrents-csv", "knaben", "limetorrents")])
        self.assertEqual({o["site"]: o["error"] for o in out},
                         {s: "unrecognised" for s in ("apibay", "torrents-csv", "knaben", "limetorrents")})
        self.assertTrue(all(o["results"] == [] for o in out))

    def test_network_error_is_reported(self):
        self.fake.close()
        out = self.run_search([{"query": "Example Film 2017", "site": "apibay"}])
        self.assertEqual(out[0]["error"], "network")

    def test_unknown_site_and_past_deadline_are_skipped(self):
        out = self.run_search([{"query": "Example Film 2017", "site": "nowhere"}])
        self.assertEqual(out[0]["error"], "skipped")
        out = self.run_search([{"query": "Example Film 2017", "site": "apibay"}], deadline_s=-1)
        self.assertEqual(out[0]["error"], "skipped")
        self.assertEqual(self.fake.hits, [])

    def test_queries_to_one_site_are_3s_apart(self):
        stamps = []
        real_fetch = magnet_worker._fetch

        def fetch(*a, **kw):
            stamps.append((a[0], self.clock.now()))
            return real_fetch(*a, **kw)

        for site in magnet_worker.SITES:
            self.fake.replies[site] = (200, HTML, fixture("blank.html"))
        items = [{"query": "Film %d" % i, "site": s} for i in range(3) for s in ("apibay", "knaben")]
        with mock.patch.object(magnet_worker, "_fetch", fetch):
            self.run_search(items)
        for site in ("apibay", "knaben"):
            times = [t for s, t in stamps if s == site]
            self.assertEqual(len(times), 3)
            self.assertTrue(all(b - a >= magnet_worker.QUERY_GAP_S for a, b in zip(times, times[1:])), times)
        # interleaved: the two sites' first queries don't wait on each other
        self.assertEqual(stamps[0][1], stamps[1][1])

    def test_results_keep_item_order_and_fields(self):
        for site in magnet_worker.SITES:
            self.fake.replies[site] = (200, HTML, fixture("blank.html"))
        items = [{"query": "B", "site": "knaben"}, {"query": "A", "site": "apibay"}]
        out = self.run_search(items)
        self.assertEqual([(o["query"], o["site"]) for o in out], [("B", "knaben"), ("A", "apibay")])
        self.assertTrue(all(set(o) == {"query", "site", "error", "results"} for o in out))


if __name__ == "__main__":
    unittest.main()
