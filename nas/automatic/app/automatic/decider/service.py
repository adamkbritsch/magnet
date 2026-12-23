"""The AI's place in the service: which one is connected, its test, and what a screen can ask about it.

Nothing here decides anything. ready() is the gate in front of every job that asks the AI."""
import json
import os
import secrets
import threading
import time
from dataclasses import asdict, replace

from .ask import TEST_JOB, TIME_LIMIT_S, TOKENS
from .connect import CONNECTION, Connection, at_home, load, normal_address, save
from .styles import Fault

COMPANY = ("This AI belongs to a company. Every page goes to it: what you watched, the titles on the lists, and your own lines about your "
           "taste. A free service may keep them or train on them. Unless it is free, every run costs you money. The monthly limit stops it.")
TEST = "decider.test"
STEPS = ("key", "form", "long")
MAX_TOKENS, LONG_ANSWER = 6_000, 16_000         # the second for a model that thinks before it answers
REQUESTS_A_NIGHT, NIGHTS = 8, 30                # what the month's figure counts with
NOT_TAKEN = (400, 422)
SHAPES = [{"shape": shape, "temperature": temperature, "limit": limit} for shape in ("json_schema", "json_object")
          for temperature in (True, False) for limit in ("max_tokens", "max_completion_tokens")]

with open(os.path.join(os.path.dirname(__file__), "forms", "test.json"), encoding="utf-8") as f:
    TRIAL = json.load(f)                        # made-up titles
IDS = range(1, len(TRIAL["tonight"]) + 1)
SHORT_FORM = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
TRIAL_FORM = {"type": "object", "additionalProperties": False, "required": ["first", "note"], "properties": {
    "first": {"type": "array", "minItems": 0, "maxItems": 10, "items": {"type": "integer", "enum": list(IDS)}}, "note": {"type": "string"}}}


class Conflict(Exception):
    """The API's 409."""


def _table(head, columns, rows):
    return "\n".join([f"# {head}", "", " | ".join(columns), *rows, "", ""])


def trial_pages():
    """(the page of 40 titles, the longest page there will be)."""
    page = _table("Tonight's list", TRIAL["columns"], [f"{i} | {row}" for i, row in zip(IDS, TRIAL["tonight"])]) + (
        '# Your form\n\nAnswer with one JSON object in this shape, and nothing around it:\n\n{"first": [7, 22, 15], "note": "..."}\n\n'
        "- `first`: the ids of the ten best titles for tonight, in order. No id twice.\n- `note`: one short line about the list.\n")
    return page, "".join(_table(a["head"], a["columns"], a["rows"]) for a in TRIAL["above"]) + page


def fits_trial(text):
    try:
        got = json.loads(text)
    except ValueError:
        return None, ["not JSON"]
    if not (isinstance(got, dict) and set(got) == {"first", "note"} and isinstance(got["first"], list) and isinstance(got["note"], str)
            and all(type(i) is int for i in got["first"])):
        return None, ["wrong shape"]
    return got, []


def check_trial(text):
    got, why = fits_trial(text)
    if got and not set(got["first"]) <= set(IDS):
        return None, ["an id that isn't on the list"]
    if got and len(set(got["first"])) < len(got["first"]):
        return None, ["an id twice"]
    return got, why


def _whole(value, least, most, what):
    if type(value) is not int or not least <= value <= most:
        raise ValueError(f"{what} is a whole number from {least:,} to {most:,}")
    return value


class Decider:
    def __init__(self, store, keys, asker, clock, *, zone, rows, libraries, sections, log):
        """zone: the owner's time zone as it was set, "" = none; rows: the switch for the two rows; libraries: Plex library
        names; sections() -> {name: Plex's number}, and it may raise."""
        self.store, self.keys, self.asker, self.clock, self.log = store, keys, asker, clock, log
        self.zone, self.rows, self.libraries, self.sections = zone, rows, tuple(libraries), sections
        self.testing = ""               # the id of the connection whose test is running
        self._lock = threading.Lock()

    def _test_of(self, conn):
        test = self.store.get(TEST) or {}
        return test if test.get("connection") == conn.id else {}

    def ready(self):
        """"" when a job may ask the AI, or why not."""
        conn = load(self.store)
        if conn is None:
            return "no AI is connected"
        test = self._test_of(conn)
        if not test.get("passed"):
            return "its test hasn't passed"
        if test["key"] != self.keys.id(conn.address):
            return "the key changed since its test"
        if not self.zone:
            return "no time zone is set"
        if not self.libraries:
            return "no library is named"
        try:
            known = self.sections()
        except Exception:               # whatever Plex's client raises: the job can't run without it
            return "Plex doesn't answer"
        return next((f"Plex has no library called {name}" for name in self.libraries if name not in known), "")

    def status(self):
        conn, rows, month = load(self.store), self.store.get("decider.rows"), self.clock.month()
        shown = None
        if conn:
            test = self._test_of(conn)
            running = self.testing == conn.id
            shown = {"style": conn.style, "address": conn.address, "model": conn.model, "home": conn.home, "key": bool(self.keys.id(conn.address)),
                     "test": {"running": running, **{k: test.get(k) for k in ("passed", "at", "steps", "month")}} if test or running else None}
        return {"rows": {"on": self.rows, "why_not": self.ready(), "last": {"night": rows["last"], "result": rows.get("result")} if rows else None},
                "connection": shown, "tokens": {"month": month, "used": self.asker.used(), "limit": conn.tokens_month if conn else 0},
                "timezone": self.zone}

    def connect(self, body):
        """The owner's new connection. The one before it, and its test, count no more."""
        if not isinstance(body, dict):
            raise ValueError("a connection has a style, an address and a model")
        style, address, model = (body.get(k) if isinstance(body.get(k), str) else "" for k in ("style", "address", "model"))
        if style not in ("openai", "claude"):
            raise ValueError("the style is openai or claude")
        address, model = normal_address(address), model.strip()
        if not model or not model.isprintable():
            raise ValueError("a model's name is needed")
        max_tokens = _whole(body.get("max_tokens", MAX_TOKENS), 1_000, 100_000, "max_tokens")
        tokens_month = _whole(body.get("tokens_month", 0), 0, 10 ** 12, "tokens_month")
        home = at_home(address)
        if not home:
            if not address.startswith("https://"):
                raise ValueError("an address outside your home begins with https://")
            if not tokens_month:
                raise ValueError("an AI outside your home needs a monthly limit (tokens_month)")
            if body.get("agreed") is not True:
                raise Conflict(COMPANY)
        save(self.store, Connection(secrets.token_hex(8), style, address, model, home, max_tokens=max_tokens, tokens_month=tokens_month))
        self.log("decider: a new AI is connected; it is asked for nothing before its test has passed")
        return self.status()

    # ---- the test ----
    def start_test(self):
        conn = load(self.store)
        if conn is None:
            raise Conflict("no AI is connected")
        with self._lock:
            if self.testing:
                raise Conflict("a test is running")
            self.testing = conn.id
        threading.Thread(target=self._run_test, args=(conn,), name="decider-test", daemon=True).start()
        return {"running": True}

    def _run_test(self, conn):
        key, steps, start = self.keys.id(conn.address), {}, time.monotonic()
        month = 0

        def end(name, why):
            nonlocal start
            steps[name] = {"ok": not why, "seconds": round(time.monotonic() - start, 1), "why": why}
            start = time.monotonic()
        try:
            settled, page, long_page = conn, *trial_pages()
            for name in STEPS:
                try:
                    if name == "key":
                        self._short_question(conn)
                        why = ""
                    elif name == "form":
                        settled, got = self._settle(conn, page)
                        month, why = (got.reply.tokens_in + got.reply.tokens_out) * REQUESTS_A_NIGHT * NIGHTS, got.why
                    else:
                        why = self._ask(settled, "long", long_page, TRIAL_FORM, fits_trial).why
                except Fault as fault:
                    why = fault.why
                end(name, why)
                if why:
                    break
        except Exception as e:                          # its words could hold what was sent
            self.log(f"decider: the test broke off ({type(e).__name__})")
            end(next(s for s in STEPS if s not in steps), "the test broke off")
        try:
            passed = len(steps) == len(STEPS) and all(s["ok"] for s in steps.values())
            for name in STEPS:
                steps.setdefault(name, {"ok": False, "seconds": 0, "why": "not asked"})
            at = self.clock.clock()
            if passed:
                tested = asdict(replace(settled, tested=at))
                self.store.update(CONNECTION, lambda now: tested if now and now["id"] == conn.id else now)
            self.store.put(TEST, {"connection": conn.id, "key": key, "passed": passed, "at": at, "steps": steps, "month": month})
            self.log(f"decider: the AI's test {'passed' if passed else 'did not pass'}")
        finally:
            self.testing = ""

    def _ask(self, conn, part, page, form, check):
        return self.asker.once(conn, TEST_JOB, part, "You answer with one JSON object and nothing around it.", page, form, check, {}, TIME_LIMIT_S)

    def _short_question(self, conn):
        """Raises the Fault of an address, key or model that is wrong. What the provider takes is the next step's question."""
        try:
            self._ask(conn, "key", 'Are you there? Answer with this JSON object: {"ok": true}', SHORT_FORM, lambda text: ({}, []))
        except Fault as fault:
            if fault.status not in NOT_TAKEN:
                raise

    def _settle(self, conn, page):
        """(the connection as this provider takes it, its answer). The first way of asking that it doesn't refuse; but a refusal
        can also mean "not now", so before a weaker way is kept, the full one is asked once more."""
        def ask(one):
            try:
                return self._ask(one, "form", page, TRIAL_FORM, check_trial)
            except Fault as fault:
                if fault.status not in NOT_TAKEN:
                    raise
                return fault
        ways = [replace(conn, **shape) for shape in (SHAPES if conn.style == "openai" else SHAPES[:1])]
        for way in ways:
            got = ask(way)
            if not isinstance(got, Fault):
                break
        else:
            raise got
        if way != ways[0]:
            again = ask(ways[0])
            if not isinstance(again, Fault):
                way, got = ways[0], again
        if got.reply.why == "cut off" and way.max_tokens < LONG_ANSWER:
            way = replace(way, max_tokens=LONG_ANSWER)
            got = self._ask(way, "form", page, TRIAL_FORM, check_trial)
        return way, got

    # ---- what was asked ----
    def runs(self, job=None, since=0.0, limit=50):
        return {"runs": self.store.decider_runs(job, since, min(max(limit, 1), 500))}
