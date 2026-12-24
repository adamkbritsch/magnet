import os
import shutil
import tempfile
import unittest

from automatic.mover import PARTIAL, Mover, MoveError, tree
from automatic.store import Store


class MoverTest(unittest.TestCase):
    """Two temporary folders stand in for two NAS volumes."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.a = os.path.join(self.tmp, "Disk2")
        self.b = os.path.join(self.tmp, "Disk3")
        for d in (self.a, self.b, os.path.join(self.a, "Movies"), os.path.join(self.b, "Movies")):
            os.makedirs(d, exist_ok=True)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.logged = []
        self.mover = Mover([self.a, self.b], self.store, log=self.logged.append, floor=0)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, size=1000):
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(os.urandom(size))
        return p

    def run_next(self):
        job = next(j for j in self.mover._jobs if j["state"] == "queued")
        job["state"] = "running"
        self.mover.move(job)
        return job

    def test_a_file_moves_to_another_volume_and_the_original_goes(self):
        src = self.write("Disk2/Movies/Film (2020).mkv", 50000)
        with open(src, "rb") as f:
            data = f.read()
        got = self.mover.enqueue(src, os.path.join(self.b, "Movies"))
        self.assertEqual(got["job"]["state"], "queued")
        job = self.run_next()
        dest = os.path.join(self.b, "Movies", "Film (2020).mkv")
        self.assertEqual(job["state"], "done", job)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertFalse(os.path.exists(src))
        self.assertEqual(os.listdir(os.path.join(self.b, "Movies")), ["Film (2020).mkv"])
        self.assertIn("moved to Disk3", self.store.events(5)[0]["message"])

    def test_a_folder_moves_whole_with_its_times_and_without_the_nas_thumbnails(self):
        self.write("Disk2/Show (2001)/Season 01/E01.mkv", 3000)
        self.write("Disk2/Show (2001)/Season 01/E01.srt", 30)
        self.write("Disk2/Show (2001)/@eaDir/thumb.jpg", 10)
        src = os.path.join(self.a, "Show (2001)")
        os.utime(os.path.join(src, "Season 01", "E01.mkv"), (1_600_000_000, 1_600_000_000))
        self.mover.enqueue(src, self.b)
        job = self.run_next()
        dest = os.path.join(self.b, "Show (2001)")
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(tree(dest), {"Season 01/E01.mkv": 3000, "Season 01/E01.srt": 30})
        self.assertEqual(int(os.path.getmtime(os.path.join(dest, "Season 01", "E01.mkv"))), 1_600_000_000)
        self.assertFalse(os.path.exists(src))
        self.assertEqual((job["files_done"], job["files_total"]), (2, 2))

    def test_a_copy_keeps_the_original(self):
        src = self.write("Disk2/Movies/A.mkv")
        self.mover.enqueue(src, os.path.join(self.b, "Movies"), keep=True)
        self.assertEqual(self.run_next()["state"], "done")
        self.assertTrue(os.path.exists(src) and os.path.exists(os.path.join(self.b, "Movies", "A.mkv")))
        self.assertIn("copied to Disk3", self.store.events(5)[0]["message"])

    def test_a_taken_name_comes_back_as_the_relays_conflict_report(self):
        src = self.write("Disk2/Movies/A.mkv", 10)
        self.write("Disk3/Movies/A.mkv", 20)
        got = self.mover.enqueue(src, os.path.join(self.b, "Movies"))
        c = got["conflict"]
        self.assertEqual(c["dest_name"], "A.mkv")
        self.assertEqual((c["conflicts"][0]["src_size"], c["conflicts"][0]["dest_size"]), (10, 20))
        self.assertEqual(self.mover._jobs, [])
        # Told to, a file replaces the file there.
        self.mover.enqueue(src, os.path.join(self.b, "Movies"), overwrite=True)
        self.assertEqual(self.run_next()["state"], "done")
        self.assertEqual(os.path.getsize(os.path.join(self.b, "Movies", "A.mkv")), 10)

    def test_a_folder_is_never_replaced(self):
        self.write("Disk2/X/a.mkv")
        self.write("Disk3/X/b.mkv")
        with self.assertRaisesRegex(MoveError, "rename one of them"):
            self.mover.enqueue(os.path.join(self.a, "X"), self.b, overwrite=True)

    def test_refusals(self):
        src = self.write("Disk2/Movies/A.mkv")
        with self.assertRaisesRegex(MoveError, "same volume"):
            self.mover.enqueue(src, self.a)
        with self.assertRaisesRegex(MoveError, "whole volume"):
            self.mover.enqueue(self.a, self.b)
        with self.assertRaisesRegex(MoveError, "NAS's volumes"):
            self.mover.enqueue(src, self.tmp)
        with self.assertRaisesRegex(MoveError, "no such folder"):
            self.mover.enqueue(src, os.path.join(self.b, "Nope"))
        with self.assertRaisesRegex(MoveError, "single path component"):
            self.mover.enqueue(src, self.b, dest_name="../A.mkv")
        os.symlink(src, os.path.join(self.a, "link.mkv"))
        with self.assertRaisesRegex(MoveError, "is a link"):
            self.mover.enqueue(os.path.join(self.a, "link.mkv"), self.b)
        self.mover.enqueue(src, self.b)
        with self.assertRaisesRegex(MoveError, "already on its way"):
            self.mover.enqueue(src, os.path.join(self.b, "Movies"))

    def test_too_little_room_is_refused(self):
        src = self.write("Disk2/Movies/A.mkv")
        self.mover.floor = 10 ** 18
        with self.assertRaisesRegex(MoveError, "GB every volume keeps"):
            self.mover.enqueue(src, self.b)

    def test_a_copy_that_does_not_check_out_keeps_the_original_and_leaves_nothing(self):
        src = self.write("Disk2/Movies/A.mkv", 5000)
        self.mover.enqueue(src, self.b)
        real = self.mover._copy_file

        def short(s, d, job):
            real(s, d, job)
            with open(d, "r+b") as f:
                f.truncate(10)
        self.mover._copy_file = short
        job = self.run_next()
        self.assertEqual(job["state"], "failed")
        self.assertIn("did not check out", job["error"])
        self.assertTrue(os.path.exists(src))
        self.assertEqual(os.listdir(self.b), ["Movies"])

    def test_a_cancelled_move_removes_its_partial_copy_and_keeps_the_original(self):
        src = self.write("Disk2/Movies/A.mkv", 5000)
        self.mover.enqueue(src, self.b)
        job = self.mover._jobs[0]
        job["cancel"] = True
        job["state"] = "running"
        self.mover.move(job)
        self.assertEqual(job["state"], "cancelled")
        self.assertTrue(os.path.exists(src))
        self.assertEqual(os.listdir(self.b), ["Movies"])

    def test_a_restart_starts_an_interrupted_move_over(self):
        src = self.write("Disk2/Movies/A.mkv", 5000)
        self.mover.enqueue(src, self.b)
        self.mover._jobs[0]["state"] = "running"
        self.mover._save(force=True)
        self.write("Disk3/" + PARTIAL + "A.mkv", 100)          # what the restart cut short
        again = Mover([self.a, self.b], self.store, log=self.logged.append, floor=0)
        self.assertEqual(again._jobs[0]["state"], "queued")
        self.mover = again
        self.assertEqual(self.run_next()["state"], "done")
        self.assertEqual(sorted(os.listdir(self.b)), ["A.mkv", "Movies"])
        self.assertEqual(os.path.getsize(os.path.join(self.b, "A.mkv")), 5000)

    def test_an_original_that_changed_while_copying_is_kept(self):
        self.write("Disk2/F/a.mkv", 100)
        src = os.path.join(self.a, "F")
        self.mover.enqueue(src, self.b)
        real = self.mover._copy

        def grow(s, d, job):
            real(s, d, job)
            self.write("Disk2/F/b.mkv", 5)
        self.mover._copy = grow
        job = self.run_next()
        self.assertEqual(job["state"], "done")
        self.assertIn("kept", job["note"])
        self.assertTrue(os.path.exists(os.path.join(src, "a.mkv")))
        self.assertTrue(os.path.exists(os.path.join(self.b, "F", "a.mkv")))

    def test_streaming_paces_the_copy(self):
        src = self.write("Disk2/Movies/A.mkv", 100)
        self.mover.streaming = lambda: True
        self.mover.streaming_mbps = 0
        self.mover.enqueue(src, self.b)
        job = self.mover._jobs[0]
        slept = []

        def nap(s):
            slept.append(s)
            job["cancel"] = True
        import automatic.mover as m
        real, m.time.sleep = m.time.sleep, nap
        try:
            job["state"] = "running"
            self.mover.move(job)
        finally:
            m.time.sleep = real
        self.assertEqual(slept, [5])
        self.assertEqual(job["state"], "cancelled")
        self.assertTrue(os.path.exists(src))

    def test_by_default_a_move_waits_out_a_stream(self):
        # The hub (12-22): protecting playback comes first, a fresh install too. With no rate
        # set, a move copies nothing while Plex streams instead of crawling beside it.
        src = self.write("Disk2/Movies/A.mkv", 100)
        mover = Mover([self.a, self.b], self.store, log=self.logged.append, floor=0, streaming=lambda: True)
        mover.enqueue(src, self.b)
        job = mover._jobs[0]
        slept = []

        def nap(s):
            slept.append((s, job["bytes_done"], job["note"]))
            job["cancel"] = True
        import automatic.mover as m
        real, m.time.sleep = m.time.sleep, nap
        try:
            job["state"] = "running"
            mover.move(job)
        finally:
            m.time.sleep = real
        self.assertEqual(slept, [(5, 0, "waiting for Plex to finish streaming")])

    def test_the_example_settings_say_what_the_service_does_unset(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        lines = open(os.path.join(here, "site.env.example")).read().splitlines()
        stated = [l.split("=", 1)[1] for l in lines if l.startswith("MOVE_STREAMING_MBPS=")]
        self.assertEqual([float(v) for v in stated], [Mover([self.a], self.store, log=None).streaming_mbps])
        self.assertEqual(stated, ["0"])

    def test_actions(self):
        src = self.write("Disk2/Movies/A.mkv")
        jid = self.mover.enqueue(src, self.b)["job"]["id"]
        self.assertEqual(self.mover.act(jid, "cancel")["jobs"][0]["state"], "cancelled")
        got = self.mover.act(jid, "retry")
        self.assertEqual(got["job"]["state"], "queued")
        self.assertEqual(len(self.mover._jobs), 1)
        self.run_next()
        new = self.mover._jobs[0]["id"]
        self.assertEqual(self.mover.act(new, "dismiss")["jobs"], [])
        self.assertNotIn("_rate", str(self.store.get("mover.jobs")))


if __name__ == "__main__":
    unittest.main()
