"""The week's list: what may leave, who put it there, and how far it got.

It never deletes anything. A yes goes to nfo's Offloads with the exact files the list showed, and only Offloads deletes, after its own
checks. No title is ever named to it from here, so a title that stays is refused there too, even if this list were wrong. Before each
yes, the owner's or the week's, why() is asked again with what is known at that moment."""
import json
import threading
from datetime import timedelta

from .choose import WEEK
from .facts import NotKnown
from .service import Conflict
from .stays import LONGER, NO, why

DAY = 86400
WEEK_S = 7 * DAY - 3 * 3600     # the next Sunday: its night's work may begin earlier than this one's ended, or the clocks change
EARLY_S = DAY                   # what makes room for something that waits: time for the owner's no
NO_DAYS, UNITS, SHOWN_S = 56, 50, 56 * DAY
STATES = {"waiting": "agreed", "checking": "agreed", "running": "going", "offloaded": "gone", "cancelled": "off"}    # Offloads' -> ours
WAITING = ("A", "B", "C")       # what these wait for isn't held up by the week's day or its limit (forms/PAGES.md)


class Week:
    def __init__(self, store, clock, offload, fresh, stage, log):
        """clock: the owner's. offload: nfo's Offloads. fresh() -> (Facts, Around), or NotKnown. stage() -> off | paper | ask | auto."""
        self.store, self.clock, self.offload, self.fresh, self.stage, self.log = store, clock, offload, fresh, stage, log
        self._lock = threading.RLock()

    # -- the lines -------------------------------------------------------------------------
    def rows(self):
        """The open lines, and what became of the others in the last 8 weeks; the oldest first."""
        return [_shown(r) for r in self.store.decider_week(self.clock.clock() - SHOWN_S)]

    def _open(self):
        return self.store.decider_week()

    def _row(self, line):
        row = self.store.decider_week_line(line)
        if not row:
            raise ValueError("no such line")
        return row

    def _save(self, row, **changes):
        self.store.decider_week_set(row["id"], changed=self.clock.clock(), **changes)

    def _end(self, row, state, said):
        self._save(row, state=state, said=said)
        self.store.event("decider", "", f"{row['title']}: {'not offloaded' if state == 'refused' else 'off the list'}: {said}")
        return said

    def spent(self):
        """(bytes, films and seasons) that left within a week for the AI's own ideas, his yes to them included."""
        since = self.clock.clock() - WEEK_S
        rows = [r for r in self.store.decider_week(since) if r["state"] in STATES.values() and r["state"] != "off" and r["agreed"] > since
                and r["waits"] not in WAITING]
        return sum(map(_bytes, rows)), sum(r["units"] for r in rows)

    def view(self):
        size, units = self.spent()
        return {"stage": self.stage(), "leaving": self.rows(), "week": {"bytes": size, "units": units, "most_bytes": WEEK, "most_units": UNITS}}

    def act(self, body):
        """One lever by hand: {"do": "add", "folder"}, {"do": "yes", "id", "files"}, {"do": "off", "id", "forever"} or
        {"do": "take_back", "id"}. The answer is the line as it is then."""
        kinds = {"folder": str, "id": int, "files": list, "forever": bool}
        needs = {"add": ["folder"], "yes": ["id", "files"], "off": ["id"], "take_back": ["id"]}
        do = body.get("do") if isinstance(body, dict) else None
        if not isinstance(do, str) or do not in needs:
            raise ValueError("do must be one of " + ", ".join(needs))
        given = {k: body[k] for k in needs[do] + ["forever"] * (do == "off" and "forever" in body) if k in body}
        if wrong := [k for k in needs[do] if k not in given] + [k for k, v in given.items() if type(v) is not kinds[k]]:
            raise ValueError(f"{do} needs {' and '.join(dict.fromkeys(wrong))}")
        return getattr(self, do)(**given)

    # -- on the list, and off it -----------------------------------------------------------
    def put(self, picks, waits=""):
        """The AI's picks, as choose.py settled them. waits: what the room is for, "A" to "D"."""
        with self._lock:
            have = {r["guid"] for r in self._open()}
            for p in picks:
                if p["guid"] not in have:
                    got = self.offload.ask({"folder": p["folder"]})
                    if got["state"] in ("plan", "refused"):         # any other: it leaves already, by another door
                        self._list(p, got, "ai", waits)

    def _list(self, pick, got, by, waits):
        refused = got["state"] == "refused"
        line = self.store.decider_week_add(
            **{k: pick[k] for k in ("guid", "folder", "title", "units", "why")}, codes=json.dumps(list(pick["codes"])), by=by, waits=waits,
            state="refused" if refused else "listed", said="; ".join(got["why"]), changed=self.clock.clock(), **self._since(got, waits))
        return _shown(self._row(line))

    def _since(self, got, waits):
        """From now on these files are what the list shows."""
        now = self.clock.clock()
        return {"files": json.dumps(got["files"]), "at": now, "looked": now, "due": now + (EARLY_S if waits in WAITING else WEEK_S)}

    def add(self, folder):
        """The owner puts it there. That is no yes yet: the line shows the files first."""
        facts, around = self._known()
        t = next((t for t in facts.titles.values() if t.folder == folder), None)
        if not t:
            raise ValueError("no title of this library has that folder")
        if reasons := why(t, around, "A"):
            raise Conflict(reasons[0].told)
        with self._lock:
            if any(r["guid"] == t.guid for r in self._open()):
                raise Conflict("it is on the list already")
            got = self.offload.ask({"folder": folder})
            if got["state"] != "plan":
                raise Conflict("; ".join(got["why"]) or "it leaves already")
            pick = {"guid": t.guid, "folder": folder, "title": t.title, "units": len(t.units), "why": "", "codes": [r.code for r in why(t, around)]}
            return self._list(pick, got, "you", "A")

    def off(self, id, forever=False):
        """The owner's no: it stays for 8 weeks at least, whatever waits for its room."""
        with self._lock:
            row = self._row(id)
            if row["state"] not in ("listed", "agreed"):
                raise Conflict(_not_now(row))
            self._stop(row)
            today = self.clock.now().date()
            self.store.tag_put(row["guid"], NO, today.isoformat(), "" if forever else (today + timedelta(days=NO_DAYS)).isoformat(), "viewer")
            self._end(row, "off", "you said no")
            return _shown(self._row(id))

    # -- a yes -----------------------------------------------------------------------------
    def yes(self, id, files):
        """The owner's yes to exactly these files: it is offloaded right away."""
        if self.stage() not in ("ask", "auto"):
            raise Conflict("nothing leaves while the AI is off or only tries things out")
        row = self._row(id)
        if row["state"] != "listed":
            raise Conflict(_not_now(row))
        if files != json.loads(row["files"]):
            raise Conflict("this yes is to other files than the list has")
        known = self._known()
        with self._lock:
            if self._row(id) != row:
                raise Conflict("it changed just now: look at it again")
            if said := self._agree(row, known):
                raise Conflict(said)
            return _shown(self._row(id))

    def take_back(self, id):
        """The yes, until its first file is gone. The line starts anew, so nothing goes by itself a moment later."""
        with self._lock:
            row = self._row(id)
            if row["state"] != "agreed":
                raise Conflict(_not_now(row))
            self._stop(row)
            self._save(row, state="listed", said="", agreed=0, **self._since({"files": json.loads(row["files"])}, row["waits"]))
            return _shown(self._row(id))

    def _known(self):
        try:
            return self.fresh()
        except NotKnown as e:
            raise Conflict(str(e)) from e

    def _agree(self, row, known):
        """Hands the title to Offloads. Else why not, and the line says so too: it is off the list, or shows its new files."""
        facts, around = known
        t = facts.titles.get(row["guid"])
        if not t:
            return self._end(row, "off", "it isn't in Plex any more")
        if reasons := why(t, around, row["waits"]):
            return self._end(row, "off", reasons[0].told)
        got = self.offload.ask({"folder": t.folder})
        if got["state"] == "refused":
            return self._end(row, "refused", "; ".join(got["why"]))
        moved = t.folder != row["folder"]
        if moved or got["files"] != json.loads(row["files"]):
            said = "it moved, so look at its files again" if moved else "its files changed, so look at them again"
            self._save(row, state="listed", said=said, folder=t.folder, agreed=0, units=len(t.units), **self._since(got, row["waits"]))
            return said
        self._save(row, state="agreed", said="", agreed=self.clock.clock())     # first: after a restart tick() asks once more
        got = self.offload.ask({"folder": t.folder, "confirm": True, "files": got["files"]})
        return self._end(row, "refused", "; ".join(got["why"])) if got["state"] == "refused" else ""

    def _job(self, row):
        """What Offloads has of this yes, or None."""
        return next((j for j in self.offload.rows() if j["folder"] == row["folder"] and j["at"] >= row["agreed"] > 0), None)

    def _stop(self, row):
        if self._job(row):
            try:
                self.offload.ask({"folder": row["folder"], "stop": True})
            except ValueError as e:
                raise Conflict(str(e)) from e

    # -- by itself -------------------------------------------------------------------------
    def tick(self):
        """Every minute. Plex is asked only when a line is due, and once a day for the others."""
        stage, known = self.stage(), []
        for row in self._open():
            try:
                step = self._step(row, stage)
                if step and not known:
                    known.append(self.fresh())
                with self._lock:
                    if step and self._row(row["id"]) == row:
                        step(row, known[0])
            except NotKnown as e:
                if row["said"] != str(e):
                    self._save(row, said=str(e))
            except Exception as e:                      # one line must not keep the others
                self.log(f"decider: {row['title']} on the week's list: {type(e).__name__}: {e}")

    def _step(self, row, stage):
        """What is left to do with fresh facts; what needs none is done here."""
        with self._lock:
            if self._row(row["id"]) != row:
                return None
            job, now = self._job(row), self.clock.clock()
            state = STATES.get(job["state"], "refused") if job else row["state"]
            if state in ("off", "refused"):
                self._end(row, state, "; ".join(job["why"]) or "it was taken back")
            elif state != row["state"]:
                self._save(row, state=state, said="")
            elif state != "going":
                if said := self._touched(row):
                    self._stop(row)
                    self._end(row, "off", said)
                elif not job:
                    return self._due(row, stage, now)
        return None

    def _due(self, row, stage, now):
        """The step for a line that Offloads doesn't have yet."""
        if row["state"] == "agreed":                    # Offloads never heard of that yes
            if stage in ("ask", "auto"):
                return self._agree
            self._end(row, "off", "the AI was turned off")
        elif stage == "auto" and now >= row["due"]:
            return self._agree if self._fits(row) else None
        elif stage != "auto" and now >= row["at"] + WEEK_S:
            self._end(row, "off", "nobody answered in time")
        elif now - row["looked"] >= DAY:
            return self._look
        return None

    def _touched(self, row):
        """What happened since it was listed, by the play log and the tags alone."""
        if self.store.played_since(row["guid"], row["at"]):
            return "it was played"
        today = self.clock.now().date().isoformat()
        if any(t["guid"] == row["guid"] and not t["ended"] and t["reason"] != LONGER and (not t["until"] or t["until"] >= today)
               for t in self.store.tags()):
            return "it stays now"

    def _fits(self, row):
        """In what may leave in a week without the owner's yes to it. One title bigger than that may leave alone."""
        size, units = self.spent()
        return row["waits"] in WAITING or not units or size + _bytes(row) <= WEEK and units + row["units"] <= UNITS

    def _look(self, row, known):
        facts, around = known
        t = facts.titles.get(row["guid"])
        reasons = why(t, around, row["waits"]) if t else []
        if reasons or not t:
            self._end(row, "off", reasons[0].told if reasons else "it isn't in Plex any more")
        else:
            self._save(row, looked=self.clock.clock(), said="")


def _bytes(row):
    return sum(f["size"] for f in json.loads(row["files"]))


def _not_now(row):
    return {"going": "it has begun", "gone": "it is offloaded already", "agreed": "you agreed to it already"}.get(row["state"], "it is off the list")


def _shown(row):
    """early: a rule gave way to what waits for the room."""
    codes = json.loads(row["codes"])
    return {**{k: row[k] for k in ("id", "at", "guid", "folder", "title", "by", "waits", "why", "state", "said", "due")},
            "files": json.loads(row["files"]), "bytes": _bytes(row), "codes": codes, "early": bool(codes)}
