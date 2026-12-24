"""A made-up Movies library on a real temporary folder, with a Plex that scans it (FakePlex) and a Visionary, for
the organizer's tests."""
import json
import os
import shutil
import tempfile
import unittest

from automatic.nfo.organize_plan import Planner
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.plexinfo import PlexLibrary
from automatic.nfo.visionary import Visionary
from automatic.store import Store
from test_library_move import LONG_AGO, FakePlex, free

Q = "/queue/Disk2"
ROOT, AUTO = f"{Q}/Movies", f"{Q}/movies-automated"
BAY, HOOK, SIGNAL, FERRY = "Quiet Bay (2015)", "Sky-Hook (2011)", "Orchard Signal (1998)", "Glass Ferry (2003)"
MASTER = "Quiet Bay (2015) HDR10 DV upscaled.mkv"
ONE_TRACK = b"# VobSub index file, v7\nid: en, index: 0\ntimestamp: 00:00:01:000, filepos: 000000000\n"
TWO_TRACKS = ONE_TRACK + b"id: fr, index: 1\ntimestamp: 00:00:01:000, filepos: 000000800\n"


class FilmPlex(FakePlex):
    """FakePlex with each film's year. A film with more files is one item with versions."""

    def film(self, rk, title, year, *files, **more):
        return self.add(rk, "movie", title, [f"/media/{f}" for f in files], year=year, **more)

    def _meta(self, it, extras=False):
        return {**super()._meta(it, extras), "year": it.get("year")}


class OrganizeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.disk = d = os.path.join(self.tmp, "Disk2")
        for n in ("Movies", "movies-automated", "TV-Shows"):
            os.makedirs(os.path.join(d, n))
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.paths = Paths({Q: d}, {f"{d}/Movies": "/media/Movies", f"{d}/movies-automated": "/media/movies-automated"})
        self.roots = lambda: Roots([ROOT, AUTO], [f"{Q}/TV-Shows"])
        self.plex = FilmPlex(self.paths)
        self.plex.get = self._sections(self.plex.get)
        self.now, self.page = 1_800_000_000.0, free()
        key = os.path.join(self.tmp, "visionary-look")
        with open(key, "w") as f:
            f.write("k\n")
        self.visionary = Visionary(self.store, "http://mac:1", key, fetch=self._state, clock=lambda: self.now,
                                   log=lambda m: None, follows=True)
        self.visionary.refresh()
        self.planner = self.make_planner()

    def make_planner(self, **kw):
        return Planner(self.paths, PlexLibrary(self.plex, self.paths, clock=lambda: self.now), self.visionary,
                       clock=lambda: self.now, **kw)

    def _state(self, address, headers):
        if self.page is None:
            raise OSError("no route")
        return json.dumps(self.page).encode()

    def _sections(self, get):
        def ask(path):
            if path == "/library/sections":
                self.plex.calls.append(("get", path))
                return {"Directory": [{"key": "2", "type": "movie", "Location": [
                    {"path": "/media/Movies"}, {"path": "/media/movies-automated"}]}]}
            return get(path)
        return ask

    def put(self, rel, data=b"x" * 10, at=LONG_AGO):
        """A file under the volume; without a slash, loose in Movies."""
        p = os.path.join(self.disk, rel if "/" in rel else f"Movies/{rel}")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        os.utime(p, (at, at))
        return p

    def loose(self, rk, folder_name, file=None, **more):
        """A loose film in Movies, known to Plex."""
        title, year = folder_name[:-7], int(folder_name[-5:-1])
        file = file or f"{folder_name}.mkv"
        self.put(file)
        return self.plex.film(rk, title, year, f"Movies/{file}", **more)

    def tree(self, rel="Movies"):
        top = os.path.join(self.disk, rel)
        return sorted(os.path.relpath(os.path.join(d, n), top) for d, _, names in os.walk(top) for n in names)

    def folders(self, rel="Movies"):
        top = os.path.join(self.disk, rel)
        return sorted(os.path.relpath(os.path.join(d, n), top) for d, dirs, _ in os.walk(top) for n in dirs)
