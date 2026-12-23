"""Site search: per-site parsers, 3 s pacing, and the fail-closed reply check.

A localhost HTTP server stands in for every site (SITES' base URLs are pointed at it), so
no test reaches the internet. Fixture names and hashes are made up; only the shapes are real.
"""
import http.server
import email.utils
import json
import os
import tempfile
import threading
import time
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


class DripServer:
    """A 200 whose body comes one byte every `gap` seconds: each read is quick, the whole reply is not."""

    def __init__(self, body, gap=0.1):
        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    for b in body:
                        self.wfile.write(bytes([b]))
                        self.wfile.flush()
                        time.sleep(gap)
                except OSError:
                    pass            # the client gave up, which is the point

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
            self.assertTrue(all(b - a >= magnet_worker._gap(site) for a, b in zip(times, times[1:])), times)
        # interleaved: the two sites' first queries don't wait on each other
        self.assertEqual(stamps[0][1], stamps[1][1])

    def test_a_site_with_a_slower_pace_never_holds_the_others_up(self):
        """apibay limited us at one question every 3 s for 80 minutes: it gets one every 10 s, and what it had no time
        for is skipped once the others are done."""
        self.assertEqual((magnet_worker._gap("apibay"), magnet_worker._gap("knaben"), magnet_worker._gap("a.host")), (10, 3, 3))
        self.fake.replies["apibay"] = (200, JSON, fixture("apibay-none.json"))
        self.fake.replies["knaben"] = (200, JSON, fixture("knaben-none.json"))
        t0 = self.clock.now()
        out = self.run_search([{"query": "Film %d" % i, "sites": ["apibay", "knaben"]} for i in range(25)])
        self.assertLessEqual(self.clock.now() - t0, 25 * magnet_worker.QUERY_GAP_S)
        said = {s: [o["error"] for o in out if o["site"] == s] for s in ("apibay", "knaben")}
        self.assertEqual(said["knaben"], [""] * 25)
        self.assertEqual(said["apibay"], [""] * 8 + ["skipped"] * 17)
        self.assertEqual(len([h for h in self.fake.hits if h[0] == "apibay"]), 8)

    def run_main(self, jobs, root=None):
        """Jobs through the worker's own loop, as the box runs them; returns {id: result}.
        root: a folder from an earlier run_main, to run again with its state."""
        if root is None:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            root = self.root = tmp.name
        os.makedirs(os.path.join(root, "jobs"), exist_ok=True)
        for n, job in enumerate(jobs):
            path = os.path.join(root, "jobs", job["id"] + ".json")
            with open(path, "w") as f:
                json.dump(job, f)
            os.utime(path, (1000 + n, 1000 + n))        # oldest first = list order
        with mock.patch.object(magnet_worker, "_log"):
            magnet_worker.main(root)
        out = {}
        for job in jobs:
            with open(os.path.join(root, "results", job["id"] + ".json")) as f:
                out[job["id"]] = json.load(f)
        return out

    def cooldown(self):
        with open(os.path.join(self.root, "state.json")) as f:
            return json.load(f).get("site_cooldown", {})

    def set_cooldown(self, **changes):
        path = os.path.join(self.root, "state.json")
        with open(path) as f:
            state = json.load(f)
        for site, c in changes.items():
            state["site_cooldown"][site].update(c)
        with open(path, "w") as f:
            json.dump(state, f)

    def two_sites(self, job_id):
        return [{"id": job_id, "kind": "search", "items": [{"query": "Film " + job_id, "sites": ["apibay", "knaben"]}]}]

    def test_a_rate_limited_site_cools_down_across_runs(self):
        self.fake.replies["apibay"] = (429, JSON, b"{}")                 # no Retry-After
        self.fake.replies["knaben"] = (200, JSON, fixture("knaben-none.json"))
        t0 = time.time()
        self.run_main(self.two_sites("a"))
        c = self.cooldown()["apibay"]
        self.assertEqual((c["strikes"], c["why"]), (1, "rate-limited"))
        self.assertAlmostEqual(c["until"] - t0, magnet_worker.COOLDOWN_S, delta=5)
        res = self.run_main(self.two_sites("b"), root=self.root)["b"]   # the next run, 5 minutes on
        self.assertEqual([r["error"] for r in res["items"]], ["rate-limited", ""])
        self.assertEqual([h[0] for h in self.fake.hits].count("apibay"), 1)   # not asked again
        self.set_cooldown(apibay={"until": time.time() - 1})            # the hour is over; still limited
        self.run_main(self.two_sites("c"), root=self.root)
        c = self.cooldown()["apibay"]
        self.assertEqual(c["strikes"], 2)
        self.assertAlmostEqual(c["until"] - time.time(), 2 * magnet_worker.COOLDOWN_S, delta=5)
        self.set_cooldown(apibay={"until": time.time() - 1})
        self.fake.replies["apibay"] = (200, JSON, fixture("apibay-none.json"))
        res = self.run_main(self.two_sites("d"), root=self.root)["d"]
        self.assertEqual([r["error"] for r in res["items"]], ["", ""])
        self.assertNotIn("apibay", self.cooldown())                     # a real answer clears it

    def test_cooldown_doubling_stops_at_a_day(self):
        self.assertEqual(magnet_worker._cooldown_s(1, None), magnet_worker.COOLDOWN_S)
        self.assertEqual(magnet_worker._cooldown_s(30, None), magnet_worker.COOLDOWN_MAX_S)

    def test_retry_after_is_honoured_in_seconds_or_as_a_date(self):
        self.fake.replies["apibay"] = (429, dict(JSON, **{"Retry-After": "120"}), b"{}")
        self.run_main(self.two_sites("a"))
        self.assertAlmostEqual(self.cooldown()["apibay"]["until"] - time.time(), 120, delta=5)
        when = email.utils.formatdate(time.time() + 600, usegmt=True)
        self.assertAlmostEqual(magnet_worker._retry_after(when, time.time()), 600, delta=5)
        self.assertIsNone(magnet_worker._retry_after("soon", time.time()))
        self.assertEqual(magnet_worker._retry_after("99999999", time.time()), magnet_worker.RETRY_AFTER_MAX_S)

    def test_a_challenge_cools_down_too(self):
        self.fake.replies["apibay"] = (200, HTML, fixture("challenge.html"))
        self.run_main(self.two_sites("a"))
        self.assertEqual(self.cooldown()["apibay"]["why"], "challenge")
        res = self.run_main(self.two_sites("b"), root=self.root)["b"]
        self.assertEqual(res["items"][0]["error"], "challenge")
        self.assertEqual([h[0] for h in self.fake.hits].count("apibay"), 1)

    def test_25_queries_on_5_sites_take_about_75_seconds_not_375(self):
        self.serve("none")
        self.fake.replies["eztv"] = (200, JSON, fixture("eztv-none.json"))
        items = [{"query": f"Example Show S01E{e:02d}", "imdb": "1234567", "sites": list(magnet_worker.SITES)}
                 for e in range(1, 26)]
        t0 = self.clock.now()
        out = self.run_search(items)
        self.assertEqual(len(out), 125)
        self.assertEqual({o["error"] for o in out if o["site"] != "apibay"}, {""})
        self.assertLess(self.clock.now() - t0, 25 * magnet_worker.QUERY_GAP_S + 5)     # sites interleave

    def test_a_run_fits_inside_the_loop_timeout(self):
        # No request starts after RUN_BUDGET_S, and one request is cut off at its total limit,
        # so the slowest run ends well before the screen loop's `timeout 285` kills it.
        w = magnet_worker
        tail = max(w.SEARCH_TOTAL_S, w.HTTP_TOTAL_S, w.TIMEOUT_S * w.TRIES) + w.QUERY_GAP_S
        self.assertLessEqual(w.RUN_BUDGET_S + tail + 10, w.LOOP_TIMEOUT_S)
        self.assertEqual(w.LOOP_TIMEOUT_S, 285)

    def test_i4_job_with_a_sites_list_searches_each_site(self):
        self.serve("results")
        res = self.run_main([{"id": "s1", "kind": "search",
                              "items": [{"query": "Example Film 2017", "sites": ["apibay", "knaben"]}]}])["s1"]
        self.assertEqual([(r["query"], r["site"], r["error"]) for r in res["items"]],
                         [("Example Film 2017", "apibay", ""), ("Example Film 2017", "knaben", "")])
        self.assertEqual([len(r["results"]) for r in res["items"]], [2, 2])

    def test_site_values_that_are_not_names_are_skipped_not_a_crash(self):
        out = self.run_search([{"query": "Example Film 2017", "site": ["apibay"]},
                               {"query": "Example Film 2017", "sites": [{"x": 1}, "nowhere"]}])
        self.assertEqual([o["error"] for o in out], ["skipped", "skipped", "skipped"])
        self.assertEqual(self.fake.hits, [])

    def test_a_site_dripping_bytes_is_cut_off_as_network(self):
        drip = DripServer(b"[" + b" " * 40 + b"]")
        self.addCleanup(drip.close)
        magnet_worker.SITES["apibay"]["base"] = drip.base          # SITES is this test's own copy
        with mock.patch.object(magnet_worker, "SEARCH_TIMEOUT_S", 0.3), \
                mock.patch.object(magnet_worker, "SEARCH_TOTAL_S", 0.8):
            t0 = time.monotonic()
            out = self.run_search([{"query": "Example Film 2017", "site": "apibay"}])
            took = time.monotonic() - t0
        self.assertEqual(out[0]["error"], "network")
        self.assertLess(took, 2.0)

    def test_a_stop_and_the_pacing_last_the_whole_run(self):
        self.fake.replies["apibay"] = (429, JSON, b"{}")
        self.fake.replies["knaben"] = (200, JSON, fixture("knaben-none.json"))
        stamps = []
        real_fetch = magnet_worker._fetch

        def fetch(*a, **kw):
            stamps.append((a[0], time.monotonic()))
            return real_fetch(*a, **kw)

        jobs = [{"id": j, "kind": "search", "items": [{"query": "Film " + j, "sites": ["apibay", "knaben"]}]}
                for j in ("a", "b")]
        with mock.patch.object(magnet_worker, "_fetch", fetch), mock.patch.object(magnet_worker, "QUERY_GAP_S", 0.5):
            res = self.run_main(jobs)
        self.assertEqual([r["error"] for r in res["b"]["items"]], ["rate-limited", ""])
        self.assertEqual([s for s, _ in stamps].count("apibay"), 1)       # job b never asks apibay again
        knaben = [t for s, t in stamps if s == "knaben"]
        self.assertGreaterEqual(knaben[1] - knaben[0], 0.49)              # the gap holds across jobs

    def test_rows_in_a_changed_shape_are_unrecognised_not_empty(self):
        knaben = json.loads(fixture("knaben-results.json"))
        knaben["hits"] = [{("infoHash" if k == "hash" else k): v for k, v in hit.items()} for hit in knaben["hits"]]
        csv = json.loads(fixture("torrentscsv-results.json"))
        csv["torrents"] = [{("info_hash" if k == "infohash" else k): v for k, v in r.items()} for r in csv["torrents"]]
        self.fake.replies["knaben"] = (200, JSON, json.dumps(knaben).encode())
        self.fake.replies["torrents-csv"] = (200, JSON, json.dumps(csv).encode())
        self.fake.replies["apibay"] = (200, JSON, b"[]")        # apibay always sends its placeholder row
        out = self.run_search([{"query": "Example Film 2017", "site": s} for s in ("knaben", "torrents-csv", "apibay")])
        self.assertEqual([o["error"] for o in out], ["unrecognised"] * 3)

    def test_knaben_is_asked_for_every_word_of_the_query(self):
        self.fake.replies["knaben"] = (200, JSON, fixture("knaben-none.json"))
        self.run_search([{"query": "Example Film 2017", "site": "knaben"}])
        body = json.loads([hit[3] for hit in self.fake.hits if hit[0] == "knaben"][0])
        self.assertEqual((body["search_type"], body["search_field"], body["query"]),
                         ("100%", "title", "Example Film 2017"))

    def eztv(self, reply, item):
        self.fake.replies["eztv"] = reply
        return self.run_search([dict({"sites": ["eztv"]}, **item)])

    def test_eztv_reads_only_the_asked_episode(self):
        out = self.eztv((200, JSON, fixture("eztv-results.json")), {"query": "Example Show S01E05", "imdb": "tt1234567"})
        self.assertEqual((out[0]["site"], out[0]["error"]), ("eztv", ""))
        rows = out[0]["results"]
        self.assertEqual([r["infohash"] for r in rows], ["ab" * 20, "cd" * 20])          # S01E04 left out
        self.assertEqual((rows[0]["name"], rows[0]["seeders"], rows[0]["leechers"], rows[0]["size"], rows[0]["size_tol"]),
                         ("Example Show S01E05 1080p WEB H264-GROUP", 42, 7, 2147483648, 0))
        self.assertTrue(rows[0]["magnet"].startswith("magnet:?xt=urn:btih:" + "ab" * 20))
        self.assertEqual(rows[0]["page"], "https://example.invalid/ep/9000001/example-show-s01e05/")
        path = [hit[2] for hit in self.fake.hits if hit[0] == "eztv"][0]
        self.assertEqual(path, "/eztv/api/get-torrents?imdb_id=1234567&limit=100&page=1")

    def test_eztv_with_no_match_is_empty_not_error(self):
        out = self.eztv((200, JSON, fixture("eztv-none.json")), {"query": "Example Show S01E05", "imdb": "1234567"})
        self.assertEqual((out[0]["error"], out[0]["results"]), ("", []))

    def test_eztv_needs_an_episode_query_and_an_imdb_id(self):
        out = self.run_search([{"query": "Example Show S01", "sites": ["eztv"], "imdb": "tt1234567"},
                               {"query": "Example Show S01E05", "sites": ["eztv"]},
                               {"query": "Example Show S01E05", "sites": ["eztv"], "imdb": "not-an-id"}])
        self.assertEqual([o["error"] for o in out], ["skipped"] * 3)
        self.assertEqual(self.fake.hits, [])

    def test_eztv_episode_not_on_the_first_page_is_incomplete_not_empty(self):
        doc = json.loads(fixture("eztv-results.json"))
        doc["torrents_count"] = 250                     # 100 per page: this episode may be on a later one
        out = self.eztv((200, JSON, json.dumps(doc).encode()), {"query": "Example Show S02E01", "imdb": "1234567"})
        self.assertEqual((out[0]["error"], out[0]["results"]), ("incomplete", []))

    def test_eztv_rows_in_a_changed_shape_are_unrecognised(self):
        doc = json.loads(fixture("eztv-results.json"))
        doc["torrents"] = [{("info_hash" if k == "hash" else k): v for k, v in r.items()} for r in doc["torrents"]]
        out = self.eztv((200, JSON, json.dumps(doc).encode()), {"query": "Example Show S01E05", "imdb": "1234567"})
        self.assertEqual(out[0]["error"], "unrecognised")
        out = self.eztv((200, JSON, b'{"torrents_count": 5, "limit": 100, "page": 1}'),
                        {"query": "Example Show S01E05", "imdb": "1234567"})
        self.assertEqual(out[0]["error"], "unrecognised")

    def test_results_keep_item_order_and_fields(self):
        for site in magnet_worker.SITES:
            self.fake.replies[site] = (200, HTML, fixture("blank.html"))
        items = [{"query": "B", "site": "knaben"}, {"query": "A", "site": "apibay"}]
        out = self.run_search(items)
        self.assertEqual([(o["query"], o["site"]) for o in out], [("B", "knaben"), ("A", "apibay")])
        self.assertTrue(all(set(o) == {"query", "site", "error", "results"} for o in out))



H1, H2 = "a" * 40, "b" * 40
MEDIAINFO_PAGE = (b"<html><head><title>Example Film 2017</title><script>var x = 'Video: 480p';</script></head><body>"
                  b"<div class=sidebar>Other.Film.2019.2160p.HDR-OTHER</div><pre>Video\nFormat : HEVC\n"
                  b"Width : 3 840 pixels\n\nAudio #1\nFormat : E-AC-3 JOC\nChannel(s) : 6 channels</pre></body></html>")


class DetailTest(unittest.TestCase):
    """W4 Task 21: a link's detail page, read on the seedbox for what its name leaves out. Bot checks
    are never solved: a challenge stops that host and rests it. FlareSolverr-tagged sites are never asked."""
    setUp = SitesTest.setUp

    def run_detail(self, items, deadline_s=600, state=None):
        return magnet_worker.detail(items, self.clock.now() + deadline_s, sleep=self.clock.sleep, now=self.clock.now,
                                    state=state)

    def page(self, site="limetorrents", n=1):
        return f"{self.fake.base}/{site}/torrent/{n}/example-film-2017.html"

    def test_a_pages_pre_blocks_are_its_description(self):
        self.fake.replies["limetorrents"] = (200, HTML, MEDIAINFO_PAGE)
        [out] = self.run_detail([{"infohash": H1, "url": self.page()}])
        self.assertEqual((out["infohash"], out["url"], out["error"]), (H1, self.page(), ""))
        self.assertEqual(out["text"], "Video\nFormat : HEVC\nWidth : 3 840 pixels\nAudio #1\nFormat : E-AC-3 JOC\n"
                                      "Channel(s) : 6 channels")

    def test_a_page_with_no_pre_block_gives_its_text_without_scripts(self):
        body = (b"<html><head><script>var x = 'Video: 480p';</script><style>p{}</style></head><body><div>"
                b"VIDEO......: HEVC 3840x2160 HDR10<br>AUDIO......: DD+ 5.1 &amp; Atmos</div></body></html>")
        self.fake.replies["limetorrents"] = (200, HTML, body)
        [out] = self.run_detail([{"infohash": H1, "url": self.page()}])
        self.assertEqual(out["text"], "VIDEO......: HEVC 3840x2160 HDR10\nAUDIO......: DD+ 5.1 & Atmos")

    def test_a_pirate_bay_page_is_read_through_apibays_description(self):
        self.fake.replies["apibay"] = (200, JSON, json.dumps({"id": "123", "descr": "Audio: TrueHD 7.1 Atmos"}).encode())
        [out] = self.run_detail([{"infohash": H1, "url": "https://thepiratebay.org/description.php?id=123"}])
        self.assertEqual((out["error"], out["text"]), ("", "Audio: TrueHD 7.1 Atmos"))
        self.assertEqual([h[2] for h in self.fake.hits], ["/apibay/t.php?id=123"])

    def test_a_pirate_bay_page_through_a_mirror_path_is_read_through_apibay_too(self):
        self.fake.replies["apibay"] = (200, JSON, json.dumps({"id": "77", "descr": "Video: HDR10"}).encode())
        [out] = self.run_detail([{"infohash": H1, "url": "https://mirror.example.invalid/thepiratebay/description.php?id=77"}])
        self.assertEqual((out["error"], [h[2] for h in self.fake.hits]), ("", ["/apibay/t.php?id=77"]))

    def test_a_url_with_spaces_is_asked_with_them_escaped(self):
        self.fake.replies["limetorrents"] = (200, HTML, MEDIAINFO_PAGE)
        [out] = self.run_detail([{"infohash": H1, "url": self.fake.base + "/limetorrents/Example-Film-7-1   -torrent-1.html"}])
        self.assertEqual((out["error"], [h[2] for h in self.fake.hits]), ("", ["/limetorrents/Example-Film-7-1%20%20%20-torrent-1.html"]))

    def test_flaresolverr_sites_and_odd_urls_are_never_asked(self):
        urls = ["https://1337x.to/torrent/1/example/", "https://eztvx.to/ep/1/example/", "https://nyaa.si/view/1",
                "ftp://example.invalid/x", "", None]
        out = self.run_detail([{"infohash": H1, "url": u} for u in urls])
        self.assertEqual([o["error"] for o in out], ["skipped"] * len(urls))
        self.assertEqual(self.fake.hits, [])

    def test_a_challenge_stops_that_host_and_rests_it_across_runs(self):
        self.fake.replies["limetorrents"] = (403, dict(HTML, **{"cf-mitigated": "challenge"}), fixture("challenge.html"))
        state = {}
        out = self.run_detail([{"infohash": H1, "url": self.page(n=1)}, {"infohash": H2, "url": self.page(n=2)}],
                              state=state)
        self.assertEqual([o["error"] for o in out], ["challenge", "challenge"])
        self.assertEqual(len(self.fake.hits), 1)
        self.assertEqual(state["site_cooldown"]["limetorrents"]["why"], "challenge")
        self.fake.replies["limetorrents"] = (200, HTML, MEDIAINFO_PAGE)
        [again] = self.run_detail([{"infohash": H1, "url": self.page()}], state=state)
        self.assertEqual((again["error"], len(self.fake.hits)), ("challenge", 1))

    def test_pages_on_one_host_are_3s_apart(self):
        self.fake.replies["limetorrents"] = (200, HTML, MEDIAINFO_PAGE)
        self.run_detail([{"infohash": H1, "url": self.page(n=1)}, {"infohash": H2, "url": self.page(n=2)}])
        self.assertEqual(self.clock.slept, [magnet_worker.QUERY_GAP_S])

    def test_a_page_that_isnt_there_is_an_error_and_past_the_deadline_is_skipped(self):
        [out] = self.run_detail([{"infohash": H1, "url": self.page()}])
        self.assertEqual(out["error"], "unrecognised")
        [out] = self.run_detail([{"infohash": H1, "url": self.page()}], deadline_s=-1)
        self.assertEqual(out["error"], "skipped")

    def test_a_long_page_is_cut_to_the_text_limit(self):
        self.fake.replies["limetorrents"] = (200, HTML, b"<pre>" + b"x" * (magnet_worker.DETAIL_TEXT_MAX + 50) + b"</pre>")
        [out] = self.run_detail([{"infohash": H1, "url": self.page()}])
        self.assertEqual(len(out["text"]), magnet_worker.DETAIL_TEXT_MAX)

    def test_a_detail_job_runs(self):
        self.fake.replies["limetorrents"] = (200, HTML, MEDIAINFO_PAGE)
        out = magnet_worker.run_job({"id": "dtl-1", "kind": "detail", "items": [{"infohash": H1, "url": self.page()}]},
                                    {}, time.time() + 60)
        self.assertEqual((out["id"], [o["error"] for o in out["items"]]), ("dtl-1", [""]))


if __name__ == "__main__":
    unittest.main()
