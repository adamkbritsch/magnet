"""The seedbox worker's job loop: lock, order, budget, atomic results."""
import contextlib
import fcntl
import json
import os
import tempfile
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

        def run_job(job, state, deadline, run=None):
            res = real_run_job(job, state, deadline, run)
            clock[0] += magnet_worker.RUN_BUDGET_S + 1     # the first job used the whole budget
            return res

        with mock.patch.object(magnet_worker, "run_job", run_job):
            self.assertEqual(magnet_worker.main(root, now=lambda: clock[0]), 0)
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
        write(root, "jobs/j3.json", {"id": "j3", "kind": "scrape", "items": []})
        magnet_worker.main(root)
        self.assertTrue(exists(root, "jobs/j2.json.bad"))
        self.assertFalse(exists(root, "jobs/j2.json"))
        self.assertFalse(exists(root, "results/j2.json"))
        self.assertTrue(exists(root, "results/j3.json"))


if __name__ == "__main__":
    unittest.main()
