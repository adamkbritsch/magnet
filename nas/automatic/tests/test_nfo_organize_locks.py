"""The two locks around the organizer's batches: the NAS's own (nas-lock's state file) and a library pipeline's."""
import fcntl
import json
import os
import shutil
import tempfile
import unittest

from automatic.nfo.organize_locks import NasLock, PipelineLock


class Nas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.path, self.now = os.path.join(self.tmp, "nas-lock.json"), 1_800_000_000.0
        self.lock = NasLock(self.path, clock=lambda: self.now)

    def state(self, new=None):
        if new is not None:
            with open(self.path, "w") as f:
                json.dump(new, f)
        with open(self.path) as f:
            return json.load(f)

    def test_a_take_says_who_until_when_and_release_empties_it(self):
        self.state({})
        self.assertTrue(self.lock.try_take("batch 1 of r1", 30))
        self.assertEqual(self.state(), {"holder": "Magnet: Automatic: organizer batch 1 of r1", "since": int(self.now),
                                        "chat": "Magnet: Automatic", "expires": int(self.now) + 1800})
        self.assertTrue(self.lock.try_take("batch 1 of r1", 30), "its own")
        self.lock.release()
        self.assertEqual(self.state(), {})

    def test_the_first_take_on_a_new_nas(self):
        self.assertTrue(self.lock.try_take("batch 1 of r1", 30))

    def test_another_chats_hold_is_waited_for_and_never_touched(self):
        for held in ({"holder": "Magnet: Files: a move", "since": 1},
                     {"holder": "Magnet: Automatic: deploy", "since": 1, "chat": "Magnet: Automatic"}):
            self.state(held)
            self.assertFalse(self.lock.try_take("batch 1 of r1", 30))
            self.assertEqual(self.lock.holder(), held["holder"])
            self.lock.release()
            self.assertEqual(self.state(), held)

    def test_an_expired_nas_lock_hold_is_free(self):
        self.state({"holder": "Magnet: Files: a move", "since": 1, "expires": self.now - 1})
        self.assertEqual(self.lock.holder(), "")
        self.assertTrue(self.lock.try_take("batch 1 of r1", 30))

    def test_a_renewal_goes_on_from_now_and_says_when_it_was_lost(self):
        self.lock.try_take("batch 1 of r1", 30)
        self.now += 600
        self.assertTrue(self.lock.renew(30))
        self.assertEqual(self.state()["expires"], int(self.now) + 1800)
        self.now += 1801
        self.assertFalse(self.lock.renew(30), "it ran out")
        self.state({"holder": "Magnet: Files: a move", "since": 1})
        self.assertFalse(self.lock.renew(30))
        self.assertEqual(self.state()["holder"], "Magnet: Files: a move")

    def test_a_state_it_cannot_read_is_not_free(self):
        with open(self.path, "w") as f:
            f.write('{"holder": "Magnet: Fi')
        self.assertFalse(self.lock.try_take("batch 1 of r1", 30))
        self.assertIn("could not be read", self.lock.holder())

    def test_every_change_is_in_the_locks_log(self):
        self.lock.try_take("batch 1 of r1", 30)
        self.lock.release()
        with open(os.path.join(self.tmp, "nas-lock.log")) as f:
            lines = [line.rstrip("\n").split("\t")[1:] for line in f]
        self.assertEqual(lines, [
            ["take", "before=free", "after=Magnet: Automatic: organizer batch 1 of r1"],
            ["release", "before=Magnet: Automatic: organizer batch 1 of r1", "after=free"]])

    def test_no_nas_lock_means_no_waiting(self):
        lock = NasLock("")
        self.assertTrue(lock.try_take("batch 1 of r1", 30) and lock.renew(30))
        self.assertEqual(lock.holder(), "")
        lock.release()


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.path = os.path.join(self.tmp, "maintenance.lock")

    def test_it_is_taken_only_when_free_and_given_back(self):
        lock = PipelineLock(self.path)
        self.assertTrue(lock.try_take())
        with open(self.path) as f:
            with self.assertRaises(OSError):
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock.release()
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertFalse(PipelineLock(self.path).try_take())

    def test_runs_that_waited_for_it_are_the_flags_beside_it(self):
        lock = PipelineLock(self.path)
        for n in ("maintenance.lock", "maintenance.lock.rename", "other.flag"):
            open(os.path.join(self.tmp, n), "w").close()
        self.assertEqual(lock.pending(), ["maintenance.lock.rename"])

    def test_no_pipeline_means_no_waiting(self):
        lock = PipelineLock("")
        self.assertTrue(lock.try_take())
        lock.release()
        self.assertEqual(lock.pending(), [])


if __name__ == "__main__":
    unittest.main()
