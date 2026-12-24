"""The owner's Keep and Stop Keeping. A kept title lies in their own folder; until its move there is done, a tag keeps it.

Both only ask the library move, which has its own checks and waits for a quiet moment. Stop Keeping deletes nothing: the title may then
be suggested like any other."""
import threading
import time

from .facts import NotKnown
from .service import Conflict
from .stays import DAY, KEEPING, NO

WAITING, TICK_S = "decider.keep", 60
MOVER_OFF = "moving titles to your own folder is switched off; it stays all the same"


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
        try:
            facts, _ = self.fresh()
        except NotKnown as e:
            raise Conflict(str(e)) from e
        t = next((t for t in facts.titles.values() if t.folder == folder), None)
        if not t:
            raise ValueError("no title of this library has that folder")
        with self._lock:
            waits = self._keep(t) if body["keep"] else self._stop(t)
        self.store.event("decider", "", f"{t.title}: {'kept' if body['keep'] else 'no longer kept'}")
        return {"folder": t.folder, "title": t.title, "kept": body["keep"], "waits": waits}

    def view(self):
        """What is kept by its tag alone, and what its move waits for."""
        return {"waiting": [{k: row[k] for k in ("folder", "title", "waits")} for row in self._rows().values()]}

    # -- the two levers: each gives what the title still waits for, or "" ------------------
    def _keep(self, t):
        if week := self.week():
            week.kept(t.guid)
        if not t.pool:
            return ""
        self.store.tag_put(t.guid, KEEPING, self.clock.now().date().isoformat(), "", "viewer")
        row = self._rows().get(t.guid)
        return self._look(t.guid, row) if row and row["move"] else self._move(t)

    def _stop(self, t):
        if self.mover and (said := self.mover.busy([t.folder])):
            raise Conflict(said)
        if not t.pool:
            if not self.mover:
                raise Conflict("it can't be moved out of your own folder now")
            job = self.mover.view(self.mover.enqueue(t.folder, by="viewer", to="automated")["id"])
            if job["state"] == "refused":
                raise Conflict(job["error"])
        for reason in (KEEPING, NO):
            self.store.tag_end(t.guid, reason, self.clock.clock())
        self._save(t.guid, None)
        return "" if t.pool else job["note"] or "its move to the automated folder is queued"

    # -- the way to the owner's own folder -------------------------------------------------
    def _rows(self):
        return self.store.get(WAITING) or {}

    def _save(self, guid, row):
        self.store.update(WAITING, lambda rows: {**{g: r for g, r in (rows or {}).items() if g != guid}, **({guid: row} if row else {})})

    def _move(self, t):
        job = self.mover and self.mover.view(self.mover.enqueue(t.folder, by="viewer", to="library")["id"])
        waits = (job["error"] or job["note"] or "its move to your own folder is queued") if job else MOVER_OFF
        self._save(t.guid, {"folder": t.folder, "title": t.title, "move": job["id"] if job else 0, "tried": self.clock.clock() if job else 0, "waits": waits})
        return waits

    def tick(self):
        """Every minute. Plex is asked only for a title whose move has to be tried again: once a day, or when the mover was switched on."""
        held = {t["guid"] for t in self.store.tags() if t["reason"] == KEEPING and not t["ended"]}
        for guid, row in self._rows().items():
            try:
                with self._lock:
                    self._look(guid, row) if guid in held else self._save(guid, None)
            except NotKnown:
                pass                                        # the next minute
            except Exception as e:                          # one title must not keep the others; its words could hold a name
                self.log(f"decider: the move of a kept title failed ({type(e).__name__})")

    def _look(self, guid, row):
        job = self.mover and row["move"] and self.mover.view(row["move"]) or {"state": "", "note": "", "error": ""}
        if job["state"] == "moved":
            self.store.tag_end(guid, KEEPING, self.clock.clock())
            self._save(guid, None)
            return ""
        waits = job["note"] or job["error"] or row["waits"]
        if waits != row["waits"]:
            self._save(guid, {**row, "waits": waits})
        if self.mover and job["state"] not in ("queued", "running") and self.clock.clock() - row["tried"] >= DAY:
            t = self.fresh()[0].titles.get(guid)
            if t and t.pool:
                return self._move(t)
            if t:                                           # it lies in their own folder already
                self.store.tag_end(guid, KEEPING, self.clock.clock())
                self._save(guid, None)
                return ""
            waits = "it isn't in Plex any more"
            self._save(guid, {**row, "tried": self.clock.clock(), "waits": waits})
        return waits

    def run(self, nap=time.sleep):
        while True:
            self.tick()
            nap(TICK_S)
