"""The seedbox worker's job loop: lock, order, budget, atomic results."""
import contextlib
import fcntl
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import magnet_worker


def write(root, rel, obj, raw=None):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(raw if raw is not None else json.dumps(obj))
    return path


def read(root, rel):
    with open(os.path.join(root, rel)) as f:
        return json.load(f)


def exists(root, rel):
    return os.path.exists(os.path.join(root, rel))


@contextlib.contextmanager
def held_lock(root):
    fd = os.open(os.path.join(root, ".lock"), os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class JobLoopTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        for p in (mock.patch.object(magnet_worker, "_log"),
                  mock.patch.object(magnet_worker, "DEFAULT_TRACKERS", ())):   # never a real tracker from tests
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def test_job_becomes_result_and_job_is_deleted(self):
        root = self.root
        write(root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
        self.assertEqual(magnet_worker.main(root), 0)
        res = read(root, "results/j1.json")
        self.assertEqual((res["id"], res["items"]), ("j1", []))
        self.assertRegex(res["finished"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertFalse(exists(root, "jobs/j1.json"))

    def test_a_busy_box_leaves_the_job_for_the_next_run(self):
        # the seedbox caps its account at 150 tasks; above 125 the worker starts nothing (the hubs, 2026-12-22)
        write(self.root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
        with mock.patch.object(magnet_worker, "_tasks", return_value=126):
            self.assertEqual(magnet_worker.main(self.root), 0)
        self.assertTrue(exists(self.root, "jobs/j1.json"))
        self.assertFalse(exists(self.root, "results/j1.json"))
        self.assertTrue(any("126" in str(c) for c in magnet_worker._log.call_args_list))

    def test_the_task_count_is_read_before_each_job(self):
        for n in (1, 2):
            write(self.root, f"jobs/j{n}.json", {"id": f"j{n}", "kind": "scrape", "items": []})
            os.utime(os.path.join(self.root, f"jobs/j{n}.json"), (n, n))
        with mock.patch.object(magnet_worker, "_tasks", side_effect=[120, 130, 130]):
            magnet_worker.main(self.root)
        self.assertEqual((exists(self.root, "results/j1.json"), exists(self.root, "jobs/j2.json")), (True, True))

    def test_results_nobody_took_away_are_cleared_after_three_days(self):
        """The service's delete can miss a file the relay's mount doesn't show."""
        with tempfile.TemporaryDirectory() as root:
            results = os.path.join(root, "results")
            os.makedirs(os.path.join(root, "jobs"))
            os.makedirs(os.path.join(results, "a folder.json"))
            old, new = time.time() - 3 * 86400 - 60, time.time() - 3 * 86400 + 600
            for name, at in (("srch-1.json", old), ("hd-1.head", old), ("srch-2.json", new), ("notes.txt", old), ("a b.json", old)):
                path = os.path.join(results, name)
                open(path, "w").close()
                os.utime(path, (at, at))
            os.utime(os.path.join(results, "a folder.json"), (old, old))
            with mock.patch.object(magnet_worker, "_log"):
                magnet_worker.main(root)
            self.assertEqual(sorted(os.listdir(results)), ["a b.json", "a folder.json", "notes.txt", "srch-2.json"])

    def test_a_run_that_leaves_work_says_so_and_a_busy_box_gets_its_long_rest(self):
        # the loop rests 20 s on this code and 5 minutes on any other, so the loop itself never changes again
        self.assertEqual(magnet_worker.JOBS_WAIT, 75)
        self.jobs("j1", "j2")
        with self.each_takes(magnet_worker.RUN_BUDGET_S + 1) as clock:
            self.assertEqual(magnet_worker.main(self.root, now=lambda: clock[0]), 75)
        with mock.patch.object(magnet_worker, "_tasks", return_value=126):
            self.assertEqual(magnet_worker.main(self.root), 0, "the box is busy: no hurry")
        self.assertEqual(magnet_worker.main(self.root), 0, "nothing left")

    def jobs(self, *names):
        for n, name in enumerate(names):
            os.utime(write(self.root, f"jobs/{name}.json", {"id": name, "kind": "scrape", "items": []}), (1000 + n, 1000 + n))

    @contextlib.contextmanager
    def each_takes(self, seconds, then=lambda job: None):
        clock, real = [5000.0], magnet_worker.run_job
        self.ran = []

        def run_job(job, *a):
            res = real(job, *a)
            clock[0] += seconds
            self.ran.append(job["id"])
            then(job)
            return res

        with mock.patch.object(magnet_worker, "run_job", run_job):
            yield clock

    def test_what_the_owner_asked_for_goes_first(self):
        self.jobs("a-old", "b-old", "now-1", "now-2")
        with self.each_takes(1) as clock:
            magnet_worker.main(self.root, now=lambda: clock[0])
        self.assertEqual(self.ran, ["now-1", "now-2", "a-old", "b-old"])

    def test_a_job_that_comes_during_the_run_is_taken_in_the_same_run(self):
        self.jobs("a", "b")
        with self.each_takes(1, lambda job: self.jobs("now-1") if job["id"] == "a" else None) as clock:
            self.assertEqual(magnet_worker.main(self.root, now=lambda: clock[0]), 0)
        self.assertEqual(self.ran, ["a", "now-1", "b"])

    @contextlib.contextmanager
    def stuck(self, name):
        """That job's file can't be removed."""
        real = os.remove

        def remove(path, *a, **k):
            if os.path.basename(path) == name + ".json" and "jobs" in path:
                raise PermissionError(path)
            return real(path, *a, **k)

        with mock.patch.object(magnet_worker.os, "remove", remove):
            yield

    def test_a_job_that_cannot_be_removed_is_done_once_and_holds_up_no_other(self):
        self.jobs("a", "b")
        with self.each_takes(1) as clock, self.stuck("a"):
            self.assertEqual(magnet_worker.main(self.root, now=lambda: clock[0]), 0, "it is no work that waits")
            self.assertEqual(self.ran, ["a", "b"])
            os.unlink(os.path.join(self.root, "results/a.json"))        # its result was collected
            self.jobs("c")
            self.assertEqual(magnet_worker.main(self.root, now=lambda: clock[0]), 0)
        self.assertEqual(self.ran, ["a", "b", "c"])
        magnet_worker.main(self.root)
        self.assertFalse(exists(self.root, "jobs/a.json"), "removed as soon as it can be")
        self.assertNotIn("a", json.dumps(read(self.root, "state.json").get("done", [])))

    def test_a_job_whose_result_is_there_is_not_done_again(self):
        self.jobs("a", "b")                                             # the run before was stopped after a's result
        write(self.root, "results/a.json", {"id": "a", "items": [1]})
        with self.each_takes(1) as clock:
            self.assertEqual(magnet_worker.main(self.root, now=lambda: clock[0]), 0)
        self.assertEqual((self.ran, read(self.root, "results/a.json")["items"]), (["b"], [1]))
        self.assertFalse(exists(self.root, "jobs/a.json"))

    def test_an_unreadable_task_count_does_not_block(self):
        write(self.root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
        with mock.patch.object(magnet_worker, "_tasks", return_value=None):
            magnet_worker.main(self.root)
        self.assertTrue(exists(self.root, "results/j1.json"))

    def test_the_run_logs_the_task_count(self):
        with mock.patch.object(magnet_worker, "_tasks", return_value=111):
            magnet_worker.main(self.root)
        self.assertIn("tasks 111", str(magnet_worker._log.call_args_list[-1]))

    def test_second_run_exits_while_locked(self):
        root = self.root
        with held_lock(root):
            write(root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
            self.assertEqual(magnet_worker.main(root), 0)
            self.assertTrue(exists(root, "jobs/j1.json"))
            self.assertFalse(exists(root, "results/j1.json"))

    def test_result_written_atomically_before_job_deleted(self):
        root = self.root
        write(root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
        calls = []
        real_replace, real_remove = os.replace, os.remove

        def replace(src, dst):
            calls.append(("replace", os.path.relpath(src, root), os.path.relpath(dst, root)))
            return real_replace(src, dst)

        def remove(path):
            calls.append(("remove", os.path.relpath(path, root)))
            return real_remove(path)

        with mock.patch.object(magnet_worker.os, "replace", replace), \
                mock.patch.object(magnet_worker.os, "remove", remove):
            magnet_worker.main(root)
        job_calls = [c for c in calls if "j1" in c[-1]]
        self.assertEqual(job_calls, [
            ("replace", os.path.join("results", ".j1.json.tmp"), os.path.join("results", "j1.json")),
            ("remove", os.path.join("jobs", "j1.json")),
        ])

    def test_partial_tmp_result_is_ignored(self):
        root = self.root
        write(root, "results/.j1.json.tmp", None, raw='{"id": "j1", "ite')
        write(root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
        magnet_worker.main(root)
        self.assertEqual(read(root, "results/j1.json")["items"], [])
        self.assertFalse(exists(root, "results/.j1.json.tmp"))
        self.assertFalse(exists(root, "jobs/j1.json"))

    def test_unknown_kind_gives_error_result(self):
        root = self.root
        write(root, "jobs/j1.json", {"id": "j1", "kind": "other"})
        magnet_worker.main(root)
        res = read(root, "results/j1.json")
        self.assertEqual(res["id"], "j1")
        self.assertEqual(res["error"], "unknown kind")
        self.assertIn("finished", res)
        self.assertFalse(exists(root, "jobs/j1.json"))

    def test_jobs_run_oldest_first_and_stop_at_budget(self):
        root = self.root
        old = write(root, "jobs/b-old.json", {"id": "b-old", "kind": "scrape", "items": []})
        new = write(root, "jobs/a-new.json", {"id": "a-new", "kind": "scrape", "items": []})
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        clock = [5000.0]
        real_run_job = magnet_worker.run_job

        def run_job(job, state, deadline, run=None, root=None):
            res = real_run_job(job, state, deadline, run, root)
            clock[0] += magnet_worker.RUN_BUDGET_S + 1     # the first job used the whole budget
            return res

        with mock.patch.object(magnet_worker, "run_job", run_job):
            self.assertEqual(magnet_worker.main(root, now=lambda: clock[0]), magnet_worker.JOBS_WAIT)
        self.assertTrue(exists(root, "results/b-old.json"))
        self.assertFalse(exists(root, "results/a-new.json"))
        self.assertTrue(exists(root, "jobs/a-new.json"))

    def test_long_log_is_trimmed_to_its_tail(self):
        lines = ["2026-12-21T00:00:00+00:00 run %06d jobs done 0, left 0\n" % i for i in range(40000)]   # ~2 MB
        with open(os.path.join(self.root, "worker.log"), "w") as f:
            f.writelines(lines)
        self.assertEqual(magnet_worker.main(self.root), 0)
        with open(os.path.join(self.root, "worker.log")) as f:
            kept = f.read()
        self.assertLessEqual(len(kept), magnet_worker.LOG_KEEP)
        self.assertTrue(kept.endswith(lines[-1]))
        self.assertIn(kept[:kept.index("\n") + 1], lines)          # cut at a line start, no half line

    def test_short_log_is_left_alone(self):
        with open(os.path.join(self.root, "worker.log"), "w") as f:
            f.write("one line\n")
        magnet_worker.main(self.root)
        with open(os.path.join(self.root, "worker.log")) as f:
            self.assertEqual(f.read(), "one line\n")

    def test_bad_json_job_is_moved_aside(self):
        root = self.root
        write(root, "jobs/j2.json", None, raw="{not json")
        old = time.time() - magnet_worker.HALF_S - 1
        os.utime(os.path.join(root, "jobs/j2.json"), (old, old))
        write(root, "jobs/j3.json", {"id": "j3", "kind": "scrape", "items": []})
        magnet_worker.main(root)
        self.assertTrue(exists(root, "jobs/j2.json.bad"))
        self.assertFalse(exists(root, "jobs/j2.json"))
        self.assertFalse(exists(root, "results/j2.json"))
        self.assertTrue(exists(root, "results/j3.json"))

    def test_a_job_still_being_written_waits_for_the_next_run(self):
        """The relay can't rename on the seedbox, so a job comes up under its own name, and may be read half done."""
        whole = json.dumps({"id": "j2", "kind": "scrape", "items": []})
        write(self.root, "jobs/j2.json", None, raw=whole[:20])
        write(self.root, "jobs/j3.json", {"id": "j3", "kind": "scrape", "items": []})
        self.assertEqual(magnet_worker.main(self.root), magnet_worker.JOBS_WAIT, "it is looked at again soon")
        self.assertTrue(exists(self.root, "jobs/j2.json"))
        self.assertTrue(exists(self.root, "results/j3.json"), "the others don't wait for it")
        write(self.root, "jobs/j2.json", None, raw=whole)
        self.assertEqual(magnet_worker.main(self.root), 0)
        self.assertTrue(exists(self.root, "results/j2.json"))


H = "ab" * 20


class HeadJobTest(unittest.TestCase):
    """A head job (W4 Task 21 step 4) copies the start of one file of a check torrent, and reads nothing
    outside that torrent's own folder, magnet-check/<hash> beside the worker's root."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.downloads = os.path.join(self._tmp.name, "downloads")
        self.root = os.path.join(self.downloads, ".magnet-worker")
        self.own = os.path.join(self.downloads, "magnet-check", H)
        os.makedirs(os.path.join(self.own, "Show.S01"))
        p = mock.patch.object(magnet_worker, "_log")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def put(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def run_head(self, file, hash_=H, job_id="h1"):
        write(self.root, f"jobs/{job_id}.json", {"id": job_id, "kind": "head", "hash": hash_, "file": file})
        magnet_worker.main(self.root)
        return read(self.root, f"results/{job_id}.json")

    def test_the_first_4_mib_are_copied_beside_the_result(self):
        data = os.urandom(5 << 20)
        self.put(os.path.join(self.own, "Show.S01", "E01.mkv"), data)
        res = self.run_head("Show.S01/E01.mkv")
        self.assertEqual((res.get("error"), res["bytes"]), (None, 4 << 20))
        with open(os.path.join(self.root, "results", "h1.head"), "rb") as f:
            self.assertEqual(f.read(), data[:4 << 20])
        self.assertFalse(exists(self.root, "jobs/h1.json"))

    def test_a_short_file_is_copied_whole(self):
        self.put(os.path.join(self.own, "Film.mkv"), b"x" * 1000)
        self.assertEqual(self.run_head("Film.mkv")["bytes"], 1000)

    def test_nothing_outside_its_own_folder_is_read(self):
        other = os.path.join(self.downloads, "Movies", "Film.mkv")
        self.put(other, b"secret")
        os.symlink(other, os.path.join(self.own, "link.mkv"))
        os.symlink(other, os.path.join(self.own, "part.mkv.!qB"))
        self.put(os.path.join(self.downloads, "magnet-check", "cd" * 20, "Film.mkv"), b"other check")
        away = "not in its own folder"
        for n, (file, hash_, error) in enumerate((("../../Movies/Film.mkv", H, away), ("link.mkv", H, away),
                                                  (other, H, away), ("../" + "cd" * 20 + "/Film.mkv", H, away),
                                                  ("", H, away), ("part.mkv", H, away),
                                                  ("Film.mkv", "../Movies", "bad job"),
                                                  ("Show.S01", H, "not found"))):
            with self.subTest(file=file, hash=hash_):
                res = self.run_head(file, hash_, job_id=f"h{n}")
                self.assertEqual(res.get("error"), error)
                self.assertFalse(exists(self.root, f"results/h{n}.head"))

    def test_an_incomplete_file_qb_marks_with_its_extension_is_copied(self):
        self.put(os.path.join(self.own, "Show.S01", "E01.mkv.!qB"), b"y" * 100)
        self.assertEqual(self.run_head("Show.S01/E01.mkv")["bytes"], 100)

    def test_a_link_is_refused_even_when_it_points_inside_its_own_folder(self):
        self.put(os.path.join(self.own, "Show.S01", "E01.mkv"), b"x" * 100)
        os.symlink(os.path.join(self.own, "Show.S01", "E01.mkv"), os.path.join(self.own, "Show.S01", "alias.mkv"))
        self.assertEqual(self.run_head("Show.S01/alias.mkv")["error"], "not a plain file")
        self.assertFalse(os.path.exists(os.path.join(self.root, "results", "h1.head")))

    def test_a_file_whose_start_has_not_come_yet_says_so(self):
        # qB gives a file its full size before its first piece is in
        self.put(os.path.join(self.own, "Show.S01", "E01.mkv"), bytes(5 << 20))
        self.assertEqual(self.run_head("Show.S01/E01.mkv")["error"], "not downloaded yet")
        self.assertFalse(os.path.exists(os.path.join(self.root, "results", "h1.head")))

    def test_no_head_is_copied_while_uncollected_heads_fill_their_cap(self):
        self.assertEqual(magnet_worker.HEAD_RESULTS_MAX, 256 << 20)
        self.put(os.path.join(self.own, "Show.S01", "E01.mkv"), b"x" * 100)
        self.put(os.path.join(self.root, "results", "old.head"), b"y" * 1000)
        with mock.patch.object(magnet_worker, "HEAD_RESULTS_MAX", 1000):
            res = self.run_head("Show.S01/E01.mkv")
        self.assertEqual(res["error"], "results full")
        self.assertFalse(os.path.exists(os.path.join(self.root, "results", "h1.head")))
        self.assertTrue(any("results full" in str(c) for c in magnet_worker._log.call_args_list))
        with mock.patch.object(magnet_worker, "HEAD_RESULTS_MAX", 1001):
            self.assertEqual(self.run_head("Show.S01/E01.mkv", job_id="h2")["bytes"], 100)

    def test_a_missing_file_says_so(self):
        self.assertEqual(self.run_head("Show.S01/E02.mkv")["error"], "not found")

    def test_a_job_id_that_isnt_a_plain_name_writes_no_head(self):
        self.put(os.path.join(self.own, "Film.mkv"), b"x" * 10)
        write(self.root, "jobs/h1.json", {"id": "../h1", "kind": "head", "hash": H, "file": "Film.mkv"})
        magnet_worker.main(self.root)
        self.assertEqual(read(self.root, "results/h1.json").get("error"), "bad job")
        self.assertEqual([n for n in os.listdir(self.root) if n.endswith(".head")], [])
        self.assertEqual([n for n in os.listdir(os.path.join(self.root, "results")) if n.endswith(".head")], [])


if __name__ == "__main__":
    unittest.main()
