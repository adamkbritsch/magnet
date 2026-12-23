"""The remover, on made-up folders in a made-up trash: it deletes exactly what one job names, and looks again by itself."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "remover"))
import remover as rm                                                                    # noqa: E402

DAY = 86400
AT = 1_807_000_000                                      # 2027-04-06, 01:46 UTC
SHOW = "/queue/Disk2/magnet-trash/Quiet Harbor (2019)"
FILM = "/queue/Disk3/magnet-trash/Quiet Bay (2015)"
OWN = "/queue/Disk2/TV Shows/Kept Show (2001)"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for d in ("queue", "jobs", "state"):
            os.mkdir(os.path.join(self.tmp, d))
        self.now, self.said, self.n = AT, [], 0
        self.start()
        self.put(f"{SHOW}/tvshow.nfo", "<tvshow/>")
        for e in (1, 2):
            self.put(f"{SHOW}/Season 01/Quiet Harbor - S01E0{e}.mkv", "x" * (10 + e))
        self.put(f"{SHOW}/Season 01/Quiet Harbor - S01E01.srt", "sub")
        self.put(f"{FILM}/movie.nfo", "<movie/>")
        self.put(f"{FILM}/Quiet Bay (2015).mkv", "film")
        self.own = self.put(f"{OWN}/Kept Show - S01E01.mkv")

    def start(self):
        """A remover as it comes up: only what is on disk is known."""
        self.remover = rm.Remover(*(os.path.join(self.tmp, d) for d in ("jobs", "state", "queue")),
                                  clock=lambda: self.now, log=self.said.append)

    def disk(self, path):
        return self.tmp + path

    def put(self, path, text="x"):
        os.makedirs(os.path.dirname(self.disk(path)), exist_ok=True)
        with open(self.disk(path), "w") as f:
            f.write(text)
        return path

    def files(self, folder):
        out = []
        for d, _, names in os.walk(self.disk(folder)):
            for path in (os.path.join(d, n) for n in names):
                st = os.lstat(path)
                out.append({"path": path[len(self.tmp):], "size": st.st_size, "mtime": st.st_mtime_ns})
        return sorted(out, key=lambda f: f["path"])

    def job(self, folder=SHOW, **changes):
        self.n += 1
        return {"version": 1, "id": f"job-{self.n}", "folder": folder, "files": self.files(folder), "made": self.now,
                **changes}

    def hand(self, job, name=None):
        with open(os.path.join(self.tmp, "jobs", name or f"{job['id']}.json"), "w") as f:
            json.dump(job, f)

    def answer(self, id):
        try:
            with open(os.path.join(self.tmp, "jobs", f"{id}.done.json")) as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def run_job(self, job):
        self.hand(job)
        self.remover.tick()
        return self.answer(job["id"])

    def left(self, folder=SHOW):
        return sorted(os.path.relpath(os.path.join(d, f), self.disk(folder))
                      for d, _, fs in os.walk(self.disk(folder)) for f in fs)

    def dies(self, after):
        """The remover is killed once it has deleted `after` files, and comes up again."""
        unlink, n = os.unlink, [0]

        def last(name, *a, **k):
            if n[0] == after:
                raise KeyboardInterrupt
            n[0] += "dir_fd" in k
            return unlink(name, *a, **k)
        with mock.patch.object(rm.os, "unlink", last), self.assertRaises(KeyboardInterrupt):
            self.remover.tick()
        self.start()

    def refused(self, job, *words, folder=None):
        """Refused, with these words among the reasons, and every file still there."""
        folder = folder or SHOW
        before = self.left(folder)
        got = self.run_job(job)
        self.assertEqual((got["state"], got["removed"]), ("refused", []), got)
        for w in words:
            self.assertIn(w, "; ".join(got["why"]))
        self.assertEqual(self.left(folder), before)
        return got


class Deletes(Base):
    def test_everything_goes_the_nfo_and_the_folder_too(self):
        self.put(f"{SHOW}/.plexmatch")
        job = self.job()
        self.assertEqual(self.run_job(job), {"id": job["id"], "state": "removed", "why": [],
                                             "removed": [f["path"] for f in job["files"]]})
        self.assertEqual(len(job["files"]), 5)
        self.assertFalse(os.path.exists(self.disk(SHOW)))
        self.assertTrue(os.path.isdir(self.disk(os.path.dirname(SHOW))), "the trash folder itself stays")
        self.assertEqual(self.left(FILM), ["Quiet Bay (2015).mkv", "movie.nfo"])
        self.assertEqual(os.listdir(os.path.join(self.tmp, "jobs")), [f"{job['id']}.done.json"])

    def test_what_the_nas_and_a_mac_leave_behind_is_not_in_the_way(self):
        job = self.job()
        self.put(f"{SHOW}/.DS_Store")
        self.put(f"{SHOW}/Season 01/@eaDir/deep/thumb.jpg")
        self.assertEqual(self.run_job(job)["state"], "removed")
        self.assertFalse(os.path.exists(self.disk(SHOW)))

    def test_what_is_hidden_has_to_be_on_the_list(self):
        job = self.job()
        self.put(f"{SHOW}/.plexmatch")
        self.refused(job, ".plexmatch", "not on the list")

    def test_what_comes_while_it_works_stays(self):
        job, look = self.job(), self.remover.look

        def then_more(*a):
            why = look(*a)
            self.put(f"{SHOW}/Extras/new.mkv")
            return why
        with mock.patch.object(self.remover, "look", then_more):
            got = self.run_job(job)
        self.assertEqual((got["state"], len(got["removed"]), self.left()), ("part", 4, ["Extras/new.mkv"]))
        self.assertIn("folder", got["why"][0])

    def test_another_size_or_date_refuses_all_of_it(self):
        for key in ("size", "mtime"):
            job = self.job()
            job["files"][1][key] += 1
            self.refused(job, "Quiet Harbor - S01E01.srt", "changed")

    def test_an_unexpected_file_in_the_folder_refuses(self):
        job = self.job()
        self.put(f"{SHOW}/Season 02/Quiet Harbor - S02E01.mkv")
        self.refused(job, "Season 02/Quiet Harbor - S02E01.mkv", "not on the list")

    def test_a_file_that_is_not_there_refuses(self):
        job = self.job()
        os.remove(self.disk(job["files"][0]["path"]))
        self.refused(job, "is not there")

    def test_a_file_that_cannot_be_deleted_is_told(self):
        job, unlink = self.job(), os.unlink

        def stuck(name, *a, **k):
            if str(name).endswith("E02.mkv"):
                raise PermissionError(13, "Permission denied")
            return unlink(name, *a, **k)
        with mock.patch.object(rm.os, "unlink", stuck):
            got = self.run_job(job)
        self.assertEqual((got["state"], len(got["removed"])), ("part", 2))
        self.assertIn("Permission denied", got["why"][0])
        self.assertEqual(self.left(), ["Season 01/Quiet Harbor - S01E02.mkv", "tvshow.nfo"])

    def test_a_file_that_changes_after_the_look_stays(self):
        job, last = self.job(), f"{SHOW}/Season 01/Quiet Harbor - S01E02.mkv"
        look = self.remover.look

        def then_changes(*a):
            why = look(*a)
            self.put(last, "a new copy")
            return why
        with mock.patch.object(self.remover, "look", then_changes):
            got = self.run_job(job)
        self.assertEqual(got["state"], "part")
        self.assertIn(last, got["why"][0])
        self.assertTrue(os.path.exists(self.disk(last)))


class Paths(Base):
    def test_a_link_is_not_followed(self):
        job, inside = self.job(), f"{SHOW}/Season 01/linked.mkv"
        os.symlink(self.disk(self.own), self.disk(inside))
        self.refused({**job, "id": "a"}, "linked.mkv")
        st = os.stat(self.disk(self.own))
        self.refused({**job, "id": "b", "files": [*job["files"], {"path": inside, "size": st.st_size,
                                                                  "mtime": st.st_mtime_ns}]}, "linked.mkv")
        os.remove(self.disk(inside))
        os.symlink(self.disk(OWN), self.disk(f"{SHOW}/Season 02"))
        self.refused({**job, "id": "c"}, "Season 02")
        self.assertTrue(os.path.exists(self.disk(self.own)))

    def test_a_link_in_what_the_nas_left_never_leads_out(self):
        job = self.job()
        os.makedirs(self.disk(f"{SHOW}/@eaDir"))
        os.symlink(self.disk(OWN), self.disk(f"{SHOW}/@eaDir/linked"))
        self.assertEqual(self.run_job(job)["state"], "removed")
        self.assertTrue(os.path.exists(self.disk(self.own)))

    def test_a_folder_that_is_a_link_is_refused(self):
        folder = "/queue/Disk2/magnet-trash/Kept Show (2001)"
        os.symlink(self.disk(OWN), self.disk(folder))
        files = [{**f, "path": f["path"].replace(OWN, folder)} for f in self.files(OWN)]
        self.refused(self.job(folder, files=files), folder, folder=OWN)

    def test_only_a_title_in_a_trash_folder_is_known(self):
        trash = os.path.dirname(SHOW)
        for folder in (OWN, "/queue/Disk2/tv-automated/Quiet Harbor (2019)", f"{trash}/../TV Shows/Kept Show (2001)", trash,
                       f"{OWN}/", f"{trash}//Kept Show (2001)", SHOW.replace("/queue/", "/data/"), f"{SHOW}/Season 01",
                       SHOW[1:], f"{trash}/.", f"/queue{SHOW}"):
            with self.subTest(folder):
                files = [{**f, "path": f["path"].replace(OWN, folder)} for f in self.files(OWN)]
                self.refused(self.job(folder, files=files), "is not a title's folder in the trash", folder=OWN)

    def test_a_path_outside_its_folder_is_refused(self):
        for path in (self.own, f"{SHOW}/../../TV Shows/Kept Show (2001)/Kept Show - S01E01.mkv",
                     f"{SHOW}/Season 01//Quiet Harbor - S01E01.mkv", SHOW, ""):
            with self.subTest(path):
                job = self.job()
                self.refused({**job, "files": [*job["files"], {"path": path, "size": 1, "mtime": 1}]}, "in this folder")

    def test_a_folder_it_cannot_read_is_refused(self):
        job, inside = self.job(), self.disk(f"{SHOW}/Season 01")
        os.chmod(inside, 0)
        self.addCleanup(os.chmod, inside, 0o755)
        got = self.run_job(job)
        self.assertEqual((got["state"], got["removed"]), ("refused", []))
        self.assertIn("Permission denied", got["why"][0])

    def test_a_title_may_begin_with_dots(self):
        folder = "/queue/Disk2/magnet-trash/...and the Sea (1979)"
        self.put(f"{folder}/and the Sea (1979).mkv")
        self.assertEqual(self.run_job(self.job(folder))["state"], "removed")

    def test_a_file_listed_twice_is_refused(self):
        job = self.job()
        self.refused({**job, "files": [*job["files"], job["files"][0]]}, "twice")


class Jobs(Base):
    def test_a_record_it_cannot_read_stops_everything(self):
        with open(os.path.join(self.tmp, "state", "state.json"), "w") as f:
            f.write("{")
        self.start()
        self.refused(self.job(), "own record")
        with open(os.path.join(self.tmp, "state", "state.json")) as f:
            self.assertEqual(f.read(), "{", "it is left for somebody to look at")

    def test_a_job_older_than_a_day_is_refused(self):
        self.refused(self.job(made=self.now - DAY - 1), "old")

    def test_one_that_waited_is_refused(self):
        # That nobody is watching was looked up right before it was made.
        self.refused(self.job(made=self.now - rm.FRESH_S - 1), "old")
        self.refused(self.job(made=self.now + 3600), "future")

    def killed(self, job, after):
        self.hand(job)
        self.dies(after)

    def test_a_job_is_done_once(self):
        job = self.job()
        self.killed(job, 1)
        self.assertEqual(len(self.left()), 3)
        self.now += 3600
        self.remover.tick()
        got = self.answer(job["id"])
        self.assertEqual((got["state"], len(got["removed"])), ("removed", 4))
        for f in job["files"]:                          # the same files again, as they were
            self.put(f["path"], "x" * f["size"])
            os.utime(self.disk(f["path"]), ns=(f["mtime"], f["mtime"]))
        os.remove(os.path.join(self.tmp, "jobs", f"{job['id']}.done.json"))
        self.assertEqual(self.run_job(job), got, "the same answer")
        self.assertEqual(len(self.left()), 4)

    def test_what_changed_while_it_was_down_stays(self):
        job = self.job()
        self.killed(job, 1)
        self.put(f"{SHOW}/Season 01/Quiet Harbor - S01E02.mkv", "a new copy")
        self.remover.tick()
        got = self.answer(job["id"])
        self.assertEqual((got["state"], len(got["removed"])), ("part", 1))
        self.assertEqual(len(self.left()), 3)

    def test_one_that_was_begun_is_not_finished_days_later(self):
        job = self.job()
        self.killed(job, 1)
        self.now += DAY + 1
        self.remover.tick()
        self.assertEqual(self.answer(job["id"])["state"], "part")
        self.assertEqual(len(self.left()), 3)

    def test_killed_at_the_very_end_it_still_answers(self):
        for folder, last in ((SHOW, "_save"), (FILM, "_answer")):       # its record, or the answer itself
            with self.subTest(last):
                job, real, calls = self.job(folder), getattr(self.remover, last), []

                def dies(*a):
                    calls.append(a)
                    if last == "_answer" or len(calls) == 2:
                        raise KeyboardInterrupt
                    return real(*a)
                self.hand(job)
                with mock.patch.object(self.remover, last, dies), self.assertRaises(KeyboardInterrupt):
                    self.remover.tick()
                self.start()
                self.remover.tick()
                got = self.answer(job["id"])
                self.assertEqual((got["state"], got["removed"]), ("removed", [f["path"] for f in job["files"]]))

    def test_a_folder_that_became_a_link_while_it_was_down(self):
        job = self.job()
        self.killed(job, 1)
        season, away = self.disk(f"{SHOW}/Season 01"), os.path.join(self.tmp, "away")
        shutil.move(season, away)
        os.symlink(away, season)
        self.remover.tick()
        self.assertEqual(self.answer(job["id"])["state"], "part", "one file went before")
        self.assertEqual(len(os.listdir(away)), 2)

    def test_another_job_under_a_used_id_is_refused(self):
        job = self.job()
        self.run_job(job)
        self.refused({**self.job(FILM), "id": job["id"]}, "id", folder=FILM)

    def test_half_a_job_file_is_left_alone(self):
        for name, text in (("job-9.json", '{"version": 1, "id": "job'), ("job-8.json.tmp", json.dumps(self.job())),
                           ("notes.txt", "x")):
            with open(os.path.join(self.tmp, "jobs", name), "w") as f:
                f.write(text)
        before = sorted(os.listdir(os.path.join(self.tmp, "jobs")))
        self.remover.tick()
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "jobs"))), before)
        self.assertEqual(len(self.left()), 4)

    def test_a_job_that_says_too_little_or_too_much_is_refused(self):
        good = self.job()
        for n, change in enumerate(({"version": 2}, {"id": "other"}, {"files": "all"}, {"files": [{"path": good["files"][0]["path"]}]},
                                    {"made": "now"}, {"folder": None}, {"all": True})):
            with self.subTest(change):
                self.hand({**good, "id": f"n{n}", **change}, f"n{n}.json")
                self.remover.tick()
                self.assertEqual(self.answer(f"n{n}")["state"], "refused")
        self.assertEqual(len(self.left()), 4)

    def test_one_that_was_taken_back_is_not_done(self):
        job, rename = self.job(), os.rename

        def too_late(src, dst, **k):
            os.remove(src)                              # the service was quicker
            return rename(src, dst, **k)
        self.hand(job)
        with mock.patch.object(rm.os, "rename", too_late):
            self.remover.tick()
        self.assertEqual((len(self.left()), os.listdir(os.path.join(self.tmp, "jobs")), self.said), (4, [], []))

    def test_one_that_is_taken_back_while_it_works_stops(self):
        job, unlink = self.job(), os.unlink

        def once(name, *a, **k):
            unlink(name, *a, **k)
            if "dir_fd" in k and (at := os.path.join(self.tmp, "jobs", f"{job['id']}.taken.json")) and os.path.exists(at):
                unlink(at)
        self.hand(job)
        with mock.patch.object(rm.os, "unlink", once):
            self.remover.tick()
        self.assertEqual(len(self.left()), 3, "one file, and no more")
        self.assertEqual(sum("Error" in s for s in self.said), 0)

    def test_what_only_has_the_name_of_junk_is_not_junk(self):
        for path in ("._extras/Making It.mkv", ".DS_Store/a.mkv", "Season 01/@eaDir"):
            with self.subTest(path):
                job = self.job()
                self.put(f"{SHOW}/{path}")
                self.refused(job, "not on the list")
                self.assertTrue(os.path.exists(self.disk(f"{SHOW}/{path}")))
                os.remove(self.disk(f"{SHOW}/{path}"))
                if "/" in path and not path.startswith("Season"):
                    os.rmdir(os.path.dirname(self.disk(f"{SHOW}/{path}")))
        for name in ("@eaDir", "._link", ".DS_Store"):
            job, link = self.job(), self.disk(f"{SHOW}/{name}")
            os.symlink(self.disk(OWN), link)
            self.refused(job, name)
            self.assertTrue(os.path.islink(link))
            os.remove(link)

    def test_a_folder_with_nothing_left_in_it_goes(self):
        for f in self.files(SHOW):
            os.remove(self.disk(f["path"]))
        self.assertEqual(self.run_job(self.job(files=[]))["state"], "removed")
        self.assertFalse(os.path.exists(self.disk(SHOW)))
        self.refused(self.job(FILM, files=[]), "not on the list", folder=FILM)

    def test_without_any_trash_folder_it_waits(self):
        made, sleeps = rm.Remover, []

        def sleep(s):
            sleeps.append(s)
            if len(sleeps) == 3:
                raise KeyboardInterrupt
        nowhere = [os.path.join(self.tmp, d) for d in ("jobs", "state", "nowhere")]
        with mock.patch.object(rm, "Remover", lambda log: made(*nowhere, log=self.said.append)), \
                mock.patch.object(rm.time, "sleep", sleep), self.assertRaises(KeyboardInterrupt):
            rm.main()
        self.assertEqual(self.said, ["the remover is up: no folders"])

    def test_a_job_that_fails_does_not_stop_the_next(self):
        bad, good = self.job(), self.job(FILM)
        look = self.remover.look
        self.hand(bad)
        self.hand(good)
        with mock.patch.object(self.remover, "look", lambda job, *a: 1 / 0 if job["id"] == bad["id"] else look(job, *a)):
            self.remover.tick()
            self.remover.tick()
        self.assertEqual(self.answer(good["id"])["state"], "removed")
        self.assertEqual((len(self.left()), self.answer(bad["id"])), (4, None))
        self.assertEqual(sum("ZeroDivisionError" in s for s in self.said), 1, "said once")

    def test_old_answers_and_records_are_cleared_away(self):
        self.run_job(self.job())
        self.now += 9 * DAY
        self.remover.tick()
        self.assertEqual(os.listdir(os.path.join(self.tmp, "jobs")), [])
        self.run_job(self.job(FILM))
        with open(os.path.join(self.tmp, "state", "state.json")) as f:
            self.assertEqual(len(json.load(f)["jobs"]), 1)


if __name__ == "__main__":
    unittest.main()
