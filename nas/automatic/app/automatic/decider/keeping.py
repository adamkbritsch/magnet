"""The owner's Keep and Stop Keeping. A kept title lies in their own folder; until its move there is done, a tag keeps it. Stop Keeping
puts a title into Visiting, the automated folder, and a tag holds it there for thirty days.

Both only ask the library move, which has its own checks and waits for a quiet moment. Neither deletes anything. What was asked last is
what happens: a move the other way that hasn't begun is taken back, and one that has is followed by the move that undoes it."""
import threading
import time
from datetime import timedelta

from .facts import NotKnown
from .service import Conflict
from .stays import DAY, KEEPING, MOVED, NO

WAITING, TICK_S = "decider.keep", 60
VISIT = timedelta(days=30)
MOVER_OFF = "moving titles to your own folder is switched off; it stays all the same"
QUEUED = {"library": "its move to your own folder is queued", "automated": "its move to the automated folder is queued"}
AFTER = "a move to the automated folder ends first; then it comes back to your own folder"


def _own(job):
    """Whether the title of this move lies in the owner's own folder now."""
    return job["at"] == job["src" if job["to"] == "automated" else "dest"]


class Keeping:
    def __init__(self, store, clock, fresh, week, mover, log):
        """clock: the owner's. fresh() -> (Facts, Around), or NotKnown. week() -> the week.Week, or None. mover: the LibraryMove, or None
        when it is off."""
        self.store, self.clock, self.fresh, self.week, self.mover, self.log = store, clock, fresh, week, mover, log
        self._lock = threading.RLock()

    def act(self, body):
        """{"folder", "keep": true | false}: a title's own folder says which one it is. Its name may come too and isn't looked at, for the one
        in the .nfo can differ from Plex's."""
        folder = body.get("folder") if isinstance(body, dict) else None
        if not (folder and isinstance(folder, str)) or type(body.get("keep")) is not bool:         # "" is a title in several folders
            raise ValueError("keep needs folder, and keep: true or false")
        guid, title, *lies = self._title(folder)
        with self._lock:
            job = self._job(folder)
            at, own = (job["at"], _own(job)) if job and job["at"] else lies
            waits = (self._keep if body["keep"] else self._stop)(guid, title, at, own, job if job and job["state"] in ("queued", "running") else None)
        self.store.event("decider", "", f"{title}: {'kept' if body['keep'] else 'no longer kept'}")
        return {"folder": folder, "title": title, "kept": body["keep"], "waits": waits}

    def view(self):
        """What is kept by its tag alone, and what its move waits for."""
        return {"waiting": [{k: row[k] for k in ("folder", "title", "waits")} for row in self._rows().values() if row.get("keep", True)]}

    def _title(self, folder):
        """(guid, name, its folder, whether that is the owner's own). While a move that was asked for here goes on, Plex can show the title in
        both folders, and just after it in the old one, as the page he presses it on can: either folder of the move will do."""
        job = self._job(folder)
        ends = {f for f in (folder, *((job["src"], job["dest"]) if job else ())) if f}
        for guid, row in self._rows().items():
            if job and job["at"] and row["folder"] in ends:
                return guid, row["title"], job["at"], _own(job)
        try:
            titles = {t.folder: t for t in self.fresh()[0].titles.values() if t.folder in ends}
        except NotKnown as e:
            raise Conflict(str(e)) from e
        if not titles:
            if self.mover and (said := self.mover.busy([folder])):
                raise Conflict(said)
            raise ValueError("no title of this library has that folder")
        t = titles.get(folder) or next(iter(titles.values()))
        return t.guid, t.title, t.folder, not t.pool

    # -- the two levers: each gives what the title still waits for, or "" ------------------
    def _keep(self, guid, title, at, own, going):
        if week := self.week():
            week.kept(guid)
        old = self._rows().get(guid)
        if own and not going and (self.mover or not old):   # with the mover off, one it has queued still waits there
            return self._home(guid, at)
        self.store.tag_put(guid, KEEPING, self.clock.now().date().isoformat(), "", "viewer")
        if not going and not (old and old["move"]):
            waits = self._move(guid, at, title)
        else:
            self._save(guid, row := {"tried": 0, "waits": MOVER_OFF, **(old or {}), "folder": at, "title": title, "keep": True,
                                     "move": going["id"] if going else old["move"]})
            waits = self._look(guid, row)
        self._over(guid, MOVED)
        return waits

    def _stop(self, guid, title, at, own, going):
        if going and going["to"] == "library" and self._took_back(going):
            going = None
        if not (going and going["to"] == "automated"):
            if self.mover and (said := self.mover.busy([at])):
                raise Conflict(said)
            going = None
        if own and not self.mover:
            raise Conflict("it can't be moved out of your own folder now")
        today, row = self.clock.now().date(), None
        self.store.tag_put(guid, MOVED, today.isoformat(), (today + VISIT).isoformat(), "viewer")
        self._lies(guid, at)
        if own or going:                                    # the tag and this row come first: a restart now ends both, or finds the move
            row = {"folder": at, "title": title, "keep": False, "move": going["id"] if going else 0, "tried": 0, "waits": ""}
        self._save(guid, row)
        if own and not going:
            job = self.mover.view(self.mover.enqueue(at, by="viewer", to="automated")["id"])
            if job["state"] == "refused":
                self._over(guid, MOVED)
                self._save(guid, None)
                raise Conflict(job["error"])
            self._save(guid, row := {**row, "move": job["id"]})
        self._over(guid, KEEPING, NO)
        return self._look(guid, row) if row else ""

    def _home(self, guid, folder):
        """It lies in the owner's own folder, and needs no tag."""
        self._over(guid, MOVED)
        self._lies(guid, folder)
        self._over(guid, KEEPING)
        self._save(guid, None)
        return ""

    def _over(self, guid, *reasons):
        for reason in reasons:
            self.store.tag_end(guid, reason, self.clock.clock())

    def _lies(self, guid, folder):
        """Where tag.py finds the .nfo that has the tag, or that has it still when it ended during the move."""
        for t in self.store.tags():
            if (t["guid"], t["reason"]) == (guid, MOVED):
                self.store.tag_seen(guid, MOVED, t["state"], [folder], t["until"] if t["ended"] else t["told"], 0)

    # -- the ways between the two folders --------------------------------------------------
    def _rows(self):
        return self.store.get(WAITING) or {}

    def _save(self, guid, row):
        self.store.update(WAITING, lambda rows: {**{g: r for g, r in (rows or {}).items() if g != guid}, **({guid: row} if row else {})})

    def _job(self, what):
        return self.mover.of(what) if self.mover else None

    def _took_back(self, job):
        """Only a move that was asked for here, or by the week's list, which has let go of it. Another's goes on."""
        return job["by"] in ("viewer", "decider") and self.mover.drop(job["id"])

    def _move(self, guid, folder, title):
        job = self.mover and self.mover.view(self.mover.enqueue(folder, by="viewer", to="library")["id"])
        waits = (job["error"] or job["note"] or QUEUED["library"]) if job else MOVER_OFF
        self._save(guid, {"folder": folder, "title": title, "keep": True, "waits": waits, "move": job["id"] if job else 0,
                          "tried": self.clock.clock() if job else 0})
        return waits

    def tick(self):
        """Every minute. Plex is asked only for a title whose move has to be tried again: once a day, or when the mover was switched on."""
        for guid in self._rows():
            try:
                with self._lock:
                    row = self._rows().get(guid)            # he may have pressed the other one meanwhile
                    held = {t["reason"] for t in self.store.tags() if t["guid"] == guid and not t["ended"]}
                    if row:
                        self._look(guid, row) if (KEEPING if row.get("keep", True) else MOVED) in held else self._save(guid, None)
            except NotKnown:
                pass                                        # the next minute
            except Exception as e:                          # one title must not keep the others; its words could hold a name
                self.log(f"decider: the move of a kept title failed ({type(e).__name__})")

    def _look(self, guid, row):
        """The next step to what was asked last, and what it waits for."""
        if not self.mover:
            return self._says(guid, row, MOVER_OFF)
        keep = row.get("keep", True)
        job = self._job(row["move"] or row["folder"]) if row["move"] or not keep else None
        going = job and job["state"] in ("queued", "running")
        if not keep:
            return self._visits(guid, row, job, going)
        if going and job["to"] == "automated":
            if not self._took_back(job):
                return self._says(guid, row, AFTER)
            job, going = self._job(job["id"]), False
        if going:
            return self._says(guid, row, job["note"] or QUEUED["library"])
        if job and (_own(job) or not job["at"] and (job["to"], job["state"]) == ("library", "moved")):
            return self._home(guid, job["dest"] if job["to"] == "library" else job["src"])
        if job and job["to"] == "automated" and job["at"]:  # it went there after all: back at once
            self._lies(guid, job["at"])
            return self._move(guid, job["at"], row["title"])
        if self.clock.clock() - row["tried"] < DAY:
            return self._says(guid, row, job and job["error"] or row["waits"])
        t = self.fresh()[0].titles.get(guid)
        if t and t.pool:
            return self._move(guid, t.folder, t.title)
        if t and t.folder:                                  # it lies in their own folder already
            return self._home(guid, t.folder)
        waits = "it lies in more than one folder" if t else "it isn't in Plex any more"
        self._save(guid, {**row, "tried": self.clock.clock(), "waits": waits})
        return waits

    def _visits(self, guid, row, job, going):
        """Its tag stays as long as it is on its way to Visiting, or there."""
        if going:
            return self._says(guid, row, job["note"] or QUEUED[job["to"]])
        if job and not job["at"]:                           # its volume can't be seen now
            return row["waits"]
        if _own(job) if job else not row["move"]:           # it never went
            self._over(guid, MOVED)
        elif job:
            self._lies(guid, job["at"])
        self._save(guid, None)
        return ""

    def _says(self, guid, row, waits):
        if waits != row["waits"]:
            self._save(guid, {**row, "waits": waits})
        return waits

    def run(self, nap=time.sleep):
        while True:
            self.tick()
            nap(TICK_S)
