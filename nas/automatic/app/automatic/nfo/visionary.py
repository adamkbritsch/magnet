"""What Visionary, the upscaler on the owner's Mac, has a hand in: the one check for everything that renames or
moves an existing library file or folder it did not ask for.

Its state page is read once a run and the answer is kept here, because the Mac is a laptop: while it is away, the
last answer stands. Visionary uploads a finished file under its real name, so a file that changed in the last
hours may still be on its way, whatever the page says."""
import json
import os
import time
import unicodedata
import urllib.request

from .release import is_visionary_master

STATE_KEY = "visionary.state"
RECENT_S = 6 * 3600
TIMEOUT_S = 5


def _fetch(address, headers):
    with urllib.request.urlopen(urllib.request.Request(address, headers=headers), timeout=TIMEOUT_S) as r:
        return r.read()


def _name(s):
    return unicodedata.normalize("NFC", s.rstrip("/"))      # a Mac can write an accent as two characters


def read_state(page):
    """What the checks need of the state page: the files, shows and folders Visionary has in work or keeps records
    under. Raises when a part is missing or has another shape, so that a later Visionary can't read as idle."""
    work, selected, dv = page["orchestrator"], page["movies"]["selected"]["items"], page["dv_convert"]["queue"]
    lanes = [work.get("finishing") or {}, work.get("finishing2") or {}]
    current, series = work.get("current") or {}, page.get("series") or {}
    files = [i["name"] for i in selected] + [i["name"] for i in dv if i.get("state") != "done"]
    files += [current.get("source_name")] + [lane.get("source") for lane in lanes]
    shows = [current.get("series"), series.get("selected"), *(series.get("active") or [])]
    shows += [i.get("series") for i in page.get("up_next") or []]
    return {"files": sorted({_name(n) for n in files if n}), "shows": sorted({_name(n) for n in shows if n}),
            "folders": sorted({_name(p) for p in page["keyed_folders"]}), "revising": bool(work.get("revising")),
            "uploading": any(lane.get("stage") == "upload" for lane in lanes)}


class Visionary:
    def __init__(self, store, url="", token="", fetch=_fetch, clock=time.time, log=print):
        """url: its address, or several with commas (a laptop has one by cable and one by Wi-Fi); "" for none."""
        self.store, self.fetch, self.clock, self.log = store, fetch, clock, log
        self.urls = [u.strip().rstrip("/") for u in url.split(",") if u.strip()]
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.answered, self._told = False, False

    def refresh(self) -> bool:
        """Reads the page. False, and the saved answer stands, when it doesn't answer or can't be understood."""
        self.answered = False
        for url in self.urls:
            try:
                state = read_state(json.loads(self.fetch(f"{url}/api/state", self.headers)))
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                if not self._told:
                    self.log(f"Visionary did not answer: {type(e).__name__}: {e}")
                continue
            self.store.put(STATE_KEY, {**state, "at": self.clock()})
            self.answered = True
            break
        self._told = not self.answered
        return self.answered

    def _saved(self):
        return (self.store.get(STATE_KEY) if self.urls else None) or {}

    def status(self):
        return {"on": bool(self.urls), "answered": self.answered, "saved_at": self._saved().get("at")}

    def keyed(self, folder) -> bool:
        """Does it keep records under this folder's name, or under one around or inside it?"""
        path = _name(folder)
        return any(path == k or path.startswith(k + "/") or k.startswith(path + "/")
                   for k in self._saved().get("folders") or [])

    def uploading(self) -> bool:
        return bool(self._saved().get("uploading"))

    def busy(self, folder, files) -> str:
        """Why the folder stays as it is for now, or "". files: {name: when it changed}."""
        saved = self._saved()
        if os.path.basename(_name(folder)) in (saved.get("shows") or ()):
            return "Visionary has the show in work"
        for name, changed in files.items():
            if _name(name) in (saved.get("files") or ()):
                return f"Visionary has {name} in work"
            if saved.get("revising") and is_visionary_master(name):
                return "Visionary is revising a master's sound"
            if abs(self.clock() - changed) < RECENT_S:
                return f"{name} changed in the last {RECENT_S // 3600} hours"
        return ""
