"""The owner's Keep and Stop Keeping. A kept title lies in their own folder; until its move there is done, a tag keeps it. Stop Keeping
puts a title into Visiting, the automated folder, and a tag holds it there for thirty days.

Both only ask the library move, which has its own checks and waits for a quiet moment. Neither deletes anything. What was asked last is
what happens: a move the other way that hasn't begun is taken back, and one that has, or that somebody else asked for too, is followed by
the move that undoes it.

What the owner asked for is written down first, as "new", and stays so until its tags are as it says: a restart in between is made good by the
next tick()."""
import threading
import time
from datetime import timedelta

from ..library_move import UNFINISHED
from .facts import NotKnown
from .service import Conflict
from .stays import DAY, KEEPING, MOVED, NO

WAITING, TICK_S = "decider.keep", 60
VISIT = timedelta(days=30)
OURS = ("viewer", "decider")        # who asks the mover for the owner: these levers, and the week's list, which has let go of it by then
TWO = "Plex lists two titles in that folder: ask again once it lists one"
MOVER_OFF = "moving titles to your own folder is switched off; it stays all the same"
QUEUED = {"library": "its move to your own folder is queued", "automated": "its move to the automated folder is queued"}
FIRST = {"automated": "a move to the automated folder ends first; then it comes back to your own folder",
         "library": "a move to your own folder ends first; then it goes back to the automated folder"}


def _own(job):
    """Whether the title of this move lies in the owner's own folder now."""
    return job["at"] == job["src" if job["to"] == "automated" else "dest"]


def _going(job):
    """This move while it hasn't ended, else None."""
    return job if job and job["state"] in ("queued", "running") else None


class Keeping:
    def __init__(self, store, clock, fresh, week, mover, log, trash=None):
        """clock: the owner's. fresh() -> (Facts, Around), or NotKnown. week() -> the week.Week, or None. mover: the LibraryMove, or None
        when it is off. trash: the Trash, or None."""
        self.store, self.clock, self.fresh, self.week, self.mover, self.log, self.trash = store, clock, fresh, week, mover, log, trash
        self._lock = threading.RLock()

    def act(self, body):
        """{"folder", "keep": true | false}: a title's own folder says which one it is. Its name may come too and isn't looked at, for the one
        in the .nfo can differ from Plex's."""
        folder = body.get("folder") if isinstance(body, dict) else None
        if not (folder and isinstance(folder, str)) or type(body.get("keep")) is not bool:         # "" is a title in several folders
            raise ValueError("keep needs folder, and keep: true or false")
        guid, title, *lies = self._title(folder)
        with self._lock:
            job = self._of_it(folder)
            at, own = (job["at"], _own(job)) if job and job["at"] else lies
            going = _going(job)
            if self.mover:                                  # the folder of an old page counts only while a move of it goes on
                asked = [lies[0], at], [folder, *((going["src"], going["dest"]) if going else ())]
                if body["keep"] and self.mover.trashed(*asked):
                    self._call_off(guid, at)
                if said := self.mover.trashed(*asked):
                    raise Conflict(said)
            try:
                waits = (self._keep if body["keep"] else self._stop)(guid, title, at, own, going)
            except NotKnown as e:
                raise Conflict(str(e)) from e
        self.store.event("decider", "", f"{title}: {'kept' if body['keep'] else 'no longer kept'}", folder=folder)
        return {"folder": folder, "title": title, "kept": body["keep"], "waits": waits}

    def view(self):
        """What is kept by its tag alone, and what its move waits for."""
        return {"waiting": [{k: row[k] for k in ("folder", "title", "waits")} for row in self._rows().values() if row.get("keep", True)]}

    # -- which title it is -----------------------------------------------------------------
    def _title(self, folder):
        """(guid, name, its folder, whether that is the owner's own). While a move that was asked for here goes on, Plex can show the title in
        both folders, and just after it in the old one, as the page the owner presses it on can: either folder of the move will do."""
        for guid, row in self._rows().items():
            job = self._job(row["move"])
            if job and job["at"] and self._means(job, folder):
                return guid, row["title"], job["at"], _own(job)
        try:
            titles = self.fresh()[0].titles.values()
        except NotKnown as e:
            raise Conflict(str(e)) from e
        job = self._of_it(folder)
        for f in (folder, *((job["src"], job["dest"]) if job else ())):
            found = [t for t in titles if t.folder == f and (f == folder or self._means(job, f))]
            if len(found) > 1:                              # one has left it, and Plex keeps that one as missing
                raise Conflict(TWO)
            if found:
                return found[0].guid, found[0].title, f, not found[0].pool
        if self.mover and (said := self.mover.trashed([folder]) or self.mover.busy([folder])):
            raise Conflict(said)
        raise ValueError("no title of this library has that folder")

    def _means(self, job, folder):
        """Whether this folder is that of the move's own title: it lies there, or it did and nothing lies there now. Two titles can have one
        folder name: the folder where one was refused is the other's, and so is one that is there again since it left."""
        if folder not in (job["src"], job["dest"]) or (job["state"], folder) == ("refused", job["dest"]):
            return False
        its, there = self._job(job["id"]) or job, self._job(folder) or job      # its own place, and what the folder itself says
        return folder == its["at"] or folder != there["at"]

    def _of_it(self, folder):
        """The newest move of the title in this folder, or None."""
        job = self._job(folder)
        return self._job(job["id"]) if job and self._means(job, folder) else None

    # -- the two levers: each gives what the title still waits for, or "" ------------------
    def _keep(self, guid, title, at, own, going):
        if week := self.week():
            week.kept(guid)
        old = self._rows().get(guid)
        if own and not going and (self.mover or not old):   # with the mover off, one it has queued still waits there
            return self._home(guid, at)
        row = {"tried": 0, "waits": MOVER_OFF, **(old or {}), "folder": at, "title": title, "keep": True, "new": True,
               "move": going["id"] if going else old["move"] if old else 0}
        self._save(guid, row)
        return self._look(guid, row)

    def _stop(self, guid, title, at, own, going):
        if not (going and going["to"] == "automated"):
            if self.mover and (said := self.mover.busy([at], but=going and going["id"])):
                raise Conflict(said)                        # asked before anything is taken back
            if going and self._took_back(going):
                going = None
            elif going and not self._follows(guid, going):
                raise Conflict(UNFINISHED)
        if own and not self.mover:
            raise Conflict("it can't be moved out of your own folder now")
        if not own and not going:                           # it is in Visiting. The row goes last: until then it follows what was asked before
            self._visit(guid, at)
            self._over(guid, KEEPING, NO)
            old = self._rows().get(guid) or {}              # with the mover off, a way home it has queued goes when it is on again
            self._save(guid, {**old, "keep": False} if old.get("move") and not self.mover else None)
            return ""
        row = {"folder": at, "title": title, "keep": False, "new": True, "move": going["id"] if going else 0, "tried": 0, "waits": ""}
        self._save(guid, row)
        self._visit(guid, at)                               # before the move: nothing gets to Visiting without it
        if not going and (said := self._leave(guid, row, at)):
            raise Conflict(said)
        return self._look(guid, self._rows()[guid])

    def _call_off(self, guid, folder):
        """Keep on a title that only waits for the Trash takes that yes back, the owner's own or the week's. One that has begun goes on."""
        if self.trash and any(i["from"] == folder and self.trash.waits(i) for i in self.trash.items()):
            if week := self.week():
                week.kept(guid)                             # a line of the list takes its yes back itself
            self.trash.call_off(folder)

    def _follows(self, guid, going):
        """Whether the way back can follow the owner's own way home, which somebody else asked for too: while it waits, or when they said so before."""
        row = self._rows().get(guid) or {}
        return row.get("move") == going["id"] and (not row.get("keep", True) or (self._job(going["id"]) or going)["state"] == "queued")

    def _leave(self, guid, row, folder):
        """Out of the owner's own folder. Why not, or ""; then it stays there, and needs no tag."""
        job = self.mover.view(self.mover.enqueue(folder, by="viewer", to="automated")["id"])
        if job["state"] == "refused":
            self._home(guid, folder)
            return job["error"]
        self._save(guid, {**row, "folder": folder, "move": job["id"]})
        return ""

    def _visit(self, guid, folder):
        """It may lie in Visiting for thirty days from today."""
        today = self.clock.now().date()
        self.store.tag_put(guid, MOVED, today.isoformat(), (today + VISIT).isoformat(), "viewer")
        self._lies(guid, folder)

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
        return self.mover.of(what) if self.mover and what else None

    def _took_back(self, job):
        """Only a move that was asked for here, or by the week's list, which has let go of it. One that another asked for too goes on."""
        return self.mover.drop(job["id"], by=OURS)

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
                    row, today = self._rows().get(guid), self.clock.now().date().isoformat()    # the owner may have pressed the other one meanwhile
                    held = {t["reason"] for t in self.store.tags() if t["guid"] == guid and not t["ended"] and not "" < t["until"] < today}
                    if row:
                        self._look(guid, row) if row.get("new") or (KEEPING if row.get("keep", True) else MOVED) in held else self._save(guid, None)
            except NotKnown:
                pass                                        # the next minute
            except Exception as e:                          # one title must not keep the others; its words could hold a name
                self.log(f"decider: the move of a kept title failed ({type(e).__name__})")

    def _look(self, guid, row):
        """The next step to what was asked last, and what it waits for."""
        keep, new = row.get("keep", True), row.get("new")
        if keep and new:
            self.store.tag_put(guid, KEEPING, self.clock.now().date().isoformat(), "", "viewer")
            self._over(guid, MOVED)
        if not self.mover:
            return self._says(guid, row, MOVER_OFF) if keep else row["waits"]
        job = self._job(row["move"])
        if not keep:
            return self._visits(guid, row, job)
        if new and not row["move"]:
            return self._move(guid, row["folder"], row["title"])
        going = _going(job)
        if going and going["to"] == "automated":
            if not self._took_back(going):
                return self._says(guid, row, FIRST["automated"])
            job, going = self._job(going["id"]), None
        if going:
            return self._says(guid, row, going["note"] or QUEUED["library"])
        if job and (_own(job) or not job["at"] and (job["to"], job["state"]) == ("library", "moved")):
            return self._home(guid, job["dest"] if job["to"] == "library" else job["src"])
        if job and job["to"] == "automated" and job["at"]:  # it went there after all: back at once
            self._lies(guid, job["at"])
            return self._move(guid, job["at"], row["title"])
        if self.clock.clock() - row["tried"] < DAY:
            return self._says(guid, row, job and job["error"] or row["waits"])
        titles = self.fresh()[0].titles
        t = titles.get(guid)
        two = t and any(o.folder == t.folder for o in titles.values() if t.folder and o is not t)
        if t and t.pool and not two:
            return self._move(guid, t.folder, t.title)
        if t and t.folder and not two:                      # it lies in their own folder already
            return self._home(guid, t.folder)
        waits = TWO if two else "it lies in more than one folder" if t else "it isn't in Plex any more"
        self._says(guid, {**row, "tried": self.clock.clock()}, waits)
        return waits

    def _visits(self, guid, row, job):
        """Its tag stays as long as it is on its way to Visiting, or there."""
        if not row["move"] and (last := self._job(row["folder"])) and (last["src"], last["to"]) == (row["folder"], "automated"):
            job = last                                      # asked for, and cut before its number was written down
        going = _going(job)
        if job:
            at, own = job["at"], _own(job) and not going
        elif row["move"]:                                   # the mover has forgotten it: Plex knows where the title lies
            t = self.fresh()[0].titles.get(guid)
            at, own = (t.folder, bool(t.folder) and not t.pool) if t else ("", False)
        else:                                               # it was never asked for
            at, own = row["folder"], True
        if own and job and job["to"] == "library":          # the other move had to end first
            return "" if self._leave(guid, row, at) else self._look(guid, self._rows()[guid])
        if own:                                             # it never went
            return self._home(guid, at)
        if row.get("new"):
            self._visit(guid, at or row["folder"])
            self._over(guid, KEEPING, NO)
        if going:
            return self._says(guid, {**row, "move": going["id"]}, FIRST["library"] if going["to"] == "library" else going["note"] or QUEUED["automated"])
        if job and not at:                                  # its volume can't be seen now, or it left for the Trash
            return self._says(guid, row, row["waits"])
        if at:
            self._lies(guid, at)
        self._save(guid, None)
        return ""

    def _says(self, guid, row, waits):
        """Kept in its row, which isn't new any more."""
        row = {**{k: v for k, v in row.items() if k != "new"}, "waits": waits}
        if row != self._rows().get(guid):
            self._save(guid, row)
        return waits

    def run(self, nap=time.sleep):
        while True:
            self.tick()
            nap(TICK_S)
