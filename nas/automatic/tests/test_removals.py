"""Handing a title in the Trash to the remover and waiting for its answer, with the real remover on made-up folders."""
import json
import os
import unittest

from automatic.removals import Removals
from test_remover import FILM, SHOW, Base


class Handing(Base):
    def setUp(self):
        super().setUp()
        self.up, self.slept = True, 0
        self.jobs = os.path.join(self.tmp, "jobs")
        self.remove = self.service()

    def service(self):
        return Removals(self.jobs, clock=lambda: self.now + 0.5, sleep=self.sleep, log=self.said.append)

    def sleep(self, s):
        """Time passes, and the remover works, when it is up."""
        self.now += s
        self.slept += s
        if self.up:
            self.remover.tick()

    def ask(self, folder=SHOW, files=None):
        return self.remove(folder, self.files(folder) if files is None else files)

    def test_the_title_goes_and_the_answer_comes_back(self):
        paths = [f["path"] for f in self.files(SHOW)]
        self.assertEqual(self.ask(), {"state": "removed", "removed": paths, "why": []})
        self.assertFalse(os.path.exists(self.disk(SHOW)))
        self.assertEqual(os.listdir(self.jobs), [], "nothing is left lying about")

    def test_a_no_comes_back_with_its_reasons(self):
        files = self.files(SHOW)
        self.put(f"{SHOW}/new.mkv")
        got = self.ask(files=files)
        self.assertEqual((got["state"], got["removed"], len(self.left())), ("refused", [], 5))
        self.assertIn("new.mkv", got["why"][0])

    def test_the_dates_are_the_ones_from_the_owners_yes(self):
        files = self.files(SHOW)
        os.utime(self.disk(files[1]["path"]), ns=(1, 1))
        self.assertIn("changed", self.ask(files=files)["why"][0])

    def test_a_folder_it_cannot_write_to_is_told(self):
        for service in (self.remove, Removals(os.path.join(self.tmp, "nowhere"), clock=lambda: self.now, sleep=self.sleep)):
            service.folder = os.path.join(self.tmp, "nowhere")
            got = service(SHOW, self.files(SHOW))
            self.assertEqual((got["state"], self.slept, len(self.left())), ("waiting", 0, 4))
            self.assertIn("can't be asked", got["why"][0])

    def test_when_the_remover_is_away_the_job_is_taken_back(self):
        self.up = False
        got = self.ask()
        self.assertEqual((got["state"], got["removed"]), ("waiting", []))
        self.assertIn("remover", got["why"][0])
        self.assertEqual((os.listdir(self.jobs), len(self.left())), ([], 4))
        self.assertLess(self.slept, 900, "before the job is too old for the remover")
        self.up = True
        self.sleep(2)
        self.assertEqual(len(self.left()), 4, "it finds nothing to do when it is back")

    def test_one_that_was_begun_is_waited_for(self):
        self.up, sleep, begun = False, self.sleep, []

        def slow(s):
            sleep(s)
            if self.slept > 500 and not begun:          # it begins, deletes one file and dies
                begun.append(self.slept)
                self.dies(after=1)
            self.up = self.slept > 1500
        self.remove.sleep = slow
        got = self.ask()
        self.assertEqual((got["state"], len(got["removed"])), ("removed", 4))
        self.assertGreater(self.slept, 1500)

    def test_one_that_was_begun_and_never_ends_is_told(self):
        self.up, sleep = False, self.sleep

        def dead(s):
            sleep(s)
            for name in os.listdir(self.jobs):
                if name.count(".") == 1:
                    os.rename(os.path.join(self.jobs, name), os.path.join(self.jobs, name.replace(".json", ".taken.json")))
        self.remove.sleep = dead
        got = self.ask()
        self.assertEqual(got["state"], "waiting")
        self.assertIn("begun", got["why"][0])
        self.assertLessEqual(self.slept, 3700)
        self.assertEqual(os.listdir(self.jobs), [], "taken back, so nobody goes on with it later")

    def test_an_answer_that_comes_with_the_hour_counts(self):
        self.up, sleep = False, self.sleep

        def last_moment(s):
            sleep(s)
            name = next((n for n in os.listdir(self.jobs) if n.count(".") == 1), None)
            if name:
                os.rename(os.path.join(self.jobs, name), os.path.join(self.jobs, name.replace(".json", ".taken.json")))
        self.remove.sleep = last_moment
        take_back = self.remove._take_back

        def ended(path):
            if path.endswith(".taken.json"):
                os.unlink(path)
                with open(path.replace(".taken.", ".done."), "w") as f:
                    json.dump({"id": "x", "state": "removed", "removed": [], "why": []}, f)
            return take_back(path)
        self.remove._take_back = ended
        self.assertEqual(self.ask()["state"], "removed")

    def test_a_job_from_before_a_restart_is_taken_back(self):
        # Nobody waits for it any more, and nobody looked whether somebody is watching since.
        self.hand(self.job())
        self.hand(self.job(), "job-7.taken.json")
        self.hand(self.job(), "job-8.done.json")
        self.service()
        self.assertEqual(os.listdir(self.jobs), [])

    def test_two_titles_have_two_ids(self):
        self.assertEqual(self.ask()["state"], "removed")
        self.assertEqual(self.ask(FILM)["state"], "removed")

    def test_half_an_answer_is_none(self):
        self.up, n = False, []

        def half(s):
            self.slept += s
            id = next(x.split(".")[0] for x in os.listdir(self.jobs))
            n.append(id)
            with open(os.path.join(self.jobs, f"{id}.done.json"), "w") as f:
                f.write("{" if len(n) == 1 else json.dumps({"id": id, "state": "removed", "removed": [], "why": []}))
        self.remove.sleep = half
        self.assertEqual((self.ask()["state"], len(n)), ("removed", 2))

    def test_the_job_is_made_with_whole_numbers(self):
        self.up, seen = False, []

        def look(s):
            self.sleep(s)
            for name in os.listdir(self.jobs):
                with open(os.path.join(self.jobs, name)) as f:
                    seen.append(json.load(f))
        self.remove.sleep = look
        self.ask()
        self.assertEqual((seen[0]["made"], seen[0]["version"], set(seen[0]["files"][0])),
                         (self.now - self.slept, 1, {"path", "size", "mtime"}))


if __name__ == "__main__":
    unittest.main()
