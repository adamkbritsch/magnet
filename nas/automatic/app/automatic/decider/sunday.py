"""Sunday night: the AI is asked what may leave, and its picks go on the week's list. Nothing leaves from here; week.py has the list.

It is asked three times about the same titles, each time in another order, and what two of the answers have counts. choose.py settles
beforehand what may stand on a page, and afterwards how much of the picks is needed. A volume over 95% is asked about on any night, for
letting go only. When the picks don't bring it under that, a second question adds the titles whose rules give way to it."""
import os
import random
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from ..nfo.writer import attention_clear
from .ask import Session, notice
from .check import AGREE, picks_check, vote
from .choose import GB, WEEK, after, kept, leaves, lists, room, staying
from .clock import US_DAYS, today_line
from .facts import ASKED, Facts, NotKnown
from .goal import EXTRA_RUN
from .page import form_for, numbered, page, system_text
from .stays import LONGER, Around

STATE, NOTICE = "decider.choose", "decider-room"
START, LAST, AGAIN_S = "04:30", "10:00", 30 * 60        # without the AI or Plex it is tried again until LAST, then the next night
ASKS, ROUNDS = 3, 3
LET_GO = {"let_go"}
TICK_S = 60
TOO_FEW = "too few answers could be used"


class Away(Exception):
    """The AI or Plex can't be asked now; its words say why."""


@dataclass
class Run:
    """What one run's questions share, and how far it got."""
    facts: Facts
    around: Around
    today: str              # the page's line
    words: list             # the owner's own lines
    counted: list
    system: tuple           # system_text's
    until: float | None     # the epoch after which an answer is of no use
    ai: Session
    volumes: list = field(default_factory=list)     # as they are once everything on the list has left
    taken: set = field(default_factory=set)         # the guids that aren't asked about again
    listed: int = 0
    few: bool = False       # a question had too few usable answers


def nearly_full(volumes):
    """Those over 95%, with what has to leave until they are under it again."""
    return [replace(v, goal=EXTRA_RUN) for v in volumes if v.full > EXTRA_RUN]


class ChooseJob:
    def __init__(self, store, asker, clock, fresh, goals, week, viewer, ready, log, *, private, days="", rng=None):
        """fresh: around.Surroundings. goals: goal.Goals. week: week.Week. viewer, ready, private and days as in rows.RowsJob."""
        self.store, self.asker, self.clock, self.fresh, self.goals, self.week = store, asker, clock, fresh, goals, week
        self.viewer, self.ready, self.log, self.private = viewer, ready, log, private
        self.days, self.rng = days or US_DAYS, rng or random.Random()
        self._busy = threading.Lock()

    def run(self, nap=time.sleep):
        while True:
            for step in (self.week.tick, self.tick):        # first what is due: then its titles are no longer in the way
                try:
                    step()
                except Exception as e:                      # its words could hold a title
                    self.log(f"decider: choosing what may leave failed ({type(e).__name__})")
            nap(TICK_S)

    @property
    def running(self):
        return self._busy.locked()

    # -- when ------------------------------------------------------------------------------
    def _state(self):
        return self.store.get(STATE) or {}

    def _save(self, **changes):
        self.store.update(STATE, lambda state: {**(state or {}), **changes})

    def _sunday(self):
        """The Sunday this week began with. Its run is made up for when that night had none."""
        today = self.clock.now().date()
        return (today - timedelta(days=(today.weekday() + 1) % 7)).isoformat()

    def tick(self):
        state = self._state()
        night = self.clock.due(START, LAST, state.get("night", ""))
        if self.week.stage() == "off" or not night or self.clock.clock() < state.get("next", 0):
            return
        whole = state.get("week") != self._sunday()
        if (whole or nearly_full(self._volumes())) and self._busy.acquire(blocking=False):
            try:
                self._night(night, whole)
            finally:
                self._busy.release()

    def _night(self, night, whole):
        self._save(night=night, at=self.clock.clock(), result="it broke off")       # before the first question: a crash asks nothing twice
        result, more = "", {}
        try:
            result = self._choose(whole, night, self.clock.at(LAST))
            more = {"week": self._sunday()} if whole and result != TOO_FEW else {}
        except Away as e:
            result, more = str(e), {"night": "", "next": self.clock.clock() + AGAIN_S}
        self._save(result=result, **more)
        self.log(f"decider: what may leave: {result}")

    def settled(self):
        """Nothing more is asked about what may leave in this night, for now."""
        return self.week.stage() == "off" or not self.running and self._state().get("night") == self.clock.now().date().isoformat()

    def start(self, path=None):
        """By the owner's hand, for every volume or for one: "" or why not. The week's own run comes all the same."""
        if self.week.stage() == "off":
            return "choosing what may leave is switched off"
        if path is not None:
            volume = next(iter(self._volumes(path)), None)
            if not volume:
                raise ValueError("there is no such volume")
            if not volume.must_leave:
                now = nearly_full([v for v in self.goals.volumes() if v.path == path])
                return f"{(volume.free - now[0].free) / GB:,.0f} GB of it is in the Trash: delete it there to make room now" if now else "there is room on it"
        if why := self.ready():
            return why
        if not self._busy.acquire(blocking=False):
            return "it is being asked already"
        threading.Thread(target=self._by_hand, args=(path,), name="choose-by-hand", daemon=True).start()
        return ""

    def _by_hand(self, path):
        at, result = self.clock.clock(), "it broke off"
        try:
            result = self._choose(path is None, path=path)
        except Away as e:
            result = str(e)
        except Exception as e:                              # its words could hold a title
            self.log(f"decider: choosing by hand failed ({type(e).__name__})")
        finally:
            self._save(by_hand={"at": at, "result": result})
            self._busy.release()

    def status(self):
        state, now = self._state(), self.clock.now()
        today, week = now.date(), self._sunday()
        coming = date.fromisoformat(week) + timedelta(days=7)
        if state.get("week") != week:
            coming = today + timedelta(days=now.strftime("%H:%M") >= LAST or state.get("night") == today.isoformat())
        return {"running": self.running, "last": {"at": state["at"], "result": state["result"]} if "at" in state else None,
                "by_hand": state.get("by_hand"), "next": coming.isoformat()}

    # -- the questions ---------------------------------------------------------------------
    def _volumes(self, path=None):
        """As they will be once the Trash has deleted what is in it: nothing more leaves for that room."""
        held = self.week.holds()
        return [replace(v, free=v.free + held.get(v.path, 0)) for v in self.goals.volumes() if path in (None, v.path)]

    def _full(self, volume):
        """Percent, as its disk is now, the Trash included."""
        return next((v.full for v in self.goals.volumes() if v.path == volume.path), volume.full)

    def _choose(self, whole, night="", until=None, path=None):
        """What came of it, in words. whole: the week's run, with every part of the form; else for letting go only. night: the date it is
        kept under, beside what the plain rule would have picked. path: for this volume alone."""
        try:
            run = self._run(until)
            self.goals.expect(self.fresh.ahead(run.facts))
            disk, run.taken = self._volumes(path), self.week.leaving()
            run.volumes = after(disk, [run.facts.titles[g] for g in run.taken if g in run.facts.titles])
            may_go = self._first(run, whole, night, path)
            self._again(run)
        except Away as e:
            for v in nearly_full(self._volumes(path))[:1]:
                self._tell(f"{_named(v)} is {self._full(v):.0f}% full, and the AI can't be asked what may leave: {e}.")
            raise
        self._say(run, disk, may_go, path)
        if run.listed:
            return f"{run.listed} on the list"
        return TOO_FEW if run.few else "nothing was picked" if any(v.must_leave for v in run.volumes) else "every volume has its room"

    def _run(self, until):
        if why := self.ready():
            raise Away(why)
        try:
            facts, around = self.fresh()
        except NotKnown as e:
            raise Away(str(e)) from e
        try:
            words, counted, _, _ = self.viewer()
        except ASKED as e:
            raise Away(f"Plex doesn't answer ({type(e).__name__})") from e
        return Run(facts, around, today_line(self.clock.now().date(), self.days), words, counted, system_text("choose", self.private), until, self.asker.session())

    def _first(self, run, whole, night, path):
        """The titles no rule speaks for. The week's limit holds, but not for what brings a volume under 95% again. The rows of "May go"."""
        limited, spent = whole or path, self.week.planned()
        volumes = run.volumes if limited else nearly_full(run.volumes)
        week = max(0, WEEK - spent) if limited else sum(v.must_leave for v in volumes)
        rows = lists(run.facts, volumes, run.around, taken=run.taken) if week else {}
        may_go = rows.get("may_go", [])
        if whole and (some := staying(run.facts, volumes, run.around, self.fresh.whole, self.week.asked(), moves=bool(self.week.move))):
            rows["staying"] = some
        got = self._ask(run, "", volumes, rows, None if whole else LET_GO, "", week)
        paper, only_shown = self.week.stage() == "paper", []
        for p in got.get("keep_longer", ()):
            t, until = run.facts.titles[p["guid"]], self._keep(p, paper)
            run.facts.titles[t.guid] = replace(t, tags=(*t.tags, (LONGER, until)))
            only_shown.append({"guid": t.guid, "folder": t.folder, "title": t.title, "weeks": p["weeks"], "until": until, "why": p["why"]})
        if whole:
            self.week.on_paper(only_shown if paper else [])
        if not paper:                                       # there no yes could do anything
            for p in _picked(got.get("ask_about"), rows.get("staying", [])):
                self.week.ask(p)
        picks = _picked(got.get("let_go"), may_go)
        if night and whole:
            plain = [[r["guid"], r["title"], r["year"]] for r in leaves(may_go, volumes, WEEK, spent)]
            self.store.decider_order_put(night, "leave", "", plain, [p["guid"] for p in picks])
        while some := leaves(_left(picks, run), nearly_full(run.volumes), week=None):       # once more when one of them was refused
            self._put(run, some, "C")
        if limited:
            self._put(run, leaves(_left(picks, run), run.volumes, WEEK, spent), "")
        return may_go

    def _again(self, run):
        """The second question, for what is still over 95%; about the rest once more, as long as that brings something."""
        for n in range(1, ROUNDS + 1):
            tight = nearly_full(run.volumes)
            rows = lists(run.facts, tight, run.around, "C", run.taken) if tight else {}
            got = self._ask(run, f"again {n}", tight, rows, LET_GO, "C", None)
            picks = _picked(got.get("let_go"), [r for some in rows.values() for r in some])
            if not self._put(run, leaves(picks, tight, week=None), "C"):
                break

    def _ask(self, run, part, volumes, rows, only, waits, week):
        """{a part of the form: the picks at least two answers have}."""
        if not rows:
            return {}
        answers, ours = [], kept(run.facts.own)
        for n in range(1, ASKS + 1):
            some = numbered(rows, self.rng)
            text = page("choose", run.today, (run.words, run.counted), some, {"Room": room(volumes, waits, week), "Kept for good": ours}, only)
            got = run.ai.ask("choose", f"{part} {n} of {ASKS}".strip(), run.system[0], text, form_for("choose", some, only),
                             picks_check("choose", some, only, bool(run.words), [r["title"] for r in ours[1]]), run.system[1], until=run.until)
            if run.ai.over or got is None and not run.ai.unusable:
                raise Away(run.ai.why)
            answers += [got] if got else []
        run.few = run.few or len(answers) < AGREE
        return vote(answers)

    def _put(self, run, picks, waits):
        """How many of them are on the list now."""
        listed = self.week.put(picks, waits)
        run.volumes = after(run.volumes, [run.facts.titles[g] for g in listed])
        run.taken = run.taken | {p["guid"] for p in picks}
        run.listed += len(listed)
        return len(listed)

    def _keep(self, pick, paper=False):
        """The last day it is kept longer. What was there already is never cut short. paper: it gets no mark, which would hold for weeks."""
        guid, today = pick["guid"], self.clock.now().date()
        until = (today + timedelta(weeks=pick["weeks"])).isoformat()
        had = next((t["until"] for t in self.store.tags() if t["guid"] == guid and t["reason"] == LONGER and not t["ended"]), until)
        if not had or had > until:
            return had
        if paper:
            return until
        self.store.tag_put(guid, LONGER, today.isoformat(), until, "ai")
        return until

    # -- what the owner hears --------------------------------------------------------------
    def _say(self, run, disk, may_go, path):
        """One notice when a volume stays too full, or over its goal with nothing that may leave."""
        held = self.week.holds()
        for v in nearly_full(run.volumes)[:1]:
            return self._tell(f"{_named(v)} is {self._full(v):.0f}% full, and what may leave there isn't enough.")
        for v in disk:
            if nearly_full([replace(v, free=v.free - held.get(v.path, 0))]) and not nearly_full([v]):
                return self._tell(f"{_named(v)} is {self._full(v):.0f}% full, and {held[v.path] / GB:,.0f} GB of that is in the Trash. Delete it there to make room now.")
        going = {r["shelf"] for r in may_go}
        leaving = {t.volume for g in run.taken if (t := run.facts.titles.get(g))}
        for v in run.volumes:
            if v.must_leave and v.shelf not in going and v.path not in leaving:
                return self._tell(f"{_named(v)} is over its goal of {v.goal}%, and every title there stays.")
        if path is None:
            attention_clear(self.store, NOTICE)

    def _tell(self, detail):
        notice(self.store, NOTICE, "A volume is too full", detail, self.clock.clock)


def _named(volume):
    return os.path.basename(volume.path)


def _left(picks, run):
    return [p for p in picks if p["guid"] not in run.taken]


def _picked(picks, rows):
    """The picks as rows of the list, with the AI's line of why."""
    by = {r["guid"]: r for r in rows}
    return [{**by[p["guid"]], "why": p["why"]} for p in picks or ()]
