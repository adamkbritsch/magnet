"""The AI's place in the service: which one is connected, its test, and what a screen can ask about it.

Nothing here decides anything. ready() is the gate in front of every job that asks the AI."""
import json
import os
import secrets
import stat
import threading
import time
from dataclasses import asdict, replace
from datetime import datetime

from ..nfo.writer import attention_clear
from .ask import NOTICE, TEST_JOB, TIME_LIMIT_S, TOKENS
from .check import fits, rows_check
from .connect import CONNECTION, Connection, at_home, load, normal_address, save
from .known import Known
from .message import answers, merged
from .page import columns, form_for, own_changed, own_shown, own_words, rows_page, system_text
from .styles import Fault
from .taste import by_genre, counted, lately, mine

COMPANY = ("This AI belongs to a company. Every page goes to it: what you watched, the titles on the lists, and your own lines about your "
           "taste. A free service may keep them or train on them. Unless it is free, every run costs you money. The monthly limit stops it.")
TEST, BEFORE = "decider.test", "decider.before"         # the second: what was connected until the owner took it away
ON_SCREEN = "in Plex within about 5 minutes after it is ordered, or after the stream ends"      # the script's own pace
JOBS = ("rows", "choose", "message")    # each has its own switch
STAGE, STAGES = "decider.stage", ("off", "paper", "ask", "auto")        # how far the week's list may go; on paper no title leaves
PRACTICE = "practice-only"               # a file in the private folder: while it is there, the list goes no further than paper
REST_S = {"later": 30 * 60, "stop": 86400}      # after a fault of that kind a job asks nothing for so long
STEPS = ("key", "form", "long")
MAX_TOKENS, LONG_ANSWER = 6_000, 16_000         # the second for a model that thinks before it answers
REQUESTS_A_NIGHT, NIGHTS = 8, 30                # what the month's figure counts with
NOT_TAKEN = (400, 422)
NO_ANSWER = "Plex doesn't answer"               # the one reason of ready() that can be over by the night
NOT_ASKED = "Plex wasn't asked yet"             # since the start, by anyone
YEAR_S = 365 * 86400
SHAPES = [{"shape": shape, "temperature": temperature, "limit": limit} for shape in ("json_schema", "json_object")
          for temperature in (True, False) for limit in ("max_tokens", "max_completion_tokens")]

with open(os.path.join(os.path.dirname(__file__), "forms", "test.json"), encoding="utf-8") as f:
    TRIAL = json.load(f)                        # made-up titles
SHORT_FORM = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}


class Conflict(Exception):
    """The API's 409."""


def _cells(head, lines):
    names = columns(head)
    return [dict(zip(names, [cell.strip() for cell in line.split(" | ")] + [""] * len(names))) for line in lines]


def trial():
    """(tonight's 40 rows, their page, the longest page there will be)."""
    rows = _cells("Tonight's list", [f"{i} | {line.removesuffix(' |')}" for i, line in enumerate(TRIAL["tonight"], 1)])
    rows = [{**row, "id": int(row["id"])} for row in rows]
    page = rows_page(TRIAL["today"], ([], TRIAL["counted"]), _cells("The last two weeks", TRIAL["lately"]), rows)
    above = ["\n".join([f"# {a['head']}", "", " | ".join(a["columns"]), *a["rows"]]) for a in TRIAL["above"]]
    return rows, page, "\n\n".join([*above, page])


def _whole(value, least, most, what):
    if type(value) is not int or not least <= value <= most:
        raise ValueError(f"{what} is a whole number from {least:,} to {most:,}")
    return value


class Decider:
    def __init__(self, store, keys, asker, clock, *, zone, switches, libraries, private, log, owner="1", known=None,
                 limit="off"):
        """zone: the owner's time zone as it was set, "" = none; switches: {job: on}, a job that isn't named is off; libraries:
        plays.Libraries, the ones the AI may hear of; private: the folder with the owner's own words and examples;
        owner: the Plex account whose plays are the viewer's; known: known.Known; limit: the last of STAGES the owner may switch to."""
        self.store, self.keys, self.asker, self.clock, self.log = store, keys, asker, clock, log
        self.zone, self.libraries, self.private = zone, libraries, private
        self.switches = {job: bool(switches.get(job)) for job in JOBS}
        self.owner, self.known, self.limit = owner, known or Known(), limit
        self.job = None                 # rows.RowsJob, when the rows are on
        self.goals = None               # goal.Goals, when the volumes can be seen from here
        self.week = None                # week.Week: what may leave
        self.choose = None              # sunday.ChooseJob, which fills it
        self.keeping = None             # keeping.Keeping: the owner's Keep and Stop Keeping
        self.writing = None             # writing.Writing: the AI's own message
        self.testing = ""               # the id of the connection whose test is running
        self._lock = threading.Lock()
        self._rests = {}                # {job: (until, why)}, after a fault
        self._plex = NOT_ASKED          # what it last said of its libraries: {name: number}, or why it said nothing

    def _test_of(self, conn):
        test = self.store.get(TEST) or {}
        return test if test.get("connection") == conn.id else {}

    def ready(self, ask=True):
        """"" when a job may ask the AI, or why not. ask: False where nobody should wait for Plex; its last answer counts then."""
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
        if not self.libraries.names:
            return "no library is named"
        plex = self._plex
        if ask:
            try:
                plex = self.libraries.sections()
            except Exception:           # whatever Plex's client raises: the job can't run without it
                plex = NO_ANSWER
            self._plex = plex
        if isinstance(plex, str):
            return plex
        return next((f"Plex has no library called {name}" for name in self.libraries.names if name not in plex), "")

    def question(self, job, part, system, page, form, check, versions=None):
        """(the checked answer, "") or (None, why there is none), for any job. check(text) -> (kept | None, [why, ...]).
        After a fault the job gets the same reason without a request for a while: a queue would only meet it once for each title,
        and every other job would wait for that."""
        if job not in JOBS:
            raise ValueError(f"no job is called {job}")
        why = self.ready() if self.switches[job] else f"{job} is switched off"
        until, rests = self._rests.get(job, (0, ""))
        if not why and self.clock.clock() < until:
            why = rests
        if why:
            return None, why
        session = self.asker.session()
        kept = session.ask(job, part, system, page, form, check, versions or {})
        if session.over:
            self._rests[job] = self.clock.clock() + REST_S[session.fault.kind], session.why
        return kept, session.why

    def played(self, at=None):
        """(the owner's plays of a year, {guid: title with its genres}). at: as it was at that past moment. It raises when Plex doesn't answer."""
        now = self.clock.clock() if at is None else at
        return mine(self.store, self.owner, self.libraries.numbers(), now - YEAR_S, now), self.known.played(self.store.titles())

    def viewer(self, at=None):
        """(the owner's own lines, what the play log says, the last two weeks, by_genre()) for a page. at: a past moment, for a page as
        it would have been then: nothing newer is on it. It raises when Plex doesn't answer."""
        now, day = (self.clock.clock(), None) if at is None else (at, datetime.fromtimestamp(at, self.clock.zone).date())
        plays, titles = self.played(at)
        return merged(own_words(self.private, day), answers(self.store, self.clock.zone, day)), counted(plays, titles, now), lately(plays, titles, now), by_genre(plays, titles)

    def _words_file(self):
        """Its text. One that can't be read is an error: taken for an empty one, the next change would throw it away."""
        try:
            with open(os.path.join(self.private, "words.md"), encoding="utf-8-sig") as f:       # some editors put a mark at the start
                return f.read()
        except FileNotFoundError:
            return ""
        except (OSError, UnicodeDecodeError) as e:
            raise Conflict("words.md can't be read") from e

    def words(self):
        """The owner's own lines about their taste, as they typed them."""
        return {"text": "\n".join(own_shown(self._words_file()))}

    def set_words(self, body):
        """{"text", "was"}: their lines from now on, and the ones they were made of, as words() had them. When those aren't there any more
        nothing changes: somebody else's would be lost. Only that they changed is logged, never what they say."""
        text, was = (body.get(k) if isinstance(body, dict) else None for k in ("text", "was"))
        if not isinstance(text, str):
            raise ValueError("your lines are sent as text")
        if not isinstance(was, str):
            raise ValueError("a change comes with the lines it started from: was")
        with self._lock:
            there = self._words_file()
            if was != "\n".join(own_shown(there)):
                raise Conflict("The lines have changed since you opened them.")
            words = own_changed(there, text, self.clock.now().date().isoformat())
            if words != there:
                self._write_words(words.encode())
                self.log("decider: the owner's own lines were changed")
        return self.words()

    def _write_words(self, data):
        """Whole or not at all. The file keeps its mode, and a link to it stays one."""
        path = os.path.realpath(os.path.join(self.private, "words.md"))
        tmp = f"{path}.{secrets.token_hex(4)}"
        try:
            os.makedirs(self.private, 0o750, exist_ok=True)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640), "wb") as f:
                os.fchmod(f.fileno(), stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else 0o640)     # whatever the umask is
                f.write(data)
            os.replace(tmp, path)
        except OSError as e:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise Conflict("words.md can't be written") from e

    def order_now(self):
        """The two rows by the owner's hand. The night's own run comes all the same."""
        why = self.job.start() if self.job else "ordering the rows is switched off"
        if why:
            raise Conflict(why)
        return {"running": True, "shows": ON_SCREEN}

    def reach(self):
        """How far the owner may switch it now: the setting, but only paper while the practice file is there. It is looked for each
        time, so taking it away needs no restart. When nobody can tell, it is there."""
        if STAGES.index(self.limit) > STAGES.index("paper"):
            try:
                os.lstat(os.path.join(self.private, PRACTICE))
            except FileNotFoundError:
                return self.limit
            except OSError:
                pass
            return "paper"
        return self.limit

    def stage(self):
        return min(self.reach(), self.store.get(STAGE) or "off", key=STAGES.index)

    def set_stage(self, body):
        stage = body.get("stage") if isinstance(body, dict) else None
        if not isinstance(stage, str) or stage not in STAGES:
            raise ValueError("the stage is one of " + ", ".join(STAGES))
        reach = self.reach()
        if STAGES.index(stage) > STAGES.index(reach):
            raise Conflict(f"it can't go further than {reach} here")
        if stage == "paper" and reach != self.limit:        # on, as far as it goes now; once the file is away, each title waits for a yes
            stage = "ask"
        self.store.put(STAGE, stage)
        self.log(f"decider: choosing what may leave: {stage}{', but it only practises for now' * (reach != self.limit and stage != 'off')}")
        return self.status()

    def choose_now(self, path=None):
        """What may leave, asked by the owner's hand, for every volume or for one."""
        why = self.choose.start(path) if self.choose else "choosing what may leave is switched off"
        if why:
            raise Conflict(why)
        return {"running": True}

    def make_room(self, body):
        path = body.get("path") if isinstance(body, dict) else None
        if not isinstance(path, str):
            raise ValueError("room is made on one volume: path")
        return self.choose_now(path)

    def status(self):
        conn, rows, month, why = load(self.store), self.store.get("decider.rows"), self.clock.month(), self.ready()
        shown = None
        if conn:
            test = self._test_of(conn)
            running = self.testing == conn.id
            shown = {"style": conn.style, "address": conn.address, "model": conn.model, "home": conn.home, "key": bool(self.keys.id(conn.address)),
                     "test": {"running": running, **{k: test.get(k) for k in ("passed", "at", "steps", "month")}} if test or running else None}
        return {"rows": {"on": self.switches["rows"], "why_not": why, "last": {"night": rows["last"], "result": rows.get("result")} if rows and rows.get("last") else None,
                         "by_hand": (rows or {}).get("by_hand"), "running": bool(self.job and self.job.running),
                         "next": self.clock.iso(self.job.next_run()) if self.job and why in ("", NO_ANSWER) else None},
                "choose": {"stage": self.stage(), "limit": self.reach(), "why_not": why,
                           **(self.choose.status() if self.choose else {"running": False, "last": None, "by_hand": None, "next": None})},
                "connection": shown, "before": None if conn else self.store.get(BEFORE),
                "tokens": {"month": month, "used": self.asker.used(conn.address) if conn else 0, "limit": conn.tokens_month if conn else 0},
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
        attention_clear(self.store, NOTICE)             # it was about the one before
        self.log("decider: a new AI is connected; it is asked for nothing before its test has passed")
        return self.status()

    def disconnect(self):
        """No job asks anything from now on, and the key is gone. What is needed to connect it again stays, for the form."""
        conn = load(self.store)
        if conn:
            self.store.put(BEFORE, {k: getattr(conn, k) for k in ("style", "address", "model", "max_tokens", "tokens_month")})
            self.store.put(CONNECTION, None)
            self.log("decider: the AI is disconnected")
        attention_clear(self.store, NOTICE)
        try:
            self.keys.remove()
        except OSError as e:
            raise Conflict("the AI is disconnected, but the file with its key could not be removed") from e
        return self.status()

    def set_key(self, body):
        """The owner's key, for the one address it comes with. An empty one takes away the key that is saved for that address."""
        address, key = (body.get(k) if isinstance(body, dict) else None for k in ("address", "key"))
        if not isinstance(address, str) or not isinstance(key, str):
            raise ValueError("a key comes with the address it is for")
        address = normal_address(address)
        try:
            if key:
                self.keys.save(address, key)
            elif self.keys.id(address):
                self.keys.remove()
        except OSError as e:
            raise Conflict("the file with the key could not be changed") from e
        self.log(f"decider: the key to an AI is {'saved' if key else 'taken away'}")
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
            rows, page, long_page = trial()
            settled, form, (system, versions) = conn, form_for("rows", {"tonight": rows}), system_text("rows", self.private)

            def ask(one):
                return self._ask(one, "form", page, form, rows_check(rows), system, versions)

            def only_fits(text):
                answer, why = fits(text, form)
                return answer, [why] if why else []
            for name in STEPS:
                try:
                    if name == "key":
                        self._short_question(conn)
                        why = ""
                    elif name == "form":
                        settled, got = self._settle(conn, ask)
                        month, why = (got.reply.tokens_in + got.reply.tokens_out) * REQUESTS_A_NIGHT * NIGHTS, got.why
                    else:
                        why = self._ask(settled, "long", long_page, form, only_fits, system, versions).why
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
                attention_clear(self.store, NOTICE)
                self._rests.clear()
            self.store.put(TEST, {"connection": conn.id, "key": key, "passed": passed, "at": at, "steps": steps, "month": month})
            self.log(f"decider: the AI's test {'passed' if passed else 'did not pass'}")
        finally:
            self.testing = ""

    def _ask(self, conn, part, page, form, check, system="You answer with one JSON object and nothing around it.", versions=None):
        if load(self.store) is None:
            raise Fault("stop", "no AI is connected")
        return self.asker.once(conn, TEST_JOB, part, system, page, form, check, versions or {}, TIME_LIMIT_S)

    def _short_question(self, conn):
        """Raises the Fault of an address, key or model that is wrong. What the provider takes is the next step's question."""
        try:
            self._ask(conn, "key", 'Are you there? Answer with this JSON object: {"ok": true}', SHORT_FORM, lambda text: ({}, []))
        except Fault as fault:
            if fault.status not in NOT_TAKEN:
                raise

    @staticmethod
    def _settle(conn, ask):
        """(the connection as this provider takes it, its answer). The first way of asking that it doesn't refuse; but a refusal
        can also mean "not now", so before a weaker way is kept, the full one is asked once more."""
        def tried(one):
            try:
                return ask(one)
            except Fault as fault:
                if fault.status not in NOT_TAKEN:
                    raise
                return fault
        ways = [replace(conn, **shape) for shape in (SHAPES if conn.style == "openai" else SHAPES[:1])]
        for way in ways:
            got = tried(way)
            if not isinstance(got, Fault):
                break
        else:
            raise got
        if way != ways[0]:
            again = tried(ways[0])
            if not isinstance(again, Fault):
                way, got = ways[0], again
        if got.reply.why == "cut off" and way.max_tokens < LONG_ANSWER:
            way = replace(way, max_tokens=LONG_ANSWER)
            got = ask(way)
        return way, got

    # ---- what was asked ----
    def runs(self, job=None, since=0.0, limit=50):
        return {"runs": self.store.decider_runs(job, since, min(max(limit, 1), 500))}
