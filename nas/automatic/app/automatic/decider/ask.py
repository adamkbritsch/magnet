"""A question to the AI: asked at most twice unless its job says otherwise, recorded, counted, and stopped by the owner's limit.

A bad answer costs its own question only. A fault (nothing answered, or it refused the request) ends the job's session:
its next question would meet the same one. What the owner has to mend is one notice, and so is a week without an answer."""
import json
import threading
from datetime import timedelta
from typing import NamedTuple

from ..nfo.writer import attention_clear, attention_post
from . import styles
from .connect import load

TOKENS = "decider.tokens"
NOTICE = "decider-ai"
TRIES = 2
TIME_LIMIT_S, LEAST_S = 900, 60
SILENT_NIGHTS = 7
MONTHS_KEPT = 13
TEXTS_KEPT_DAYS = 365
ANSWER_KEPT = 64 * 1024
LETTERS_A_TOKEN = 3         # for a provider that doesn't count them: rather too many tokens than too few
TEST_JOB = "test"


class Answer(NamedTuple):
    kept: dict | None       # what the job's check kept, or None
    why: str
    reply: styles.Reply


def notice(store, key, title, detail, clock):
    """One notice, put up again only when it says something else."""
    if ((store.get("attention.posted") or {}).get(key) or {}).get("detail") != detail:
        attention_post(store, key, title, detail, clock)


class Session:
    """One job's questions in one go. over: a fault ended it, and nothing more is asked in it."""

    def __init__(self, asker):
        self.asker, self.fault, self.why = asker, None, ""      # why: the last question had no answer
        self.unusable = False                                   # it had answers, and none of them could be used

    @property
    def over(self):
        return self.fault is not None

    def ask(self, job, part, system, page, form, check, versions, until=None, least=LEAST_S, tries=TRIES):
        """The checked answer, or None when this question is skipped, with the reason in self.why. check(text) -> (kept | None,
        [why, ...]); until: the epoch after which an answer is of no use; least: the seconds before it in which nothing is asked."""
        asker = self.asker
        if self.over:
            return None                 # its why stands
        self.why, self.unusable, conn = "", False, load(asker.store)
        try:
            for _ in range(tries):
                with asker.turn:        # waiting for it takes time, and the AI may be another one afterwards
                    if self._gone(conn):
                        return None
                    left = TIME_LIMIT_S if until is None else min(TIME_LIMIT_S, until - asker.clock.clock())
                    if left < least:
                        self.why = "no time left"
                        asker.log(f"decider: {job} {part}: no time left to ask")
                        return None
                    got = asker.once(conn, job, part, system, page, form, check, versions, left)
                if self._gone(conn):
                    return None
                if got.kept is not None:
                    attention_clear(asker.store, NOTICE)
                    self.why = ""
                    return got.kept
                self.why = got.why
            self.unusable = True
            asker.log(f"decider: {job} {part}: no usable answer, skipped")
        except styles.Fault as fault:
            if self._gone(conn):
                return None
            self.fault, self.why = fault, fault.why
            asker.log(f"decider: {job} {part}: {fault.why}; it asks nothing more now")
            if fault.kind == "stop":
                asker.notice(f"{fault.why[0].upper()}{fault.why[1:]}. Until that is put right, everything runs without it.")
                return None
        asker.silent(self.why)
        return None

    def _gone(self, conn):
        """The owner took the AI away or connected another one, also while it was thinking: its answer is used for nothing."""
        now = load(self.asker.store)
        if now is None:
            self.why = "no AI is connected"
        elif now.id != conn.id:
            self.why = "another AI was connected"
        else:
            return False
        return True


class Asker:
    def __init__(self, store, keys, clock, log, send=styles.send):
        self.store, self.keys, self.clock, self.log, self.send = store, keys, clock, log, send
        self.turn = threading.RLock()       # one request at a time, whichever job it is for: an AI at home has one place

    def session(self):
        self.store.decider_trim((self.clock.now() - timedelta(days=TEXTS_KEPT_DAYS)).timestamp())
        return Session(self)

    def used(self, address):
        """This month's tokens at this provider: a limit is about its bill, and another AI's work is no part of that."""
        return sum((self.store.get(TOKENS) or {}).get(self.clock.month(), {}).get(address, (0, 0)))

    def once(self, conn, job, part, system, page, form, check, versions, timeout):
        """One request, recorded and counted. Raises the Fault; also when the owner's limit is reached, before anything is sent."""
        with self.turn:
            return self._once(conn, job, part, system, page, form, check, versions, timeout)

    def _once(self, conn, job, part, system, page, form, check, versions, timeout):
        if conn.tokens_month and self.used(conn.address) >= conn.tokens_month:
            raise styles.Fault("stop", f"its limit of {conn.tokens_month:,} tokens a month is reached")
        key = self.keys.read(conn.address)

        def clean(text):
            return text.replace(key, "[key]") if key else text
        start = self.clock.now()
        run = {"at": start.timestamp(), "night": start.date().isoformat(), "job": job, "part": part, "connection": conn.id,
               "model": conn.model, "versions": versions, "text": system, "page": page, "form": json.dumps(form)}
        try:
            reply, seconds = self.send(conn, key, system, page, form, timeout)
        except styles.Fault as fault:
            self.store.decider_run_add(**run, why=fault.why, seconds=self.clock.clock() - run["at"])
            self.log(f"decider: {job} {part}: {fault.why}" + (f" ({fault.what})" if fault.what else ""))
            raise
        if not (reply.tokens_in or reply.tokens_out):
            sent = len(system) + len(page) + len(run["form"])
            reply = styles.Reply(reply.text, reply.why, sent // LETTERS_A_TOKEN, len(reply.text) // LETTERS_A_TOKEN)
        kept, said = (None, [reply.why]) if reply.why else check(reply.text)
        said = [clean(w) for w in said]
        why = "; ".join(said) if kept is None else ""
        self._count(conn.address, reply)
        self.store.decider_run_add(**run, answer=clean(reply.text).encode()[:ANSWER_KEPT].decode(errors="ignore"), why=why,
                                   dropped=[] if kept is None else said, tokens_in=reply.tokens_in, tokens_out=reply.tokens_out,
                                   seconds=seconds)
        return Answer(kept, why, reply)

    def _count(self, address, reply):
        month = self.clock.month()

        def add(months):
            months = months or {}
            by = months.get(month, {})
            was = by.get(address, (0, 0))
            months[month] = {**by, address: [was[0] + reply.tokens_in, was[1] + reply.tokens_out]}
            return {m: months[m] for m in sorted(months)[-MONTHS_KEPT:]}
        self.store.update(TOKENS, add)

    def silent(self, why):
        """A week without a usable answer is one notice."""
        nights = self.store.decider_nights(SILENT_NIGHTS, but=TEST_JOB)
        if len(nights) == SILENT_NIGHTS and not any(went_well for _, went_well in nights):
            self.notice(f"It gave no usable answer in its last {SILENT_NIGHTS} nights. The last reason: {why}.")

    def notice(self, detail):
        notice(self.store, NOTICE, "The AI couldn't be asked", detail, self.clock.clock)
