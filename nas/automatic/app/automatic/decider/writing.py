"""The AI's own message: when it may write one, and what the owner did with it. message.py has the page and the check.

A message changes nothing by itself. An answer becomes one of the owner's own lines, which every later page has; closing it says nothing."""
import json
import random
import threading
import time
from collections import Counter
from datetime import date, timedelta

from .clock import US_DAYS, today_line
from .facts import ASKED
from .message import form, front_rows, key, kinds, message_check, message_page, record, standing, stands_out, system_text, with_ids
from .page import age, one_line
from .rows import KEPT, STOOD
from .service import NO_ANSWER, NOT_ASKED, Conflict
from .sunday import START as CHOOSING
from .taste import last_two_weeks, lately_row

STATE, WRITES = "decider.message", "decider.write"      # the second: "Write to me", on until the owner switches it off
START, LAST, AGAIN_S = "04:05", "10:00", 30 * 60        # after the rows; without the AI or Plex it is tried again until LAST
TRIES = 3
HAD, NAMED = timedelta(days=183), 10                    # so long a message counts as had, and so many of the last are on the page
PAUSE = timedelta(days=28)                              # from the last one, once two in a row were closed
QUIET, WROTE = "nothing stands out", "it wrote to you"
TICK_S = 60


class Away(Exception):
    """The AI or Plex can't be asked now; its words say why."""


class Writing:
    def __init__(self, store, asker, clock, viewer, played, ready, known, log, *, choose=None, days="", rng=None):
        """viewer() -> (the owner's words, the counted lines, ...); played() -> (their plays of a year, {guid: title with genres}), and both
        raise when Plex doesn't answer; ready(ask=True) -> "" or why nothing may be asked, without a question to Plex when ask is False;
        known: known.Known; choose: sunday.ChooseJob, or None when it is off; days: today_line's."""
        self.store, self.asker, self.clock, self.viewer, self.played = store, asker, clock, viewer, played
        self.ready, self.known, self.log, self.choose = ready, known, log, choose
        self.days, self.rng = days or US_DAYS, rng or random.Random()
        self._busy, self._lock = threading.Lock(), threading.Lock()

    def run(self, nap=time.sleep):
        while True:
            try:
                self.tick()
            except Exception as e:                          # its words could hold a title
                self.log(f"decider: the AI's message failed ({type(e).__name__})")
            nap(TICK_S)

    @property
    def running(self):
        return self._busy.locked()

    def writes(self):
        return self.store.get(WRITES) is not False

    # -- when ------------------------------------------------------------------------------
    def _state(self):
        return self.store.get(STATE) or {}

    def _save(self, **changes):
        self.store.update(STATE, lambda state: {**(state or {}), **changes})

    def _waits(self):
        """Why no message may be written now, or ""."""
        if any(m["done"] is None for m in self.store.decider_messages()):
            return "its last message waits for you"
        return "another question waits for you" if self.choose and self.choose.week.asks() else ""

    def _pause(self, night):
        last = self.store.decider_messages()[:2]
        if len(last) == 2 and not any(m["answer"] for m in last) and date.fromisoformat(night) - date.fromisoformat(last[0]["night"]) < PAUSE:
            return "you closed its last two, so it writes every fourth week only"
        return ""

    def _coming(self, last, rest):
        """The epoch of the first Sunday's run from then on. What may leave is asked about first, when that is on."""
        start = CHOOSING if self.choose and self.choose.week.stage() != "off" else START
        return self.clock.coming(start, LAST, last, sundays=True, rest=rest)

    def next_run(self):
        """The epoch of the week's next run: now, while it is due. tick goes by it too."""
        state = self._state()
        return self._coming(state.get("night", ""), state.get("next", 0))

    def _next(self):
        """When it may write next by itself, or None: as things are now, the AI wouldn't be asked. The owner looks at it, so Plex isn't
        asked: its last answer counts, and before the first one there is none."""
        if not self.writes() or self.ready(ask=False) not in ("", NO_ANSWER) or self._waits():
            return None
        at = self.next_run()
        while self._pause(self.clock.iso(at)[:10]):
            at = self._coming("", at + 86400)
        return self.clock.iso(at)

    def tick(self):
        if self.writes() and self.ready(ask=False) == NOT_ASKED:
            self.ready()                                    # for _next
        if not self.writes() or self.next_run() > self.clock.clock() or self.choose and not self.choose.settled():
            return
        if self._busy.acquire(blocking=False):
            try:
                self._night(self.clock.now().date().isoformat())
            finally:
                self._busy.release()

    def _night(self, night):
        self._save(night=night, at=self.clock.clock(), result="it broke off")       # before the question: a crash asks nothing twice
        more = {}
        try:
            result = self._waits() or self._pause(night) or self._write(self.clock.at(LAST))
        except Away as e:
            result, more = str(e), {"night": "", "next": self.clock.clock() + AGAIN_S}
        self._save(result=result, **more)
        self.log(f"decider: the AI's message: {result}")

    def _by_hand(self):
        at, result = self.clock.clock(), "it broke off"
        try:
            result = self._write()
        except Away as e:
            result = str(e)
        except Exception as e:                              # its words could hold a title
            self.log(f"decider: the AI's message by hand failed ({type(e).__name__})")
        finally:
            self._save(by_hand={"at": at, "result": result})
            self._busy.release()

    # -- the question ----------------------------------------------------------------------
    def _write(self, until=None):
        """What came of it, in words."""
        if why := self.ready():
            raise Away(why)
        try:
            words, counted, *_ = self.viewer()
            plays, titles = self.played()
        except ASKED as e:
            raise Away(f"Plex doesn't answer ({type(e).__name__})") from e
        now, today = self.clock.clock(), self.clock.now().date()
        stood = {night: rows for night, rows in (self.store.get(STOOD) or {}).items() if night >= (today - KEPT).isoformat()}
        found = self.known.many(t[1] for rows in stood.values() for some in rows.values() for t in some)
        rows = standing(stood, plays, titles, {i: one.genres for i, one in found.items()}, self.clock)
        recent, before = last_two_weeks(plays, titles, now), self.store.decider_messages()
        out = stands_out(kinds(rows), words, [m["title"] for m in before if m["at"] > now - HAD.total_seconds()],
                         Counter(t["genres"][0] for t, _, finished in recent if finished and t["genres"]))
        if not out:
            return QUIET
        front, lately = with_ids([front_rows(rows, out), [{"key": key(t), **lately_row(t, finished)} for t, _, finished in recent]], self.rng)
        by_id = {row["id"]: row for row in (*lately, *front)}
        page = message_page(today_line(today, self.days), (words, counted), out, front, record(rows), lately,
                            [{"when": f"{age(m['at'], now)} ago".replace("today ago", "today"), "title": m["title"], "their answer": m["answer"] or "closed it"} for m in before[:NAMED]])
        check = message_check(page, {i: row["title"] for i, row in by_id.items()}, [genre for genre, _ in out], [m["title"] for m in before[:NAMED]], self.days)
        system, versions = system_text()
        ai = self.asker.session()
        got = ai.ask("message", "", system, page, form(by_id), check, versions, until=until, tries=TRIES)
        if got is None and not ai.unusable:
            raise Away(ai.why)
        if got is None:
            return "no answer could be used"
        if got["send"] == "nothing":
            return "it had nothing to say"
        self._keep(got, [by_id[i]["key"] for i in got["titles"]], [*titles.values(), *rows])
        return WROTE

    def _keep(self, got, named, known):
        """known: rows with a kind, title, year and IMDb id, and Plex's id where it stood in front."""
        about = {key(t): {"id": t.get("id"), "imdb": t["imdb"], "title": one_line(t["title"]), "year": t["year"], "kind": t["kind"]} for t in known if t["title"]}
        model = self.store.decider_runs("message", limit=1)[0]["model"]
        self.store.decider_message_add(at=self.clock.clock(), night=self.clock.now().date().isoformat(), model=model, title=got["title"],
                                       text=json.dumps(got["text"]), titles=json.dumps([about[k] for k in named]), answers=json.dumps(got["answers"]))

    # -- the owner's side ------------------------------------------------------------------
    def view(self):
        state, messages = self._state(), self.store.decider_messages()
        waits, models = next((m for m in messages if m["done"] is None), None), {}
        for m in reversed(messages):
            one = models.setdefault(m["model"], {"model": m["model"], "messages": 0, "answered": 0, "closed": 0})
            one["messages"] += 1
            one["answered"] += bool(m["answer"])
            one["closed"] += m["done"] is not None and not m["answer"]
        return {"write": self.writes(), "running": self.running, "last": {"at": state["at"], "result": state["result"]} if "at" in state else None,
                "by_hand": state.get("by_hand"), "next": self._next(), "models": list(models.values()),
                "message": {k: waits[k] for k in ("id", "at", "title", "text", "titles", "answers", "seen")} if waits and self.writes() else None}

    def allow(self, body):
        """"Write to me"."""
        if not isinstance(body, dict) or type(body.get("write")) is not bool:
            raise ValueError("write is true or false")
        self.store.put(WRITES, body["write"])
        return self.view()

    def act(self, body):
        """{"do": "seen" | "close", "id"}, {"do": "answer", "id", "answer": the button's words}, or {"do": "now"}: the AI is asked now,
        through the checks of every Sunday."""
        do = body.get("do") if isinstance(body, dict) else None
        if do == "now":
            self._now()
        elif do in ("seen", "close", "answer"):
            with self._lock:
                self._done(do, body.get("id"), body.get("answer"))
        else:
            raise ValueError("do must be one of seen, answer, close, now")
        return self.view()

    def _now(self):
        if why := ("" if self.writes() else "writing to you is switched off") or self._waits() or self.ready():
            raise Conflict(why)
        if not self._busy.acquire(blocking=False):
            raise Conflict("it is being asked already")
        threading.Thread(target=self._by_hand, name="message-by-hand", daemon=True).start()

    def _done(self, do, which, answer):
        m = next((m for m in self.store.decider_messages() if type(which) is int and m["id"] == which), None)
        if not m:
            raise ValueError("no such message")
        if do == "answer" and answer not in m["answers"]:
            raise ValueError("the answer is one of its two")
        if m["done"] is not None:
            raise Conflict("it is answered already" if m["answer"] else "it is closed already")
        now = self.clock.clock()
        done = {} if do == "seen" else {"done": now, "answer": answer if do == "answer" else ""}
        self.store.decider_message_set(which, seen=m["seen"] or now, **done)
