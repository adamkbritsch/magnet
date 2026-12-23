"""What Visionary, the upscaler on the owner's Mac, has a hand in: the one check for everything that renames or
moves an existing library file or folder it did not ask for.

Its state page is read once a run and the answer is kept here, because the Mac is a laptop: while it is away, the
last answer stands (six hours long where it would hold every folder), and a file that changed in the last hours may
still be on its way from it. Visionary follows renames through their record (renames.py), so a folder it keeps
records under is free to go once nothing is being uploaded into it."""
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
    return unicodedata.normalize("NFC", s)      # a Mac can write an accent as two characters


def _spellings(name):
    """A real name, and the ways the page can spell it: some of its names come from the NAS's FTP server, which
    sends them in another encoding."""
    return {_name(s) for n in (name, _name(name))
            for s in (n, *(n.encode(e, "replace").decode("latin-1") for e in ("gb18030", "utf-8")))}


def read_state(page):
    """What the checks need of the state page: the files Visionary has in work, the shows it uploads into, the
    folders it keeps records under and whether it can follow a rename. Raises when a part is missing or has
    another shape, so that a later Visionary can't read as idle."""
    work, selected, dv = page["orchestrator"], page["movies"]["selected"]["items"], page["dv_convert"]["queue"]
    lanes = [work.get("finishing") or {}, work.get("finishing2") or {}]
    sending = [lane for lane in lanes if lane.get("stage") == "upload"]
    files = [i["name"] for i in selected] + [i["name"] for i in dv if i.get("state") != "done"]
    files += [lane["source"] for lane in sending if lane.get("source")]
    return {"files": sorted({_name(n) for n in files}),
            "shows": sorted({_name(lane["series"]) for lane in sending if lane.get("series")}),
            "unnamed": any(not lane.get("series") and not lane.get("movie") for lane in sending),
            "folders": sorted({_name(p) for p in page["keyed_folders"]}), "revising": bool(work.get("revising")),
            "stuck": str(page["renames"].get("error") or "")}


class Visionary:
    def __init__(self, store, url="", key_file="", follows=False, fetch=_fetch, clock=time.time, log=print):
        """url: its address, or several with commas (a laptop has one by cable and one by Wi-Fi); "" for none.
        key_file: where Visionary writes the key to its page. follows: the rename record has a copy that it reads."""
        self.store, self.follows, self.fetch, self.clock, self.log = store, follows, fetch, clock, log
        self.urls = [u.strip().rstrip("/") for u in url.split(",") if u.strip()]
        self.key_file = key_file
        self.answered, self._told = False, False

    def _key(self):
        """Read at every check, so a new key needs no restart. "" for none, or for what can't be one."""
        try:
            with open(self.key_file) as f:
                key = f.read().strip()
        except (OSError, ValueError):
            return ""
        return key if key.isascii() and key.isprintable() and " " not in key else ""

    def refresh(self) -> bool:
        """Reads the page. False, and the saved answer stands, when it doesn't answer or can't be understood."""
        self.answered, key = False, self._key()
        if self.urls and not key and not self._told:
            self.log("Visionary was not asked: there is no key to its page")
        for url in self.urls if key else ():
            try:
                state = read_state(json.loads(self.fetch(f"{url}/api/state", {"Authorization": f"Bearer {key}"})))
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

    def busy(self, folder, files) -> str:
        """Why the folder stays as it is for now, or "". files: {name: when it changed}."""
        saved = self._saved()
        # What would hold every folder counts only while it is news: a Mac can leave in that state for weeks.
        fresh = self.clock() - (saved.get("at") or 0) < RECENT_S
        if (saved.get("unnamed") and fresh) or _spellings(os.path.basename(folder.rstrip("/"))) & set(saved.get("shows") or ()):
            return "Visionary is uploading an episode"
        work = set(saved.get("files") or ())
        for name, changed in files.items():
            if _spellings(name) & work:
                return f"Visionary has {name} in work"
            if saved.get("revising") and is_visionary_master(name):
                return "Visionary is revising a master's sound"
            if not self.answered and abs(self.clock() - changed) < RECENT_S:
                return f"{name} changed in the last {RECENT_S // 3600} hours"
        if self.keyed(folder):
            if not self.follows:
                return "Visionary keeps records under this name and can't follow it: RENAMES_COPY is not set"
            if saved.get("stuck") and fresh:
                return f"Visionary can't follow a rename now: {saved['stuck']}"
        return ""
