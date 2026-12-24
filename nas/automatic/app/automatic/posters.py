"""The titles' pictures, from Plex through the service: Plex's token never leaves the NAS. A picture is kept on disk under a key that changes
with it, so the Mac may keep one for good. Plex's list is read in the background, and nobody waits for it."""
import contextlib
import http.client
import os
import re
import threading
import time
import urllib.parse

LOOK_S = 600
PAGE = 200                              # titles in one answer of Plex's: a whole library at once takes too much memory
WIDTHS = (160, 320, 640)                # what the screens need, small and large, at two pixels a point
_THUMB = re.compile(r"/library/metadata/(\d+)/thumb/(\d+)")
KINDS = ("movie", "show")
AT_ONCE = 2                             # pictures Plex scales at a time: a new screen asks for hundreds


class NoPicture(Exception):
    """Plex didn't give it now."""


def _both(one, other):
    """Two editions of a film as one: the first picture there is, the day the first of them came, and the plays of both."""
    (key, since, had), (key2, since2, more) = one, other
    return (key or key2, min(filter(None, (since, since2)), default=None),
            {**had, "times": had["times"] + more["times"], "last": max(filter(None, (had["last"], more["last"])), default=None)})


class Posters:
    def __init__(self, plex, folder, libraries, log=print):
        """plex: seasons.Plex. folder: where the pictures are kept. libraries: plays.Libraries, the only ones that are read."""
        self.plex, self.folder, self.libraries, self.log = plex, folder, libraries, log
        self._of = {}                   # {(kind, id, edition): (key, when Plex added it, what was played)}; edition None: all of them
        self._keys = {}                 # {key: Plex's path of the picture}
        self._silent, self._few = False, threading.BoundedSemaphore(AT_ONCE)
        self._scaling, self._turn = set(), threading.Condition()        # the pictures Plex is being asked for

    # -- which title has which -------------------------------------------------------------
    def look(self):
        """Reads Plex's lists of the libraries the owner named. Without an answer, what was known stays."""
        of, keys = {}, {}
        try:
            named = self.libraries.numbers()
            for section in self.plex.get("/library/sections").get("Directory") or []:
                if section.get("type") not in KINDS or section["key"] not in named:
                    continue
                for item in self._listed(section["key"]):
                    m = _THUMB.fullmatch(item.get("thumb") or "")
                    key = f"{m[1]}-{m[2]}" if m else ""
                    if key:
                        keys[key] = item["thumb"]
                    film = section["type"] == "movie"
                    played = {"times": item.get("viewCount", 0) if film else None, "seen": None if film else item.get("viewedLeafCount", 0),
                              "of": None if film else item.get("leafCount"), "last": item.get("lastViewedAt")}
                    for i in {item.get("guid"), *(g["id"] for g in item.get("Guid") or [])}:
                        got, both = (key, item.get("addedAt"), played), (section["type"], i, None)
                        of.setdefault((section["type"], i, item.get("editionTitle") or ""), got)
                        of[both] = _both(of[both], got) if film and both in of else of.get(both, got)
        except (OSError, http.client.HTTPException, ValueError, LookupError, AttributeError, TypeError) as e:
            if not self._silent:
                self.log(f"posters: Plex gave no list ({type(e).__name__}); the known ones stay")
            self._silent = True
            return
        self._of, self._keys, self._silent = of, keys, False
        self._tidy(keys)

    def _listed(self, section):
        """Every film or show of a section, never its episodes."""
        start = 0
        while True:
            page = self.plex.get(f"/library/sections/{section}/all?includeGuids=1&excludeFields=summary,tagline"
                                 f"&X-Plex-Container-Start={start}&X-Plex-Container-Size={PAGE}").get("Metadata") or []
            yield from page
            if len(page) < PAGE:
                return
            start += PAGE

    def _find(self, kind, ids, edition):
        """What Plex says of a title. It may not know an edition by its name, and of a folder with two it knows only those."""
        known = self._of
        return next((known[k] for e in (edition, "" if edition else None) for i in ids if (k := (kind, i, e)) in known), ("", None, None))

    def of(self, kind, ids, edition=""):
        """(its picture's key or "", when Plex added it or None)"""
        return self._find(kind, ids, edition)[:2]

    def played(self, kind, ids, edition=""):
        """How often a film was played, or how many of a show's episodes, and when last. None while Plex hasn't said."""
        return self._find(kind, ids, edition)[2]

    def run(self, wait=lambda: time.sleep(LOOK_S)):
        told = ""
        while True:
            try:
                self.look()
                told = ""
            except Exception as e:              # whatever it is, the next look may go well
                if told != (told := type(e).__name__):
                    self.log(f"posters: a look broke off, the next one is in {LOOK_S // 60} minutes: {told}")
            wait()

    # -- the pictures ----------------------------------------------------------------------
    def picture(self, key, width):
        """The JPEG, or None when no title has that key."""
        thumb = self._keys.get(key)
        if not thumb:
            return None
        width = next((w for w in WIDTHS if w >= width), WIDTHS[-1])
        path = os.path.join(self.folder, f"{key}-{width}.jpg")
        data = self._kept(path)
        if data is None:
            with self._alone(path), self._few:
                data = self._kept(path) or self._scaled(path, thumb, width)         # another may have asked for the same one
        return data

    @contextlib.contextmanager
    def _alone(self, path):
        """One at a time for each picture. Who waits here takes none of the few places at Plex."""
        with self._turn:
            self._turn.wait_for(lambda: path not in self._scaling)
            self._scaling.add(path)
        try:
            yield
        finally:
            with self._turn:
                self._scaling.discard(path)
                self._turn.notify_all()

    @staticmethod
    def _kept(path):
        try:
            with open(path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def _scaled(self, path, thumb, width):
        """From Plex, and then kept."""
        asks = urllib.parse.urlencode({"width": width, "height": width * 3 // 2, "minSize": 1, "upscale": 0, "format": "jpeg", "url": thumb})
        try:
            data = self.plex.fetch(f"/photo/:/transcode?{asks}")
        except (OSError, http.client.HTTPException) as e:
            raise NoPicture from e
        if not data.startswith(b"\xff\xd8"):
            raise NoPicture
        os.makedirs(self.folder, exist_ok=True)
        part = f"{path}.{threading.get_ident()}"
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, path)
        return data

    def _tidy(self, keys):
        """Takes away the pictures no title has any more."""
        try:
            for name in os.listdir(self.folder):
                if name.rsplit("-", 1)[0] not in keys:
                    os.remove(os.path.join(self.folder, name))
        except FileNotFoundError:
            pass
