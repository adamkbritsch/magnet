"""The permanent record of renames and moves in the library, and its copy for another app (made-up titles)."""
import os
import shutil
import tempfile
import threading
import unittest

from automatic.nfo.renames import RENAMES_FILE, record_rename

OLD, NEW = "/queue/Disk2/TV-Shows/Quiet Bay (2015) (2015)", "/queue/Disk2/TV-Shows/Quiet Bay (2015)"


class Record(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.record, self.copy = os.path.join(self.tmp, RENAMES_FILE), os.path.join(self.tmp, "shared", "renames.jsonl")

    def add(self, old=OLD, new=NEW, by="organizer", kind="folder", copy=None):
        record_rename(self.tmp, old, new, by, kind, copy=self.copy if copy is None else copy, clock=lambda: 1767323045)

    def text(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_the_line_is_pinned(self):
        self.add()
        self.assertEqual(self.text(self.record), '{"at": "2026-01-02T03:04:05Z", "old": "' + OLD + '", "new": "' + NEW
                         + '", "by": "organizer", "kind": "folder"}\n')

    def test_lines_are_only_added(self):
        self.add()
        first = self.text(self.record)
        self.add(NEW, OLD)
        self.assertTrue(self.text(self.record).startswith(first))
        self.assertEqual(self.text(self.record).count("\n"), 2)

    def test_the_same_change_recorded_again_after_a_restart_is_one_line(self):
        self.add()
        self.add()
        self.assertEqual(self.text(self.record).count("\n"), 1)
        self.add(NEW, OLD)
        self.add()
        self.assertEqual(self.text(self.record).count("\n"), 3, "made again later: a change of its own")

    def test_the_copy_is_the_record_byte_for_byte(self):
        self.add()
        self.add(NEW, OLD)
        self.assertEqual(self.text(self.copy), self.text(self.record))

    def test_a_copy_that_fell_behind_catches_up(self):
        self.add(copy="")
        self.assertFalse(os.path.exists(self.copy))
        self.add(copy=self.copy)
        self.assertEqual(self.text(self.copy), self.text(self.record))

    def test_a_copy_cut_in_the_middle_of_a_line_is_finished(self):
        self.add()
        with open(self.copy, "r+b") as f:
            f.truncate(20)
        self.add(NEW, OLD)
        self.assertEqual(self.text(self.copy), self.text(self.record))

    def test_a_copy_that_is_something_else_is_left_as_it_is(self):
        os.makedirs(os.path.dirname(self.copy))
        with open(self.copy, "w") as f:
            f.write("not the record")
        with self.assertRaises(OSError):
            self.add()
        self.assertEqual(self.text(self.copy), "not the record")
        self.assertEqual(self.text(self.record).count("\n"), 1, "the record itself has its line")

    def test_a_line_a_full_disk_cut_short_is_written_again_whole(self):
        self.add()
        whole = self.text(self.record)
        with open(self.record, "a") as f:
            f.write('{"at": "2026-01')
        self.add(NEW, OLD)
        self.assertTrue(self.text(self.record).startswith(whole + '{"at": "2026-01-02T03:04:05Z", "old": "' + NEW))
        self.assertEqual(self.text(self.record).count("\n"), 2)
        self.assertEqual(self.text(self.copy), self.text(self.record))

    def test_two_writers_at_once_lose_and_mix_up_nothing(self):
        failed = []

        def work(who):
            for i in range(60):
                try:
                    self.add(f"/{who}/{i}", f"/{who}/new {i}")
                except Exception as e:
                    failed.append(e)
        both = [threading.Thread(target=work, args=(w,)) for w in "ab"]
        for t in both:
            t.start()
        for t in both:
            t.join()
        self.assertEqual((failed, self.text(self.record).count("\n")), ([], 120))
        self.assertEqual(self.text(self.copy), self.text(self.record))

    def test_an_unknown_kind_or_writer_is_refused(self):
        for bad in ({"by": "someone"}, {"kind": "disk"}):
            with self.assertRaises(ValueError):
                self.add(**bad)
        self.assertFalse(os.path.exists(self.record))


if __name__ == "__main__":
    unittest.main()
