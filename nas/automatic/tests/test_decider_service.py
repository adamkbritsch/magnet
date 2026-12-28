"""Connecting an AI, its test, and what a screen can ask (a made-up AI, the real handler on a free port)."""
import contextlib
import http.client
import http.server
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from unittest import mock

from automatic.__main__ import make_choose, make_decider, make_fresh, make_keeping, make_rows, make_tags, make_writing, start_choose
from automatic.api import API, make_handler
from automatic.decider import service
from automatic.decider.ask import NOTICE, Asker
from automatic.decider.clock import US_DAYS, OwnerClock
from automatic.decider.connect import SHARED, KeyFile, load
from automatic.decider.goal import Goals
from automatic.decider.known import Known
from automatic.decider.service import COMPANY, Conflict, Decider
from automatic.decider.trashed import IntoTheTrash
from automatic.decider.week import OnlyPlans
from automatic.decider.writing import Writing
from automatic.nfo.doc import Link, MovieDoc, Version
from automatic.nfo.paths import Paths, Roots
from automatic.nfo.types import Check
from automatic.nfo.writer import attention_post
from automatic.plays import Libraries
from automatic.store import Store
from automatic.trash import Trash
from fake_ai import FakeAI
from test_decider_known import Catalogue

ROWS = service.trial()[0]


def answer(ids=(3, 1, 2, 6, 7), **kw):
    return json.dumps({"what_matters": "Ships.", "first": [{"title": ROWS[(i - 1) % 40]["title"], "id": i, "why": "It fits.", "codes": ["like_lately"]}
                                                           for i in ids], "next": [4, 5], "note": "", **kw})


GOOD = answer()
AWAY = {"style": "claude", "address": "https://ai.example.com", "model": "made-up-1", "tokens_month": 3_000_000}


class Service(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store, self.keys = Store(os.path.join(self.tmp, "automatic.db")), KeyFile(self.tmp)
        self.addCleanup(self.store.close)
        self.now = datetime(2027, 4, 20, 10, 30, tzinfo=timezone.utc).timestamp()
        self.ai = FakeAI("openai", good=GOOD)
        self.addCleanup(self.ai.close)
        lookup = mock.patch.object(service, "at_home", lambda address: address.startswith("http://127.0.0.1:"))     # no real name lookup
        lookup.start()
        self.addCleanup(lookup.stop)
        self.plex = {"Films": "2", "Shows": "4"}
        self.lines = []
        self.make()
        gate = types.SimpleNamespace(qbit=types.SimpleNamespace(configured=True, blocked=False, last_error=""), known={})
        self.api = API(gate, None, self.store, "tok", ("/downloads/", "/seedbox/downloads/"), log=lambda m: None)
        self.api.decider = self.decider
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.api))
        threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def make(self, zone="Europe/Berlin", libraries=("Films", "Shows"), on=("rows",)):
        clock = OwnerClock(zone, lambda: self.now)
        self.decider = Decider(self.store, self.keys, Asker(self.store, self.keys, clock, self.lines.append), clock, zone=zone,
                               switches=dict.fromkeys(on, True), libraries=Libraries(libraries, self.sections), private=self.tmp, log=self.lines.append)

    def sections(self):
        if self.plex is None:
            raise OSError("nobody there")
        return self.plex

    def call(self, method, path, body=None, token="tok"):
        r = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                   headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def put(self, body):
        return self.call("PUT", "/v1/decider/connection", body)

    def connect(self, **kw):
        status, got = self.put({"style": self.ai.style, "address": self.ai.url, "model": "made-up-1", **kw})
        self.assertEqual(status, 200, got)
        return got

    def run_test(self):
        """Runs the connection's test to its end, and gives what the status then says of it."""
        self.assertEqual(self.call("POST", "/v1/decider/test")[0], 202)
        for _ in range(500):
            got = self.call("GET", "/v1/decider")[1]["connection"]["test"]
            if not got["running"]:
                return got
            time.sleep(0.01)
        self.fail("the test never ended")

    def outcome(self):
        self.connect()
        got, conn = self.run_test(), load(self.store)
        return got["passed"], conn.shape, conn.temperature, conn.limit

    def bodies(self):
        return [body for _, _, body in self.ai.seen]


class Connecting(Service):
    def test_a_company_needs_a_yes_a_limit_and_https(self):
        self.assertEqual(self.put(AWAY), (409, {"error": COMPANY}))
        self.assertEqual(self.put({**AWAY, "agreed": "yes"})[0], 409)
        self.assertEqual(self.put({**AWAY, "agreed": True, "tokens_month": 0})[0], 400)
        self.assertEqual(self.put({**AWAY, "agreed": True, "address": "http://ai.example.com"})[0], 400)
        self.assertIsNone(load(self.store))
        status, got = self.put({**AWAY, "agreed": True})
        self.assertEqual((status, got["connection"]["home"], got["tokens"]), (200, False, {"month": "2027-04", "used": 0, "limit": 3_000_000}))

    def test_what_a_company_gets_is_said_word_for_word(self):
        self.assertEqual(COMPANY, "This AI belongs to a company. Every page goes to it: what you watched, the titles on the lists, and your own "
                                  "lines about your taste. A free service may keep them or train on them. Unless it is free, every run costs you "
                                  "money. The monthly limit stops it.")

    def test_one_at_home_needs_none_of_that(self):
        got = self.connect()["connection"]
        self.assertEqual(got, {"style": "openai", "address": self.ai.url, "model": "made-up-1", "home": True, "key": False, "test": None})
        self.assertEqual(load(self.store).max_tokens, 6000)

    def test_what_is_no_connection_is_refused(self):
        good = {"style": "openai", "address": self.ai.url, "model": "made-up-1"}
        for change in ({"style": "gemini"}, {"address": "ftp://x"}, {"address": 5}, {"address": None}, {"model": " "}, {"model": None},
                       {"model": "a\nb"}, {"max_tokens": 10}, {"max_tokens": "6000"}, {"max_tokens": True}, {"tokens_month": -1}, {"tokens_month": 1.5}):
            self.assertEqual(self.put({**good, **change})[0], 400, change)
        for body in ([], "x", {}):
            self.assertEqual(self.put(body)[0], 400, body)
        self.assertIsNone(load(self.store))

    def test_a_new_connection_has_a_new_id_even_when_it_says_the_same(self):
        self.connect()
        first = load(self.store).id
        self.connect()
        self.assertNotEqual(load(self.store).id, first)

    def test_the_status_says_there_is_a_key_and_never_which(self):
        self.connect()
        self.keys.save(self.ai.url, "sk-made-up")
        self.run_test()
        status, got = self.call("GET", "/v1/decider")
        self.assertEqual((status, got["connection"]["key"]), (200, True))
        for path in ("/v1/decider", "/v1/decider/runs", "/v1/decider/runs/1"):
            self.assertNotIn("sk-made-up", json.dumps(self.call("GET", path)[1]), path)
        self.keys.save("https://ai.example.com", "sk-another")
        self.assertFalse(self.call("GET", "/v1/decider")[1]["connection"]["key"], "that key is for another address")

    def test_the_token_is_asked_for(self):
        for method, path in (("GET", "/v1/decider"), ("GET", "/v1/decider/runs"), ("PUT", "/v1/decider/connection"), ("POST", "/v1/decider/test")):
            self.assertEqual(self.call(method, path, None if method == "GET" else {}, token="nope")[0], 401)

    def test_everything_else_works_with_no_ai(self):
        self.assertEqual(self.call("GET", "/v1/tags")[0], 404, "as without a play log")
        self.assertEqual(self.call("GET", "/v1/events")[0], 200)
        self.assertEqual(self.call("GET", "/v1/decider"), (200, {
            "rows": {"on": True, "why_not": "no AI is connected", "last": None, "by_hand": None, "running": False, "next": None}, "connection": None, "before": None,
            "choose": {"stage": "off", "limit": "off", "why_not": "no AI is connected", "running": False, "last": None, "by_hand": None, "next": None},
            "tokens": {"month": "2027-04", "used": 0, "limit": 0}, "timezone": "Europe/Berlin", "keys": True}))
        self.api.decider = None
        self.assertEqual(self.call("GET", "/v1/decider")[0], 404)
        self.assertEqual(self.call("GET", "/v1/events")[0], 200)


class Testing(Service):
    def test_a_good_one(self):
        self.connect()
        got = self.run_test()
        self.assertEqual((got["passed"], list(got["steps"])), (True, ["key", "form", "long"]))
        self.assertEqual([(s["ok"], s["why"]) for s in got["steps"].values()], [(True, "")] * 3)
        self.assertEqual(got["month"], 150 * 8 * 30)
        self.assertEqual(load(self.store).tested, self.now)
        short, form, long = [b["messages"][1]["content"] for b in self.bodies()]
        self.assertLess(len(short), 200)
        self.assertEqual(form.count(" min | "), 40)
        self.assertTrue(long.endswith(form) and len(long) > 3 * len(form))
        self.assertEqual(long.count("\n# ") + 1, 4 + form.count("\n# ") + 1)
        self.assertIn("# Tonight's row", self.bodies()[1]["messages"][0]["content"], "with the guides, as on a real night")
        self.assertEqual(self.call("GET", "/v1/decider")[1]["tokens"]["used"], 450)
        self.assertEqual({r["job"] for r in self.store.decider_runs()}, {"test"})

    def test_a_server_that_takes_no_shape_still_passes(self):
        self.ai.refuses = {"json_schema"}
        self.assertEqual(self.outcome(), (True, "json_object", True, "max_tokens"))

    def test_a_server_that_knows_only_the_new_limit_and_no_temperature(self):
        self.ai.refuses = {"max_tokens", "temperature"}
        self.assertEqual(self.outcome(), (True, "json_schema", False, "max_completion_tokens"))

    def test_a_server_that_was_only_busy_keeps_the_full_setting(self):
        self.ai.answers = ["good", 400, 400]
        self.assertEqual(self.outcome(), (True, "json_schema", True, "max_tokens"))

    def test_a_server_that_refuses_everything(self):
        self.ai.answers = [400] * 99
        self.connect()
        got = self.run_test()
        self.assertFalse(got["passed"])
        self.assertEqual([(s["ok"], s["why"]) for s in got["steps"].values()],
                         [(True, ""), (False, "it can't run now, or doesn't take this request"), (False, "not asked")])
        self.assertEqual(len(self.ai.seen), 1 + 8)

    def test_claudes_style_has_one_way_to_ask(self):
        self.ai.close()
        self.ai = FakeAI("claude", good=GOOD)
        self.addCleanup(self.ai.close)
        self.assertTrue(self.outcome()[0])
        self.assertNotIn("temperature", json.dumps(self.bodies()))
        self.ai.seen.clear()
        self.ai.answers = ["good", 400]
        self.connect()
        self.assertFalse(self.run_test()["passed"])
        self.assertEqual(len(self.ai.seen), 2)

    def test_a_wrong_key_stops_at_the_first_question(self):
        self.ai.answers = [401]
        self.connect()
        got = self.run_test()
        self.assertEqual([(s["ok"], s["why"]) for s in got["steps"].values()], [(False, "the key was refused"), (False, "not asked"), (False, "not asked")])
        self.assertEqual((len(self.ai.seen), self.store.get("attention.posted") or {}), (1, {}))

    def test_a_long_thinker_gets_more_room_and_keeps_it(self):
        self.ai.answers = ["good", "cut off"]
        self.connect()
        self.assertTrue(self.run_test()["passed"])
        self.assertEqual([b["max_tokens"] for b in self.bodies()], [6000, 6000, 16000, 16000])
        self.assertEqual(load(self.store).max_tokens, 16000)
        self.ai.answers = ["good", "cut off", "cut off"]
        self.connect()
        self.assertEqual(self.run_test()["steps"]["form"]["why"], "cut off")

    def test_an_answer_that_is_not_the_form_fails(self):
        for bad, why in (("Here you go: " + GOOD, "not JSON"), ("[1]", "wrong shape"), (answer(note=5), "wrong shape"),
                         (answer((3, 1, 2, 41, 99)), "too few good lines"), (answer((3, 1, 2, 2, 1)), "too few good lines"), ("blank", "blank")):
            self.ai.answers = ["good", bad]
            self.connect()
            self.assertEqual(self.run_test()["steps"]["form"]["why"], why, bad)

    def test_the_long_page_only_has_to_fit_the_form(self):
        self.ai.answers = ["good", "good", answer((99,))]
        self.connect()
        self.assertTrue(self.run_test()["passed"])
        self.ai.answers = ["good", "good", "Sorry, that is a long page."]
        self.connect()
        self.assertEqual(self.run_test()["steps"]["long"]["why"], "not JSON")

    def test_one_at_a_time_and_none_without_a_connection(self):
        self.assertEqual(self.call("POST", "/v1/decider/test"), (409, {"error": "no AI is connected"}))
        self.connect()
        self.ai.answers = [("drip", 0.05)]
        self.assertEqual(self.call("POST", "/v1/decider/test")[0], 202)
        self.assertEqual(self.call("POST", "/v1/decider/test"), (409, {"error": "a test is running"}))
        self.assertTrue(self.call("GET", "/v1/decider")[1]["connection"]["test"]["running"])

    def test_the_owners_limit_holds_for_a_test_too(self):
        self.connect(tokens_month=100)
        self.store.put("decider.tokens", {"2027-04": {self.ai.url: [80, 20]}})
        self.assertEqual(self.run_test()["steps"]["key"]["why"], "its limit of 100 tokens a month is reached")
        self.assertEqual(self.ai.seen, [])

    def test_a_connection_that_changed_meanwhile_keeps_its_own_words(self):
        self.connect()
        ask = self.decider.asker.once

        def once(conn, job, part, *a, **k):
            if part == "form":
                self.connect(model="made-up-2")
            return ask(conn, job, part, *a, **k)
        with mock.patch.object(self.decider.asker, "once", once):
            self.assertEqual(self.call("POST", "/v1/decider/test")[0], 202)
            for _ in range(500):
                if len(self.ai.seen) >= 3 and not self.decider.testing:
                    break
                time.sleep(0.01)
        conn = load(self.store)
        self.assertEqual((conn.model, conn.tested), ("made-up-2", None))
        self.assertIsNone(self.call("GET", "/v1/decider")[1]["connection"]["test"])

    def test_a_test_that_breaks_ends_and_says_so(self):
        self.connect()
        with mock.patch.object(self.decider.asker, "once", side_effect=RuntimeError("sk-made-up")):
            got = self.run_test()
        self.assertFalse(got["passed"])
        self.assertEqual(got["steps"]["key"]["why"], "the test broke off")
        self.assertNotIn("sk-made-up", "".join(self.lines))
        self.assertTrue(self.run_test()["passed"], "the next one runs")


class Ready(Service):
    def test_rows_stay_off_until_the_test_of_this_connection_and_key_has_passed(self):
        self.assertEqual(self.decider.ready(), "no AI is connected")
        self.connect()
        self.assertEqual(self.decider.ready(), "its test hasn't passed")
        self.ai.answers = [401]
        self.run_test()
        self.assertEqual(self.decider.ready(), "its test hasn't passed")
        self.run_test()
        self.assertEqual(self.decider.ready(), "")
        self.connect(model="made-up-2")
        self.assertEqual(self.decider.ready(), "its test hasn't passed")
        self.run_test()
        self.keys.save(self.ai.url, "sk-made-up")
        self.assertEqual(self.decider.ready(), "the key changed since its test")
        self.run_test()
        self.assertEqual(self.decider.ready(), "")
        self.ai.answers = [402]
        self.run_test()
        self.assertEqual(self.decider.ready(), "its test hasn't passed", "the last test counts")

    def test_a_restart_keeps_the_test(self):
        self.connect()
        self.run_test()
        self.make()
        self.assertEqual(self.decider.ready(), "")

    def test_rows_stay_off_without_a_time_zone_or_with_a_library_plex_does_not_know(self):
        self.connect()
        self.run_test()
        self.make(zone="")
        self.assertEqual(self.decider.ready(), "no time zone is set")
        self.make(libraries=())
        self.assertEqual(self.decider.ready(), "no library is named")
        self.make(libraries=("Films", "Old Shows"))
        self.assertEqual(self.decider.ready(), "Plex has no library called Old Shows")
        self.make()
        self.plex = None
        self.assertEqual(self.decider.ready(), "Plex doesn't answer")

    def test_without_asking_plex_its_last_answer_counts(self):
        self.connect()
        self.assertEqual(self.decider.ready(ask=False), "its test hasn't passed")
        self.run_test()
        self.make()
        plex, self.plex = self.plex, None
        self.assertEqual(self.decider.ready(ask=False), "Plex wasn't asked yet")
        self.assertEqual((self.decider.ready(), self.decider.ready(ask=False)), ("Plex doesn't answer",) * 2)
        self.plex = {"Films": "2"}
        self.assertEqual((self.decider.ready(ask=False), self.decider.ready(), self.decider.ready(ask=False)), ("Plex doesn't answer", *["Plex has no library called Shows"] * 2))
        self.plex = plex
        self.assertEqual((self.decider.ready(), self.decider.ready(ask=False)), ("", ""))

    def test_the_status_has_the_reason_the_switch_and_the_last_night(self):
        self.make(on=())
        self.api.decider = self.decider
        self.store.put("decider.rows", {"last": "2027-04-19", "result": {"films": "ordered"}, "fronts": {"2027-04-19": {}}})
        self.assertEqual(self.call("GET", "/v1/decider")[1]["rows"],
                         {"on": False, "why_not": "no AI is connected", "last": {"night": "2027-04-19", "result": {"films": "ordered"}},
                          "by_hand": None, "running": False, "next": None})

    def test_when_the_rows_are_ordered_next(self):
        def shown():
            return self.call("GET", "/v1/decider")[1]["rows"]["next"]
        night = datetime(2027, 4, 21, 1, 30, tzinfo=timezone.utc).timestamp()
        self.decider.job = types.SimpleNamespace(next_run=lambda: night, running=False)
        self.assertIsNone(shown(), "no AI is connected")
        self.connect()
        self.assertIsNone(shown(), "its test hasn't passed")
        self.run_test()
        self.assertEqual(shown(), "2027-04-21T03:30:00+02:00")
        self.plex = None
        self.assertEqual(shown(), "2027-04-21T03:30:00+02:00", "Plex may answer again by then")
        self.plex = {"Films": "2"}
        self.assertIsNone(shown(), "it has no library called Shows")
        self.plex, self.decider.job = {"Films": "2", "Shows": "4"}, None
        self.assertIsNone(shown(), "switched off")


class TheViewer(Service):
    def test_the_viewer_is_the_owner_in_the_named_libraries(self):
        self.store.title_put("plex://a", "movie", "Quiet Orbit", 2019, "tt1", 100)
        self.store.title_put("plex://b", "movie", "Holiday at the lake", 2019, "", 10)
        for guid, section, account in (("plex://a", "2", "1"), ("plex://b", "15", "1"), ("plex://b", "2", "7")):
            self.store.play_add(self.now - 86400, kind="movie", guid=guid, section=section, account_id=account, duration_s=6000, reached_s=6000, watched_s=6000)
        with open(os.path.join(self.tmp, "words.md"), "w") as f:
            f.write("- more ships\n")
        self.decider.known = Known(Catalogue(tt1=(("drama",), 7.0, 10)))
        words, counted, lately, tried = self.decider.viewer()
        self.assertEqual((words, counted, [t["title"] for t in lately], tried["films"]), (["more ships"], [], ["Quiet Orbit"], {"drama": (1, 1)}))

    def test_the_viewer_of_a_past_day(self):
        self.store.title_put("plex://a", "movie", "Quiet Orbit", 2019, "tt1", 100)
        self.store.title_put("plex://b", "movie", "Quiet Bay", 2019, "tt1", 100)
        for guid, days in (("plex://a", 9), ("plex://b", 2)):
            at = self.now - days * 86400
            self.store.play_add(at, last=at + 6000, kind="movie", guid=guid, section="2", account_id="1", duration_s=6000, reached_s=6000, watched_s=6000)
        with open(os.path.join(self.tmp, "words.md"), "w") as f:
            f.write("- 2027-04-19: more ships\n- 2027-04-14: no westerns\n")
        berlin = datetime(2027, 4, 13, 22, 30, tzinfo=timezone.utc).timestamp()         # the 14th there
        words, _, lately, _ = self.decider.viewer(berlin)
        self.assertEqual((words, [t["title"] for t in lately]), (["2027-04-14: no westerns"], ["Quiet Orbit"]))


class TheNotice(Service):
    """It goes when what it says is over, not only with the next good night."""

    def post(self):
        attention_post(self.store, NOTICE, "The AI couldn't be asked", "The key was refused.")

    def there(self):
        return NOTICE in (self.store.get("attention.posted") or {})

    def test_a_test_that_passes_takes_it_away(self):
        self.connect()
        self.post()
        self.ai.answers = [401]
        self.run_test()
        self.assertTrue(self.there(), "still so")
        self.run_test()
        self.assertFalse(self.there())

    def test_a_new_connection_takes_it_away(self):
        self.post()
        self.connect()
        self.assertFalse(self.there())

    def test_the_rows_switched_off_take_it_away(self):
        self.post()
        make_rows(self.decider)
        self.assertTrue(self.there())
        self.make(on=("choose",))
        self.assertIsNone(make_rows(self.decider))
        self.assertTrue(self.there(), "another job asks it all the same")
        self.make(on=())
        self.assertIsNone(make_rows(self.decider))
        self.assertFalse(self.there())


class Disconnecting(Service):
    def off(self):
        return self.call("POST", "/v1/decider/disconnect", {})

    def test_the_key_goes_every_job_stops_and_the_address_stays(self):
        self.connect(tokens_month=500_000)
        self.keys.save(self.ai.url, "sk-made-up")
        self.run_test()
        self.assertEqual(self.decider.ready(), "")
        attention_post(self.store, NOTICE, "The AI couldn't be asked", "The key was refused.")
        status, got = self.off()
        self.assertEqual((status, got["connection"], got["rows"]["why_not"]), (200, None, "no AI is connected"))
        self.assertEqual(got["before"], {"style": "openai", "address": self.ai.url, "model": "made-up-1", "max_tokens": 6000, "tokens_month": 500_000})
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "decider-key.json")))
        self.assertNotIn(NOTICE, self.store.get("attention.posted") or {}, "it was about this one")
        self.assertNotIn("sk-made-up", json.dumps(got) + "".join(self.lines))

    def test_connecting_again_takes_what_was_kept_and_needs_its_test(self):
        self.connect()
        self.run_test()
        before = self.off()[1]["before"]
        status, got = self.put(before)
        self.assertEqual((status, got["connection"]["address"], got["connection"]["test"], got["before"]), (200, self.ai.url, None, None))
        self.assertEqual(self.decider.ready(), "its test hasn't passed")

    def test_with_none_connected_a_key_that_is_there_goes_all_the_same(self):
        self.keys.save(self.ai.url, "sk-made-up")
        with mock.patch("os.replace"):              # a kill in the middle of the next save
            self.keys.save(self.ai.url, "sk-made-up")
        self.assertEqual(self.off()[0], 200)
        self.assertEqual((self.keys.read(self.ai.url), [name for name in os.listdir(self.tmp) if "key" in name]), ("", []))

    def test_a_test_that_runs_asks_nothing_more(self):
        self.connect()

        def made(body):
            self.off()
            return GOOD
        self.ai.make = made
        self.assertEqual(self.call("POST", "/v1/decider/test")[0], 202)
        for _ in range(500):
            if self.ai.seen and not self.decider.testing:
                break
            time.sleep(0.01)
        self.assertEqual((len(self.ai.seen), load(self.store)), (1, None))

    def test_a_key_file_that_stays_is_said(self):
        self.connect()
        with mock.patch.object(self.keys, "remove", side_effect=OSError("no")):
            status, got = self.off()
        self.assertEqual((status, got["error"]), (409, "the AI is disconnected, but the file with its key could not be removed"))
        self.assertIsNone(load(self.store))


class TheKey(Service):
    """The owner's key comes over the network once, and is seen nowhere but in its file. The Host is a loopback address here."""
    KEY = "sk-made-up"

    def setUp(self):
        super().setUp()
        self.api.log = self.lines.append
        self.path = os.path.join(self.tmp, "decider-key.json")

    def send(self, address, key, **headers):
        return self.raw(json.dumps({"address": address, "key": key}).encode(), **headers)[:2]

    def raw(self, body, token="tok", method="PUT", path="/v1/decider/key", **headers):
        """(status, answer, everything that came back). The connection stays open, and another request follows on it, as an app sends them."""
        head = {"Host": "127.0.0.1", "Authorization": f"Bearer {token}", "Content-Length": str(len(body)), **{k.replace("_", "-"): v for k, v in headers.items()}}
        with socket.create_connection(self.url.removeprefix("http://").split(":"), timeout=10) as s:
            s.sendall(f"{method} {path} HTTP/1.1\r\n".encode() + b"".join(f"{k}: {v}\r\n".encode() for k, v in head.items() if v is not None) + b"\r\n" + body
                      + b"GET /healthz HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            got = b""
            try:
                while some := s.recv(65536):
                    got += some
            except OSError:
                pass
        head, _, rest = got.partition(b"\r\n\r\n")
        size = int(re.search(rb"Content-Length: (\d+)", head)[1])
        return int(head.split()[1]), json.loads(rest[:size]), got.decode()

    def nowhere(self, *answers):
        """In no file of the data folder but its own (what is new in the store is in SQLite's -wal file), and in no answer, log line or event."""
        for name in os.listdir(self.tmp):
            if os.path.join(self.tmp, name) != self.path:
                with open(os.path.join(self.tmp, name), "rb") as f:
                    self.assertNotIn(b"sk-m", f.read(), name)
        with contextlib.closing(sqlite3.connect(os.path.join(self.tmp, "automatic.db"))) as db:
            self.assertNotIn("sk-m", "".join(db.iterdump()))
        self.assertNotIn("sk-", "".join(map(str, answers)) + "".join(self.lines) + json.dumps(self.store.events(500)))

    def test_it_is_saved_and_the_status_says_only_that_there_is_one(self):
        old = os.umask(0o002)
        self.addCleanup(os.umask, old)
        self.connect()
        status, got = self.send(self.ai.url + "/", self.KEY)
        self.assertEqual((status, got["connection"]["key"], got), (200, True, self.call("GET", "/v1/decider")[1]))
        self.assertEqual((self.keys.read(self.ai.url), stat.S_IMODE(os.stat(self.path).st_mode)), (self.KEY, 0o600))
        self.assertTrue(self.run_test()["passed"])
        self.assertEqual({headers["authorization"] for _, headers, _ in self.ai.seen}, {f"Bearer {self.KEY}"})
        self.assertEqual(self.send(self.ai.url, self.KEY + "2")[1]["rows"]["why_not"], "the key changed since its test")
        self.nowhere(got)

    def test_it_goes_to_the_address_it_came_with_and_to_no_other(self):
        self.connect()
        status, got = self.send("https://ai.example.com", self.KEY)
        self.assertEqual((status, got["connection"]["key"], self.keys.read("https://ai.example.com")), (200, False, self.KEY))
        self.run_test()
        self.assertEqual([headers.get("authorization") for _, headers, _ in self.ai.seen], [None] * 3)

    def test_an_empty_one_takes_away_the_one_of_that_address(self):
        self.send("https://ai.example.com", self.KEY)
        self.assertEqual((self.send("https://other.example.com", "")[0], self.keys.read("https://ai.example.com")), (200, self.KEY))
        self.assertEqual((self.send("https://ai.example.com/", "")[0], os.path.exists(self.path)), (200, False))
        self.assertEqual(self.send("https://ai.example.com", "")[0], 200, "there is none any more")

    def test_what_is_wrong_is_said_without_it(self):
        good = "https://ai.example.com"
        for address, key in ((good, "sk-made\nup"), (good, "sk-made up"), (good, "sk-m\u00e4de"), (good, " \n"), (good, None), (good, ["sk-made-up"]), (None, self.KEY), (5, self.KEY),
                             (self.KEY, good), ("https://ai.example.com:sk-made-up", "x"), ("https://sk-made-up@ai.example.com", "x")):
            status, got = self.send(address, key)
            self.assertEqual((status, list(got)), (400, ["error"]), (address, key))
            self.nowhere(got)
        for body in (b'["sk-made-up"]', b'"sk-made-up"', b"sk-made-up", b'{"address": "https://ai.example.com", "key": "sk-made\nup"}', b'{"key": "sk-made\\sk"}', b'{"key": "sk-\xe4\xf6"}', b""):
            status, got, whole = self.raw(body)
            self.assertEqual(status, 400, body)
            self.nowhere(whole)
            self.assertNotRegex(whole, "made|0xe4", body)
        self.assertFalse(os.path.exists(self.path))

    def test_a_request_that_is_turned_away_unread_is_not_read_as_the_next_one(self):
        body = json.dumps({"address": "https://ai.example.com", "key": self.KEY}).encode()
        for status, sent in ((401, {"token": "nope"}), (400, {"Content_Length": str(2 * 1024 * 1024)})):
            got = self.raw(body, **sent)
            self.assertEqual(got[0], status)
            self.nowhere(got[2])
            self.assertEqual((got[2].count("HTTP/1.1 "), "Connection: close" in got[2]), (1, True))
        self.assertFalse(os.path.exists(self.path))

    def test_a_body_that_is_not_read_whole_closes_the_connection(self):
        body = b"{}" + json.dumps({"address": "https://ai.example.com", "key": self.KEY}).encode()
        for status, sent in ((404, {"method": "GET"}), (200, {"method": "GET", "path": "/v1/decider"}), (200, {"path": "/healthz"}), (200, {"path": "/healthz", "Content_Length": None}),
                             (400, {"Content_Length": None}), (400, {"Content_Length": self.KEY}), (400, {"Content_Length": "-5"}), (400, {"Content_Length": "1_0"}), (400, {"Content_Length": ""}),
                             (400, {"Content_Length": "20"}), (400, {"Content_Length": "2", "Transfer_Encoding": "chunked"}), (400, {"Content_Length": None, "Transfer_Encoding": "chunked"}),
                             (404, {"method": "GET", "Content_Length": None, "Transfer_Encoding": "chunked"})):
            got = self.raw(body, **sent)
            self.assertEqual((got[0], got[2].count("HTTP/1.1 "), "Connection: close" in got[2]), (status, 1, True), sent)
            self.nowhere(got[2])
        self.assertFalse(os.path.exists(self.path))

    def test_what_is_no_request_is_refused_without_its_words(self):
        """A body that comes after a good request can't be told from the next one."""
        body = json.dumps({"address": "https://ai.example.com", "key": self.KEY}).encode()
        out = io.StringIO()
        with contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
            for sent, status in ((b"GET /healthz HTTP/1.1\r\n\r\n" + body, 400), (b"PUT /healthz HTTP/1.1\r\nContent-Length: 0\r\n\r\n" + body, 400), (b"sk-made-up", 400), (b"sk-made-up x", 400),
                                 (b"GET / sk-made-up", 400), (b"GET / HTTP/9.sk-made-up", 400), (b"GET / HTTP/9.9", 505), (b"sk-made-up / HTTP/1.1\r\n", 501), (b"GET /sk-made-up" + b"x" * 70000, 414),
                                 (b"GET / HTTP/1.1\r\nX: sk-made-up" + b"x" * 70000, 431)):
                with socket.create_connection(self.url.removeprefix("http://").split(":"), timeout=10) as s:
                    s.sendall(sent + b"\r\n")
                    s.shutdown(socket.SHUT_WR)
                    got = b""
                    with contextlib.suppress(OSError):
                        while some := s.recv(65536):
                            got += some
                self.assertTrue(f" {status} ".encode() in got or f"Error code: {status}".encode() in got, (sent[:60], got))
                self.nowhere(got.decode())
        self.assertEqual(out.getvalue(), "")

    def test_a_hundred_good_requests_stay_on_one_connection(self):
        conn = http.client.HTTPConnection(self.url.removeprefix("http://"), timeout=10)
        self.addCleanup(conn.close)
        conn.connect()
        sock, head = conn.sock, {"Authorization": "Bearer tok"}
        good = json.dumps({"address": "https://ai.example.com", "key": self.KEY})
        for n in range(100):
            conn.request(*(("GET", "/v1/decider", None, head), ("PUT", "/v1/decider/key", good, head), ("POST", "/v1/decider/disconnect", None, head), ("PUT", "/v1/decider/key", "[]", head))[n % 4])
            with conn.getresponse() as resp:
                resp.read()
                self.assertEqual((resp.status, resp.getheader("Connection"), conn.sock is sock), (400 if n % 4 == 3 else 200, None, True), n)

    def test_only_over_tailscale_or_https(self):
        no = (409, {"error": "The key can only be sent over Tailscale."})
        for host in ("192.168.1.5:8790", "nas.local:8790", None):
            self.assertEqual(self.send("https://ai.example.com", self.KEY, Host=host), no, host)
        self.assertEqual(self.send("https://ai.example.com", self.KEY, Host=None, X_Forwarded_Proto="https"), no)
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.call("GET", "/v1/decider")[0], 200)
        for headers in ({"Host": f"{SHARED[5]}:8790"}, {"Host": "nas.example.com", "X_Forwarded_Proto": "https"}):
            self.assertEqual(self.send("https://ai.example.com", self.KEY, **headers)[0], 200, headers)

    def test_the_app_is_told_whether_a_key_can_come_the_way_it_asks(self):
        def keys(**headers):
            return self.raw(b"", method="GET", path="/v1/decider", **headers)[1]["keys"]
        self.assertEqual([False, False, True, True], [keys(Host="192.168.1.5:8790"), keys(Host="nas.local:8790"), keys(Host=f"{SHARED[5]}:8790"),
                                                      keys(Host="nas.example.com", X_Forwarded_Proto="https")])

    def test_each_answer_that_is_the_status_says_it_too(self):
        """An app that takes the answer to a change for the new status must not lose the field for the key."""
        self.connect()
        for method, path, body in (("PUT", "connection", {"style": "openai", "address": self.ai.url, "model": "made-up-2", "tokens_month": 0}),
                                   ("PUT", "key", {"address": self.ai.url, "key": self.KEY}), ("PUT", "stage", {"stage": "off"}), ("POST", "disconnect", {})):
            status, got = self.call(method, f"/v1/decider/{path}", body)
            self.assertEqual((status, got), (200, self.call("GET", "/v1/decider")[1]), path)
            self.assertTrue(got["keys"])

    def test_a_file_that_cannot_be_written_is_said(self):
        with mock.patch.object(self.keys, "save", side_effect=OSError("no space")):
            self.assertEqual(self.send("https://ai.example.com", self.KEY), (409, {"error": "the file with the key could not be changed"}))
        self.nowhere()


class TheWords(Service):
    """The owner's own lines, typed in the app. The clock says 2027-04-20 in Berlin, and no AI is connected."""
    HAND = ('# Mine\n\nabout me\n- 2027-04-02: "more ships"\n- 2027-03-01: and no\n  westerns\n\n  an indented note\n# Later\n- comedies  when it rains\n- 2027-02-01\n\nthe end\n')

    def setUp(self):
        super().setUp()
        self.api.log = self.lines.append
        self.path = os.path.join(self.tmp, "words.md")

    def by_hand(self, text):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def file(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    def text(self):
        status, got = self.call("GET", "/v1/decider/words")
        self.assertEqual((status, list(got)), (200, ["text"]))
        return got["text"]

    def type(self, text, was=None):
        """was: the lines the app had; None: the ones that are there."""
        return self.call("PUT", "/v1/decider/words", {"text": text, "was": self.call("GET", "/v1/decider/words")[1].get("text", "") if was is None else was})

    def changed(self, hand, typed):
        self.by_hand(hand)
        self.assertEqual(self.type(typed)[0], 200, typed)
        return self.file()

    def test_each_line_gets_its_day_and_keeps_it(self):
        self.assertEqual(self.text(), "")
        self.assertEqual(self.type("more ships\n\n  no westerns \r\n"), (200, {"text": "more ships\nno westerns"}))
        self.assertEqual(self.file(), "- 2027-04-20 more ships\n- 2027-04-20 no westerns\n")
        self.now = datetime(2027, 4, 21, 22, 30, tzinfo=timezone.utc).timestamp()       # the 22nd there
        self.assertEqual(self.type("no westerns at all\nmore ships\nmore ships")[1]["text"], "no westerns at all\nmore ships\nmore ships")
        self.assertEqual(self.file(), "- 2027-04-22 no westerns at all\n- 2027-04-20 more ships\n- 2027-04-22 more ships\n")
        self.assertEqual(self.decider.viewer()[0], ["2027-04-22 no westerns at all", "2027-04-22 more ships", "2027-04-20 more ships"])
        self.assertEqual((self.type("")[1]["text"], self.file()), ("", ""))

    def test_a_line_comes_back_as_it_was_typed(self):
        lines = ["# not a heading", "- a dash", "-", "2027-01-01 a day of its own", "2027-01-01: another", "2027-01-01", ": a colon", "two  spaces | a pipe", "caf\u00e9 \U0001f6a2"]
        for _ in range(2):
            self.assertEqual(self.type("\n".join(lines)), (200, {"text": "\n".join(lines)}))
            self.assertEqual(self.text(), "\n".join(lines))
        self.assertEqual(self.file(), "".join(f"- 2027-04-20 {line}\n" for line in lines))

    def test_a_file_made_by_hand_is_shown_whole_line_by_line(self):
        self.by_hand(self.HAND)
        self.assertEqual(self.text(), '"more ships"\nand no westerns\ncomedies  when it rains\n2027-02-01')
        self.type(self.text())
        self.assertEqual(self.file(), self.HAND, "nothing was changed")

    def test_a_change_keeps_whatever_else_is_in_the_file(self):
        self.by_hand(self.HAND)
        self.type('and no westerns\nno jokes\ncomedies  when it rains\n"more ships"')
        self.assertEqual(self.file(), '# Mine\n\nabout me\n- 2027-04-02: "more ships"\n- 2027-03-01: and no\n  westerns\n- 2027-04-20 no jokes\n\n'
                                      '  an indented note\n# Later\n- comedies  when it rains\n\nthe end\n')
        self.type("")
        self.assertEqual((self.file(), self.text()), ("# Mine\n\nabout me\n\n  an indented note\n# Later\n\nthe end\n", ""))
        self.by_hand("# Mine")
        self.type("ships")
        self.assertEqual(self.file(), "# Mine\n- 2027-04-20 ships\n")

    def test_every_line_stays_under_its_own_heading(self):
        hand = "# Films\n- 2027-01-01 ships\n<!-- note -->\n\n# Never\n- 2027-01-02 westerns\n- comedies\n"
        for typed, now in (
                ("ships\nwesterns\ncomedies\nno jokes", hand + "- 2027-04-20 no jokes\n"),
                ("ships\nlong nights\nwesterns\ncomedies", hand.replace("ships\n", "ships\n- 2027-04-20 long nights\n")),
                ("long nights\nships\nwesterns\ncomedies", hand.replace("- 2027-01-01 ships", "- 2027-04-20 long nights\n- 2027-01-01 ships")),
                ("ships\ncomedies", hand.replace("- 2027-01-02 westerns\n", "")),
                ("ships\nno westerns\ncomedies", hand.replace("2027-01-02 westerns", "2027-04-20 no westerns")),          # only edited: it keeps its place
                ("no westerns\nships\ncomedies", hand.replace("- 2027-01-02 westerns\n", "").replace("- 2027-01-01 ships", "- 2027-04-20 no westerns\n- 2027-01-01 ships")),     # and moved
                ("small ships\nand boats\nwesterns\ncomedies", hand.replace("- 2027-01-01 ships\n", "- 2027-04-20 small ships\n- 2027-04-20 and boats\n")),
                ("ships\nlong nights\ncomedies", hand.replace("- 2027-01-02 westerns\n", "").replace("ships\n", "ships\n- 2027-04-20 long nights\n")),
                ("comedies\nwesterns\nships", hand)):
            self.assertEqual(self.changed(hand, typed), now, typed)
        self.assertEqual(self.changed("# Films\n- ships", "ships\nwesterns"), "# Films\n- ships\n- 2027-04-20 westerns\n", "its last line had no end")

    def test_a_file_made_by_hand_may_be_over_the_limits(self):
        long, many = "ships " * 100, [f"film {n}" for n in range(45)]
        self.assertEqual(self.changed(f"- {long}\n- comedies\n", f"{long.strip()}\nno jokes"), f"- {long}\n- 2027-04-20 no jokes\n")
        self.assertEqual(self.type(f"{long}x\nno jokes"), (400, {"error": "line 1 is too long: a line has 489 characters at most"}), "a new one may not")
        hand = "".join(f"- {line}\n" for line in many)
        self.assertEqual(self.changed(hand, "\n".join(many[1:])), "".join(f"- {line}\n" for line in many[1:]))
        self.assertEqual(self.type("\n".join(["ships", *many[3:]]))[0], 200, "43 of 44")
        self.assertEqual(self.type("\n".join(["ships", "comedies", *many[4:]])), (400, {"error": "there are 43 lines, and 40 is the most"}))

    def test_lines_that_came_since_are_not_lost(self):
        self.by_hand("- ships\n")
        was = self.text()
        self.by_hand("- ships\n- 2027-04-19 by hand\n")
        since = (409, {"error": "The lines have changed since you opened them."})
        self.assertEqual((self.type("ships\nno jokes", was), self.file()), (since, "- ships\n- 2027-04-19 by hand\n"))
        was = self.text()
        self.assertEqual(self.type("ships\nby hand\none", was)[0], 200)
        self.assertEqual((self.type("ships\nby hand\ntwo", was), self.text()), (since, "ships\nby hand\none"))
        for body in ({"text": "ships"}, {"text": "ships", "was": None}, {"text": "ships", "was": ["ships"]}):
            self.assertEqual(self.call("PUT", "/v1/decider/words", body), (400, {"error": "a change comes with the lines it started from: was"}), body)
        self.assertEqual(self.text(), "ships\nby hand\none")

    def test_of_two_changes_at_once_only_one_is_taken(self):
        writes, both = self.decider._write_words, threading.Barrier(2)
        writing, got = threading.Event(), []

        def write(data):
            writing.set()
            with contextlib.suppress(threading.BrokenBarrierError):
                both.wait(0.3)                      # for the other one, which must not get here
            writes(data)
        with mock.patch.object(self.decider, "_write_words", write):
            threads = [threading.Thread(target=lambda line=line: got.append((line, self.type(line, "")[0]))) for line in ("one", "two")]
            threads[0].start()
            writing.wait(5)
            threads[1].start()
            for thread in threads:
                thread.join()
        self.assertEqual((dict(got), self.text()), ({"one": 200, "two": 409}, "one"))

    def test_a_mark_at_the_files_start_hides_no_line(self):
        with open(self.path, "wb") as f:
            f.write(b"\xef\xbb\xbf- 2027-04-01 caf\xc3\xa9s\n- ships\n")
        self.assertEqual((self.text(), self.decider.viewer()[0]), ("caf\u00e9s\nships", ["2027-04-01 caf\u00e9s", "ships"]))
        self.type("caf\u00e9s\nships\nno jokes")
        self.assertEqual((self.file(), self.text()), ("- 2027-04-01 caf\u00e9s\n- ships\n- 2027-04-20 no jokes\n", "caf\u00e9s\nships\nno jokes"))

    def test_the_file_keeps_its_mode_and_a_link_to_it_stays_one(self):
        folder = os.path.join(self.tmp, "elsewhere")
        os.mkdir(folder)
        there = os.path.join(folder, "mine.md")
        os.symlink(there, self.path)
        for mode in (None, 0o664, 0o600):
            if mode:
                os.chmod(there, mode)
            self.assertEqual(self.type(f"ships {mode}")[0], 200)
            self.assertEqual((os.readlink(self.path), os.listdir(folder), stat.S_IMODE(os.stat(there).st_mode), self.text()), (there, ["mine.md"], mode or 0o640, f"ships {mode}"))
        self.assertFalse([name for name in os.listdir(self.tmp) if name.startswith("words.md.")])

    def test_too_much_is_refused_and_never_cut(self):
        most = "x" * 489
        self.assertEqual(self.type(most)[0], 200)
        self.assertEqual(self.decider.viewer()[0], ["2027-04-20 " + most])
        self.assertEqual(self.type("ships\n\n" + most + "x"), (400, {"error": "line 3 is too long: a line has 489 characters at most"}))
        self.assertEqual(self.type("\n".join(["ships"] * 41)), (400, {"error": "there are 41 lines, and 40 is the most"}))
        self.assertEqual(self.text(), most)
        self.assertEqual(self.type("\n".join(["ships"] * 40))[0], 200)
        for body in ({}, [], {"text": None}, {"text": ["ships"]}):
            self.assertEqual(self.call("PUT", "/v1/decider/words", body), (400, {"error": "your lines are sent as text"}), body)

    def test_the_file_is_put_in_place_whole(self):
        self.decider.private = os.path.join(self.tmp, "decider")
        self.path = os.path.join(self.decider.private, "words.md")
        for umask in (0o002, 0o077):
            old = os.umask(umask)
            try:
                self.assertEqual(self.type(f"ships {umask}")[0], 200)
            finally:
                os.umask(old)
            self.assertEqual((stat.S_IMODE(os.stat(self.path).st_mode), os.listdir(self.decider.private)), (0o640, ["words.md"]))
        before = self.file()
        with mock.patch("os.replace", side_effect=OSError("no")):
            self.assertEqual(self.type("jokes"), (409, {"error": "words.md can't be written"}))
        self.assertEqual((self.file(), os.listdir(self.decider.private)), (before, ["words.md"]))

    def test_a_file_that_cannot_be_read_is_not_an_empty_one(self):
        for broken in (b"- 2027-04-02: caf\xe9\n", None):
            if broken:
                with open(self.path, "wb") as f:
                    f.write(broken)
            else:
                os.remove(self.path)
                os.mkdir(self.path)
            for got in (self.call("GET", "/v1/decider/words"), self.type("ships")):
                self.assertEqual(got, (409, {"error": "words.md can't be read"}))

    def test_what_was_typed_is_in_no_log_and_no_event(self):
        self.type("a secret taste")
        self.type("a secret taste\n" + "secret" * 100)
        self.assertNotIn("secret", json.dumps(self.type("a secret taste", "a secret")))
        self.type("a secret taste")
        self.assertEqual(self.lines, ["decider: the owner's own lines were changed"])
        self.assertNotIn("secret", json.dumps(self.store.events(500)))


class RowsNow(Service):
    def test_the_owner_can_start_it(self):
        started = []
        self.decider.job = types.SimpleNamespace(start=lambda: started.append(1) or "", running=True)
        self.assertEqual(self.call("POST", "/v1/decider/rows", {}), (202, {"running": True, "shows": "in Plex within about 5 minutes after it is ordered, or after the stream ends"}))
        self.assertEqual((started, self.call("GET", "/v1/decider")[1]["rows"]["running"]), ([1], True))

    def test_what_stops_the_night_stops_it_too(self):
        self.decider.job = types.SimpleNamespace(start=lambda: "its test hasn't passed", running=False)
        self.assertEqual(self.call("POST", "/v1/decider/rows", {}), (409, {"error": "its test hasn't passed"}))

    def test_switched_off_is_switched_off(self):
        self.assertEqual(self.call("POST", "/v1/decider/rows", {}), (409, {"error": "ordering the rows is switched off"}))

    def test_its_result_stands_beside_the_nights(self):
        self.store.put("decider.rows", {"last": "2027-04-19", "result": {"films": "ordered"}, "fronts": {}, "by_hand": {"at": 5.0, "result": {"films": "no time left"}}})
        got = self.call("GET", "/v1/decider")[1]["rows"]
        self.assertEqual((got["last"]["result"], got["by_hand"], got["running"]),
                         ({"films": "ordered"}, {"at": 5.0, "result": {"films": "no time left"}}, False))


class TheGoals(Service):
    def setUp(self):
        super().setUp()
        disk = types.SimpleNamespace(f_frsize=1, f_blocks=1000, f_bavail=50)
        self.decider.goals = Goals(self.store, ["/queue/Disk1"], self.lines.append, stat=lambda path: disk, device=lambda path: 1)

    def test_they_are_listed_and_set(self):
        volume = {"shelf": "A", "path": "/queue/Disk1", "size": 1000, "free": 50, "full": 95.0, "goal": 90, "coming": 0, "episodes": 0,
                  "room": 0, "must_leave": 50}
        self.assertEqual(self.call("GET", "/v1/decider/goals"), (200, {"volumes": [volume]}))
        self.assertEqual(self.call("PUT", "/v1/decider/goals", {"path": "/queue/Disk1", "goal": 95}),
                         (200, {"volumes": [{**volume, "goal": 95, "must_leave": 0}]}))

    def test_what_is_no_goal_is_refused(self):
        for body in ({}, [], {"path": "/queue/Disk1"}, {"path": "/queue/Disk1", "goal": 99}, {"path": "/queue/Disk9", "goal": 80}):
            self.assertEqual(self.call("PUT", "/v1/decider/goals", body)[0], 400, body)

    def test_without_volumes_there_is_nothing_to_ask(self):
        self.decider.goals = None
        self.assertEqual(self.call("GET", "/v1/decider/goals")[0], 404)


class TheWeek(Service):
    """The list's own rules are tested in test_decider_week.py."""

    def setUp(self):
        super().setUp()
        self.did = []
        self.decider.week = types.SimpleNamespace(view=lambda: {"leaving": []}, act=self.act)

    def act(self, body):
        self.did.append(body)
        if body.get("id") == 9:
            raise Conflict("it has begun")
        return {"id": 1}

    def test_it_is_shown_and_changed_by_hand(self):
        self.assertEqual(self.call("GET", "/v1/decider/week"), (200, {"leaving": []}))
        self.assertEqual(self.call("POST", "/v1/decider/week", {"do": "off", "id": 1}), (200, {"id": 1}))
        self.assertEqual(self.call("POST", "/v1/decider/week", {"do": "off", "id": 9}), (409, {"error": "it has begun"}))
        self.assertEqual(len(self.did), 2)

    def test_without_it_there_is_no_such_route(self):
        self.decider.week = None
        self.assertEqual(self.call("GET", "/v1/decider/week")[0], 404)


class ItsMessage(Service):
    """The job's own rules are tested in test_decider_writing.py."""

    def setUp(self):
        super().setUp()
        self.message = self.store.decider_message_add(at=self.now, night="2027-04-18", model="made-up-1", title="Fewer dramas?", text='["You played none."]',
                                                      titles="[]", answers='["Leave Them Out", "Keep Trying"]')

    def write(self):
        self.decider.writing = Writing(self.store, self.decider.asker, self.decider.clock, self.decider.viewer, self.decider.played, self.decider.ready,
                                       self.decider.known, self.lines.append)

    def test_it_is_shown_and_answered(self):
        self.write()
        status, got = self.call("GET", "/v1/decider/message")
        self.assertEqual((status, got["message"]["title"], got["write"]), (200, "Fewer dramas?", True))
        self.assertEqual(self.call("PUT", "/v1/decider/message", {"write": False})[1]["write"], False)
        self.assertEqual(self.call("PUT", "/v1/decider/message", {"write": "no"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/decider/message", {"do": "answer", "id": self.message, "answer": "Maybe"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/decider/message", {"do": "answer", "id": self.message, "answer": "Keep Trying"})[0], 200)
        self.assertEqual(self.call("POST", "/v1/decider/message", {"do": "close", "id": self.message}), (409, {"error": "it is answered already"}))

    def test_plex_is_not_asked_for_it(self):
        self.connect()
        self.run_test()
        self.make()                                 # a start
        self.api.decider = self.decider
        self.write()
        sections, asked = self.sections, []
        self.decider.libraries.sections = lambda: asked.append(1) or sections()
        self.assertIsNone(self.call("POST", "/v1/decider/message", {"do": "seen", "id": self.message})[1]["next"])
        self.assertIsNone(self.call("POST", "/v1/decider/message", {"do": "close", "id": self.message})[1]["next"], "nobody has asked Plex since the start")
        self.assertEqual((self.call("GET", "/v1/decider/message")[1]["next"], asked), (None, []))
        self.decider.writing.tick()
        self.assertEqual((self.call("GET", "/v1/decider/message")[1]["next"], asked), ("2027-04-25T04:05:00+02:00", [1]))

    def test_without_it_there_is_no_such_route_but_an_answer_stays_on_every_page(self):
        self.assertEqual(self.call("GET", "/v1/decider/message")[0], 404)
        with open(os.path.join(self.tmp, "words.md"), "w", encoding="utf-8") as f:
            f.write("- 2027-04-21: more ships\n- 2027-01-01: fewer jokes\n")
        self.store.decider_message_set(self.message, seen=self.now, done=self.now, answer="Keep Trying")
        line = '2027-04-20: asked "Fewer dramas?", they chose "Keep Trying"'
        self.assertEqual(self.decider.viewer()[0], ["2027-04-21: more ships", line, "2027-01-01: fewer jokes"])
        self.assertEqual(self.decider.viewer(self.now - 86400)[0], ["2027-01-01: fewer jokes"])


class ChoosingNow(Service):
    """The job's own rules are tested in test_decider_sunday.py."""

    def setUp(self):
        super().setUp()
        self.started, self.why = [], ""
        self.decider.limit = "paper"
        self.decider.choose = types.SimpleNamespace(start=self.start, status=lambda: {"running": True, "last": None, "by_hand": None, "next": "2027-04-25"})

    def start(self, path=None):
        if path == "/queue/Disk9":
            raise ValueError("there is no such volume")
        self.started.append(path)
        return self.why

    def stage(self, body):
        return self.call("PUT", "/v1/decider/stage", body)

    def test_the_owner_switches_it_on_as_far_as_the_setting_goes(self):
        self.assertEqual(self.decider.stage(), "off")
        status, got = self.stage({"stage": "paper"})
        self.assertEqual((status, got["choose"], self.decider.stage()), (200, {"stage": "paper", "limit": "paper", "why_not": "no AI is connected", "running": True, "last": None,
                                                                               "by_hand": None, "next": "2027-04-25"}, "paper"))
        self.assertEqual(self.stage({"stage": "auto"}), (409, {"error": "it can't go further than paper here"}))
        for body in ({"stage": "on"}, {}, [], {"stage": 1}, {"stage": ["paper"]}):
            self.assertEqual(self.stage(body)[0], 400, body)
        self.decider.limit = "off"
        self.assertEqual((self.decider.stage(), self.store.get("decider.stage")), ("off", "paper"), "the setting is the stronger one")

    def test_no_stage_goes_above_any_of_the_four_limits(self):
        for n, limit in enumerate(service.STAGES):
            for m, stage in enumerate(service.STAGES):
                self.store.put("decider.stage", "off")
                self.decider.limit = limit
                status, got = self.stage({"stage": stage})
                self.assertEqual((status, self.decider.stage()), (200, stage) if m <= n else (409, "off"), (limit, stage))
                if m > n:
                    self.assertEqual(got, {"error": f"it can't go further than {limit} here"})

    def test_the_owner_can_start_it_for_every_volume_or_for_one(self):
        self.assertEqual(self.call("POST", "/v1/decider/choose", {}), (202, {"running": True}))
        self.assertEqual(self.call("POST", "/v1/decider/room", {"path": "/queue/Disk1"}), (202, {"running": True}))
        self.assertEqual(self.started, [None, "/queue/Disk1"])
        for body in ({}, [], {"path": 1}, {"path": "/queue/Disk9"}):
            self.assertEqual(self.call("POST", "/v1/decider/room", body)[0], 400, body)
        self.why = "it is being asked already"
        self.assertEqual(self.call("POST", "/v1/decider/choose", {}), (409, {"error": "it is being asked already"}))

    def test_keep_and_stop_keeping(self):
        self.assertEqual(self.call("GET", "/v1/decider/keep")[0], 404)
        asked = []
        self.decider.keeping = types.SimpleNamespace(view=lambda: {"waiting": []}, act=lambda body: asked.append(body) or {"kept": True})
        self.assertEqual(self.call("GET", "/v1/decider/keep"), (200, {"waiting": []}))
        self.assertEqual(self.call("POST", "/v1/decider/keep", {"folder": "x"}), (200, {"kept": True}))
        self.assertEqual((asked, self.call("PUT", "/v1/decider/keep", {})[0]), ([{"folder": "x"}], 404))

    def test_without_the_job_it_is_switched_off(self):
        self.decider.choose = None
        self.assertEqual(self.call("POST", "/v1/decider/choose", {}), (409, {"error": "choosing what may leave is switched off"}))
        self.assertEqual(self.call("GET", "/v1/decider")[1]["choose"]["next"], None)


class Question(Service):
    """The one function every other module asks with."""

    def setUp(self):
        super().setUp()
        self.make(on=("choose",))
        self.api.decider = self.decider
        self.connect()
        self.run_test()
        self.ai.seen.clear()
        self.ai.make = lambda body: '{"ok": true}'

    def ask(self, job="choose"):
        return self.decider.question(job, "a title", "the guides", "the page", service.SHORT_FORM, self.check, {"guides": "1"})

    @staticmethod
    def check(text):
        return (json.loads(text), []) if text.startswith("{") else (None, ["not JSON"])

    def test_the_checked_answer(self):
        self.assertEqual(self.ask(), ({"ok": True}, ""))
        [run] = self.decider.runs(job="choose")["runs"]
        self.assertEqual((run["part"], run["versions"]), ("a title", {"guides": "1"}))

    def test_it_says_why_there_is_none(self):
        self.ai.answers = ["no", "no"]
        self.assertEqual(self.ask(), (None, "not JSON"))
        self.assertEqual(self.ask(), ({"ok": True}, ""), "a bad answer costs its own question only")

    def test_switched_off_or_not_ready_asks_nothing(self):
        self.assertEqual(self.ask("rows"), (None, "rows is switched off"))
        self.keys.save(self.ai.url, "sk-made-up")
        self.assertEqual(self.ask(), (None, "the key changed since its test"))
        self.call("POST", "/v1/decider/disconnect", {})
        self.assertEqual(self.ask(), (None, "no AI is connected"))
        self.assertEqual(self.ai.seen, [])

    def test_a_job_nobody_knows_is_a_mistake(self):
        with self.assertRaises(ValueError):
            self.ask("anything")

    def test_after_a_fault_the_job_rests_instead_of_meeting_it_again(self):
        for answer, why, rest in ((503, "it can't be reached", 30 * 60), (402, "there is no credit left", 86400)):
            with self.subTest(why):
                self.ai.seen.clear()
                self.ai.answers = [answer]
                self.assertEqual([self.ask(), self.ask()], [(None, why)] * 2)
                self.now += rest - 1
                self.assertEqual(self.ask(), (None, why))
                self.assertEqual(len(self.ai.seen), 1)
                self.now += 1
                self.assertEqual(self.ask(), ({"ok": True}, ""))

    def test_a_test_that_passes_ends_the_rest(self):
        self.ai.answers = [401]
        self.assertEqual(self.ask(), (None, "the key was refused"))
        self.ai.make = lambda body: GOOD if "tonight" in json.dumps(body).lower() else '{"ok": true}'
        self.assertTrue(self.run_test()["passed"])
        self.assertEqual(self.ask(), ({"ok": True}, ""))


class Runs(Service):
    def test_the_list_and_one_whole(self):
        self.connect()
        self.run_test()
        status, got = self.call("GET", "/v1/decider/runs?limit=2")
        self.assertEqual((status, [r["part"] for r in got["runs"]]), (200, ["long", "form"]))
        self.assertEqual(self.call("GET", "/v1/decider/runs?job=rows")[1], {"runs": []})
        self.assertEqual(self.call("GET", f"/v1/decider/runs?since={self.now + 1}")[1], {"runs": []})
        self.assertEqual(self.call("GET", "/v1/decider/runs?limit=-1")[1]["runs"][0]["part"], "long")
        whole = self.call("GET", f"/v1/decider/runs/{got['runs'][1]['id']}")[1]
        self.assertEqual((whole["answer"], json.loads(whole["form"])["required"]), (GOOD, ["what_matters", "first", "next", "note"]))
        self.assertIn("The Long Bowsprit", whole["page"])

    def test_what_is_not_there(self):
        self.assertEqual(self.call("GET", "/v1/decider/runs/99")[0], 404)
        self.assertEqual(self.call("GET", "/v1/decider/runs/first")[0], 400)
        self.assertEqual(self.call("GET", "/v1/decider/runs?since=yesterday")[0], 400)
        self.assertEqual(self.call("GET", "/v1/decider/nothing")[0], 404)


class Wiring(unittest.TestCase):
    def made(self, trash=None, **env):
        self.said = []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env), mock.patch("automatic.__main__.log", self.said.append):
            for name in ("DECIDER_ROWS", "DECIDER_CHOOSE", "DECIDER_MESSAGE", "DECIDER_LIBRARIES", "OWNER_TZ"):
                if name not in env:
                    os.environ.pop(name, None)
            plex = types.SimpleNamespace(get=lambda path: {"Directory": [{"title": "Films", "key": "2"}]} if path == "/library/sections" else None)
            return make_decider(Store(os.path.join(tmp, "automatic.db")), tmp, plex, None, **{"trash": trash} if trash else {})

    def test_nothing_set_is_off(self):
        d = self.made()
        self.assertEqual((d.switches, d.zone, d.libraries.names, d.clock.month()), (dict.fromkeys(service.JOBS, False), "", (), datetime.now(timezone.utc).strftime("%Y-%m")))

    def test_the_settings(self):
        d = self.made(DECIDER_ROWS="on", DECIDER_LIBRARIES="Films | Shows|", OWNER_TZ="Europe/Berlin")
        self.assertEqual((d.switches["rows"], d.switches["choose"], d.zone, d.libraries.names, d.libraries.sections()), (True, False, "Europe/Berlin", ("Films", "Shows"), {"Films": "2"}))

    def test_choosing_goes_as_far_as_the_setting_says_when_there_is_a_trash(self):
        for word, limit in (("off", "off"), ("paper", "paper"), ("Paper ", "paper"), ("ask", "ask"), (" AUTO", "auto")):
            d = self.made(trash=object(), DECIDER_CHOOSE=word)
            self.assertEqual((d.limit, d.switches["choose"], self.said), (limit, limit != "off", []), word)

    def test_without_the_trash_choosing_goes_as_far_as_paper(self):
        for word, limit, lines in (("off", "off", 0), ("paper", "paper", 0), ("ask", "paper", 1), ("auto", "paper", 1)):
            d = self.made(DECIDER_CHOOSE=word)
            self.assertEqual((d.limit, d.switches["choose"], len(self.said)), (limit, limit != "off", lines), word)
            self.assertTrue(all(word in line and "the Trash" in line for line in self.said), self.said)

    def test_any_other_word_for_choosing_is_off_and_the_log_says_so(self):
        for trash in (None, object()):
            for env in ({"DECIDER_CHOOSE": "on"}, {"DECIDER_CHOOSE": "ask, auto"}, {"DECIDER_CHOOSE": " "}, {}):
                d = self.made(trash=trash, **env)
                self.assertEqual((d.limit, d.switches["choose"], len(self.said)), ("off", False, 1), env)
                self.assertIn("DECIDER_CHOOSE", self.said[0])

    def test_a_message_is_about_the_rows(self):
        for env, on in (({}, False), ({"DECIDER_MESSAGE": "on"}, False), ({"DECIDER_ROWS": "on"}, False), ({"DECIDER_ROWS": "on", "DECIDER_MESSAGE": "on"}, True)):
            d = self.made(**env)
            with mock.patch("automatic.__main__.log") as said:
                job = make_writing(d)
            self.assertEqual((job is not None, said.called), (on, env == {"DECIDER_MESSAGE": "on"}), env)
            self.assertIs(d.writing, job)

    def test_a_zone_that_is_none_is_no_zone(self):
        self.assertEqual(self.made(OWNER_TZ="Mars/Base").zone, "")


class TheChooseJob(unittest.TestCase):
    """From the settings to a list on paper, with the service's own parts: Plex, Sonarr and the .nfo files are made up."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.lines = []
        for p in (mock.patch.dict(os.environ, {"DECIDER_CHOOSE": "paper", "DECIDER_LIBRARIES": "Films|Shows", "OWNER_TZ": "Europe/Berlin", "VISIONARY_URL": ""}),
                  mock.patch("automatic.__main__.log", self.lines.append)):
            p.start()
            self.addCleanup(p.stop)
        self.disk = os.path.join(self.tmp, "disk")
        self.folder = "/queue/Disk1/movies-automated/Example Film (2019)"
        os.makedirs(self.disk + "/movies-automated/Example Film (2019)")
        with open(self.disk + "/movies-automated/Example Film (2019)/Example Film.mkv", "wb") as f:
            f.write(b"x" * 9)
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        self.addCleanup(self.store.close)
        self.store.nfo_ids_set(self.folder, ["imdb://tt11"])
        self.plex = types.SimpleNamespace(get=self.get)
        doc = MovieDoc(versions=[Version(file="Example Film.mkv", size=9, redownload=97, covered_by="L1")],
                       links=[Link(id="L1", match="exact", checks=[Check("2026-12-01T00:00:00Z", 40, 0, 0, 3, "scrape", 1)])])
        paths = Paths({"/queue/Disk1": self.disk}, {self.disk: "/data/disk1"})
        self.nfo = types.SimpleNamespace(paths=paths, roots=lambda: Roots(["/queue/Disk1/movies-automated"], ["/queue/Disk1/tv-automated"]),
                                         read=lambda folder: doc, streaming=lambda: False, enqueue=lambda row: True, lists=None, plex=None,
                                         sonarr=types.SimpleNamespace(get=lambda what: [{"path": "/tv1/Example Show", "monitored": True}, {"monitored": True}]))
        self.decider = make_decider(self.store, self.tmp, self.plex, None)

    def get(self, path):
        if path == "/library/sections":
            return {"Directory": [{"title": "Films", "key": "2"}, {"title": "Shows", "key": "4"}]}
        film = {"type": "movie", "ratingKey": "11", "guid": "plex://movie/11", "title": "Example Film", "year": 2019, "duration": 6_000_000, "addedAt": 1_600_000_000,
                "Guid": [{"id": "imdb://tt11"}], "Media": [{"Part": [{"file": "/data/disk1/movies-automated/Example Film (2019)/Example Film.mkv", "size": 9}]}]}
        if path.endswith("/collection"):
            return {"size": 0}
        films = [film] if "/sections/2/all" in path or "/metadata/11" in path else []
        return {"totalSize": len(films), "Metadata": films}

    def choose(self, **kw):
        return make_choose(self.decider, self.nfo, self.fresh(**kw))

    def fresh(self, **kw):
        tags = make_tags(self.store, None, self.plex)
        return make_fresh(self.decider, **{"nfo": self.nfo, "plex": self.plex, "sessions": lambda: {}, "tags": tags, **kw})

    def test_keeping_needs_no_ai_and_no_list(self):
        self.decider.limit = "off"
        self.assertIsNone(make_keeping(self.decider, self.fresh(nfo=None), None))
        keeping = make_keeping(self.decider, self.fresh(), None)
        got = keeping.act({"folder": self.folder, "title": "Example Film", "keep": True})
        self.assertEqual((got["kept"], [t["reason"] for t in self.store.tags()]), (True, ["keeping"]))

    def test_from_the_facts_to_the_list_on_paper(self):
        disk = types.SimpleNamespace(f_frsize=1, f_blocks=1000, f_bavail=95)
        self.decider.goals = Goals(self.store, ["/queue/Disk1"], self.lines.append, stat=lambda path: disk, device=lambda path: 1)
        job = self.choose()
        facts, around = job.fresh()
        t = facts.titles["plex://movie/11"]
        self.assertEqual((t.pool, t.folder, around.visionary, job.fresh.ahead(facts)), (True, self.folder, frozenset(), {}))
        self.assertIs(self.decider.week, job.week)
        self.assertEqual((job.week.stage(), self.decider.stage()), ("off", "off"))
        self.store.put("decider.stage", "paper")
        self.assertEqual(job.week.stage(), "paper")
        pick = {"guid": t.guid, "folder": t.folder, "title": t.title, "units": 1, "why": "x", "codes": []}
        self.assertEqual(job.week.put([pick]), [t.guid])
        line, = job.week.view()["leaving"]
        self.assertEqual(line["files"], [{"path": self.folder + "/Example Film.mkv", "size": 9}])
        with self.assertRaises(Conflict):
            job.week.act({"do": "yes", "id": line["id"], "files": line["files"]})
        self.assertTrue(os.path.exists(self.disk + "/movies-automated/Example Film (2019)/Example Film.mkv"))

    def test_the_ais_page_and_the_list_count_the_same_size(self):
        """A featurette is no version of the film, and leaves with it."""
        for name, size in (("Featurettes/On the Set.mkv", 4), ("movie.nfo", 50)):
            path = f"{self.disk}/movies-automated/Example Film (2019)/{name}"
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(b"x" * size)
        disk = types.SimpleNamespace(f_frsize=1, f_blocks=1000, f_bavail=95)
        self.decider.goals = Goals(self.store, ["/queue/Disk1"], self.lines.append, stat=lambda path: disk, device=lambda path: 1)
        self.store.put("decider.stage", "paper")
        job = self.choose()
        t = job.fresh()[0].titles["plex://movie/11"]
        job.week.put([{"guid": t.guid, "folder": t.folder, "title": t.title, "units": 1, "why": "x", "codes": []}])
        self.assertEqual((t.bytes, job.week.view()["leaving"][0]["bytes"]), (13, 13))

    def test_a_match_that_was_changed_in_plex_is_told(self):
        self.fresh()()
        self.assertNotIn("nfo-other-film", self.store.get("attention.posted") or {})
        self.store.nfo_ids_set(self.folder, ["imdb://tt12"])
        self.fresh()()
        self.assertIn("Example Film (2019): Plex says Example Film (2019), imdb tt11, and its .nfo says imdb tt12.",
                      self.store.get("attention.posted")["nfo-other-film"]["detail"])

    def trash(self):
        """The Trash itself, with a mover that moves nothing yet."""
        self.sent = []
        mover = types.SimpleNamespace(enqueue=lambda path, by, **kw: self.sent.append((path, by)) or {"id": 1}, view=lambda n: {"state": "queued", "note": None})
        return Trash(self.store, self.nfo.paths, self.nfo.roots, mover, None, libraries=lambda: ["/data/disk1/movies-automated"], streaming=lambda: False,
                     log=self.lines.append, read=self.nfo.read)

    def test_with_choosing_off_only_the_owners_own_lines_go(self):
        self.decider.limit = "off"
        self.store.put("decider.stage", "auto")
        for trash, state in ((None, "refused"), (self.trash(), "agreed")):
            self.assertIsNone(make_choose(self.decider, self.nfo, self.fresh(), trash))
            week = self.decider.week
            self.assertEqual((week.view()["stage"], week.view()["leaving"]), ("off", week.rows()))
            line = week.act({"do": "add", "folder": self.folder})
            try:
                week.act({"do": "yes", "id": line["id"], "files": line["files"]})
            except Conflict as e:
                self.assertEqual(str(e), "nothing can be offloaded here yet")
            self.assertEqual(week.rows()[-1]["state"], state)
        self.assertEqual((self.sent, self.lines), ([(self.folder, "the owner")], [f"trash: {self.folder}: on its way to the Trash, 1 files"]))
        self.assertEqual((self.decider.status()["choose"]["stage"], self.decider.status()["choose"]["running"]), ("off", False))
        for asks in (self.decider.choose_now, lambda: self.decider.make_room({"path": "/queue/Disk1"})):
            with self.assertRaisesRegex(Conflict, "switched off"):
                asks()

    def test_the_trash_stands_behind_the_list_at_every_limit(self):
        self.decider.goals = object()
        for limit in ("off", "paper", "ask", "auto"):
            self.decider.limit = limit
            make_choose(self.decider, self.nfo, self.fresh())
            self.assertIsInstance(self.decider.week.offload, OnlyPlans)
            make_choose(self.decider, self.nfo, self.fresh(), self.trash())
            self.assertIsInstance(self.decider.week.offload, IntoTheTrash)

    def test_one_thread_looks_after_the_list(self):
        started = []
        thread = lambda target, name, daemon: types.SimpleNamespace(start=lambda: started.append((name, target)))      # noqa: E731
        self.decider.goals = object()
        with mock.patch("automatic.__main__.threading.Thread", thread):
            start_choose(self.decider, self.nfo, self.fresh(), None)
            self.assertEqual(started, [("choose", self.decider.choose.run)], "which looks after the list too")
            self.decider.limit = "off"
            start_choose(self.decider, self.nfo, self.fresh(), None)
            self.assertEqual((started[1:], self.decider.choose), ([("week", self.decider.week.run)], None))
            self.decider.week = None
            start_choose(self.decider, self.nfo, self.fresh(nfo=None), None)
            self.assertEqual((len(started), self.decider.week), (2, None), "without the .nfo files there is no list")

    def test_it_is_off_or_lacks_what_it_needs(self):
        self.assertIsNone(self.choose(), "no volumes")
        self.decider.goals = object()
        self.assertIsNone(self.choose(nfo=None))
        self.assertIsNone(self.choose(plex=None))
        self.assertEqual(len(self.lines), 3)
        self.assertIsNotNone(self.choose())
        self.decider.limit = "off"
        self.assertIsNone(self.choose())
        self.assertEqual(len(self.lines), 3)

    def test_days_that_cannot_be_read_are_the_usual_ones(self):
        self.decider.goals = object()
        with mock.patch.dict(os.environ, {"DECIDER_DAYS": "Easter=whenever"}):
            job = self.choose()
        self.assertEqual((job.days, job.fresh.days), (US_DAYS, US_DAYS))


class ThePage(unittest.TestCase):
    def test_the_made_up_titles_are_forty_and_have_every_column(self):
        self.assertEqual(([r["id"] for r in ROWS], len({r["title"] for r in ROWS})), (list(range(1, 41)), 40))
        for r in ROWS:
            self.assertRegex(r["length"] + ", " + r["up front"], r"^\d+ min, \d of 7$")
        for name, page in zip(("rows-longest.txt", "choose-longest.txt"), service.trial()[1:]):
            with open(os.path.join(os.path.dirname(__file__), "decider_pages", name), encoding="utf-8") as f:
                self.assertGreaterEqual(len(page), len(f.read()), f"a real page is never longer than the one that was tried: {name}")


if __name__ == "__main__":
    unittest.main()
