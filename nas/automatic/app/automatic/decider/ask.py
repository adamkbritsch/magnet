"""A question to the AI: asked at most twice, recorded, counted, and stopped by the owner's limit.

A bad answer costs its own question only. A fault (nothing answered, or it refused the request) ends the night: the
next question would meet the same one. What the owner has to mend is one notice, and so is a week without an answer."""
import json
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


class Asker:
    def __init__(self, store, keys, clock, log, send=styles.send):
        self.store, self.keys, self.clock, self.log, self.send = store, keys, clock, log, send
        self.night_over, self.why = False, ""      # why: the last question had no answer

    def new_night(self):
        self.night_over, self.why = False, ""
        self.store.decider_trim((self.clock.now() - timedelta(days=TEXTS_KEPT_DAYS)).timestamp())

    def used(self, address):
        """This month's tokens at this provider: a limit is about its bill, and another AI's work is no part of that."""
        return sum((self.store.get(TOKENS) or {}).get(self.clock.month(), {}).get(address, (0, 0)))

    def ask(self, job, part, system, page, form, check, versions, until=None, least=LEAST_S):
        """The checked answer, or None when this question is skipped, with the reason in self.why. check(text) -> (kept | None,
        [why, ...]); until: the epoch after which an answer is of no use; least: the seconds before it in which nothing is asked."""
        conn = load(self.store)
        if self.night_over:
            return None                 # its why stands
        self.why = why = "" if conn else "no AI is connected"
        if conn is None:
            return None
        try:
            for _ in range(TRIES):
                left = TIME_LIMIT_S if until is None else min(TIME_LIMIT_S, until - self.clock.clock())
                if left < least:
                    self.why = "no time left"
                    self.log(f"decider: {job} {part}: no time left to ask")
                    return None
                got = self.once(conn, job, part, system, page, form, check, versions, left)
                if self._disconnected():
                    return None
                if got.kept is not None:
                    attention_clear(self.store, NOTICE)
                    return got.kept
                self.why = why = got.why
            self.log(f"decider: {job} {part}: no usable answer, skipped")
        except styles.Fault as fault:
            if self._disconnected():
                return None
            self.night_over, self.why = True, fault.why
            why = fault.why
            self.log(f"decider: {job} {part}: {why}; nothing more is asked tonight")
            if fault.kind == "stop":
                self._notice(f"{why[0].upper()}{why[1:]}. Until that is put right, everything runs without it.")
                return None
        nights = self.store.decider_nights(SILENT_NIGHTS, but=TEST_JOB)
        if len(nights) == SILENT_NIGHTS and not any(went_well for _, went_well in nights):
            self._notice(f"It gave no usable answer in its last {SILENT_NIGHTS} nights. The last reason: {why}.")
        return None

    def _disconnected(self):
        """The owner took the AI away while it was thinking: its answer is used for nothing."""
        if load(self.store) is None:
            self.why = "no AI is connected"
            return True
        return False

    def once(self, conn, job, part, system, page, form, check, versions, timeout):
        """One request, recorded and counted. Raises the Fault; also when the owner's limit is reached, before anything is sent."""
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

    def _notice(self, detail):
        """One notice, put up again only when it says something else."""
        if ((self.store.get("attention.posted") or {}).get(NOTICE) or {}).get("detail") != detail:
            attention_post(self.store, NOTICE, "The AI couldn't be asked", detail, self.clock.clock)
