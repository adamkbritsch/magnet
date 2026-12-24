"""The nightly copy of every .nfo in /data (made-up titles only)."""
import os
import shutil
import tarfile
import tempfile
import time
import unittest

from automatic.nfo.archive import KEEP, Archive
from automatic.nfo.paths import Paths
from automatic.store import Store

DAY = 86400
NIGHT = time.mktime((2026, 12, 22, 3, 30, 0, 0, 0, -1))         # 03:30 local time


class Nightly(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.paths = Paths({"/queue/Disk2": os.path.join(self.tmp, "Disk2")}, {}, None)
        self.folder = os.path.join(self.tmp, "nfo-archive")
        self.now, self.busy, self.logged = NIGHT, False, []
        self.archive = Archive(self.store, self.paths, lambda: self.busy, self.folder, self.logged.append,
                               clock=lambda: self.now)
        self.film = self.nfo("/queue/Disk2/Movies/Quiet Bay (2015)", "movie", b"<movie/>")
        self.show = self.nfo("/queue/Disk2/TV-Shows/Example Show", "show", b"<tvshow/>")

    def nfo(self, target, kind, data):
        path = f"{target}/{'movie' if kind == 'movie' else 'tvshow'}.nfo"
        host = self.paths.to_host(path)
        os.makedirs(os.path.dirname(host), exist_ok=True)
        with open(host, "wb") as f:
            f.write(data)
        self.store.nfo_index(target, kind, None, "", 1, 1)
        return path

    def names(self):
        return sorted(os.listdir(self.folder)) if os.path.isdir(self.folder) else []

    def test_one_a_night_with_every_nfo_at_its_own_path(self):
        self.archive.tick()
        self.now += 3600
        self.archive.tick()
        self.assertEqual(self.names(), ["nfo-2026-12-22.tar.gz"])
        with tarfile.open(os.path.join(self.folder, self.names()[0])) as t:
            self.assertEqual({m.name: t.extractfile(m).read() for m in t},
                             {self.film[1:]: b"<movie/>", self.show[1:]: b"<tvshow/>"})
        self.now = NIGHT + DAY
        self.archive.tick()
        self.assertEqual(self.names(), ["nfo-2026-12-22.tar.gz", "nfo-2026-12-23.tar.gz"])

    def test_the_nightly_copy_of_the_data_folder_can_read_it(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.archive.tick()
        path = os.path.join(self.folder, self.names()[0])
        self.assertEqual([oct(os.stat(p).st_mode & 0o777) for p in (self.folder, path)], ["0o755", "0o644"])

    def test_it_waits_for_the_night_and_for_a_stream_to_end(self):
        self.now = NIGHT - 3600
        self.archive.tick()
        self.assertEqual(self.names(), [])
        self.now, self.busy = NIGHT, True
        self.archive.tick()
        self.assertEqual(self.names(), [])
        self.now, self.busy = NIGHT + 6 * 3600, False
        self.archive.tick()
        self.assertEqual(len(self.names()), 1, "deferred, not skipped")

    def test_fourteen_are_kept(self):
        for n in range(KEEP + 3):
            self.now = NIGHT + n * DAY
            self.archive.tick()
        self.assertEqual((KEEP, len(self.names())), (14, 14))
        self.assertEqual(self.names()[0], "nfo-2026-12-25.tar.gz")

    def test_a_missing_drive_never_pushes_out_the_copies_that_still_have_its_files(self):
        self.archive.tick()
        shutil.rmtree(self.paths.to_host("/queue/Disk2/TV-Shows"))
        for n in range(1, KEEP + 3):
            self.now = NIGHT + n * DAY
            self.archive.tick()
        with tarfile.open(os.path.join(self.folder, self.names()[0])) as t:
            self.assertIn(self.show[1:], t.getnames())
        shutil.rmtree(self.paths.to_host("/queue/Disk2/Movies"))
        before = self.names()
        self.now += DAY
        self.archive.tick()
        self.assertEqual(self.names(), before, "nothing to copy makes no archive")

    def test_one_that_fails_half_way_leaves_nothing_behind(self):
        real, self.archive._read = self.archive._read, lambda p: 1 / 0
        with self.assertRaises(ZeroDivisionError):
            self.archive.tick()
        self.assertEqual(self.names(), [])
        self.archive._read = real
        self.archive.tick()
        self.assertEqual(len(self.names()), 1)


if __name__ == "__main__":
    unittest.main()
