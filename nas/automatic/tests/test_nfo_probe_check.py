"""W4 Task 21 step 4 (the hub's A39): a gating link that still lacks a value after its name, its page and
its own text gets a probe. Its torrent fetches only the start of one Matroska file, the seedbox worker
copies the first 4 MiB, and the NAS reads that header. Made-up names only."""
import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock
import urllib.parse

import fakes
from automatic.nfo import check, detail, headjob
from automatic.nfo.check import PROBE_LIMIT, PROBE_POLL_S, PROBE_TIMEOUT_S, MetadataChecker
from automatic.nfo.constants import WORKER_ROOT
from automatic.nfo.probe import HEAD_BYTES
from automatic.qbit import QBit
from automatic.store import Store
from automatic.torrents import Torrents

from test_nfo_metadata import QB, _Handler, form, h, magnet
from test_nfo_runners import MOVIE, NOW, SHOW, FakeChecker, FakeCtx, ago, hx, link_obj, movie_doc, row
from automatic.nfo.doc import Episode, Quality, Season, ShowDoc
from test_nfo_search import FakeSonarr

E01, E02 = "Example.Show.S01/Example.Show.S01E01.mkv", "Example.Show.S01/Example.Show.S01E02.mkv"
FILES = [(E01, 3_000_000_000), (E02, 3_500_000_000), ("Example.Show.S01/Example.Show.S01.nfo", 6000),
         ("Example.Show.S01/Sample/sample.mkv", 50_000_000)]
NAME = "Example.Show.S01.2160p.WEB-DL.DDP5.1.HEVC-GRP"
PIECE = 16 << 20
E02_PIECES = (3_000_000_000 // PIECE, (3_000_000_000 + HEAD_BYTES - 1) // PIECE)     # 178 and 179
FIXTURE = os.path.join(os.path.dirname(__file__), "data", "probe", "ffmpeg-pq-sps.mkv")


class _PieceHandler(_Handler):
    """qB's piece states and properties, for a torrent the test gives "pieces" and "piece_size"."""
    def _go(self, method):
        path, _, query = self.path.partition("?")
        if (path in ("/api/v2/torrents/pieceStates", "/api/v2/torrents/properties")
                and "QBT_SID_6885=sess" in (self.headers.get("Cookie") or "")):
            q = self.server.owner
            q.calls.append((method, path, []))
            t = q.torrents.get(dict(urllib.parse.parse_qsl(query)).get("hash"), {})
            body = t.get("pieces", []) if path.endswith("pieceStates") else {"piece_size": t.get("piece_size", 0)}
            return self._send(200, json.dumps(body).encode(), "application/json")
        return super()._go(method)


class PieceQB(QB):
    def __init__(self):
        self.torrents, self.calls, self.logins, self.free = {}, [], 0, 500 * 1024 ** 3
        fakes._Server.__init__(self, _PieceHandler)


class FakeHead:
    """The seedbox's head jobs, as the checker sees them."""
    def __init__(self):
        self.submits, self.answers, self.cancels = [], {}, []

    def submit(self, infohash, file):
        self.submits.append((infohash, file))
        return f"head-{len(self.submits) - 1}"

    def result(self, job_id):
        return self.answers.get(job_id)

    def cancel(self, job_id):
        self.cancels.append(job_id)


class ProbeCheckTest(unittest.TestCase):
    def setUp(self):
        self.qb = PieceQB()
        self.tmp = tempfile.mkdtemp()
        with open(os.path.join(self.tmp, "secrets.json"), "w") as f:
            json.dump({"qb_username": "admin", "qb_password": QB.PASSWORD}, f)
        self.store = Store(os.path.join(self.tmp, "c.db"))
        self.addCleanup(self.store.close)
        self.qbit = QBit(self.qb.url, os.path.join(self.tmp, "secrets.json"))
        self.now = [1_000_000.0]
        self.head = FakeHead()
        self.checker = self.make()

    def tearDown(self):
        self.qb.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, head=True):
        clock = lambda: self.now[0]
        return MetadataChecker(Torrents(self.qbit, log=lambda *a: None, clock=clock), self.qbit, self.store,
                               clock=clock, read=lambda rel: b"", head=self.head if head else None)

    def forms(self, path):
        return [form(c) for c in self.qb.actions(path)]

    def probing(self, n, files=FILES):
        self.checker.queue(h(n), magnet(n), ["S01"], None, probe=True)
        self.checker.tick()
        self.qb.torrents[h(n)]["downloaded"] = 0
        self.qb.finish_metadata(h(n), files, name=NAME)
        self.qb.torrents[h(n)].update(piece_size=PIECE, pieces=[0] * 420)
        return self.checker.tick()

    def pieces_in(self, n, *which):
        for i in which or E02_PIECES:
            self.qb.torrents[h(n)]["pieces"][i] = 2

    def test_a_probe_fetches_only_the_start_of_its_largest_matroska_file(self):
        self.assertEqual(self.probing(30), [])
        [prio] = self.forms("/api/v2/torrents/filePrio")
        self.assertEqual((prio["hash"], sorted(prio["id"].split("|")), prio["priority"]), (h(30), ["0", "2", "3"], "0"))
        [seq] = self.forms("/api/v2/torrents/toggleSequentialDownload")
        [limit] = self.forms("/api/v2/torrents/setDownloadLimit")
        self.assertEqual((seq["hashes"], limit["hashes"], limit["limit"]), (h(30), h(30), str(PROBE_LIMIT)))
        self.assertEqual(PROBE_LIMIT, 4 << 20)
        paths = [c[1] for c in self.qb.calls]
        self.assertLess(paths.index("/api/v2/torrents/setDownloadLimit"), paths.index("/api/v2/torrents/start"))
        self.assertLess(paths.index("/api/v2/torrents/filePrio"), paths.index("/api/v2/torrents/start"))
        self.assertEqual((self.head.submits, self.forms("/api/v2/torrents/delete")), ([], []))
        self.assertTrue(self.checker.probing())

    def test_one_probe_at_a_time_while_other_checks_go_on(self):
        # a probe downloads, so it stays alone; a check that only asks for a file list doesn't
        self.checker.queue(h(61), magnet(61), ["S01"], None, probe=True)
        self.checker.queue(h(62), magnet(62), ["S01"], None, probe=True)
        self.checker.queue(h(63), magnet(63), ["S01"], None)
        self.checker.tick()
        self.assertEqual([a["urls"] for a in self.forms("/api/v2/torrents/add")], [magnet(61), magnet(63)])

    def test_a_running_check_asked_for_a_probe_waits_for_the_one_under_way(self):
        self.checker.queue(h(64), magnet(64), ["S01"], None)
        self.checker.tick()
        self.assertEqual(self.probing(65), [])
        self.checker.queue(h(64), magnet(64), ["S01"], None, probe=True)
        self.qb.torrents[h(64)]["downloaded"] = 0
        self.qb.finish_metadata(h(64), FILES, name=NAME)
        self.assertEqual(self.checker.tick(), [])
        self.assertEqual([s["hashes"] for s in self.forms("/api/v2/torrents/start")], [h(65)])
        self.qb.torrents[h(65)]["category"] = "TV"          # the one under way is over
        self.checker.tick()
        self.checker.tick()
        self.assertEqual([s["hashes"] for s in self.forms("/api/v2/torrents/start")], [h(65), h(64)])

    def test_sequential_download_already_on_is_left_on(self):
        self.checker.queue(h(31), magnet(31), ["S01"], None, probe=True)
        self.checker.tick()
        self.qb.torrents[h(31)].update(downloaded=0, seq_dl=True)
        self.qb.finish_metadata(h(31), FILES, name=NAME)
        self.checker.tick()
        self.assertEqual(self.forms("/api/v2/torrents/toggleSequentialDownload"), [])

    def test_the_worker_copies_the_head_once_the_pieces_holding_its_first_4_mib_are_in(self):
        self.probing(32)
        self.pieces_in(32, E02_PIECES[0])
        self.assertEqual(self.checker.tick(), [])
        self.assertEqual(self.head.submits, [])
        self.pieces_in(32)
        self.assertEqual(self.checker.tick(), [])
        self.assertEqual(self.head.submits, [(h(32), E02)])
        [stop] = self.forms("/api/v2/torrents/stop")
        self.assertEqual(stop["hashes"], h(32))
        self.assertFalse(self.checker.probing())          # the worker's turn: no fast polling while it waits
        self.assertEqual(self.forms("/api/v2/torrents/delete"), [])

    def test_the_header_goes_back_with_the_result_and_the_torrent_goes_with_its_files(self):
        self.probing(33)
        self.pieces_in(33)
        self.checker.tick()
        self.assertEqual(self.checker.tick(), [])          # no answer yet
        self.head.answers["head-0"] = {"attrs": {"fps": "23.976", "language": "en"}}
        [done] = self.checker.tick()
        self.assertEqual(done["probe"], {"file": E02, "size": 3_500_000_000, "source": "stream-header",
                                         "attrs": {"fps": "23.976", "language": "en"}})
        self.assertEqual((done["verdict"], done["name"], len(done["files"])), ("ok", NAME, 4))
        self.assertNotIn("left", done)
        [gone] = self.forms("/api/v2/torrents/delete")
        self.assertEqual((gone["hashes"], gone["deleteFiles"]), (h(33), "true"))

    def test_a_head_the_worker_could_not_copy_is_given_up(self):
        self.probing(34)
        self.pieces_in(34)
        self.checker.tick()
        self.head.answers["head-0"] = {"error": "not found"}
        [done] = self.checker.tick()
        self.assertEqual(done["probe"], {"file": E02, "size": 3_500_000_000, "error": "not found"})
        self.assertEqual(self.forms("/api/v2/torrents/delete")[0]["deleteFiles"], "true")

    def test_pieces_not_in_by_the_timeout_are_given_up_and_cleaned_up(self):
        self.probing(35)
        self.now[0] += PROBE_TIMEOUT_S - 1
        self.assertEqual(self.checker.tick(), [])
        self.now[0] += 1
        [done] = self.checker.tick()
        self.assertEqual(done["probe"], {"file": E02, "size": 3_500_000_000, "error": "not downloaded in time"})
        self.assertEqual((self.head.submits, self.forms("/api/v2/torrents/delete")[0]["deleteFiles"]), ([], "true"))

    def test_a_head_job_not_answered_by_the_timeout_is_cancelled(self):
        self.probing(36)
        self.pieces_in(36)
        self.checker.tick()
        self.now[0] += PROBE_TIMEOUT_S
        [done] = self.checker.tick()
        self.assertEqual(done["probe"]["error"], "not read in time")
        self.assertEqual(self.head.cancels, ["head-0"])

    def test_a_torrent_already_in_qb_is_never_probed(self):
        self.qb.torrents[h(37)] = {"hash": h(37), "name": "Example.Film.2017", "category": "Movies", "state": "uploading",
                                   "progress": 0.5, "added_on": 1, "downloaded": 1000, "save_path": "/downloads/Movies",
                                   "files": [{"name": "Example.Film.2017/Example.Film.2017.mkv", "size": 1000}]}
        self.checker.queue(h(37), magnet(37), [], 1000, probe=True)
        [done] = self.checker.tick()
        self.assertNotIn("probe", done)
        self.assertEqual((self.forms("/api/v2/torrents/filePrio"), self.forms("/api/v2/torrents/start"),
                          self.forms("/api/v2/torrents/delete"), self.head.submits), ([], [], [], []))

    def test_a_torrent_with_no_matroska_file_says_so_and_writes_nothing(self):
        self.checker.queue(h(38), magnet(38), [], 2000, probe=True)
        self.checker.tick()
        self.qb.torrents[h(38)]["downloaded"] = 0
        self.qb.finish_metadata(h(38), [("Example.Film.2017/Example.Film.2017.mp4", 2000)])
        [done] = self.checker.tick()
        self.assertEqual(done["probe"], {"error": "no Matroska file"})
        self.assertEqual(self.forms("/api/v2/torrents/delete")[0]["deleteFiles"], "false")

    def test_a_check_moved_out_of_magnet_check_while_probing_is_left_alone(self):
        self.probing(39)
        self.qb.torrents[h(39)]["category"] = "TV"
        [done] = self.checker.tick()
        self.assertEqual(done["probe"]["error"], "moved")
        self.assertTrue(done["left"])
        self.assertEqual(self.forms("/api/v2/torrents/delete"), [])

    def test_a_check_moved_out_of_its_folder_is_never_probed(self):
        self.checker.queue(h(40), magnet(40), ["S01"], None, probe=True)
        self.checker.tick()
        self.qb.torrents[h(40)].update(downloaded=0, save_path="/downloads/TV")
        self.qb.finish_metadata(h(40), FILES, name=NAME)
        [done] = self.checker.tick()
        self.assertNotIn("probe", done)
        self.assertEqual((self.forms("/api/v2/torrents/filePrio"), self.forms("/api/v2/torrents/start")), ([], []))

    def test_incomplete_files_kept_in_a_subfolder_are_copied_from_there(self):
        self.checker.queue(h(41), magnet(41), ["S01"], None, probe=True)
        self.checker.tick()
        self.qb.torrents[h(41)].update(downloaded=0, download_path=f"/downloads/magnet-check/{h(41)}/.incomplete")
        self.qb.finish_metadata(h(41), FILES, name=NAME)
        self.qb.torrents[h(41)].update(piece_size=PIECE, pieces=[0] * 420)
        self.checker.tick()
        self.pieces_in(41)
        self.checker.tick()
        self.assertEqual(self.head.submits, [(h(41), ".incomplete/" + E02)])

    def test_a_file_already_complete_is_copied_from_where_qb_put_it(self):
        self.checker.queue(h(47), magnet(47), ["S01"], None, probe=True)
        self.checker.tick()
        self.qb.torrents[h(47)].update(downloaded=0, download_path=f"/downloads/magnet-check/{h(47)}/.incomplete")
        self.qb.finish_metadata(h(47), FILES, name=NAME)
        self.qb.torrents[h(47)].update(piece_size=PIECE, pieces=[0] * 420)
        self.checker.tick()
        self.pieces_in(47)
        self.qb.torrents[h(47)]["files"][1]["progress"] = 1.0        # all of it came: moved out of .incomplete
        self.checker.tick()
        self.assertEqual(self.head.submits, [(h(47), E02)])

    def all_probed(self, n, *answers):
        """Every episode file of a probe="all" check read in turn; each answer is a head job's result."""
        self.checker.queue(h(n), magnet(n), ["S01"], None, probe="all")
        self.checker.tick()
        self.qb.torrents[h(n)]["downloaded"] = 0
        self.qb.finish_metadata(h(n), FILES, name=NAME)
        self.qb.torrents[h(n)].update(piece_size=PIECE, pieces=[0] * 420)
        self.checker.tick()
        out = []
        for i, (pieces, answer) in enumerate(zip(((0,), E02_PIECES), answers)):
            self.pieces_in(n, *pieces)
            out += self.checker.tick()
            self.head.answers[f"head-{i}"] = answer
            out += self.checker.tick()
        return out

    def test_every_episode_file_is_probed_in_turn_and_never_the_sample(self):
        self.checker.queue(h(50), magnet(50), ["S01"], None, probe="all")
        self.checker.tick()
        self.qb.torrents[h(50)]["downloaded"] = 0
        self.qb.finish_metadata(h(50), FILES, name=NAME)
        self.qb.torrents[h(50)].update(piece_size=PIECE, pieces=[0] * 420)
        self.checker.tick()
        [prio] = self.forms("/api/v2/torrents/filePrio")
        self.assertEqual((sorted(prio["id"].split("|")), prio["priority"]), (["1", "2", "3"], "0"))
        self.pieces_in(50, 0)
        self.checker.tick()
        self.assertEqual(self.head.submits, [(h(50), E01)])
        started = len(self.qb.actions("/api/v2/torrents/start"))
        self.head.answers["head-0"] = {"attrs": {"fps": "23.976", "duration": "1800"}}
        self.assertEqual(self.checker.tick(), [])
        self.assertEqual([(p["id"], p["priority"]) for p in self.forms("/api/v2/torrents/filePrio")[1:]],
                         [("1", "1"), ("0", "0")])
        self.assertEqual(len(self.qb.actions("/api/v2/torrents/start")), started + 1)
        self.assertTrue(self.checker.probing())
        self.pieces_in(50)
        self.checker.tick()
        self.assertEqual(self.head.submits, [(h(50), E01), (h(50), E02)])
        self.assertEqual(self.forms("/api/v2/torrents/delete"), [])

    def test_an_every_file_probe_sends_what_all_agree_on_and_their_runtime_summed(self):
        [done] = self.all_probed(51, {"attrs": {"fps": "23.976", "transfer": "smpte2084", "language": "en",
                                                "duration": "1800"}},
                                 {"attrs": {"fps": "23.976", "transfer": "smpte2084", "language": "en,es",
                                            "duration": "2400"}})
        probe = done["probe"]
        self.assertEqual((probe["source"], probe["attrs"]),
                         ("stream-header", {"fps": "23.976", "transfer": "smpte2084", "runtime": "4200"}))
        self.assertEqual([(f["file"], f["size"], f["attrs"]["duration"]) for f in probe["files"]],
                         [(E01, 3_000_000_000, "1800"), (E02, 3_500_000_000, "2400")])
        self.assertEqual(self.forms("/api/v2/torrents/delete")[0]["deleteFiles"], "true")

    def test_a_file_that_could_not_be_read_leaves_the_runtime_unknown(self):
        [done] = self.all_probed(52, {"error": "not found"},
                                 {"attrs": {"fps": "23.976", "language": "en", "duration": "2400"}})
        self.assertEqual(done["probe"]["attrs"], {"fps": "23.976", "language": "en"})
        self.assertEqual(done["probe"]["files"][0], {"file": E01, "size": 3_000_000_000, "error": "not found"})

    def test_an_every_file_probe_with_nothing_read_is_an_error(self):
        [done] = self.all_probed(53, {"error": "not found"}, {"error": "head not readable"})
        self.assertEqual(done["probe"]["error"], "no file read")
        self.assertNotIn("attrs", done["probe"])

    def test_a_restart_mid_probe_carries_on(self):
        self.probing(42)
        self.checker = self.make()
        self.assertTrue(self.checker.probing())
        self.pieces_in(42)
        self.checker.tick()
        self.assertEqual(self.head.submits, [(h(42), E02)])

    def test_without_a_head_reader_a_probe_check_is_a_plain_one(self):
        self.checker = self.make(head=False)
        self.checker.queue(h(45), magnet(45), [], 1000, probe=True)
        self.checker.tick()
        self.qb.torrents[h(45)]["downloaded"] = 0
        self.qb.finish_metadata(h(45), [("Example.Film.2017/Example.Film.2017.mkv", 1000)])
        [done] = self.checker.tick()
        self.assertNotIn("probe", done)
        self.assertEqual(self.forms("/api/v2/torrents/delete")[0]["deleteFiles"], "false")

    def test_a_queued_check_takes_a_later_probe_request(self):
        self.qb.torrents["f" * 40] = {"hash": "f" * 40, "name": "x", "category": "", "state": "queuedDL",
                                      "progress": 0.0, "added_on": 1, "files": []}     # a real download waits
        self.checker.queue(h(46), magnet(46), [], 1000)
        self.checker.tick()
        self.checker.queue(h(46), magnet(46), [], 1000, first=True, probe=True)
        del self.qb.torrents["f" * 40]
        self.checker.tick()
        self.qb.torrents[h(46)]["downloaded"] = 0
        self.qb.finish_metadata(h(46), FILES, name=NAME)
        self.checker.tick()
        self.assertTrue(self.checker.probing())


class HeadJobsTest(unittest.TestCase):
    """The NAS side of the worker's head jobs: up through the relay, the copy read and parsed, and only that
    job's own result files deleted."""

    def setUp(self):
        self.ctx = FakeCtx()
        self.heads = headjob.HeadJobs(self.ctx)

    def answer(self, jid, body, head=None):
        self.ctx.relay.files[f"{WORKER_ROOT}/results/{jid}.json"] = json.dumps(dict(body, id=jid)).encode()
        if head is not None:
            self.ctx.relay.files[f"{WORKER_ROOT}/results/{jid}.head"] = head

    def test_a_head_job_goes_up_as_a_part_file_then_renamed(self):
        jid = self.heads.submit(hx(1), E02)
        self.assertEqual(self.ctx.relay.job_files(), {f"{WORKER_ROOT}/jobs/{jid}.json": {
            "id": jid, "kind": "head", "hash": hx(1), "file": E02}})
        self.assertTrue(jid.startswith("head-"))
        self.assertIn(jid, self.ctx.store.get(check.HEAD_JOBS_KEY))

    def test_the_copied_header_is_read(self):
        jid = self.heads.submit(hx(1), E02)
        self.assertIsNone(self.heads.result(jid))
        with open(FIXTURE, "rb") as f:
            self.answer(jid, {"bytes": os.path.getsize(FIXTURE)}, f.read())
        got = self.heads.result(jid)
        self.assertEqual({a: got["attrs"].get(a) for a in ("fps", "transfer", "language")},
                         {"fps": "23.976", "transfer": "smpte2084", "language": "en,es"})
        self.assertEqual(self.heads.result(jid), got)        # read once, kept until its files are gone
        self.assertIn(check.LAST_RESULT_KEY, self.ctx.store.kv)

    def test_a_worker_error_comes_back_as_it_is(self):
        jid = self.heads.submit(hx(1), E02)
        self.answer(jid, {"error": "not found"})
        self.assertEqual(self.heads.result(jid), {"error": "not found"})

    def test_a_result_whose_copy_is_missing_is_an_error(self):
        jid = self.heads.submit(hx(1), E02)
        self.answer(jid, {"bytes": 100})
        self.assertEqual(self.heads.result(jid), {"error": "head not readable"})

    def test_a_read_jobs_files_are_deleted_and_nothing_else(self):
        jid = self.heads.submit(hx(1), E02)
        self.answer(jid, {"bytes": 5}, b"12345")
        other = f"{WORKER_ROOT}/results/head-0000000000000000.head"
        self.ctx.relay.files[other] = b"not ours"
        self.heads.tidy(NOW)                                  # not read yet: nothing goes
        self.assertIn(f"{WORKER_ROOT}/results/{jid}.head", self.ctx.relay.files)
        self.heads.result(jid)
        self.heads.tidy(NOW)
        self.assertEqual(sorted(p for p in self.ctx.relay.files if "/results/" in p), [other])
        self.assertNotIn(jid, self.ctx.store.get(check.HEAD_JOBS_KEY))
        self.assertFalse(check.delete_worker_file(self.ctx, check.HEAD_JOBS_KEY, "head-0000000000000000", "results",
                                                  ".head"))
        self.assertFalse(check.delete_worker_file(self.ctx, check.HEAD_JOBS_KEY, jid, "jobs", ".head"))

    def test_a_cancelled_job_and_whatever_it_wrote_late_are_deleted(self):
        jid = self.heads.submit(hx(1), E02)
        self.heads.cancel(jid)
        self.heads.tidy(NOW)
        self.assertEqual(self.ctx.relay.job_files(), {})
        self.answer(jid, {"bytes": 5}, b"12345")                # a run that had it open wrote it anyway
        self.heads.tidy(NOW + datetime.timedelta(seconds=check.LATE_WINDOW_S))
        self.assertEqual([p for p in self.ctx.relay.files if "/results/" in p], [])

    def test_the_checker_reads_heads_through_the_relay(self):
        self.ctx.qbit = self.ctx.torrents = object()
        self.assertIsInstance(check._checker(self.ctx).head, headjob.HeadJobs)


SHOW_LIKE = [["Example.Film.2017/Example.Film.2017.mkv", 2_000_000_000]]
CUT = 30_000_000_000            # one merged cut of a season on the NAS
CUT_FILE = "Season 01/E01 - Example Show S01 Film Cut - The Long Road 2160p.mkv"     # its name names no episode
EPISODES = [[f"Example.Show.S01/Example.Show.S01E0{n}.mkv", 2_000_000_000] for n in range(1, 8)] \
    + [["Example.Show.S01/Sample/Example.Show.S01.sample.mkv", 60_000_000]]


class ProbeRunnerTest(unittest.TestCase):
    """When the runner asks for a probe, and what it does with the answer."""
    FULL = "Example.Film.2017.1080p.WEB-DL.DDP5.1.x264-GRP"      # states every floor attribute the NAS copy has

    def setUp(self):
        self.ctx = FakeCtx()

    def setup_gate(self, gating=True, files=SHOW_LIKE, **stored):
        ln = link_obj("L1", 1, "GRP", 3)
        ln.name = self.FULL
        self.ctx.docs[MOVIE] = movie_doc([ln])
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), dict({"at": ago(days=1), "verdict": "ok", "files": files},
                                                                 **stored))
        self.ctx.store.put(detail.DETAIL_TRIED_KEY, {hx(1): {"at": ago(days=1), "error": "", "target": MOVIE,
                                                             "attrs": []}})
        if gating:
            self.ctx.store.put(check.META_FIRST_KEY, [MOVIE])

    def tick(self, checker=None):
        checker = checker or FakeChecker()
        checker.head = headjob.HeadJobs(self.ctx)
        check.tick(self.ctx, checker=checker)
        return checker

    def test_a_gating_link_its_page_and_text_left_without_frame_rate_is_probed(self):
        self.setup_gate()
        self.assertEqual(self.tick().probes, [hx(1)])

    def test_a_gating_link_that_holds_our_very_file_needs_no_probe(self):
        for ours, probes in ((SHOW_LIKE[0][1], []), (SHOW_LIKE[0][1] + 1, [hx(1)])):
            self.setup_gate()
            self.ctx.store.put(check.META_SEEN_KEY, {})
            for x in (self.ctx.docs[MOVIE].versions[0], self.ctx.docs[MOVIE].links[0]):
                x.size = ours
            self.assertEqual(self.tick().probes, probes)

    def test_a_link_no_delete_waits_on_is_never_probed(self):
        self.setup_gate(gating=False)
        self.assertEqual(self.tick().probes, [])

    def test_a_link_probed_once_is_not_probed_again(self):
        self.setup_gate(probe={"file": SHOW_LIKE[0][0], "size": SHOW_LIKE[0][1], "error": "not downloaded in time"})
        self.assertEqual(self.tick().probes, [])

    def test_what_its_text_said_counts_before_the_writer_has_it(self):
        self.setup_gate(text={"file": "x.nfo", "source": "nfo-file", "attrs": {"fps": "23.976", "language": "en"}})
        self.assertEqual(self.tick().probes, [])

    def test_its_text_is_fetched_first(self):
        self.setup_gate(files=SHOW_LIKE + [["Example.Film.2017/Example.Film.2017.nfo", 300]])
        checker = self.tick()
        self.assertEqual((checker.texts, checker.probes), ([hx(1)], []))

    def test_without_a_head_reader_nothing_is_probed(self):
        self.setup_gate()
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.probes, [])

    def test_a_link_carrying_the_same_encode_as_one_probed_shares_its_header(self):
        self.setup_gate()
        ln2 = link_obj("L2", 2, "GRP", 3)
        ln2.name = self.FULL
        self.ctx.docs[MOVIE].links.append(ln2)
        self.ctx.store.links.append(row(MOVIE, "L2", 2))
        probed = {"file": "Other.Name/Other.Name.mkv", "size": SHOW_LIKE[0][1], "source": "stream-header",
                  "attrs": {"fps": "23.976", "language": "en"}}
        self.ctx.store.put(check.META_FILES_PREFIX + hx(2), {"at": ago(days=1), "verdict": "ok", "probe": probed,
                                                             "files": [[probed["file"], probed["size"]]]})
        checker = self.tick()
        self.assertEqual(checker.probes, [])
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual((ev[0], ev[3]["infohash"], ev[3]["attrs"]),
                         (MOVIE, hx(1), {"fps": {"value": "23.976", "source": "stream-header"},
                                         "language": {"value": "en", "source": "stream-header"}}))
        self.assertEqual(check.link_files(self.ctx.store, hx(1))["probe"], dict(probed, via=hx(2)))

    def test_a_small_file_of_the_same_size_shares_nothing(self):
        small = [["Example.Film.2017/Example.Film.2017.mkv", 2000]]
        self.setup_gate(files=small)
        self.ctx.store.links.append(row(MOVIE, "L2", 2))
        self.ctx.store.put(check.META_FILES_PREFIX + hx(2), {"at": ago(days=1), "verdict": "ok", "files": small,
                                                             "probe": {"file": small[0][0], "size": 2000,
                                                                       "source": "stream-header", "attrs": {"fps": "25.000"}}})
        self.assertEqual(self.tick().probes, [hx(1)])

    def test_a_probe_result_goes_to_w1_and_keeps_the_text_read_before_it(self):
        self.setup_gate(text={"file": "x.nfo", "error": "not readable"})
        probe = {"file": SHOW_LIKE[0][0], "size": SHOW_LIKE[0][1], "source": "stream-header",
                 "attrs": {"fps": "23.976", "transfer": "smpte2084"}}
        self.tick(FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": SHOW_LIKE, "probe": probe}]))
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual(ev[3]["attrs"], {"fps": {"value": "23.976", "source": "stream-header"},
                                          "transfer": {"value": "smpte2084", "source": "stream-header"}})
        got = check.link_files(self.ctx.store, hx(1))
        self.assertEqual((got["probe"], got["text"]), (probe, {"file": "x.nfo", "error": "not readable"}))

    def test_a_failed_probe_sends_nothing_but_is_kept(self):
        self.setup_gate()
        probe = {"file": SHOW_LIKE[0][0], "size": SHOW_LIKE[0][1], "error": "not downloaded in time"}
        self.tick(FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": SHOW_LIKE, "probe": probe}]))
        self.assertEqual(self.ctx.kinds("evidence"), [])
        self.assertEqual(check.link_files(self.ctx.store, hx(1))["probe"], probe)

    def setup_cut(self, size=14_000_000_000, cut=CUT, nas_files=1, episode_list="", name=CUT_FILE, **stored):
        """A show whose season 1 is one merged cut on the NAS (nas_files 1, seated as its first episode, the way
        Plex numbers it) and a gating season pack."""
        eps = [Episode(key=f"S01E0{n}", file=name if nas_files == 1 else f"Season 01/Example Show - S01E0{n}.mkv",
                       size=cut // nas_files, on_nas=n <= nas_files) for n in range(1, 8)]
        ln = link_obj("L1", 1, "GRP", 9)
        ln.kind, ln.covers, ln.size = "season-pack", "S01", size
        ln.name = "Example.Show.S01.2160p.DSNP.WEB-DL.DDP5.1.HEVC-GRP"
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=eps)], links=[ln],
                                      episode_list=episode_list)
        self.ctx.store.links = [dict(row(SHOW, "L1", 1, covers="S01"), kind="season-pack", size=size, name=ln.name)]
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), dict({"at": ago(days=1), "verdict": "ok",
                                                                  "files": EPISODES}, **stored))
        self.ctx.store.put(detail.DETAIL_TRIED_KEY, {hx(1): {"at": ago(days=1), "error": "", "target": SHOW,
                                                             "attrs": []}})
        self.ctx.store.put(check.META_FIRST_KEY, [SHOW])

    def test_an_episode_set_against_a_merged_cut_has_every_file_probed(self):
        # a merged cut against per-episode files: the floor compares the set's size over the episodes' own
        # summed runtime (the hub, A39)
        self.setup_cut()
        self.assertEqual(self.tick().probe_modes, {hx(1): "all"})

    def test_the_runtime_alone_gets_an_episode_set_probed(self):
        self.setup_cut(text={"file": "x.nfo", "source": "nfo-file",
                             "attrs": {"fps": "23.976", "language": "en", "hdr": "HDR10"}})
        self.assertEqual(self.tick().probe_modes, {hx(1): "all"})

    def test_a_set_that_clears_the_floor_on_any_runtime_is_probed_once(self):
        # REMUX sets clear it many times over: one probe per season release (the hub, A39)
        self.setup_cut(size=60_000_000_000)
        self.assertEqual(self.tick().probe_modes, {hx(1): True})

    def test_per_episode_files_on_the_nas_need_no_summed_runtime(self):
        self.setup_cut(nas_files=7, cut=7 * CUT)          # each file as big as a cut: only their number tells
        self.assertEqual(self.tick().probe_modes, {hx(1): True})

    def test_a_show_sonarr_lists_has_every_file_probed_too(self):
        # the listed total may refuse a set, never clear it (the hub, 12-22): its own runtime decides
        self.setup_cut(episode_list="sonarr")
        self.assertEqual(self.tick().probe_modes, {hx(1): "all"})

    def test_a_season_holding_one_episode_file_is_no_merged_cut(self):
        self.setup_cut(name="Season 01/Example Show - S01E01.mkv")
        self.assertEqual(self.tick().probe_modes, {hx(1): True})

    def test_an_undecided_cut_floor_asks_no_text_read(self):
        # only a probe's runtime settles it (Automatic, 12-22): the set's own .nfo is not read for it
        self.setup_cut(files=EPISODES + [["Example.Show.S01/Example.Show.S01.nfo", 6000]])
        self.ctx.docs[SHOW].links[0].quality = Quality(fps="23.976", language="en")
        self.ctx.sonarr = FakeSonarr([{"title": "Example Show"}])
        checker = self.tick()
        self.assertEqual((checker.texts, checker.probe_modes), ([], {hx(1): "all"}))

    def test_a_show_nobody_looked_up_is_looked_up_before_its_links_are_weighed(self):
        # else its identity stays unknown, and a delete would wait on a question nobody asked
        self.setup_cut(files=EPISODES + [["Example.Show.S01/Example.Show.S01.nfo", 6000]])
        self.ctx.docs[SHOW].links[0].quality = Quality(fps="23.976", language="en")
        self.ctx.sonarr = FakeSonarr([{"title": "Example Show", "year": 1999}, {"title": "Example Show", "year": 2016}])
        self.assertEqual(self.tick().texts, [hx(1)], "two shows by that title: its own text may say which")
        self.assertEqual(self.ctx.sonarr.calls, 1)

    def test_a_cut_of_unknown_size_is_probed_once(self):
        self.setup_cut(cut=0)
        self.assertEqual(self.tick().probe_modes, {hx(1): True})

    def test_a_film_against_a_film_is_probed_once(self):
        self.setup_gate()
        self.assertEqual(self.tick().probe_modes, {hx(1): True})

    def test_a_set_carrying_the_same_episode_files_as_one_probed_shares_every_header(self):
        self.setup_cut()
        self.ctx.store.links.append(dict(row(SHOW, "L2", 2, covers="S01"), kind="season-pack"))
        files = [{"file": f"Other/E0{n}.mkv", "size": 2_000_000_000, "attrs": {"fps": "23.976", "duration": "2560"}}
                 for n in range(1, 8)]
        probed = {"files": files, "source": "stream-header", "attrs": {"fps": "23.976", "runtime": "17920"}}
        self.ctx.store.put(check.META_FILES_PREFIX + hx(2), {"at": ago(days=1), "verdict": "ok", "probe": probed,
                                                             "files": [[f["file"], f["size"]] for f in files]})
        self.assertEqual(self.tick().probe_modes, {})
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual(ev[3]["attrs"]["runtime"], {"value": "17920", "source": "stream-header"})

    def test_a_set_sharing_only_some_files_with_one_probed_is_probed_itself(self):
        self.setup_cut()
        self.ctx.store.links.append(dict(row(SHOW, "L2", 2, covers="S01"), kind="season-pack"))
        files = [{"file": f"Other/E0{n}.mkv", "size": 2_000_000_000, "attrs": {"duration": "2560"}} for n in (1, 2)]
        probed = {"files": files, "source": "stream-header", "attrs": {"runtime": "5120"}}
        self.ctx.store.put(check.META_FILES_PREFIX + hx(2), {"at": ago(days=1), "verdict": "ok", "probe": probed,
                                                             "files": [[f["file"], f["size"]] for f in files]})
        self.assertEqual(self.tick().probe_modes, {hx(1): "all"})

    def test_a_probe_downloading_while_someone_watches_is_still_stopped_in_time(self):
        # qB on the seedbox is all it asks: left alone, its torrent would fetch the whole file
        self.ctx.watching = True
        checker = FakeChecker()
        checker.probing = lambda: True
        self.assertEqual(check.tick(self.ctx, checker=checker), PROBE_POLL_S)
        checker.probing = lambda: False
        self.assertEqual(check.tick(self.ctx, checker=checker), check.STREAM_WAIT_S)

    def test_a_qb_error_while_a_probe_downloads_is_retried_in_seconds(self):
        # left for the hour a failed tick waits, its torrent would fetch the whole file
        checker = FakeChecker()
        checker.probing = lambda: True
        checker.tick = mock.Mock(side_effect=RuntimeError("qB went away"))
        self.assertEqual(check.tick(self.ctx, checker=checker), PROBE_POLL_S)

    def test_a_probe_starts_no_new_checks_while_someone_watches(self):
        self.ctx.watching = True
        checker = FakeChecker()
        checker.probing = lambda: True
        check.tick(self.ctx, checker=checker)
        self.ctx.watching = False
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.new, [False, True])

    def test_the_runner_polls_fast_while_a_probe_downloads(self):
        checker = FakeChecker()
        checker.probing = lambda: True
        checker.head = object()
        self.assertEqual(check.tick(self.ctx, checker=checker), PROBE_POLL_S)
        self.assertEqual(self.ctx.relay.job_files(), {})     # nothing else is sent while it does


if __name__ == "__main__":
    unittest.main()
