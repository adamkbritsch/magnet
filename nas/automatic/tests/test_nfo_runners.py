"""W4 Task 16: the check and search runners, on a fake NfoContext. Made-up names and hashes only."""
import datetime
import json
import unittest
from unittest import mock

from automatic.nfo import check, queue, search
from automatic.nfo.check import JOBS_KEY, LAST_RESULT_KEY, STALE_KEY, delete_result
from automatic.nfo.constants import WORKER_ROOT
from automatic.nfo.doc import Episode, Found, Link, MadeFrom, MovieDoc, Quality, Search, Season, ShowDoc, UniqueId, Version
from automatic.nfo.match import RULES
from automatic.nfo.types import Check
from automatic.sorter import RelayError

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
MOVIE = "/queue/Vol/Movies/Example Film (2017)"
OTHER = "/queue/Vol/Movies/Other Film (2019)"
GB = 10 ** 9
WEB = "Example Film (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"


def hx(n):
    return "%040x" % (0xbeef0000 + n)


def ago(**kw):
    return (NOW - datetime.timedelta(**kw)).isoformat(timespec="seconds")


def uri(n, *trackers):
    return "magnet:?xt=urn:btih:" + hx(n) + "".join("&tr=" + t for t in trackers)


def row(target, link_id, n, checked="", status="alive", covers="", since="", until="", u=None, kind="movie"):
    return {"target": target, "link_id": link_id, "kind": kind, "covers": covers, "infohash": hx(n),
            "uri": u if u is not None else uri(n), "name": "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP",
            "size": 2000, "status": status, "odds": None, "checked": checked, "since": since,
            "recheck_until": until}


class FakeStore:
    def __init__(self):
        self.kv, self.links, self.items, self.log, self.history = {}, [], [], [], {}
        self.waiting = set()                              # titles whose .nfo has a row of the owner's still to do

    def get(self, key, default=None):
        v = self.kv.get(key, default)
        return json.loads(json.dumps(v))                  # a copy, as the real store's JSON is

    def put(self, key, value):
        self.kv[key] = json.loads(json.dumps(value))

    def nfo_links(self, kind=None, target=None):
        return [dict(r) for r in self.links if (kind is None or r["kind"] == kind)
                and (target is None or r["target"] == target)]

    def nfo_waiting(self, target, kinds):
        return target in self.waiting

    def nfo_items(self, kind=None):
        return [dict(r) for r in self.items if kind is None or r["kind"] == kind]

    def nfo_check_log(self, target, link_id, infohash, units, c):
        self.log.append((target, link_id, infohash, list(units), c))
        self.history.setdefault((target, link_id), []).append(dict(c.__dict__, units=list(units)))

    def nfo_check_history(self, target, link_id):
        return [dict(r) for r in self.history.get((target, link_id), [])]


class FakeRelay:
    def __init__(self):
        self.files, self.calls = {}, []

    def upload(self, path, data):
        self.calls.append(("upload", path))
        self.files[path] = bytes(data)

    def fetch(self, path, limit=4 * 1024 * 1024):
        self.calls.append(("fetch", path))
        if path not in self.files:
            raise RelayError(f"GET v1/fetch: 404 {path}")
        if len(self.files[path]) > limit:
            raise RelayError(f"{path}: larger than {limit} bytes")       # as sorter.Relay says it
        return self.files[path]

    def call(self, method, path, params=None, body=None):
        self.calls.append((path, (body or params or {}).get("path")))
        if path == "v1/rename":                             # the real one's words (guards.validate_rename)
            raise RelayError('POST v1/rename: 400 {"error": "the seedbox is read-only -- transfer it and rename the copy"}')
        if path == "v1/delete":
            self.files.pop(body["path"], None)
        return {}

    def job_files(self):
        return {p: json.loads(b) for p, b in self.files.items() if p.startswith(WORKER_ROOT + "/jobs/")}


class FakeCtx:
    def __init__(self):
        self.store, self.relay = FakeStore(), FakeRelay()
        self.qbit = self.torrents = None
        self.rows, self.attn, self.logs, self.docs = [], {}, [], {}
        self.watching, self.now = False, NOW

    def log(self, msg):
        self.logs.append(msg)

    def streaming(self):
        return self.watching

    def clock(self):
        return self.now.timestamp()

    def read(self, target):
        return self.docs.get(target)

    def enqueue(self, r):
        self.rows.append(r)
        return True

    def attention(self, key, title, detail):
        self.attn[key] = (title, detail)

    def attention_clear(self, key):
        self.attn.pop(key, None)

    def kinds(self, kind):
        return [r for r in self.rows if r[1] == kind]


def zero(at, trackers=3):
    return Check(at, 0, 0, 0, trackers, "scrape", 0)


class FakeChecker:
    def __init__(self, done=()):
        self.queued, self.done, self.firsts, self.texts, self.wait = [], list(done), [], [], False
        self.probes, self.probe_modes = [], {}
        self.run, self.new = False, []

    def queue(self, infohash, magnet, covers, nas_size, first=False, text=False, probe=False):
        self.queued.append((infohash, magnet, covers, nas_size))
        if first:
            self.firsts.append(infohash)
        if text:
            self.texts.append(infohash)
        if probe:
            self.probes.append(infohash)
            self.probe_modes[infohash] = probe

    def waiting(self):
        return self.wait

    def running(self):
        return self.run

    def probing(self):
        return False

    def tick(self, new=True, keep=False):
        self.new.append(new)
        return list(self.done)

    def settle(self, infohash, tries=0):
        self.done = [d for d in self.done if tries or d["infohash"] != infohash]


def pt(seeders, ok=True):
    return {"tracker": "udp://t.example.invalid:1337/announce", "ok": ok, "seeders": seeders, "leechers": 1,
            "completed": 5} if ok else {"tracker": "udp://t.example.invalid:1/announce", "ok": False}


class CheckRunnerTest(unittest.TestCase):
    def setUp(self):
        self.ctx = FakeCtx()

    def put_result(self, job_id, items, finished=None):
        body = {"id": job_id, "items": items, "finished": finished or ago(minutes=5)}
        self.ctx.relay.files[f"{WORKER_ROOT}/results/{job_id}.json"] = json.dumps(body).encode()

    def pending(self, job_id, links, at=None):
        jobs = self.ctx.store.get(JOBS_KEY, {})
        jobs[job_id] = {"at": at or ago(minutes=10), "links": links}
        self.ctx.store.put(JOBS_KEY, jobs)

    def test_ticks_do_nothing_while_streaming(self):
        self.ctx.watching = True
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        self.assertEqual(check.tick(self.ctx), 60)
        self.assertEqual(search.tick(self.ctx), 60)
        self.assertEqual((self.ctx.relay.calls, self.ctx.rows), ([], []))

    def test_due_links_go_up_as_a_job_under_its_own_name(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8), u=uri(1, "udp://a.example.invalid:80")),
                                row(MOVIE, "L2", 2, checked=ago(days=1)),
                                row(OTHER, "L1", 1, checked="", covers="")]
        self.assertEqual(check.tick(self.ctx), check.CHECK_FAST_S)
        uploads = [p for k, p in self.ctx.relay.calls if k == "upload"]
        self.assertEqual(len(uploads), 1)
        self.assertTrue(uploads[0].startswith(WORKER_ROOT + "/jobs/") and uploads[0].endswith(".json"))
        [(path, job)] = self.ctx.relay.job_files().items()
        self.assertEqual(path, uploads[0])
        self.assertEqual(job["kind"], "scrape")
        self.assertEqual(job["items"], [{"infohash": hx(1), "trackers": ["udp://a.example.invalid:80"]}])
        jobs = self.ctx.store.get(JOBS_KEY)
        self.assertEqual(sorted(l[:3] for l in jobs[job["id"]]["links"]), [[MOVIE, "L1", hx(1)], [OTHER, "L1", hx(1)]])
        check.tick(self.ctx)                                   # pending: not sent again
        self.assertEqual(len([1 for k, _ in self.ctx.relay.calls if k == "upload"]), 1)

    def test_scrape_result_is_logged_enqueued_and_deleted(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8)), row(OTHER, "L3", 1, checked=ago(days=8))]
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []], [OTHER, "L3", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(9), pt(3), pt(0, ok=False)]}])
        check.tick(self.ctx)
        self.assertEqual([(t, l) for t, l, *_ in self.ctx.store.log], [(MOVIE, "L1"), (OTHER, "L3")])
        rows = self.ctx.kinds("check")
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0][3]["status"], rows[0][3]["check"]["seeders"], rows[0][3]["check"]["trackers"]),
                         ("alive", 9, 2))
        self.assertGreater(rows[0][3]["odds"], 0.5)
        self.assertIn(("v1/delete", f"{WORKER_ROOT}/results/chk-1.json"), self.ctx.relay.calls)
        self.assertNotIn("chk-1", self.ctx.store.get(JOBS_KEY))
        self.assertEqual(self.ctx.store.get(LAST_RESULT_KEY), NOW.isoformat(timespec="seconds"))

    def test_result_files_not_ours_are_left_alone(self):
        self.ctx.relay.files[f"{WORKER_ROOT}/results/x.json"] = b'{"id": "x", "items": []}'
        check.tick(self.ctx)
        search.tick(self.ctx)
        touched = [p for _, p in self.ctx.relay.calls]
        self.assertNotIn(f"{WORKER_ROOT}/results/x.json", touched)
        self.assertIn(f"{WORKER_ROOT}/results/x.json", self.ctx.relay.files)

    def test_stale_job_is_dropped_and_its_links_are_due_again(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8))]
        self.pending("chk-old", [[MOVIE, "L1", hx(1), []]], at=ago(days=2, minutes=1))
        check.tick(self.ctx)
        jobs = self.ctx.store.get(JOBS_KEY)
        self.assertNotIn("chk-old", jobs)
        self.assertEqual(len(jobs), 1)                         # the link went up again in a new job

    def test_stale_job_file_and_late_result_are_deleted_and_nothing_else(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8))]
        self.pending("chk-old", [[MOVIE, "L1", hx(1), []]], at=ago(days=2, minutes=1))
        self.ctx.relay.files[f"{WORKER_ROOT}/jobs/chk-old.json"] = b"{}"
        deletes = lambda: [c[1] for c in self.ctx.relay.calls if c[0] == "v1/delete"]
        check.tick(self.ctx)
        self.assertEqual(deletes(), [f"{WORKER_ROOT}/jobs/chk-old.json"])   # a run that had it open may still write
        self.ctx.relay.files[f"{WORKER_ROOT}/results/chk-old.json"] = b'{"id": "chk-old", "items": []}'
        self.ctx.now = NOW + datetime.timedelta(hours=1)
        before = len(self.ctx.relay.calls)
        check.tick(self.ctx)
        self.assertEqual(deletes(), [f"{WORKER_ROOT}/jobs/chk-old.json", f"{WORKER_ROOT}/results/chk-old.json"])
        self.assertNotIn(("fetch", f"{WORKER_ROOT}/results/chk-old.json"), self.ctx.relay.calls[before:])  # unread
        self.ctx.now = NOW + datetime.timedelta(hours=2)
        check.tick(self.ctx)
        self.assertEqual(len(deletes()), 2)                    # forgotten once both are gone
        for jid, sub in (("chk-old", "jobs"), ("chk-old", "state"), ("../x", "jobs"), ("not-ours", "jobs"),
                         ("not-ours", "results"), ("chk-old", "results/../jobs"), (None, "jobs")):
            self.assertFalse(check.delete_worker_file(self.ctx, JOBS_KEY, jid, sub), (jid, sub))
        self.assertEqual(len(deletes()), 2)

    def test_a_scrape_job_that_is_out_is_looked_for_every_five_minutes(self):
        """The worker answers in a few minutes; an hour's wait held up every link after the first job's."""
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.assertEqual(check.tick(self.ctx), check.CHECK_FAST_S)
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(4)]}])
        self.assertEqual(check.tick(self.ctx), check.TICK_S)

    def relay_that_sees_nothing(self):
        """The relay looks through a mount that doesn't show the worker's folder: every delete there is a 404."""
        real, tried = self.ctx.relay.call, []

        def call(method, path, params=None, body=None):
            if path == "v1/delete":
                tried.append(body["path"])
                raise RelayError('POST v1/delete: 404 {"error": "no such item: %s"}' % body["path"])
            return real(method, path, params, body)
        self.ctx.relay.call = call
        return tried

    def test_a_result_that_is_not_there_is_not_deleted_again_and_again(self):
        tried = self.relay_that_sees_nothing()
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(4)]}])
        for hours in range(3):
            self.ctx.now = NOW + datetime.timedelta(hours=hours)
            check.tick(self.ctx)
        self.assertEqual(tried, [f"{WORKER_ROOT}/results/chk-1.json"])
        self.assertEqual(self.ctx.store.get(JOBS_KEY), {})
        self.assertEqual([m for m in self.ctx.logs if "failed" in m], [])

    def test_a_dropped_job_that_is_not_there_is_forgotten(self):
        tried = self.relay_that_sees_nothing()
        self.pending("chk-old", [], at=ago(days=2, minutes=1))
        for hours in range(4):
            self.ctx.now = NOW + datetime.timedelta(hours=hours)
            check.tick(self.ctx)
        self.assertEqual(tried, [f"{WORKER_ROOT}/jobs/chk-old.json", f"{WORKER_ROOT}/results/chk-old.json"])
        self.assertEqual(self.ctx.store.get(JOBS_KEY + check.DROPPED_SUFFIX), {})
        self.assertFalse(any("gave up" in m for m in self.ctx.logs))

    def test_a_dropped_job_whose_deletes_keep_failing_is_given_up(self):
        self.pending("chk-old", [], at=ago(days=2, minutes=1))
        real = self.ctx.relay.call
        def failing(method, path, params=None, body=None):
            if path == "v1/delete":
                self.ctx.relay.calls.append((path, body["path"]))
                raise RelayError("POST v1/delete: 502")
            return real(method, path, params, body)
        self.ctx.relay.call = failing
        for hours in range(5):
            self.ctx.now = NOW + datetime.timedelta(hours=hours)
            check.tick(self.ctx)
        self.assertEqual(self.ctx.store.get(JOBS_KEY + check.DROPPED_SUFFIX), {})
        self.assertEqual(len([c for c in self.ctx.relay.calls if c[0] == "v1/delete"]), 3)
        self.assertTrue(any("gave up clearing the dropped worker job chk-old" in m for m in self.ctx.logs))

    def test_result_delete_refuses_anything_else(self):
        self.pending("chk-1", [])
        jobs = self.ctx.store.get(JOBS_KEY)
        jobs["saved-1"] = {"at": ago(minutes=1), "links": [], "saved": True}
        self.ctx.store.put(JOBS_KEY, jobs)
        for bad in ("../x", "a/b", ".x.json.tmp", "chk-1", "not-ours", "", "x" * 65, None):
            self.assertFalse(delete_result(self.ctx, JOBS_KEY, bad), bad)
        self.assertEqual([c for c in self.ctx.relay.calls if c[0] == "v1/delete"], [])
        self.assertEqual(len(self.ctx.logs), 8)
        self.assertTrue(delete_result(self.ctx, JOBS_KEY, "saved-1"))
        self.assertEqual([c for c in self.ctx.relay.calls if c[0] == "v1/delete"],
                         [("v1/delete", f"{WORKER_ROOT}/results/saved-1.json")])
        self.assertFalse(delete_result(self.ctx, "nfo.other.jobs", "saved-1"))   # another runner's key: not recorded there

    def test_worker_stale_posts_then_clears_attention(self):
        self.ctx.store.put(LAST_RESULT_KEY, ago(minutes=31))
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]], at=ago(minutes=31))
        check.tick(self.ctx)
        self.assertIn(STALE_KEY, self.ctx.attn)
        self.assertIn("30 minutes", self.ctx.attn[STALE_KEY][1])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(4)]}])
        check.tick(self.ctx)
        self.assertNotIn(STALE_KEY, self.ctx.attn)

    def test_a_fresh_job_does_not_post_stale(self):
        self.ctx.store.put(LAST_RESULT_KEY, ago(hours=5))
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]], at=ago(minutes=29))
        check.tick(self.ctx)
        self.assertNotIn(STALE_KEY, self.ctx.attn)

    def test_one_scrape_job_at_a_time(self):
        self.ctx.store.links = [row(MOVIE, f"L{n}", n) for n in range(4500)]
        check.tick(self.ctx)
        [job] = self.ctx.relay.job_files().values()
        self.assertEqual(len(job["items"]), check.SCRAPE_JOB_MAX)
        self.ctx.now = NOW + datetime.timedelta(hours=3)          # unanswered for hours: still the only one
        check.tick(self.ctx)
        self.assertEqual(len(self.ctx.relay.job_files()), 1)

    def test_no_job_right_after_a_restart_within_the_hour(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        self.ctx.store.put(check.LAST_SUBMIT_KEY, ago(minutes=10))
        check.tick(self.ctx)
        self.assertEqual(self.ctx.relay.job_files(), {})
        self.ctx.now = NOW + datetime.timedelta(minutes=50)
        check.tick(self.ctx)
        self.assertEqual(len(self.ctx.relay.job_files()), 1)

    def test_saved_links_are_not_sent_again_before_the_writer_catches_up(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8))]
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(9), pt(3)]}], finished=ago(minutes=5))
        check.tick(self.ctx)
        self.assertEqual(self.ctx.relay.job_files(), {})                       # the index still says 8 days
        self.ctx.now = NOW + datetime.timedelta(hours=2)
        check.tick(self.ctx)
        self.assertEqual(self.ctx.relay.job_files(), {})
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(minutes=5))]  # the writer caught up
        check.tick(self.ctx)
        self.assertEqual((self.ctx.relay.job_files(), self.ctx.store.get(check.RECENT_KEY)), ({}, {}))

    def test_a_result_over_four_mib_is_read(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8))]
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(9), pt(3)], "pad": "x" * (5 << 20)}])
        check.tick(self.ctx)
        self.assertEqual([(t, l) for t, l, *_ in self.ctx.store.log], [(MOVIE, "L1")])

    def test_a_result_too_large_to_read_is_set_aside_not_awaited(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8))]
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(9)]}])
        with mock.patch.object(check, "RESULT_LIMIT", 100):
            check.tick(self.ctx)
        self.assertEqual(self.ctx.store.log, [])
        self.assertIn(("v1/delete", f"{WORKER_ROOT}/results/chk-1.json"), self.ctx.relay.calls)
        self.assertTrue(any("too large" in m for m in self.ctx.logs), self.ctx.logs)

    def test_an_error_on_one_link_skips_only_that_link(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8)), row(OTHER, "L3", 2, checked=ago(days=8))]
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []], [OTHER, "L3", hx(2), []]])
        self.put_result("chk-1", [{"infohash": hx(n), "per_tracker": [pt(9)]} for n in (1, 2)])
        real = self.ctx.store.nfo_check_log
        def failing(target, *a):
            if target == OTHER:
                raise RuntimeError("disk full")
            return real(target, *a)
        self.ctx.store.nfo_check_log = failing
        check.tick(self.ctx)
        self.assertEqual([r[0] for r in self.ctx.kinds("check")], [MOVIE])
        self.assertIn(("v1/delete", f"{WORKER_ROOT}/results/chk-1.json"), self.ctx.relay.calls)
        self.assertTrue(any(OTHER in m for m in self.ctx.logs), self.ctx.logs)

    def test_a_rerun_after_a_kill_logs_each_check_once(self):
        finished = ago(minutes=5)
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8))]
        self.ctx.store.history[(MOVIE, "L1")] = [Check(finished, 9, 1, 5, 1, "scrape", 1).__dict__]   # logged, then killed
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(9)]}], finished=finished)
        check.tick(self.ctx)
        self.assertEqual(self.ctx.store.log, [])
        self.assertEqual(len(self.ctx.kinds("check")), 1)

    def test_a_result_that_fails_to_save_twice_is_set_aside(self):
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(9)]}])
        with mock.patch.object(check, "_save_scrape", side_effect=RuntimeError("boom")):
            check.tick(self.ctx)
            self.assertIn("chk-1", self.ctx.store.get(JOBS_KEY))
            check.tick(self.ctx)
        self.assertNotIn("chk-1", self.ctx.store.get(JOBS_KEY))
        self.assertIn(("v1/delete", f"{WORKER_ROOT}/results/chk-1.json"), self.ctx.relay.calls)
        self.assertTrue(any("set aside" in m for m in self.ctx.logs), self.ctx.logs)

    def test_dead_verdict_abandons_and_left_posts_attention(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=1))]
        self.ctx.store.history[(MOVIE, "L1")] = [zero(ago(days=d)).__dict__ for d in (28, 21, 14, 7)]
        checker = FakeChecker([{"infohash": hx(1), "verdict": "dead", "left": True},
                               {"infohash": hx(2), "verdict": "ok"}])
        check.tick(self.ctx, checker=checker)
        [ab] = self.ctx.kinds("abandon")
        self.assertEqual((ab[0], ab[3]["infohash"], ab[3]["reason"]), (MOVIE, hx(1), "dead-a-month"))
        self.assertTrue(ab[3]["recheck_until"].startswith("2027-06-21"))
        self.assertIn("nfo-check-left-" + hx(1)[:8], self.ctx.attn)

    def test_wrong_verdict_abandons_as_wrong(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=1))]
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "wrong"}]))
        [ab] = self.ctx.kinds("abandon")
        self.assertEqual((ab[3]["reason"], ab[3]["recheck_until"]), ("wrong", ""))

    def test_fourth_zero_week_queues_a_metadata_check(self):
        self.ctx.docs[MOVIE] = MovieDoc(title="Example Film", year=2017, versions=[Version(file=WEB, size=9100, release=WEB)])
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=8))]
        self.ctx.store.history[(MOVIE, "L1")] = [zero(ago(days=d)).__dict__ for d in (22, 15, 8)]
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(0), pt(0)]}])
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.queued, [(hx(1), uri(1), [], 2000)])     # the link's own size, not the NAS file's
        self.assertEqual(self.ctx.kinds("check")[0][3]["status"], "no-seeders")

    def test_a_new_primary_link_gets_a_metadata_check(self):
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 5, status="unchecked"), link_obj("L2", 2, "OTHER", 30)])
        self.ctx.store.links = [row(MOVIE, "L1", 1, status="unchecked"), row(MOVIE, "L2", 2)]
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.queued, [(hx(1), uri(1), [], 2000)])   # W1's rank: same size, then the NAS group
        self.ctx.now = NOW + datetime.timedelta(hours=1)
        check.tick(self.ctx, checker=checker)
        self.assertEqual([q[0] for q in checker.queued], [hx(1), hx(2)])   # the backup now, the first one not again

    def test_checks_waiting_bring_the_next_tick_in_five_minutes(self):
        checker = FakeChecker()
        checker.wait = True
        self.assertEqual(check.tick(self.ctx, checker=checker), check.CHECK_FAST_S)
        self.assertEqual(check.CHECK_FAST_S, 300)
        checker.wait = False
        self.ctx.now = NOW + datetime.timedelta(hours=1)
        self.assertEqual(check.tick(self.ctx, checker=checker), check.TICK_S)

    def running(self):
        checker = FakeChecker()
        checker.run = checker.wait = True
        return checker

    def test_running_checks_are_looked_at_every_fifteen_seconds(self):
        self.assertEqual(check.tick(self.ctx, checker=self.running()), check.CHECK_POLL_S)
        self.assertEqual(check.CHECK_POLL_S, 15)

    def test_a_look_at_running_checks_does_nothing_else_until_five_minutes_have_passed(self):
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 5, status="unchecked")])
        self.ctx.store.links = [row(MOVIE, "L1", 1, status="unchecked")]
        checker = self.running()
        check.tick(self.ctx, checker=checker)
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.ctx.relay.calls.clear()
        looks = len(checker.new)
        self.ctx.now = NOW + datetime.timedelta(seconds=check.CHECK_FAST_S - 1)
        self.assertEqual(check.tick(self.ctx, checker=checker), check.CHECK_POLL_S)
        asked = [c for c in self.ctx.relay.calls if "/results/" in str(c[1])]
        self.assertEqual((asked, len(checker.new)), ([], looks + 1))
        self.ctx.now = NOW + datetime.timedelta(seconds=check.CHECK_FAST_S)
        self.assertEqual(check.tick(self.ctx, checker=checker), check.CHECK_POLL_S)
        self.assertIn(("fetch", f"{WORKER_ROOT}/results/chk-1.json"), self.ctx.relay.calls)

    def test_what_running_checks_find_is_used_at_the_next_look(self):
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 5, status="unchecked")])
        self.ctx.store.links = [row(MOVIE, "L1", 1, status="unchecked")]
        checker = self.running()
        check.tick(self.ctx, checker=checker)
        checker.done = [{"infohash": hx(1), "verdict": "ok", "files": [["Example.Film.2017.mkv", 2000]]}]
        self.ctx.now = NOW + datetime.timedelta(seconds=15)
        check.tick(self.ctx, checker=checker)
        self.assertEqual(check.link_files(self.ctx.store, hx(1))["verdict"], "ok")

    def test_running_checks_wait_while_someone_watches(self):
        self.ctx.watching = True
        checker = self.running()
        self.assertEqual(check.tick(self.ctx, checker=checker), check.STREAM_WAIT_S)
        self.assertEqual(checker.new, [])

    def box(self, tasks, minutes=4):
        """The worker's log, its last run so many minutes ago."""
        self.ctx.relay.files[WORKER_ROOT + "/worker.log"] = (
            f"{ago(minutes=30)} jobs done 1, left 0, tasks 140\n"
            f"{ago(minutes=minutes)} jobs done 0, left 3, tasks {tasks}, waited at {tasks} tasks\n").encode()

    def test_no_new_check_while_the_seedbox_is_near_its_cap(self):
        for tasks, minutes, new in ((126, 4, False), (125, 4, True), ("None", 4, True), (140, 25, True)):
            with self.subTest(tasks=tasks, minutes=minutes):
                self.setUp()
                self.box(tasks, minutes)
                checker = self.running()
                check.tick(self.ctx, checker=checker)
                self.assertEqual(checker.new, [new])

    def test_a_seedbox_count_that_cant_be_read_stops_nothing(self):
        checker = self.running()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.new, [True])

    def test_the_seedbox_count_is_read_every_five_minutes_and_a_change_is_logged_once(self):
        self.box(130)
        checker = self.running()
        for s in (0, 15, 30):
            self.ctx.now = NOW + datetime.timedelta(seconds=s)
            check.tick(self.ctx, checker=checker)
        log = ("fetch", WORKER_ROOT + "/worker.log")
        self.assertEqual((checker.new, self.ctx.relay.calls.count(log)), ([False] * 3, 1))
        self.assertEqual(len([m for m in self.ctx.logs if "130 tasks" in m]), 1)
        self.ctx.now = NOW + datetime.timedelta(minutes=5)
        self.box(90, minutes=-4)
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.new[-1], True)
        self.assertEqual(self.ctx.store.get(check.BOX_KEY)["tasks"], 90, "the count itself, not only one that is too high")

    def test_a_qb_error_costs_five_minutes_and_not_an_hour(self):
        checker = self.running()
        checker.tick = mock.Mock(side_effect=RuntimeError("qB went away"))
        self.assertEqual(check.tick(self.ctx, checker=checker), check.CHECK_FAST_S)       # the whole tick
        self.ctx.now = NOW + datetime.timedelta(seconds=15)
        self.assertEqual(check.tick(self.ctx, checker=checker), check.CHECK_FAST_S)       # a look
        self.assertEqual(len([m for m in self.ctx.logs if "qB went away" in m]), 2)

    def test_targets_that_gate_an_action_are_checked_first(self):
        other = "/queue/Vol/Movies/Other Film (2019)"
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 3)])
        self.ctx.docs[other] = movie_doc([link_obj("L1", 2, "GRP", 3)])
        self.ctx.store.links = [row(MOVIE, "L1", 1), row(other, "L1", 2)]
        self.ctx.store.put(check.META_FIRST_KEY, [other])        # a delete waits on this target's links
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual([q[0] for q in checker.queued], [hx(2), hx(1)])
        self.assertEqual(checker.firsts, [hx(2)])

    def test_every_live_link_of_a_target_a_delete_waits_on_is_checked_primaries_first(self):
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L2", 2, "OTHER", 30), link_obj("L1", 1, "GRP", 3),
                                          link_obj("L3", 3, "OTHER", 9, status="no-seeders")])
        self.ctx.store.links = [row(MOVIE, "L2", 2), row(MOVIE, "L1", 1), row(MOVIE, "L3", 3, status="no-seeders")]
        self.ctx.store.put(check.META_FIRST_KEY, [MOVIE])
        [primary] = [ln.infohash for ln in check.primary_links(self.ctx.docs[MOVIE])]
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        rest = ({hx(1), hx(2)} - {primary}).pop()
        self.assertEqual([q[0] for q in checker.queued], [primary, rest])         # the primary, then the rest live
        self.assertEqual(checker.firsts, [primary, rest])

    def test_a_link_that_becomes_primary_is_checked_then(self):
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 5), link_obj("L2", 2, "OTHER", 30)])
        self.ctx.store.links = [row(MOVIE, "L1", 1), row(MOVIE, "L2", 2)]
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L2", 2, "OTHER", 30)])          # L1 was abandoned
        self.ctx.store.links = [row(MOVIE, "L2", 2)]
        self.ctx.now = NOW + datetime.timedelta(hours=1)
        check.tick(self.ctx, checker=checker)
        self.assertEqual([q[0] for q in checker.queued], [hx(1), hx(2)])

    def backups(self):
        """A film with a first link and two more, and a season's backup: the first ones read, nothing waiting."""
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 5), link_obj("L2", 2, "OTHER", 30), link_obj("L3", 3, "THIRD", 9)])
        self.ctx.store.links = [row(SHOW, "L9", 9, covers="S01"), row(MOVIE, "L1", 1), row(MOVIE, "L2", 2),
                                row(MOVIE, "L3", 3, status="no-seeders")]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[], links=[])
        return FakeChecker()

    def test_the_other_live_links_are_read_once_no_first_one_waits(self):
        checker = self.backups()
        check.tick(self.ctx, checker=checker)
        self.assertEqual([q[0] for q in checker.queued], [hx(1)])                   # the first link alone
        checker.wait = True
        self.ctx.now += datetime.timedelta(hours=1)
        check.tick(self.ctx, checker=checker)
        self.assertEqual([q[0] for q in checker.queued], [hx(1)])                   # still checks waiting
        checker.wait = False
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"at": ago(days=0), "verdict": "ok", "files": [["a.mkv", 2000]]})
        self.ctx.now += datetime.timedelta(hours=1)
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.queued[1:], [(hx(2), uri(2), [], 2000), (hx(9), uri(9), ["S01"], 2000)])    # films first
        self.assertEqual((checker.firsts, checker.texts), ([], []))

    def test_a_link_nobody_answered_for_is_asked_again_after_a_month(self):
        checker = self.backups()
        for days, asked in ((0, 1), (0.1, 3), (0.2, 3), (29, 3), (31, 6)):
            self.ctx.now = NOW + datetime.timedelta(days=days)
            check.tick(self.ctx, checker=checker)
            self.assertEqual(len(checker.queued), asked, days)

    def test_backups_are_queued_a_hundred_at_a_time(self):
        self.ctx.store.links = [row(SHOW, f"L{n}", n, covers="S01") for n in range(1, 251)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[], links=[])
        checker = FakeChecker()
        for hours, asked in ((0, 0), (1, 100), (2, 200), (3, 250), (4, 250)):
            self.ctx.now = NOW + datetime.timedelta(hours=hours)
            check.tick(self.ctx, checker=checker)
            self.assertEqual(len(checker.queued), asked, hours)

    def test_a_link_with_a_stored_file_list_is_not_checked_again(self):
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 3)])
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"at": ago(days=3), "verdict": "ok", "files": [["a.mkv", 2000]]})
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.queued, [])

    def test_each_season_gets_its_primary_checked(self):
        eps = [Episode(key=f"S01E0{n}", file=f"Season 01/Example Show - S01E0{n}.mkv", size=900,
                       release="Example.Show.S01E01.1080p.WEB-DL.x264-GRP") for n in (1, 2)]
        off = [Episode(key="S02E01", on_nas=False)]                     # offloaded: no NAS file to rank against
        pack = lambda lid, n, name, status: Link(id=lid, kind="season-pack", covers=name.split(".")[2], status=status,
                                                 uri=uri(n), infohash=hx(n), name=name, size=1800)
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=eps), Season(number=2, episodes=off)],
                                      links=[pack("L1", 11, "Example.Show.S01.1080p.WEB-DL.x264-OTHER", "alive"),
                                             pack("L2", 12, "Example.Show.S01.1080p.WEB-DL.x264-GRP", "unchecked"),
                                             pack("L3", 13, "Example.Show.S02.1080p.WEB-DL.x264-GRP", "unchecked")])
        self.ctx.store.links = [row(SHOW, "L1", 11, covers="S01"), row(SHOW, "L2", 12, status="unchecked", covers="S01"),
                                row(SHOW, "L3", 13, status="unchecked", covers="S02")]
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual([(q[0], q[2]) for q in checker.queued], [(hx(12), ["S01"]), (hx(13), ["S02"])])

    def test_finished_checks_store_their_file_list(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1), row(MOVIE, "L2", 2)]
        files = [["Example.Film.2017/Example.Film.2017.mkv", 2000], ["Example.Film.2017/Sample.mkv", 20]]
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": files},
                                                  {"infohash": hx(2), "verdict": "dead"}]))
        self.assertEqual(check.link_files(self.ctx.store, hx(1)), {"at": NOW.isoformat(timespec="seconds"),
                                                                   "verdict": "ok", "files": files})
        self.assertIsNone(check.link_files(self.ctx.store, hx(2)))

    def test_a_metadata_name_goes_to_w1_as_evidence(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        full = "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1.Atmos-GRP"
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": [["a.mkv", 2000]],
                                                   "name": full}]))
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual((ev[0], ev[3]["infohash"], ev[3]["name"], ev[3]["attrs"], ev[3]["at"]),
                         (MOVIE, hx(1), full, {}, NOW.isoformat(timespec="seconds")))
        self.assertEqual(check.link_files(self.ctx.store, hx(1))["name"], full)

    def test_a_metadata_name_the_link_already_has_sends_no_evidence(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": [["a.mkv", 2000]],
                                                   "name": "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP"}]))
        self.assertEqual(self.ctx.kinds("evidence"), [])

    def short_link(self):
        ln = link_obj("L1", 1, "GRP", 3)
        ln.name = "Example.Film.2017.1080p.WEB-DL.x264-GRP"      # says nothing of the audio the NAS copy has
        return ln

    def test_a_primary_link_whose_name_leaves_a_floor_attribute_unknown_asks_for_its_text(self):
        ln = self.short_link()
        self.ctx.docs[MOVIE] = movie_doc([ln])
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.texts, [hx(1)])
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], ln), ["audio", "channels"])

    def test_a_primary_link_whose_name_states_every_floor_attribute_gets_no_text_read(self):
        self.ctx.docs[MOVIE] = movie_doc([link_obj("L1", 1, "GRP", 3)])
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual((len(checker.queued), checker.texts), (1, []))

    def test_a_link_read_without_its_text_is_checked_again_for_it(self):
        self.ctx.docs[MOVIE] = movie_doc([self.short_link()])
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"at": ago(days=3), "verdict": "ok", "files": [
            ["Example.Film.2017/Example.Film.2017.mkv", 2000], ["Example.Film.2017/Example.Film.2017.nfo", 300]]})
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.texts, [hx(1)])

    def test_a_link_whose_text_was_tried_or_that_has_none_is_not_checked_again(self):
        nfo = [["Example.Film.2017/Example.Film.2017.mkv", 2000], ["Example.Film.2017/Example.Film.2017.nfo", 300]]
        for stored in ({"files": nfo, "text": {"file": nfo[1][0], "error": "not readable"}},
                       {"files": [["Example.Film.2017/Example.Film.2017.mkv", 2000]]}):
            with self.subTest(stored=stored):
                self.ctx = FakeCtx()
                self.ctx.docs[MOVIE] = movie_doc([self.short_link()])
                self.ctx.store.links = [row(MOVIE, "L1", 1)]
                self.ctx.store.put(check.META_FILES_PREFIX + hx(1), dict(stored, at=ago(days=3), verdict="ok"))
                checker = FakeChecker()
                check.tick(self.ctx, checker=checker)
                self.assertEqual(checker.queued, [])

    def test_what_a_text_read_says_goes_to_w1_as_evidence(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        text = {"file": "Example.Film.2017/Example.Film.2017.nfo", "source": "nfo-file",
                "attrs": {"audio": "DDP", "channels": "5.1"}}
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": [["a.mkv", 2000]],
                                                   "text": text}]))
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual((ev[3]["name"], ev[3]["attrs"]), ("", {"audio": {"value": "DDP", "source": "nfo-file"},
                                                               "channels": {"value": "5.1", "source": "nfo-file"}}))
        self.assertEqual(check.link_files(self.ctx.store, hx(1))["text"], text)

    def test_a_text_read_that_failed_sends_nothing_but_is_kept(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        text = {"file": "Example.Film.2017/Example.Film.2017.nfo", "error": "not downloaded in time"}
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": [["a.mkv", 2000]],
                                                   "text": text}]))
        self.assertEqual(self.ctx.kinds("evidence"), [])
        self.assertEqual(check.link_files(self.ctx.store, hx(1))["text"], text)

    def big(self, *links):
        d = self.ctx.docs[MOVIE] = movie_doc(links)
        for x in [d.versions[0], *links]:
            x.size = 2 * GB
        return d

    def test_a_list_that_holds_our_very_file_has_the_nfo_written_again_once(self):
        # its number counts the link in full from then on (the hub, 12-23)
        self.big()
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=[
            Episode(key=f"S01E0{n}", file=f"Season 01/Example Show - S01E0{n}.mkv", size=GB + n) for n in (1, 2)])])
        self.ctx.store.links = [row(MOVIE, "L1", 1), row(SHOW, "L1", 2, covers="S01")]
        read = lambda n, *sizes: {"infohash": hx(n), "verdict": "ok", "files": [[f"Example.Show.S01E0{i}.mkv", s] for i, s in enumerate(sizes, 1)]}
        check.tick(self.ctx, checker=FakeChecker([read(1, 2 * GB, 5), read(2, 7, GB + 2)]))
        self.assertEqual([(r[0], r[3]["infohash"], r[3]["name"], r[3]["attrs"]) for r in self.ctx.kinds("evidence")],
                         [(MOVIE, hx(1), "", {}), (SHOW, hx(2), "", {})])
        self.ctx.rows.clear()
        check.tick(self.ctx, checker=FakeChecker([read(1, 2 * GB, 5)]))
        self.assertEqual(self.ctx.rows, [], "read before")
        check.tick(self.ctx, checker=FakeChecker([read(3, 2 * GB + 1)]))
        self.assertEqual(self.ctx.rows, [])

    def test_a_list_that_holds_our_very_file_is_never_wrong(self):
        self.big()                              # a site's page may give another size, so its check says "wrong"
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=[
            Episode(key=f"S01E0{n}", file=f"Season 01/Example Show - S01E0{n}.mkv", size=GB + n) for n in (1, 2)])])
        for r, sizes, kinds in ((row(MOVIE, "L1", 1), [2 * GB], []), (row(MOVIE, "L1", 1), [GB], ["abandon"]),
                                (row(SHOW, "L1", 1, covers="S01"), [GB + 1, GB + 2], []),
                                (row(SHOW, "L1", 1, covers="S01"), [GB + 1, 7], ["abandon"])):
            self.ctx.rows.clear()
            self.ctx.store.links = [r]
            check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "wrong", "files": [[f"{i}.mkv", s] for i, s in enumerate(sizes)]}]))
            self.assertEqual([x[1] for x in self.ctx.rows if x[1] == "abandon"], kinds, (r["covers"], sizes))

    def test_a_kept_link_no_rule_matches_has_its_files_read_after_the_primary(self):
        kept, off = link_obj("L1", 1, "GRP", 3), link_obj("L2", 2, "OTHER", 30)
        kept.name = "Example.Film.2017.1080p.HDTS.x264-GRP"
        self.big(kept, off)
        self.ctx.store.links = [row(MOVIE, "L1", 1), row(MOVIE, "L2", 2)]
        self.assertEqual([ln.id for ln in check.primary_links(self.ctx.docs[MOVIE])], ["L2", "L1"])
        self.ctx.docs[MOVIE].versions[0].file = "Example Film (2017) [2160p WEB-DL HEVC DDP 5.1]-GRP HDR10 DV upscaled.mkv"
        self.assertEqual([ln.id for ln in check.primary_links(self.ctx.docs[MOVIE])], ["L2"], "a master's size is no download's")

    def test_a_plain_web_source_asks_for_no_text(self):
        web = link_obj("L1", 1, "GRP", 3)
        web.name = "Example.Film.2017.1080p.WEB.x264.DDP5.1-ABC"
        self.big(web)
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], web), ["source"])
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(([q[0] for q in checker.queued], checker.texts), ([hx(1)], []), "no text says which it is")

    def test_a_link_that_holds_our_very_files_leaves_nothing_unknown(self):
        ln = link_obj("L1", 1, "GRP", 3)
        ln.name, ln.states = "Example.Film.2017.1080p.HDTS.x264-GRP", "audio=unknown"
        d = self.big(ln)
        self.assertNotEqual(check.link_unknowns(d, ln, gating=True, files=[["a.mkv", 5]]), [])
        self.assertEqual(check.link_unknowns(d, ln, gating=True, files=[["a.mkv", 2 * GB]]), [])
        pack = Link(id="L1", kind="season-pack", covers="S01", status="alive", infohash=hx(1), name="Example.Show.S01.1080p.WEB-DL.x264-ABC")
        d = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=[
            Episode(key=f"S01E0{n}", file=f"Example Show - S01E0{n} [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=GB + n) for n in (1, 2)])])
        both = [["a.mkv", GB + 1], ["b.mkv", GB + 2]]
        self.assertEqual(check.link_unknowns(d, pack, gating=True, files=both), [])
        self.assertIn("audio", check.link_unknowns(d, pack, gating=True, files=both[:1]))

    def test_the_checker_reads_text_through_the_relay_under_the_seedbox_downloads(self):
        self.ctx.qbit = self.ctx.torrents = object()
        self.ctx.relay.files["/seedbox/downloads/magnet-check/abc/x.nfo"] = b"text"
        self.assertEqual(check._checker(self.ctx).read("magnet-check/abc/x.nfo"), b"text")

    def test_dead_a_month_link_is_rechecked_monthly(self):
        until = (NOW + datetime.timedelta(days=150)).isoformat(timespec="seconds")
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=29), status="dead-a-month", since=ago(days=40), until=until)]
        check.tick(self.ctx)
        self.assertEqual(self.ctx.relay.job_files(), {})
        self.ctx.store.links[0]["checked"] = ago(days=30)
        check.tick(self.ctx)
        self.assertEqual(len(self.ctx.relay.job_files()), 1)
        self.ctx.store.links[0]["recheck_until"] = ago(days=1)          # past recheck_until: never again
        self.ctx.store.put(JOBS_KEY, {})
        self.ctx.relay.files.clear()
        check.tick(self.ctx)
        self.assertEqual(self.ctx.relay.job_files(), {})

    def test_dead_a_month_link_revives_on_two_good_checks(self):
        until = (NOW + datetime.timedelta(days=150)).isoformat(timespec="seconds")
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=31), status="dead-a-month", since=ago(days=62), until=until)]
        self.ctx.store.history[(MOVIE, "L1")] = [Check(ago(days=31), 3, 0, 0, 2, "scrape", 2).__dict__]
        self.pending("chk-1", [[MOVIE, "L1", hx(1), []]])
        self.put_result("chk-1", [{"infohash": hx(1), "per_tracker": [pt(4), pt(2)]}])
        check.tick(self.ctx)
        self.assertEqual(self.ctx.kinds("check")[0][3]["status"], "alive")

    def test_run_logs_an_exception_and_keeps_going(self):
        calls, waits = [], []

        def tick(ctx):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return 5

        def sleep(s):
            waits.append(s)
            if len(waits) == 2:
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            check.run(self.ctx, sleep=sleep, tick=tick)
        self.assertEqual(waits, [check.TICK_S, 5])
        self.assertTrue(any("boom" in m for m in self.ctx.logs))


SHOW = "/queue/Vol/TV/Example Show"
QUERY = "Example Film 2017 1080p"


def web_name(group):
    return f"Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-{group}"


def res(n, name, seeders=30, size=2000, magnet=None):
    return {"name": name, "infohash": hx(n) if magnet is None else "", "magnet": magnet or "", "seeders": seeders,
            "leechers": 1, "size": size, "size_tol": 0, "page": f"https://example.invalid/t/{n}"}


def link_obj(lid, n, group, seeders, match="exact", status="alive"):
    return Link(id=lid, kind="movie", covers="", match=match, status=status, uri=uri(n), infohash=hx(n),
                name=web_name(group), size=2000, found=Found(how="known-record"),
                checks=[Check(ago(days=2), seeders, 0, 0, 2, "scrape", 2)])


def movie_doc(links=(), search_state=None, redownload=None, history=()):
    return MovieDoc(title="Example Film", year=2017, ids=[UniqueId("imdb", "tt0000001")],
                    versions=[Version(file=WEB, size=2000, release=WEB, search=search_state, redownload=redownload)],
                    links=list(links), history=list(history))


class SearchFixture(unittest.TestCase):
    def setUp(self):
        self.ctx = FakeCtx()
        self.ctx.docs[MOVIE] = movie_doc()

    def pending(self, job_id, queries):
        jobs = self.ctx.store.get(search.SEARCH_JOBS_KEY, {})
        jobs[job_id] = {"at": ago(minutes=10), "queries": queries}
        self.ctx.store.put(search.SEARCH_JOBS_KEY, jobs)

    def put_result(self, job_id, rows):
        self.ctx.relay.files[f"{WORKER_ROOT}/results/{job_id}.json"] = json.dumps(
            {"id": job_id, "items": rows, "finished": ago(minutes=1)}).encode()

    def site_rows(self, results, error="", query=QUERY):
        return [{"query": query, "site": "apibay", "error": error, "results": results}] + \
               [{"query": query, "site": s, "error": error or "", "results": []} for s in ("knaben", "eztv")]


class SearchRunnerTest(SearchFixture):
    def test_the_library_is_looked_at_every_minute_while_a_job_is_out(self):
        # the worker does about three jobs in one run: with a look every 5 minutes it would find none left, and rest
        self.ctx.store.items = [{"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": None}]
        self.assertEqual(search.tick(self.ctx), 60, "it just sent one")
        [jid] = self.ctx.store.get(search.SEARCH_JOBS_KEY)
        self.assertEqual(search.tick(self.ctx), 60, "still out")
        self.put_result(jid, self.site_rows([]))
        self.assertEqual(search.tick(self.ctx), search.SEARCH_TICK_S, "back, and nothing more is due")

    def test_a_master_with_an_unknown_source_gets_a_stand_in_link(self):
        master = "Example Film (2017) [2160p BluRay HEVC 10bit DTS-HD MA 5.1]-GRP HDR10 DV upscaled.mkv"
        self.ctx.docs[MOVIE] = MovieDoc(title="Example Film", year=2017, ids=[UniqueId("imdb", "tt0000001")],
                                        versions=[Version(file=master, size=40000, release="",
                                                          made_from=MadeFrom(release="", by="visionary"))])
        q = "Example Film 2017"
        self.pending("srch-1", {q: [[MOVIE, "", "movie", master]]})
        self.put_result("srch-1", self.site_rows([res(5, "Example.Film.2017.1080p.BluRay.x264.DTS-HD.MA.5.1-GRP", size=9000),
                                                  res(6, "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP")], query=q))
        search.tick(self.ctx)
        [ln] = self.ctx.kinds("link")
        self.assertEqual((ln[3]["link"]["infohash"], ln[3]["link"]["match"]), (hx(5), "stand-in"))
        [sr] = self.ctx.kinds("search")
        self.assertEqual(sr[3]["result"], "matched")

    def test_a_season_of_masters_is_matched_as_stand_in(self):
        eps = [Episode(key=f"S01E0{n}", file=f"Season 01/Example Show - S01E0{n} [1080p WEB-DL x264 DDP 5.1]-GRP HDR10 DV upscaled.mkv",
                       size=4000) for n in (1, 2)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=eps)])
        q = "Example Show S01"
        self.pending("srch-1", {q: [[SHOW, "S01", "season", ""]]})
        self.put_result("srch-1", self.site_rows([res(7, "Example.Show.S01.1080p.WEB-DL.x264.DDP5.1-GRP"),
                                                  res(8, "Example.Show.S01.720p.HDTV.x264-AAA")], query=q))
        search.tick(self.ctx)
        self.assertEqual([(r[3]["link"]["infohash"], r[3]["link"]["match"]) for r in self.ctx.kinds("link")],
                         [(hx(7), "stand-in")])                # the masters' HDR10 DV never constrains; HDTV < WEB-DL

    def tv_search(self, unit, *names):
        """The links recorded for one unit of a two-episode season, asked for and answered with these names."""
        self.setUp()
        files = {f"S01E0{n}": f"Season 1/Example Show - S01E0{n} [1080p WEB-DL x264 DDP 5.1]-GRP.mkv" for n in (3, 4)}
        eps = [Episode(key=k, file=f, size=2000) for k, f in files.items()]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=eps)])
        kind, q = ("episode" if "E" in unit else "season"), f"Example Show {unit}"
        self.pending("srch-1", {q: [[SHOW, unit, kind, files.get(unit, "")]]})
        self.put_result("srch-1", self.site_rows([res(n, f"Example.Show.{x}.1080p.WEB-DL.x264.DDP5.1-AAA")
                                                  for n, x in enumerate(names, 5)], query=q))
        search.tick(self.ctx)
        return [r[3]["link"]["name"].split(".1080p")[0][len("Example.Show."):] for r in self.ctx.kinds("link")]

    def test_a_result_that_names_another_season_or_episode_is_no_match(self):
        # a site's text search for "Example Show S01" also returns its single episodes and other seasons
        for unit, names in (("S01", ("S02", "S01E04", "S02-S04", "Season.2", "Seasons.2-4", "Season.2.Complete")),
                            ("S01E03", ("S01E04", "S02", "S02E03", "S01E04-E05", "Season 2", "2019.05.06"))):
            for name in names:
                self.assertEqual(self.tv_search(unit, name), [], f"{name} for {unit}")
                self.assertEqual({r[3]["result"] for r in self.ctx.kinds("search")}, {"no-match"}, f"{name} for {unit}")
                self.assertEqual(len(search._live_items(self.ctx.store)), 1, "a miss still queues")

    def test_a_pack_that_holds_the_unit_matches(self):
        for unit, names in (("S01", ("S01", "S01-S03", "Season.1", "Seasons.1-3", "Seasons 1 and 2", "Season.1.Complete")),
                            ("S01E03", ("S01E03", "S01E03E04", "S01", "S01-S03", "Season 1"))):
            for name in names:
                self.assertEqual(self.tv_search(unit, name), [name], f"{name} for {unit}")

    def test_a_result_for_other_episodes_is_counted_as_coverage_in_the_job_line(self):
        self.tv_search("S01", "S02", "S01E04")
        self.assertEqual([ln.split("refused: ")[1] for ln in self.job_lines()], ["coverage 2"])

    def test_a_name_that_says_no_season_is_kept(self):
        # an unknown is never a no: its file list, read when it becomes a primary link, settles it
        self.assertEqual(self.tv_search("S01", "COMPLETE"), ["COMPLETE"])

    def test_the_right_season_is_found_among_wrong_ones(self):
        self.assertEqual(self.tv_search("S01", "S02", "S01E04", "S01", "S03"), ["S01"])

    def test_search_result_adds_links_and_records_the_search(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(5, web_name("AAA")), res(6, "Example.Film.2017.720p.WEB-DL.x264-BBB")]))
        self.assertEqual(search.tick(self.ctx), search.SEARCH_TICK_S)
        [ln] = self.ctx.kinds("link")
        body = ln[3]["link"]
        self.assertEqual((ln[0], ln[3]["unit"], body["infohash"], body["match"], body["kind"]), (MOVIE, "", hx(5), "exact", "movie"))
        self.assertEqual((body["found"]["how"], body["found"]["site"], body["status"]), ("search", "apibay", "unchecked"))
        [sr] = self.ctx.kinds("search")
        self.assertEqual((sr[0], sr[3]["unit"], sr[3]["result"], sr[3]["next"]), (MOVIE, "", "matched", ""))
        self.assertIn(("v1/delete", f"{WORKER_ROOT}/results/srch-1.json"), self.ctx.relay.calls)
        self.assertEqual(search._live_items(self.ctx.store), {})

    def job_lines(self):
        return [m for m in self.ctx.logs if "search job" in m]

    def test_a_search_job_logs_its_counts_by_site_and_by_refusal(self):
        # the result file is deleted once saved, so this line is all that is left of the sites and the refusals
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        rows = self.site_rows([res(6, "Example.Film.2017.720p.WEB-DL.x264-BBB"), res(7, web_name("AAA"), seeders=0),
                               res(8, "Other.Film.2017.1080p.WEB-DL.x264-CCC"), res(9, "Another.Film.2017.1080p.WEB-DL.x264-DDD")])
        rows[1]["error"], rows[2]["error"] = "rate-limited", "skipped"
        self.put_result("srch-1", rows)
        search.tick(self.ctx)
        self.assertEqual(self.job_lines(), ["nfo: search job srch-1: apibay 1 answered; eztv 1 skipped; knaben 1 rate-limited; "
                                            "units: 0 matched, 1 not; refused: title 2, resolution 1, seeders 1"])

    def test_a_matched_unit_logs_no_refusals_and_the_line_names_no_title(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(5, web_name("AAA")), res(6, "Example.Film.2017.720p.WEB-DL.x264-BBB")]))
        search.tick(self.ctx)
        self.assertEqual(self.job_lines(), ["nfo: search job srch-1: apibay 1 answered; eztv 1 answered; knaben 1 answered; "
                                            "units: 1 matched, 0 not"])
        self.assertNotIn("Example", self.job_lines()[0])

    def test_all_sites_failed_records_nothing(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([], error="network"))
        search.tick(self.ctx)
        self.assertEqual((self.ctx.kinds("link"), self.ctx.kinds("search")), ([], []))
        self.assertEqual(search._live_items(self.ctx.store), {})
        self.assertIn(("v1/delete", f"{WORKER_ROOT}/results/srch-1.json"), self.ctx.relay.calls)

    def test_displaced_link_is_abandoned_as_displaced(self):
        held = [link_obj(f"L{i}", i, g, s) for i, (g, s) in enumerate([("GRP", 90), ("AAA", 80), ("BBB", 70),
                                                                        ("CCC", 60), ("DDD", 3)], 1)]
        self.ctx.docs[MOVIE] = movie_doc(held)
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(9, web_name("EEE"), seeders=40)]))
        search.tick(self.ctx)
        self.assertEqual([r[3]["link"]["infohash"] for r in self.ctx.kinds("link")], [hx(9)])
        [ab] = self.ctx.kinds("abandon")
        self.assertEqual((ab[3]["infohash"], ab[3]["reason"], ab[3]["recheck_until"]), (hx(5), "displaced", ""))

    def test_excluded_hash_from_history_never_returns(self):
        gone = link_obj("L1", 5, "AAA", 0, status="abandoned")
        gone.reason = "wrong"
        self.ctx.docs[MOVIE] = movie_doc(history=[gone])
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(5, web_name("AAA"))]))
        search.tick(self.ctx)
        self.assertEqual(self.ctx.kinds("link"), [])

    def test_no_box_match_queues_a_live_item_per_live_site(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(6, "Example.Film.2017.720p.WEB-DL.x264-BBB")]))
        search.tick(self.ctx)
        [sr] = self.ctx.kinds("search")
        self.assertEqual((sr[3]["result"], sr[3]["next"]), ("no-match", "2027-01-20T12:00:00+00:00"))
        items = list(search._live_items(self.ctx.store).values())
        self.assertEqual([(i["site"], i["query"], i["target"], i["units"]) for i in items],
                         [("1337x", QUERY, "movie", [[MOVIE, "", "movie", WEB]])])

    def test_only_hfr_results_record_no_match(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})          # frame rate must match the original's
        self.put_result("srch-1", self.site_rows([res(6, "Example.Film.2017.1080p.HFR.WEB-DL.x264.DDP5.1-HHH")]))
        search.tick(self.ctx)
        self.assertEqual(self.ctx.kinds("link"), [])
        self.assertEqual(self.ctx.kinds("search")[0][3]["result"], "no-match")

    def test_live_result_is_picked_on_the_next_tick(self):
        search.add_live(self.ctx.store, QUERY, "movie", [[MOVIE, "", "movie", WEB]], NOW)
        [item] = search.live_next(self.ctx.store, "1337x", 25, now=NOW)["items"]
        magnet = "magnet:?xt=urn:btih:" + hx(7).upper() + "&dn=x"
        body = {"id": item["id"], "outcome": "results", "results": [res(7, web_name("LIV"), magnet=magnet)]}
        self.assertEqual(search.live_result(self.ctx.store, body, now=NOW), {"queued": 1})
        search.tick(self.ctx)
        [ln] = self.ctx.kinds("link")
        self.assertEqual((ln[3]["link"]["infohash"], ln[3]["link"]["found"]["site"], ln[3]["link"]["found"]["via"]),
                         (hx(7), "1337x", "mac"))
        self.assertEqual(self.ctx.kinds("search")[0][3]["result"], "matched")
        self.assertEqual(search.take_live_results(self.ctx.store), [])

    def test_live_no_results_records_no_match_without_a_new_live_item(self):
        search.add_live(self.ctx.store, QUERY, "movie", [[MOVIE, "", "movie", WEB]], NOW)
        [item] = search.live_next(self.ctx.store, "1337x", 25, now=NOW)["items"]
        search.live_result(self.ctx.store, {"id": item["id"], "outcome": "no-results", "results": []}, now=NOW)
        search.tick(self.ctx)
        self.assertEqual(self.ctx.kinds("search")[0][3]["result"], "no-match")
        self.assertEqual(search._live_items(self.ctx.store), {})

    def test_next_search_job_goes_up_once_the_last_is_saved(self):
        self.ctx.store.items = [{"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": None, "reason": ""}]
        search.tick(self.ctx)
        [(path, job)] = self.ctx.relay.job_files().items()
        self.assertEqual(job["kind"], "search")
        self.assertEqual(job["items"][0]["query"], QUERY)
        self.assertEqual(job["items"][0]["imdb"], "tt0000001")
        jobs = self.ctx.store.get(search.SEARCH_JOBS_KEY)
        self.assertEqual(jobs[job["id"]]["queries"], {QUERY: [[MOVIE, "", "movie", WEB]]})
        search.tick(self.ctx)
        self.assertEqual(len(self.ctx.relay.job_files()), 1)           # one in flight: nothing new
        self.ctx.docs[OTHER] = MovieDoc(title="Other Film", year=2019, versions=[Version(file="Other.Film.2019.1080p.WEB-DL.x264-GRP.mkv",
                                                                                        size=2000, release="Other.Film.2019.1080p.WEB-DL.x264-GRP")])
        self.ctx.store.items.append({"path": OTHER, "kind": "movie", "redownload": None, "reason": ""})
        self.ctx.relay.files.pop(path)                                # the worker took it ...
        self.put_result(job["id"], self.site_rows([res(5, web_name("AAA"))]))   # ... and answered
        search.tick(self.ctx)
        [nxt] = self.ctx.relay.job_files().values()                   # saved, and the next went up this tick ...
        self.assertEqual([i["query"] for i in nxt["items"]], ["Other Film 2019 1080p"])   # ... without the one just searched
        self.assertNotIn(job["id"], self.ctx.store.get(search.SEARCH_JOBS_KEY))

    def films(self, n):
        for i in range(n):
            t = f"/queue/Vol/Movies/Film {i:03d} (2017)"
            f = f"Film {i:03d} (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"
            self.ctx.docs[t] = MovieDoc(title=f"Film {i:03d}", year=2017, versions=[Version(file=f, size=2000, release=f)])
            self.ctx.store.items.append({"path": t + "/movie.nfo", "kind": "movie", "redownload": None})

    def asked(self):
        return [[it["query"] for it in j["items"]] for j in self.ctx.relay.job_files().values()]

    def test_enough_search_jobs_wait_to_fill_a_worker_run_and_none_asks_twice(self):
        # a run has 240 s and one job of 25 takes about 100 (the hub, 2026-12-23: hours, not days)
        self.films(100)
        search.tick(self.ctx)
        self.assertEqual(search.SEARCH_JOBS_OUT, 3)
        self.assertEqual([len(q) for q in self.asked()], [25, 25, 25])
        self.assertEqual(len(set(sum(self.asked(), []))), 75)
        search.tick(self.ctx)
        self.assertEqual(len(self.asked()), 3, "none is back: none more goes up")
        jobs = self.ctx.store.get(search.SEARCH_JOBS_KEY)
        first = next(iter(jobs))
        del self.ctx.relay.files[f"{WORKER_ROOT}/jobs/{first}.json"]
        self.put_result(first, sum((self.site_rows([], query=q) for q in jobs[first]["queries"]), []))
        search.tick(self.ctx)
        self.assertEqual((len(self.asked()), len(set(sum(self.asked(), [])) | set(jobs[first]["queries"]))), (3, 100))

    def test_a_full_scan_isnt_repeated_while_the_last_jobs_are_out(self):
        self.films(3)
        search.tick(self.ctx)
        self.assertEqual([len(q) for q in self.asked()], [3])
        with mock.patch.object(self.ctx, "read", side_effect=AssertionError("read the library again")):
            search.tick(self.ctx)
        self.assertIsNone(self.ctx.store.get(search.SCAN_IDLE_KEY))       # their misses may ask shorter titles

    def test_films_never_searched_go_before_shows(self):
        # a film's .nfo is whole after its first pass; a show's ids come with the second (the hub, 2026-12-23)
        show = "/queue/A Vol/TV/Example Show"
        self.ctx.docs[show] = ShowDoc(title="Example Show", ids=[UniqueId("tvdb", "1")], seasons=[Season(number=1, episodes=[
            Episode(key="S01E01", file="Season 1/Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=2000)])])
        self.ctx.store.items.append({"path": show + "/tvshow.nfo", "kind": "show", "redownload": None})
        self.films(25)
        search.tick(self.ctx)
        self.assertEqual([len(q) for q in self.asked()], [25, 1])
        self.assertEqual({q[:4] for q in self.asked()[0]}, {"Film"})

    def test_a_target_just_searched_waits_for_the_writer(self):
        self.ctx.store.items = [{"path": MOVIE, "kind": "movie", "redownload": None, "reason": ""}]
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(6, "Example.Film.2017.720p.WEB-DL.x264-BBB")]))
        search.tick(self.ctx)
        self.assertEqual(self.ctx.relay.job_files(), {})               # the doc has no <search> yet
        self.ctx.now = NOW + datetime.timedelta(hours=2)
        search.tick(self.ctx)
        self.assertEqual(self.ctx.relay.job_files(), {})
        written = NOW.isoformat(timespec="seconds")                    # the writer stamps the row's own time
        self.ctx.docs[MOVIE] = movie_doc(search_state=Search(last=written, result="no-match", next="2027-01-20T12:00:00+00:00",
                                                             rules=RULES))
        self.ctx.now = NOW + datetime.timedelta(hours=4)
        search.tick(self.ctx)
        self.assertEqual((self.ctx.relay.job_files(), self.ctx.store.get(search.RECENT_KEY)), ({}, {}))

    def test_unchecked_links_are_not_displaced(self):
        fresh = [link_obj(f"L{i}", i, g, 0, status="unchecked") for i, g in enumerate(["GRP", "AAA", "BBB", "CCC", "DDD"], 1)]
        for ln in fresh:
            ln.checks = []
        self.ctx.docs[MOVIE] = movie_doc(fresh)
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(9, web_name("EEE"), seeders=40)]))
        search.tick(self.ctx)
        self.assertEqual(self.ctx.kinds("abandon"), [])

    def test_no_match_with_a_site_error_tries_again_in_a_day(self):
        rows = [{"query": QUERY, "site": "apibay", "error": "", "results": [res(6, "Example.Film.2017.720p.WEB-DL.x264-BBB")]},
                {"query": QUERY, "site": "knaben", "error": "challenge", "results": []},
                {"query": QUERY, "site": "eztv", "error": "", "results": []}]
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", rows)
        search.tick(self.ctx)
        [sr] = self.ctx.kinds("search")
        self.assertEqual((sr[3]["result"], sr[3]["next"]), ("no-match", "2026-12-22T12:00:00+00:00"))

    def next_of(self, target, unit, kind, file, query, said):
        """When the unit is searched again, after a question that found nothing and these words from its sites."""
        self.pending("srch-1", {query: [[target, unit, kind, file]]})
        self.put_result("srch-1", [{"query": query, "site": s, "error": said.get(s, ""), "results": []} for s in search.SITES])
        search.tick(self.ctx)
        [sr] = self.ctx.kinds("search")
        return sr[3]["next"][:10]

    def test_a_site_that_does_not_carry_a_kind_has_not_failed(self):
        """EZTV answers for numbered episodes of a show with an IMDb id, and is skipped for all else. What apibay has,
        Knaben has too: its silence counts only when Knaben didn't answer either."""
        ep = Episode(key="S01E01", file="Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", on_nas=True, size=9)
        month, day = "2027-01-20", "2026-12-22"
        for target, unit, kind, query, ids, said, want in (
                (MOVIE, "", "movie", QUERY, "tt0000001", {"eztv": "skipped"}, month),
                (SHOW, "S01", "season", "Example Show S01", "tt0000001", {"eztv": "skipped"}, month),
                (SHOW, "S01E01", "episode", "Example Show S01E01", "", {"eztv": "skipped"}, month),
                (SHOW, "S01E01", "episode", "Example Show S01E01", "tt0000001", {"eztv": "skipped"}, day),
                (MOVIE, "", "movie", QUERY, "tt0000001", {"eztv": "network"}, day),
                (MOVIE, "", "movie", QUERY, "tt0000001", {"eztv": "skipped", "apibay": "skipped"}, month),
                (MOVIE, "", "movie", QUERY, "tt0000001", {"eztv": "skipped", "apibay": "rate-limited"}, month),
                (MOVIE, "", "movie", QUERY, "tt0000001", {"eztv": "skipped", "apibay": "skipped", "knaben": "network"}, day),
                (MOVIE, "", "movie", QUERY, "tt0000001", {"eztv": "skipped", "torrents-csv": "network"}, day)):
            with self.subTest(kind=kind, ids=ids, said=said):
                self.setUp()
                self.ctx.docs[SHOW] = ShowDoc(title="Example Show", year=2017, ids=[UniqueId("tvdb", "5")] + [UniqueId("imdb", ids)] * bool(ids),
                                              seasons=[Season(number=1, episodes=[ep])])
                self.assertEqual(self.next_of(target, unit, kind, WEB if kind == "movie" else "", query, said), want)

    def test_two_versions_record_one_search(self):
        uhd = "Example Film (2017) [2160p WEB-DL x265 DDP 5.1]-GRP.mkv"
        self.ctx.docs[MOVIE] = MovieDoc(title="Example Film", year=2017, ids=[UniqueId("imdb", "tt0000001")],
                                        versions=[Version(file=WEB, size=2000, release=WEB), Version(file=uhd, size=8000, release=uhd)])
        q2 = "Example Film 2017 2160p"
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]], q2: [[MOVIE, "", "movie", uhd]]})
        self.put_result("srch-1", self.site_rows([res(5, web_name("AAA"))]) + self.site_rows([], query=q2))
        search.tick(self.ctx)
        self.assertEqual([(r[0], r[3]["unit"], r[3]["result"]) for r in self.ctx.kinds("search")], [(MOVIE, "", "matched")])

    def test_backfill_scan_is_linear(self):
        names = [f"/queue/Vol/Movies/Film {n} (2001)" for n in range(40)]
        for t in names:
            self.ctx.docs[t] = movie_doc(search_state=Search(last=ago(days=1), result="matched", rules=RULES), redownload=90)
        self.ctx.store.items = [{"path": t, "kind": "movie", "redownload": 90, "reason": ""} for t in names]
        seen = []
        real = search.backfill_targets
        def counting(items, now, limit):
            seen.append(len(items))
            return real(items, now, limit)
        with mock.patch.object(search, "backfill_targets", counting):
            search.tick(self.ctx)
        self.assertLessEqual(sum(seen), 2 * len(names), seen)

    def test_a_query_that_fails_to_handle_is_skipped_not_wedged(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(5, web_name("AAA"))]))
        with mock.patch.object(search, "_handle", side_effect=RuntimeError("boom")):
            search.tick(self.ctx)
        self.assertNotIn("srch-1", self.ctx.store.get(search.SEARCH_JOBS_KEY))
        self.assertIn(("v1/delete", f"{WORKER_ROOT}/results/srch-1.json"), self.ctx.relay.calls)
        self.assertTrue(any(QUERY in m for m in self.ctx.logs), self.ctx.logs)

    def test_a_live_result_that_fails_twice_is_dropped_and_others_go_on(self):
        for q in ("Bad Film 2001 1080p", QUERY):
            search.add_live(self.ctx.store, q, "movie", [[MOVIE, "", "movie", WEB]], NOW)
        for item in search.live_next(self.ctx.store, "1337x", 25, now=NOW)["items"]:
            search.live_result(self.ctx.store, {"id": item["id"], "outcome": "results",
                                                "results": [res(7, web_name("LIV"))]}, now=NOW)
        real = search._handle
        def handle(ctx, query, *a, **kw):
            if query.startswith("Bad"):
                raise RuntimeError("boom")
            return real(ctx, query, *a, **kw)
        with mock.patch.object(search, "_handle", handle):
            search.tick(self.ctx)
            self.assertEqual([r["query"] for r in self.ctx.store.get(search.LIVE_RESULTS_KEY)], ["Bad Film 2001 1080p"])
            search.tick(self.ctx)
        self.assertEqual(self.ctx.store.get(search.LIVE_RESULTS_KEY), [])
        self.assertEqual([r[3]["link"]["infohash"] for r in self.ctx.kinds("link")], [hx(7)])

    def test_season_search_records_each_episode(self):
        eps = [Episode(key=f"S01E0{n}", file=f"Season 01/Example Show - S01E0{n}.mkv", size=900,
                       release="Example.Show.S01E01.1080p.WEB-DL.x264-GRP") for n in (1, 2)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=eps)])
        q = "Example Show S01"
        self.pending("srch-1", {q: [[SHOW, "S01", "season", ""]]})
        self.put_result("srch-1", self.site_rows([], query=q))
        search.tick(self.ctx)
        self.assertEqual(sorted((r[3]["unit"], r[3]["result"]) for r in self.ctx.kinds("search")),
                         [("S01E01", "no-match"), ("S01E02", "no-match")])

    def season_of_two(self):
        self.eps = [Episode(key=f"S01E0{n}", file=f"Season 01/Example Show - S01E0{n} [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=900)
                    for n in (1, 2)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", ids=[UniqueId("tvdb", "1")], seasons=[Season(number=1, episodes=self.eps)])
        self.ctx.store.items = [{"path": SHOW + "/tvshow.nfo", "kind": "show", "redownload": None}]

    def queries_out(self):
        return sorted(q for job in self.ctx.store.get(search.SEARCH_JOBS_KEY, {}).values() if not job.get("saved") for q in job["queries"])

    def answer_all(self):
        """The worker answers every job out with nothing found, and the writer writes what the tick recorded."""
        for jid, job in self.ctx.store.get(search.SEARCH_JOBS_KEY).items():
            self.put_result(jid, sum((self.site_rows([], query=q) for q in job["queries"]), []))
        self.ctx.rows.clear()
        search.tick(self.ctx)
        for r in self.ctx.kinds("search"):
            for e in self.eps:
                if e.key == r[3]["unit"]:
                    e.search = Search(last=self.ctx.now.isoformat(), result=r[3]["result"], next=r[3]["next"], rules=RULES)

    def test_an_episode_is_asked_once_by_itself_after_its_seasons_search_found_no_pack(self):
        # the season's miss is recorded on each episode, 30 days: it said nothing about their own releases
        self.season_of_two()
        search.tick(self.ctx)
        season, own = ["Example Show S01"], ["Example Show S01E01", "Example Show S01E02"]
        self.assertEqual(self.queries_out(), season, "a pack may cover them: they wait for it")
        self.answer_all()
        self.assertEqual(self.queries_out(), [], "until the writer has the season's result")
        self.ctx.now += datetime.timedelta(minutes=5)
        search.tick(self.ctx)
        self.assertEqual(self.queries_out(), own)
        self.answer_all()
        for days in (0, 1, 29):
            self.ctx.now = NOW + datetime.timedelta(days=days, hours=1)
            search.tick(self.ctx)
            self.assertEqual(self.queries_out(), [], f"asked again on day {days}")
        self.ctx.now = NOW + datetime.timedelta(days=31)
        search.tick(self.ctx)
        self.assertEqual(self.queries_out(), season)
        self.answer_all()
        self.ctx.now += datetime.timedelta(minutes=5)
        search.tick(self.ctx)
        self.assertEqual(self.queries_out(), own, "and once after each search for the season")

    def test_an_episode_its_season_pack_covers_is_not_asked(self):
        self.season_of_two()
        search.tick(self.ctx)
        self.answer_all()
        self.eps[0].covered_by = "L1"
        self.ctx.now += datetime.timedelta(minutes=5)
        search.tick(self.ctx)
        self.assertEqual(self.queries_out(), ["Example Show S01E02"])

    def test_missing_episodes_are_searched_only_once_that_is_switched_on(self):
        self.season_of_two()
        self.ctx.docs[SHOW].seasons.append(Season(number=2, episodes=[
            Episode(key="S02E05", on_nas=False, quality=Quality(resolution="1080p"))]))
        self.assertEqual([t["where"][:2] for t in search._targets(self.ctx, NOW)], [[SHOW, "all"]], "it has files here")
        self.ctx.store.put(search.SHOW_PREFIX + SHOW, {"last": ago(hours=1), "result": "no-match", "next": "", "rules": RULES})
        for state, want in ((None, [[SHOW, "S01"]]), (True, [[SHOW, "S01"], [SHOW, "S02E05"]]), (False, [[SHOW, "S01"]])):
            if state is not None:
                self.ctx.store.put(search.SEARCH_MISSING_KEY, state)
            self.assertEqual([t["where"][:2] for t in search._targets(self.ctx, NOW)], want, f"switch: {state}")

    def test_a_missing_episode_waits_for_its_seasons_search_and_is_asked_at_once_where_the_season_has_no_file(self):
        self.ctx.store.put(search.SEARCH_MISSING_KEY, True)
        self.season_of_two()
        hd = Quality(resolution="1080p", source="WEB-DL")
        self.eps[1] = Episode(key="S01E02", on_nas=False, quality=hd)
        self.eps.append(Episode(key="S02E05", on_nas=False, quality=hd))
        self.ctx.docs[SHOW].seasons = [Season(number=1, episodes=self.eps[:2]), Season(number=2, episodes=self.eps[2:])]
        search.tick(self.ctx)
        self.answer_all()                                   # the whole show comes first (test_nfo_whole_show)
        search.tick(self.ctx)
        self.assertEqual(self.queries_out(), ["Example Show S01", "Example Show S02E05"])
        self.answer_all()
        self.ctx.now += datetime.timedelta(minutes=5)
        search.tick(self.ctx)
        self.assertEqual(self.queries_out(), ["Example Show S01E01", "Example Show S01E02"], "a pack might have held it")
        self.answer_all()
        for days in (0, 29):
            self.ctx.now = NOW + datetime.timedelta(days=days, hours=1)
            search.tick(self.ctx)
            self.assertEqual(self.queries_out(), [], f"asked again on day {days}")

    def test_missing_episodes_come_after_every_show_on_the_nas(self):
        self.ctx.store.put(search.SEARCH_MISSING_KEY, True)
        self.season_of_two()
        first = "/queue/Disk2/TV-Shows/A Show"
        missing = [Episode(key=f"S01E0{n}", on_nas=False, quality=Quality(resolution="1080p")) for n in (1, 2)]
        self.ctx.docs[first] = ShowDoc(title="A Show", ids=[UniqueId("tvdb", "2")], seasons=[Season(number=1, episodes=missing)])
        self.ctx.store.items.insert(0, {"path": first + "/tvshow.nfo", "kind": "show", "redownload": None})
        with mock.patch.object(search, "SEARCH_JOB_MAX", 1):
            self.assertEqual([t["where"][:2] for t in search._targets(self.ctx, NOW)], [[SHOW, "S01"]])
        self.assertEqual([t["where"][:2] for t in search._targets(self.ctx, NOW)],
                         [[SHOW, "S01"], [first, "S01E01"], [first, "S01E02"]])

    def test_while_only_missing_episodes_are_due_only_their_shows_are_read(self):
        self.ctx.store.put(search.SEARCH_MISSING_KEY, True)
        self.season_of_two()
        for e in self.eps:
            e.covered_by, e.search = "L1", Search(last=ago(days=1), result="none", next=NOW.replace(year=NOW.year + 1).isoformat(), rules=RULES)
        gaps = f"{SHOW} With Gaps"
        missing = [Episode(key=f"S01E0{n}", on_nas=False, quality=Quality(resolution="1080p")) for n in (1, 2, 3)]
        self.ctx.docs[gaps] = ShowDoc(title="With Gaps", ids=[UniqueId("tvdb", "2")], seasons=[Season(number=1, episodes=missing)])
        self.ctx.store.items.append({"path": gaps + "/tvshow.nfo", "kind": "show", "redownload": 0,
                                     "missing": json.dumps({"n": 3, "linked": 0})})
        read, real = [], self.ctx.read
        self.ctx.read = lambda t: read.append(t) or real(t)

        def look(minutes):
            read.clear()
            got = search._targets(self.ctx, NOW + datetime.timedelta(minutes=minutes))
            return [t["where"][1] for t in got], sorted(set(read))
        with mock.patch.object(search, "SEARCH_JOB_MAX", 1):
            self.assertEqual(look(0), (["S01E01"], [SHOW, gaps]))
            self.assertEqual(look(5), (["S01E01"], [gaps]), "nothing else was due a moment ago")
            self.eps[0].search = None
            self.assertEqual(look(61), (["S01"], [SHOW]), "what is on the NAS still comes first, within the hour")
            self.eps[0].search = self.eps[1].search
            self.assertEqual(look(62)[1], [SHOW, gaps])
            for e in missing:
                e.covered_by = "L2"
            self.assertEqual(look(63), ([], [gaps]))
            self.assertEqual(look(64), ([], [SHOW, gaps]), "none left: the whole library is looked at again")

    def test_backfill_idles_for_an_hour_when_nothing_is_due(self):
        self.ctx.docs[MOVIE] = movie_doc(search_state=Search(last=ago(days=1), result="matched", rules=RULES), redownload=90)
        self.ctx.store.items = [{"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": 90, "reason": ""}]
        reads = []
        real = self.ctx.read
        self.ctx.read = lambda t: reads.append(t) or real(t)
        search.tick(self.ctx)
        search.tick(self.ctx)
        self.assertEqual((reads, self.ctx.relay.job_files()), ([MOVIE], {}))
        self.ctx.now = NOW + datetime.timedelta(seconds=search.SCAN_IDLE_S)
        search.tick(self.ctx)
        self.assertEqual(reads, [MOVIE, MOVIE])

    def test_candidates_take_the_hash_from_a_magnet(self):
        rows = [{"query": QUERY, "site": "1337x", "error": "",
                 "results": [res(7, web_name("LIV"), magnet="magnet:?xt=urn:btih:" + hx(7) + "&dn=x")]}]
        [c] = search.candidates(rows)
        self.assertEqual(c.infohash, hx(7))


if __name__ == "__main__":
    unittest.main()
