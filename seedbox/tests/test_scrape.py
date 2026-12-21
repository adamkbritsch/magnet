"""Tracker scrape: BEP 15 UDP, HTTP /scrape, the skip list. Localhost fakes only:
the real default trackers are patched out, so no test ever contacts a tracker."""
import datetime
import http.server
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

import magnet_worker

PROTOCOL_ID = 0x41727101980


def h(i):
    return f"{i:040x}"


def benc(v):
    if isinstance(v, int):
        return b"i%de" % v
    if isinstance(v, str):
        v = v.encode()
    if isinstance(v, bytes):
        return b"%d:%s" % (len(v), v)
    if isinstance(v, dict):
        keys = sorted(k.encode() if isinstance(k, str) else k for k in v)
        lookup = {(k.encode() if isinstance(k, str) else k): x for k, x in v.items()}
        return b"d" + b"".join(benc(k) + benc(lookup[k]) for k in keys) + b"e"
    raise TypeError(type(v))


class FakeUDPTracker:
    """BEP 15 connect + scrape on 127.0.0.1. counts: hash -> (seeders, completed, leechers)."""

    def __init__(self, counts=None, silent=False):
        self.counts = counts or {}
        self.silent = silent
        self.scrape_packets = 0
        self.hashes_asked = []
        self.packets = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.1)
        self.url = "udp://127.0.0.1:%d/announce" % self.sock.getsockname()[1]
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._serve, daemon=True)
        self._t.start()

    def _serve(self):
        conn_id = 0x1122334455667788
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            self.packets += 1
            if self.silent:
                continue
            if len(data) == 16:
                pid, action, tid = struct.unpack(">QII", data)
                if pid == PROTOCOL_ID and action == 0:
                    self.sock.sendto(struct.pack(">IIQ", 0, tid, conn_id), addr)
            elif len(data) >= 16:
                cid, action, tid = struct.unpack(">QII", data[:16])
                if cid != conn_id or action != 2:
                    continue
                self.scrape_packets += 1
                out = struct.pack(">II", 2, tid)
                for i in range(16, len(data), 20):
                    hx = data[i:i + 20].hex()
                    self.hashes_asked.append(hx)
                    out += struct.pack(">III", *self.counts.get(hx, (0, 0, 0)))
                self.sock.sendto(out, addr)

    def close(self):
        self._stop.set()
        self._t.join(1)
        self.sock.close()


class FakeHTTPTracker:
    """GET /scrape?info_hash=... answering a bencoded files dict."""

    def __init__(self, counts, raw=None):
        tracker = self
        self.paths = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                tracker.paths.append(self.path)
                url = urllib.parse.urlsplit(self.path)
                if url.path != "/scrape":
                    self.send_response(404)
                    self.end_headers()
                    return
                files = {}
                for part in url.query.split("&"):
                    k, _, v = part.partition("=")
                    if k == "info_hash":
                        b = urllib.parse.unquote_to_bytes(v)
                        s, c, l = counts.get(b.hex(), (0, 0, 0))
                        files[b] = {"complete": s, "downloaded": c, "incomplete": l}
                body = raw if raw is not None else benc({"files": files})
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/announce" % self.server.server_address[1]
        self._t = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._t.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class DripHTTPTracker:
    """A /scrape whose reply comes one byte every `gap` seconds: each read is quick, the whole reply is not."""

    def __init__(self, body, gap=0.1):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    for b in body:
                        self.wfile.write(bytes([b]))
                        self.wfile.flush()
                        time.sleep(gap)
                except OSError:
                    pass

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/announce" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ScrapeTest(unittest.TestCase):
    def setUp(self):
        for name, value in (("DEFAULT_TRACKERS", ()), ("TIMEOUT_S", 0.2)):
            p = mock.patch.object(magnet_worker, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.fakes = []

    def tearDown(self):
        for f in self.fakes:
            f.close()

    def udp(self, **kw):
        f = FakeUDPTracker(**kw)
        self.fakes.append(f)
        return f

    def later(self, s=60):
        return time.time() + s

    def test_udp_scrape_batches_70_and_reads_triples(self):
        counts = {h(i): (i, i * 10, i + 1) for i in range(150)}
        t = self.udp(counts=counts)
        items = [{"infohash": h(i), "trackers": [t.url]} for i in range(150)]
        out = magnet_worker.scrape(items, {}, self.later())
        self.assertEqual(t.scrape_packets, 3)
        self.assertEqual(len(out), 150)
        by = {o["infohash"]: o["per_tracker"] for o in out}
        self.assertEqual(by[h(7)], [{"tracker": t.url, "ok": True, "seeders": 7, "leechers": 8, "completed": 70}])
        self.assertEqual(by[h(149)][0]["seeders"], 149)

    def test_http_scrape_uses_scrape_url_and_reads_files_dict(self):
        f = FakeHTTPTracker({h(1): (12, 300, 4)})
        self.fakes.append(f)
        out = magnet_worker.scrape([{"infohash": h(1), "trackers": [f.url]}, {"infohash": h(2), "trackers": [f.url]}],
                                   {}, self.later())
        self.assertEqual(len(f.paths), 1)
        self.assertTrue(f.paths[0].startswith("/scrape?"))
        self.assertEqual(f.paths[0].count("info_hash="), 2)
        by = {o["infohash"]: o["per_tracker"][0] for o in out}
        self.assertEqual(by[h(1)], {"tracker": f.url, "ok": True, "seeders": 12, "leechers": 4, "completed": 300})
        self.assertEqual((by[h(2)]["ok"], by[h(2)]["seeders"]), (True, 0))

    def test_each_item_asks_own_trackers_plus_defaults_once(self):
        a, b = self.udp(counts={h(1): (5, 0, 0)}), self.udp(counts={h(1): (3, 0, 0)})
        with mock.patch.object(magnet_worker, "DEFAULT_TRACKERS", (a.url,)):
            out = magnet_worker.scrape([{"infohash": h(1), "trackers": [a.url, " " + a.url.upper(), b.url]}],
                                       {}, self.later())
        self.assertEqual(sorted(p["tracker"] for p in out[0]["per_tracker"]), sorted([a.url, b.url]))
        self.assertEqual((a.hashes_asked, b.hashes_asked), ([h(1)], [h(1)]))

    def test_tracker_without_answer_is_ok_false_not_zero(self):
        t = self.udp(silent=True)
        out = magnet_worker.scrape([{"infohash": h(1), "trackers": [t.url]}], {}, self.later())
        self.assertEqual(out[0]["per_tracker"], [{"tracker": t.url, "ok": False}])

    def test_tracker_failing_three_runs_is_skipped_then_retried_after_7_days(self):
        t, ok = self.udp(silent=True), self.udp(counts={h(1): (1, 0, 0)})   # ok: the box itself was online
        state = {}
        items = [{"infohash": h(1), "trackers": [t.url, ok.url]}]

        def row(out):
            return next(p for p in out[0]["per_tracker"] if p["tracker"] == t.url)

        for _ in range(3):
            magnet_worker.scrape(items, state, self.later())          # a direct call is a run of its own
        self.assertEqual(state["skip"][t.url]["fails"], 3)
        before = t.packets
        out = magnet_worker.scrape(items, state, self.later())
        self.assertEqual(t.packets, before)                       # skipped: not contacted
        self.assertEqual(row(out), {"tracker": t.url, "ok": False})
        eight_days_ago = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=8)
        state["skip"][t.url]["since"] = eight_days_ago.isoformat(timespec="seconds")
        t.silent = False
        out = magnet_worker.scrape(items, state, self.later())
        self.assertGreater(t.packets, before)                     # retried after 7 days
        self.assertTrue(row(out)["ok"])
        self.assertNotIn(t.url, state.get("skip", {}))            # an answer clears it

    def test_scrape_stops_at_deadline_and_marks_rest_not_ok(self):
        t = self.udp(counts={h(1): (5, 0, 0)})
        state = {}
        out = magnet_worker.scrape([{"infohash": h(1), "trackers": [t.url]}], state, time.time() - 1)
        self.assertEqual(out[0]["per_tracker"], [{"tracker": t.url, "ok": False}])
        self.assertEqual(t.packets, 0)
        self.assertEqual(state.get("skip", {}), {})               # not asked is not a failure

    def run_main(self, jobs):
        """Scrape jobs through the worker's own loop; returns the state it saved."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.makedirs(os.path.join(tmp.name, "jobs"))
        for n, job in enumerate(jobs):
            path = os.path.join(tmp.name, "jobs", job["id"] + ".json")
            with open(path, "w") as f:
                json.dump(job, f)
            os.utime(path, (1000 + n, 1000 + n))
        with mock.patch.object(magnet_worker, "_log"):
            magnet_worker.main(tmp.name)
        with open(os.path.join(tmp.name, "state.json")) as f:
            return json.load(f)

    def test_skip_list_counts_one_failure_per_run_not_per_job(self):
        silent, ok = self.udp(silent=True), self.udp(counts={h(1): (5, 0, 0)})
        jobs = [{"id": "j%d" % i, "kind": "scrape", "items": [{"infohash": h(1), "trackers": [silent.url, ok.url]}]}
                for i in range(3)]
        self.assertEqual(self.run_main(jobs)["skip"][silent.url]["fails"], 1)

    def test_a_run_where_no_tracker_answers_counts_no_failures(self):
        silent = self.udp(silent=True)
        jobs = [{"id": "j1", "kind": "scrape", "items": [{"infohash": h(1), "trackers": [silent.url]}]}]
        self.assertEqual(self.run_main(jobs).get("skip", {}), {})        # the box was offline, not the tracker

    def test_malformed_tracker_url_is_no_answer_not_a_crash(self):
        t = self.udp(counts={h(1): (5, 0, 0)})
        bad = ["udp://[bad/announce", "http://[bad/announce"]
        out = magnet_worker.scrape([{"infohash": h(1), "trackers": bad + [t.url]}], {}, self.later())
        by = {p["tracker"]: p for p in out[0]["per_tracker"]}
        self.assertEqual([by[b] for b in bad], [{"tracker": b, "ok": False} for b in bad])
        self.assertEqual(by[t.url]["seeders"], 5)

    def test_bad_bencode_reply_is_no_answer_not_a_crash(self):
        f = FakeHTTPTracker({}, raw=b"dli1eei2ee")          # a list as a dict key
        self.fakes.append(f)
        t = self.udp(counts={h(1): (5, 0, 0)})
        out = magnet_worker.scrape([{"infohash": h(1), "trackers": [f.url, t.url]}], {}, self.later())
        by = {p["tracker"]: p for p in out[0]["per_tracker"]}
        self.assertEqual((by[f.url], by[t.url]["seeders"]), ({"tracker": f.url, "ok": False}, 5))

    def test_http_tracker_dripping_bytes_is_cut_off(self):
        d = DripHTTPTracker(b"d5:filesde" + b" " * 30)
        self.fakes.append(d)
        with mock.patch.object(magnet_worker, "HTTP_TOTAL_S", 0.8):
            t0 = time.monotonic()
            out = magnet_worker.scrape([{"infohash": h(1), "trackers": [d.url]}], {}, self.later())
            took = time.monotonic() - t0
        self.assertEqual(out[0]["per_tracker"], [{"tracker": d.url, "ok": False}])
        self.assertLess(took, 2.0)


if __name__ == "__main__":
    unittest.main()
