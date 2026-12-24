"""The week's list: what may leave, who put it there, and how far it got.

It never moves or deletes anything. A yes goes to the offload (trashed.IntoTheTrash) with the exact files the list showed, and that one has
its own checks. No title the AI may let go is ever named to it, so one that stays is refused there too, even if this list were wrong.
Before each yes, the owner's or the week's, why() is asked again with what is known at that moment. Every rule gives way to the owner's
own yes, but one that wasn't there when the line was listed is shown first.

A yes may wait for hours until its title begins to move. Until then it is looked at every minute, and once more right before the move
begins. Whatever would have kept the title takes it back: a play, a tag, a no, other files, and for the week's own yes a lower stage too.

What the owner put on the list themselves needs no AI: their yes to it holds at every stage, also while choosing is off.

A title that stays is only ever a question. The owner's yes to it is the one yes that names a title: it ends what kept it, and one in
their own folder is first moved to the automated one, by the library move and its checks."""
import json
import os
import threading
import time
from contextlib import suppress
from datetime import timedelta

from ..library_move import _listing
from ..trash import later
from .choose import AGAIN, WEEK
from .facts import NotKnown
from .service import Conflict
from .stays import DAY, LONGER, MOVED, NO, OWNERS, sundays, why
from .trashed import same_files

WEEK_S, EARLY_S = sundays(1), DAY       # EARLY_S: what makes room for something that waits leaves time for the owner's no
LOOK_KEY, STAGE_KEY, PAPER_KEY = "decider.week_ticked", "decider.week_stage", "decider.week_paper"
NO_DAYS, UNITS, SHOWN_S = 7 * AGAIN, 50, 7 * AGAIN * DAY
STATES = {"waiting": "sent", "checking": "sent", "running": "going", "offloaded": "gone", "cancelled": "off"}    # the offload's -> ours
AGREED = ("agreed", "sent")     # the yes is given, and nothing has begun. "sent": the offload has it. Outside, both are "agreed"
STOPS = ("listed", "asked", "moving", *AGREED)      # where a no is in time
TURNED_OFF, BY_ITSELF = "the AI was turned off", "nothing leaves by itself any more"
NO_OFFLOAD = "nothing can be offloaded here yet"
WAITING = ("A", "B", "C")       # what these wait for isn't held up by the week's day or its limit (forms/PAGES.md)


class OnlyPlans:
    """The offload while there is no Trash: it says which files a title has, and refuses every yes."""

    def __init__(self, disk):
        """disk(folder) -> where it is opened here."""
        self.disk = disk

    def rows(self):
        return []

    def holds(self, listed):
        return {}

    def came_home(self):
        return []

    def ask(self, body):
        folder, no = body["folder"], NO_OFFLOAD if body.get("confirm") or body.get("stop") else ""
        found = {} if no else _listing(self.disk(folder) or "")
        files = [{"path": f"{folder}/{path}", "size": size} for path, (size, _) in sorted(found.items()) if not path.endswith(".nfo")]
        why = no or ("" if files else "its folder can't be read, or holds nothing")
        return {"folder": folder, "title": os.path.basename(folder), "state": "refused" if why else "plan", "why": [why] if why else [], "files": files}


class Week:
    def __init__(self, store, clock, offload, fresh, stage, log, move=None, whole=lambda title: title):
        """clock: the owner's. offload: trashed.IntoTheTrash, or OnlyPlans. fresh() -> (Facts, Around), or NotKnown. stage() -> off | paper | ask | auto.
        move: the LibraryMove, or None when it is off. whole(title) -> it with its units, also from the owner's own folders."""
        self.store, self.clock, self.offload, self.fresh, self.stage, self.log = store, clock, offload, fresh, stage, log
        self.move, self.whole, self._unknown, self._sought = move, whole, "", {}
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
        self._hold(row)
        self._save(row, state=state, said=said)
        self.store.event("decider", "", f"{row['title']}: {'not offloaded' if state == 'refused' else 'off the list'}: {said}", folder=row["folder"])
        return said

    def spent(self):
        """(bytes, films and seasons) that left within a week for the AI's own ideas, the owner's yes to them included."""
        since = self.clock.clock() - WEEK_S
        rows = [r for r in self.store.decider_week(since) if r["state"] in (*AGREED, "going", "gone") and r["agreed"] > since
                and r["waits"] not in WAITING]
        return sum(map(_bytes, rows)), sum(r["units"] for r in rows)

    def leaving(self):
        """The guids of what is on its way out, whoever put it there."""
        return {r["guid"] for r in self._open() if r["state"] != "asked"}

    def holds(self):
        """{volume: bytes} in the Trash, which fill it until they are deleted there. What leaving() names isn't among them."""
        return self.offload.holds({r["folder"] for r in self._open() if r["state"] != "asked"})

    def planned(self):
        """Bytes of the AI's own ideas on the list since a week ago: the next ones have what is left of the week's limit."""
        since = self.clock.clock() - WEEK_S
        return sum(_bytes(r) for r in self.store.decider_week(since) if r["at"] > since and r["side"] == "leave" and r["by"] == "ai"
                   and r["waits"] not in WAITING and r["state"] not in ("off", "refused"))

    def view(self):
        size, units = self.spent()
        stage, rows = self._stage(), self.rows()
        if stage == "off":                              # tick() ends these
            rows = [r for r in rows if r["by"] != "ai" or r["state"] not in ("listed", "asked")]
        return {"stage": stage, "leaving": [r for r in rows if r["side"] == "leave"], "asked": [r for r in rows if r["side"] == "ask"], "week": {"bytes": size, "units": units, "most_bytes": WEEK, "most_units": UNITS},
                "keep_longer": self.store.get(PAPER_KEY) or [] if stage == "paper" else []}

    def on_paper(self, keep_longer):
        """What the AI would have kept longer in the last run, as view() shows it: on paper no title gets that mark."""
        self.store.put(PAPER_KEY, keep_longer)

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
        """The AI's picks, as choose.py settled them; the guids of those that are on the list now. waits: what the room is for, "A" to "D"."""
        with self._lock:
            have, listed = {r["guid"] for r in self._open()}, []
            for p in picks:
                if p["guid"] not in have and not self._came_home(p):
                    got = self.offload.ask({"folder": p["folder"]})
                    if got["state"] in ("plan", "refused"):         # any other: it leaves already, by another door
                        listed += [p["guid"]] if self._list(p, got, "ai", waits)["state"] == "listed" else []
            return listed

    def ask(self, pick):
        """The AI's one question: may this title leave, that only the owner's own word keeps?"""
        with self._lock:
            if all(r["guid"] != pick["guid"] for r in self._open()) and not self._came_home(pick):
                self._list(pick, {**self.offload.ask({"folder": pick["folder"]}), "why": []}, "ai", "A", "ask")

    def asks(self):
        """Whether a question waits for the owner."""
        return any(r["state"] == "asked" for r in self._open())

    def asked(self):
        """{guid: when the owner was last asked about it}, as far back as that matters."""
        since = self.clock.clock() - sundays(AGAIN)
        return {r["guid"]: r["at"] for r in self.store.decider_week(since) if r["side"] == "ask" and r["at"] > since}

    def _list(self, pick, got, by, waits, side="leave"):
        state = _begins(side) if side == "ask" or got["state"] != "refused" else "refused"
        line = self.store.decider_week_add(
            **{k: pick[k] for k in ("guid", "folder", "title", "units", "why")}, codes=json.dumps(list(pick["codes"])), by=by, waits=waits,
            side=side, state=state, said="; ".join(got["why"]), changed=self.clock.clock(), **self._since(got, waits))
        return _shown(self._row(line))

    def _since(self, got, waits):
        """From now on these files are what the list shows."""
        self._stage()
        now = self.clock.clock()
        return {"files": json.dumps(got["files"]), "at": now, "looked": now, "due": now + _whole(waits)}

    def _stage(self):
        """The stage. When it has just become auto, every line has its whole time from now on: before, none could go by itself, so the
        owner had no reason to say no."""
        with self._lock:
            stage = self.stage()
            if self.store.get(STAGE_KEY) != stage:
                for row in self._open() if stage == "auto" else ():
                    self._save(row, due=max(row["due"], self.clock.clock() + _whole(row["waits"])))
                self.store.put(STAGE_KEY, stage)
            return stage

    def add(self, folder):
        """The owner puts it there. That is no yes yet: the line shows the files first."""
        facts, around = self._known()
        t = next((t for t in facts.titles.values() if t.folder == folder), None)
        if not t:
            raise ValueError("no title of this library has that folder")
        if reasons := why(t, around, OWNERS):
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
            row = self._as_it_is(self._row(id))
            if row["state"] not in STOPS:
                raise Conflict(_not_now(row))
            self._stop(row)
            self._no(row["guid"], forever or row["state"] == "moving")      # that one was in their own folder
            self._end(row, "off", "you said no")
            return _shown(self._row(id))

    def _no(self, guid, forever=False):
        """The tag of a no. One for good stays one."""
        today = self.clock.now().date()
        if forever or all(t["ended"] or t["until"] for t in self.store.tags() if (t["guid"], t["reason"]) == (guid, NO)):
            self.store.tag_put(guid, NO, today.isoformat(), "" if forever else (today + timedelta(days=NO_DAYS)).isoformat(), "viewer")

    def _came_home(self, title):
        """Whether the Trash has just given it back. That is a no, whoever had sent it there. title: {"guid", "folder"}."""
        if title["folder"] not in self.offload.came_home():
            return False
        self._no(title["guid"])
        self.offload.stays_now(title["folder"])
        return True

    def _home(self):
        """Finds what came home by its folder: in a line of this list, or else in the facts, which are the answer then. Plex may not show
        it yet, so it is asked again a day later; until then put() knows it."""
        if not self.offload.came_home():
            return None
        with self._lock:
            for title in {r["folder"]: r for r in self.store.decider_week(0)}.values():
                self._came_home(title)
        now = self.clock.clock()
        left = [f for f in self.offload.came_home() if not 0 <= now - self._sought.get(f, -DAY) < DAY]
        if not left:
            return None
        known, self._unknown = self.fresh(), ""
        with self._lock:
            for t in known[0].titles.values():
                self._came_home({"guid": t.guid, "folder": t.folder})
        self._sought = {**self._sought, **dict.fromkeys(left, now)}
        return known

    def kept(self, guid):
        """The owner keeps it: whatever the list has of it is over, a question too."""
        with self._lock:
            for row in [self._as_it_is(r) for r in self._open() if r["guid"] == guid]:
                if row["state"] not in STOPS:
                    raise Conflict(_not_now(row))
                self._stop(row)
                self._end(row, "off", "you are keeping it")

    # -- a yes -----------------------------------------------------------------------------
    def yes(self, id, files):
        """The owner's yes to exactly these files: it is offloaded right away, or moved first."""
        row = self._row(id)
        if row["by"] != "you" and self.stage() not in ("ask", "auto"):
            raise Conflict("nothing leaves while the AI is off or only tries things out")
        if row["state"] != _begins(row["side"]):
            raise Conflict(_not_now(row))
        if not same_files(files, json.loads(row["files"])):
            raise Conflict("this yes is to other files than the list has")
        known = self._known()
        with self._lock:
            if self._row(id) != row:
                raise Conflict("it changed just now: look at it again")
            if said := (self._let_go if row["side"] == "ask" else self._agree)({**row, "yes": "you"}, known):
                raise Conflict(said)
            return _shown(self._row(id))

    def take_back(self, id):
        """The yes, until it begins. The line starts anew, so nothing goes by itself a moment later."""
        with self._lock:
            row = self._as_it_is(self._row(id))
            if row["state"] not in AGREED:
                raise Conflict(_not_now(row))
            self._stop(row)
            self._anew(row, "")
            return _shown(self._row(id))

    def _anew(self, row, said, got=None, **changes):
        """The line waits for a yes again. got: the offload's plan, when it has other files now."""
        got = got or {"files": json.loads(row["files"])}
        self._hold(row)
        self._save(row, state=_begins(row["side"]), said=said, agreed=0, yes="", **self._since(got, row["waits"]), **changes)
        return said

    def _news(self, row, t, around):
        """The rules that didn't speak when the owner last saw the line: it shows them, and the next yes goes through. "" when none."""
        codes = json.loads(row["codes"])
        new = [r for r in why(t, around) if r.gives and r.code not in codes]
        return self._anew(row, "; ".join(r.told for r in new), codes=json.dumps(codes + [r.code for r in new])) if new else ""

    def _known(self):
        try:
            return self.fresh()
        except NotKnown as e:
            raise Conflict(str(e)) from e

    def _let_go(self, row, known):
        """The owner's yes to one that stays: what kept it ends here. "" or why not."""
        facts, around = known
        t = facts.titles.get(row["guid"])
        t = t and self.whole(t)
        if not t or not t.units:
            return self._end(row, "off", "its .nfo file can't be read" if t else "it isn't in Plex any more")
        if reasons := [r for r in why(t, around, OWNERS) if not r.asks]:
            return self._end(row, "off", reasons[0].told)
        if not t.pool and not self.move:
            return "it can't be moved out of your own folder now"
        if said := self._news(row, t, around):
            return said
        if t.pool:
            return self._agree(row, known)
        if (got := self.offload.ask({"folder": t.folder}))["state"] == "refused":
            return self._end(row, "refused", "; ".join(got["why"]))
        self._free(row, at := self.clock.clock())
        self._save(row, state="moving", yes="you", agreed=at, folder=t.folder, move=self.move.enqueue(t.folder, by="decider", to="automated")["id"])
        return ""

    def _agree(self, row, known):
        """Hands the title to the offload. Else why not, and the line says so too: it is off the list, or shows its new files."""
        facts, around = known
        t, ask, by_owner = facts.titles.get(row["guid"]), row["side"] == "ask", row["yes"] == "you"
        if not t:
            return self._end(row, "off", "it isn't in Plex any more")
        if not by_owner and (said := self._touched(row)):   # while Plex was read
            return self._end(row, "off", said)
        if reasons := [r for r in why(t, around, OWNERS if by_owner else row["waits"]) if not (ask and r.asks)]:
            return self._end(row, "off", reasons[0].told)
        if by_owner and (said := self._news(row, t, around)):
            return said
        if not t.pool:                                  # only after its move
            self._save(row, said="Plex doesn't show it in its new folder yet")
            return ""
        got = self.offload.ask({"folder": t.folder})
        if got["state"] == "refused":
            return self._end(row, "refused", "; ".join(got["why"]))
        moved = t.folder != row["folder"] and row["state"] != "moving"
        if moved or not same_files(_inside(got["files"], t.folder), _inside(json.loads(row["files"]), row["folder"])):
            said = "it moved, so look at its files again" if moved else "its files changed, so look at them again"
            return self._anew(row, "; ".join([said, *got["why"]]), got, folder=t.folder, units=len(t.units))
        # Saved first: after a restart tick() asks once more.
        by, at = row["yes"] or "week", row["agreed"] or self.clock.clock()
        self._save(row, state="agreed", said="", folder=t.folder, files=json.dumps(got["files"]), agreed=at, yes=by)
        named = {"title": got["title"]} if ask else {}
        got = self.offload.ask({"folder": t.folder, "confirm": True, "files": got["files"], "by": by, "why": row["why"], **named})
        if got["state"] == "refused":
            return self._end(row, "refused", "; ".join(got["why"]))
        if by_owner:                                    # not before: a yes that is refused ends nothing
            self._free(row, at)
        self._save(row, state=STATES[got["state"]])     # what the offload has heard of is never asked for again
        return ""

    def _free(self, row, at):
        """The owner's yes ends what kept it: what they moved to Visiting themselves, and for one that stays every other tag too. at: the yes's own
        time, by which _hold() knows them again."""
        for reason in {MOVED, *(t["reason"] for t in self._tags(row) if row["side"] == "ask")}:
            self.store.tag_end(row["guid"], reason, at)

    def _hold(self, row):
        """The yes came to nothing, so what it had ended keeps the title again."""
        for t in self.store.tags():
            if t["guid"] == row["guid"] and row["agreed"] and t["ended"] == row["agreed"]:
                self.store.tag_put(t["guid"], t["reason"], t["start"], t["until"], t["by"])

    def _job(self, row):
        """What the offload has of this yes, or None."""
        return next((j for j in self.offload.rows() if j["folder"] == row["folder"] and j["at"] >= row["agreed"] > 0), None)

    def _as_it_is(self, row):
        """The line at this moment: one that had begun may wait again, for the end of a stream say."""
        job = row["state"] == "going" and self._job(row)
        return {**row, "state": "sent"} if job and STATES.get(job["state"]) == "sent" else row

    def _stop(self, row):
        """Takes the yes back from the offload, if it has it. Conflict: it has begun."""
        if self._job(row):
            try:
                self.offload.ask({"folder": row["folder"], "stop": True})
            except ValueError as e:
                raise Conflict(str(e)) from e

    # -- by itself -------------------------------------------------------------------------
    def run(self, nap=time.sleep):
        """While choosing is off: else sunday.ChooseJob's thread does this."""
        while True:
            try:
                self.tick()
            except Exception as e:                      # its words could hold a title
                self.log(f"decider: the week's list failed ({type(e).__name__})")
            nap(60)

    def tick(self):
        """Every minute. Plex is asked only when a line is due, and once a day for the others."""
        with self._lock, later(self.store, LOOK_KEY, self.clock.clock()) as date:
            for row in self._open() if date else ():
                self.store.decider_week_set(row["id"], due=date(row["due"], _whole(row["waits"])))
        stage, known, unknown = self._stage(), None, ""
        try:
            known = self._home()
        except NotKnown as e:
            unknown = self._waits(e)
        except Exception as e:
            self.log(f"decider: what came home from the Trash: {type(e).__name__}: {e}")
        for row in self._open():
            try:
                step = self._step(row, stage, bool(date))
                if not step or unknown:                 # one question to Plex a minute, whatever the answer
                    continue
                known = known or self.fresh()
                self._unknown = ""
                with self._lock:
                    if self._row(row["id"]) == row and self.stage() == stage:       # Plex took its time
                        step(row, known)
            except NotKnown as e:
                unknown = self._waits(e)
            except Exception as e:                      # one line must not keep the others
                self.log(f"decider: {row['title']} on the week's list: {type(e).__name__}: {e}")

    def _waits(self, e):
        """Said once, however long it lasts."""
        if str(e) != self._unknown:
            self.log(f"decider: the week's list waits: {e}")
        self._unknown = str(e)
        return self._unknown

    def _step(self, row, stage, dated):
        """What is left to do with fresh facts; what needs none is done here. dated: the clock is set."""
        with self._lock:
            if self._row(row["id"]) != row:
                return None
            if row["state"] == "moving":
                return self._moving(row)
            job, now = self._job(row), self.clock.clock()
            state = STATES.get(job["state"], "refused") if job else row["state"]
            if job and row["state"] == "agreed" and row["yes"] == "you":        # a restart came before this
                self._free(row, row["agreed"])
            if job and state in ("off", "refused"):
                self._end(row, state, "; ".join(job["why"]) or "it was taken back")
            elif job and state == "sent" and (said := self._against(row, stage)):
                with suppress(Conflict):                # it began this very moment: the next look says so
                    self._stop(row)
                    self._end(row, "off", said)
            elif state != row["state"]:
                self._save(row, state=state, said="")
            elif not job and state in ("sent", "going"):        # put back, deleted or stopped there before this looked again
                self._end(row, "off", "it isn't in the Trash any more")
            elif not job:
                if said := self._touched(row):
                    self._end(row, "off", said)
                elif dated:
                    return self._due(row, stage, now)
        return None

    def ask_again(self, folders):
        """The minute's look at the line of one yes, right before the mover begins with its folders: the last minute may have changed it."""
        with self._lock:
            for row in self._open():
                if row["folder"] in folders:
                    self._step(row, self.stage(), False)

    def _against(self, row, stage):
        """What speaks against a yes that waits, or "". The owner's own is minded by no stage."""
        if row["yes"] != "you" and stage != "auto":
            return TURNED_OFF if stage == "off" else BY_ITSELF
        return self._touched(row) or "; ".join(self.offload.ask({"folder": row["folder"], "again": True})["why"])

    def _moving(self, row):
        """The library move first: queued | running | moved | refused | failed."""
        job = self.move and self.move.view(row["move"])
        if job and job["state"] == "moved":
            if not (said := self._touched(row)):
                return self._agree
            self._end(row, "off", said)
        elif job and job["state"] in ("queued", "running"):
            if (job["note"] or "") != row["said"]:
                self._save(row, said=job["note"] or "")
        elif self.move:
            self._end(row, "refused", job and job["error"] or "its move came to nothing")
        return None

    def _due(self, row, stage, now):
        """The step for a line that the offload doesn't have yet."""
        alone = stage == "auto" and all(f["path"].startswith(row["folder"] + "/") for f in json.loads(row["files"]))     # in two folders: only with the owner's yes
        if stage == "off" and row["by"] == "ai":
            self._end(row, "off", TURNED_OFF)
        elif row["state"] == "asked":
            if now >= row["at"] + WEEK_S:
                self._end(row, "off", "no answer, so it stays")
        elif row["state"] == "agreed":                    # the offload never heard of that yes
            if stage == "auto" or row["yes"] == "you" and (stage == "ask" or row["by"] == "you"):
                return self._agree
            self._end(row, "off", BY_ITSELF if stage == "ask" else TURNED_OFF)
        elif alone and now >= row["due"]:
            return self._agree if self._fits(row) else None
        elif not alone and now >= row["at"] + WEEK_S:
            self._end(row, "off", "nobody answered in time")
        elif now - row["looked"] >= DAY:
            return self._look
        return None

    def _tags(self, row):
        """The tags that keep it now; one that only the AI set gives way, and what the owner moved here waits for their yes to a line they added."""
        today, known = self.clock.now().date().isoformat(), row["state"] == "listed" and MOVED in json.loads(row["codes"])
        return [t for t in self.store.tags() if t["guid"] == row["guid"] and not t["ended"] and t["reason"] != LONGER and not (known and t["reason"] == MOVED)
                and (not t["until"] or t["until"] >= today)]

    def _touched(self, row):
        """What happened since it was listed, by the play log and the tags alone."""
        if self.store.played_since(row["guid"], row["at"]):
            return "it was played"
        return "it stays now" if row["state"] != "asked" and self._tags(row) else ""

    def _fits(self, row):
        """In what may leave in a week without the owner's yes to it. One title bigger than that may leave alone."""
        size, units = self.spent()
        return row["waits"] in WAITING or not units or size + _bytes(row) <= WEEK and units + row["units"] <= UNITS

    def _look(self, row, known):
        facts, around = known
        t = facts.titles.get(row["guid"])
        reasons = [r for r in why(t, around, row["waits"]) if r.code not in json.loads(row["codes"])] if t else []
        if reasons or not t:
            self._end(row, "off", reasons[0].told if reasons else "it isn't in Plex any more")
        else:
            self._save(row, looked=self.clock.clock())


def _whole(waits):
    """How long a line has before it goes by itself."""
    return EARLY_S if waits in WAITING else WEEK_S


def _bytes(row):
    return sum(f["size"] for f in json.loads(row["files"]))


def _begins(side):
    return "asked" if side == "ask" else "listed"


def _inside(files, folder):
    return [{**f, "path": f["path"].removeprefix(folder)} for f in files]


def _not_now(row):
    return {"moving": "it is being moved out of your own folder", "going": "it has begun", "gone": "it is offloaded already", **dict.fromkeys(AGREED, "you agreed to it already")}.get(row["state"], "it is off the list")


def _shown(row):
    """early: a rule gave way to what waits for the room."""
    codes = json.loads(row["codes"])
    return {**{k: row[k] for k in ("id", "side", "at", "guid", "folder", "title", "by", "waits", "why", "state", "said", "due", "yes")},
            "state": "agreed" if row["state"] in AGREED else row["state"],
            "files": json.loads(row["files"]), "bytes": _bytes(row), "codes": codes, "early": bool(codes)}
