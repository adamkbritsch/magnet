"""One question in each style, and what each error means (a made-up AI, no network)."""
import contextlib
import http.client
import json
import socket
import time
import unittest
from dataclasses import replace
from unittest import mock

from automatic.decider import styles
from automatic.decider.connect import Connection
from automatic.decider.styles import Fault, Reply, claude_shape, reply, request, send
from fake_ai import FakeAI

FORM = {"type": "object", "additionalProperties": False, "required": ["first"],
        "properties": {"first": {"type": "array", "minItems": 0, "maxItems": 10, "items": {"type": "integer", "enum": [1, 2]}}}}
KEY = "sk-made-up"


def conn(style, address="https://ai.example.com", **kw):
    return Connection("c1", style, address, "made-up-1", False, **kw)


class Requests(unittest.TestCase):
    def test_the_bodies(self):
        path, headers, body = request(conn("openai"), KEY, "guides", "page", FORM)
        self.assertEqual((path, headers), ("/v1/chat/completions", {"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"}))
        self.assertEqual(body, {
            "model": "made-up-1", "max_tokens": 6000, "temperature": 0.3,
            "messages": [{"role": "system", "content": "guides"}, {"role": "user", "content": "page"}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": FORM}}})
        path, headers, body = request(conn("claude"), KEY, "guides", "page", FORM)
        self.assertEqual((path, headers), ("/v1/messages", {"Content-Type": "application/json", "x-api-key": KEY, "anthropic-version": "2026-10-21"}))
        self.assertEqual(body, {
            "model": "made-up-1", "max_tokens": 6000, "system": "guides", "messages": [{"role": "user", "content": "page"}],
            "output_config": {"format": {"type": "json_schema", "schema": claude_shape(FORM)}}})

    def test_what_the_test_found_out_is_what_is_sent(self):
        _, _, body = request(conn("openai", shape="json_object", temperature=False, limit="max_completion_tokens", max_tokens=16000), KEY, "g", "p", FORM)
        self.assertEqual({k: v for k, v in body.items() if k != "messages"},
                         {"model": "made-up-1", "max_completion_tokens": 16000, "response_format": {"type": "json_object"}})
        _, _, body = request(conn("claude", shape="json_object", temperature=True, limit="max_completion_tokens"), KEY, "g", "p", FORM)
        self.assertEqual(set(body), {"model", "max_tokens", "system", "messages", "output_config"}, "Claude's style has one way only")

    def test_an_address_that_already_ends_in_the_version(self):
        for style, end in (("openai", "/chat/completions"), ("claude", "/messages")):
            for address, path in (("https://ai.example.com", "/v1" + end), ("https://ai.example.com/v1", "/v1" + end),
                                  ("https://ai.example.com/api/v1", "/api/v1" + end), ("https://ai.example.com/api", "/api/v1" + end),
                                  ("https://ai.example.com/v1beta/openai", "/v1beta/openai" + end), ("https://ai.example.com/api/v3", "/api/v3" + end),
                                  ("https://ai.example.com/vault", "/vault/v1" + end)):
                self.assertEqual(request(conn(style, address), KEY, "g", "p", FORM)[0], path)

    def test_no_key_sends_no_header_for_one(self):
        for style in ("openai", "claude"):
            self.assertFalse({"authorization", "x-api-key"} & {h.lower() for h in request(conn(style), "", "g", "p", FORM)[1]})

    def test_no_request_offers_a_tool(self):
        for style in ("openai", "claude"):
            _, _, body = request(conn(style), "k", "guides", "page", FORM)
            self.assertFalse({"tools", "tool_choice", "functions", "mcp_servers", "thinking", "web_search_options"} & set(body))

    def test_a_shape_without_what_claude_refuses(self):
        self.assertEqual(claude_shape({"type": "array", "minItems": 0, "maxItems": 10, "items": {"type": "integer", "minimum": 1, "enum": [1, 2]}}),
                         {"type": "array", "minItems": 0, "items": {"type": "integer", "enum": [1, 2]}})
        self.assertEqual(claude_shape({"type": "array", "minItems": 3, "items": {"type": "number", "maximum": 5, "multipleOf": 2}}),
                         {"type": "array", "items": {"type": "number"}})
        named = {"type": "object", "additionalProperties": False, "required": ["minimum"], "properties": {"minimum": {"type": "integer", "minimum": 1}}}
        self.assertEqual(claude_shape(named)["properties"], {"minimum": {"type": "integer"}}, "a field may be called that")
        before = json.dumps(FORM)
        claude_shape(FORM)
        self.assertEqual(json.dumps(FORM), before)


class Replies(unittest.TestCase):
    def test_claude_answers_with_its_last_text(self):
        body = {"stop_reason": "end_turn", "usage": {"input_tokens": 7, "output_tokens": 3},
                "content": [{"type": "text", "text": "first"}, {"type": "thinking", "thinking": "x"}, {"type": "text", "text": "last"}]}
        self.assertEqual(reply("claude", body), Reply("last", "", 7, 3))

    def test_other_ends(self):
        def openai(end, **message):
            return reply("openai", {"choices": [{"finish_reason": end, "message": {"content": "x", **message}}]}).why
        self.assertEqual([openai(e) for e in ("stop", "length", "content_filter", "tool_calls", None)], ["", "cut off", "refused", "refused", "refused"])
        self.assertEqual(openai("stop", refusal="No."), "refused")
        got = [reply("claude", {"stop_reason": e, "content": [{"type": "text", "text": "x"}]}).why
               for e in ("end_turn", "max_tokens", "model_context_window_exceeded", "refusal", "schema_enforcement_failed", "tool_use", None)]
        self.assertEqual(got, ["", "cut off", "cut off", "refused", "refused", "refused", "refused"])

    def test_a_body_of_another_shape_is_a_blank_answer(self):
        for style in ("openai", "claude"):
            for body in ({}, [], None, "x", 5, {"choices": []}, {"choices": [None]}, {"choices": [{"finish_reason": "stop"}]}, {"error": "x"},
                         {"choices": [{"finish_reason": "stop", "message": {"content": None}}]}, {"stop_reason": "end_turn", "content": [None, "x"]},
                         {"stop_reason": "end_turn", "content": []}, {"stop_reason": "end_turn", "content": 5}, {"choices": [{"finish_reason": "stop", "message": {"content": ["x"]}}], "usage": "x"}):
                self.assertEqual(reply(style, body), Reply("", "blank", 0, 0), body)

    def test_a_count_below_nothing_is_no_count(self):
        body = {"choices": [{"finish_reason": "stop", "message": {"content": "x"}}], "usage": {"prompt_tokens": -900, "completion_tokens": True}}
        self.assertEqual(reply("openai", body), Reply("x", "", 0, 0))


class Sending(unittest.TestCase):
    style = "openai"

    def setUp(self):
        self.use(self.style)

    def use(self, style):
        self.style, self.ai = style, FakeAI(style, good='{"first": [1]}')
        self.addCleanup(self.ai.close)

    def ask(self, timeout=10, **kw):
        return send(conn(self.style, self.ai.url, **kw), KEY, "guides", "page", FORM, timeout)

    def fault(self, **kw):
        start = time.monotonic()
        with self.assertRaises(Fault) as e:
            self.ask(**kw)
        self.last_seconds = time.monotonic() - start
        return e.exception

    def asked(self, style, *answers):
        self.use(style)
        self.ai.answers = list(answers)
        return self.ask()[0]

    def test_a_good_answer(self):
        for style, path in (("openai", "/v1/chat/completions"), ("claude", "/v1/messages")):
            self.assertEqual(self.asked(style, "good"), Reply('{"first": [1]}', "", 120, 30))
            [(where, headers, body)] = self.ai.seen
            self.assertEqual((where, body), (path, request(conn(style, self.ai.url), KEY, "guides", "page", FORM)[2]))
            self.assertIn(KEY, (headers.get("x-api-key"), headers.get("authorization", "").removeprefix("Bearer ")))
        self.assertGreater(self.ask()[1], 0)

    def test_letters_of_any_language_arrive_whole(self):
        self.assertEqual(self.asked("openai", "Größe – 日本").text, "Größe – 日本")

    def test_answers_that_cannot_be_used(self):
        for style in ("openai", "claude"):
            for how in ("blank", "spaces", "cut off", "refused"):
                self.assertEqual(self.asked(style, how).why, "blank" if how == "spaces" else how)

    def test_every_status_has_its_kind(self):
        table = {"the key was refused": (401, 403), "there is no credit left": (402,), "it doesn't know this model or address": (404,),
                 "the page is too long for this model": (413,), "it got too many requests, or its spending limit is reached": (429,),
                 "the address sends requests elsewhere": (301, 302, 307, 308)}
        later = {"it can't run now, or doesn't take this request": (400, 422), "it took too long": (408, 504),
                 "it can't be reached": (500, 502, 503, 529)}
        for style in ("openai", "claude"):
            self.use(style)
            for kind, rows in (("stop", table), ("later", later)):
                for why, codes in rows.items():
                    for code in codes:
                        self.ai.answers = [code]
                        got = self.fault()
                        self.assertEqual((got.kind, got.why, got.status), (kind, why, code))
                        self.assertNotIn(KEY, f"{got} {got!r}", "the answer repeats the request's headers")

    def test_a_redirect_is_not_followed(self):
        other = FakeAI("openai")
        self.addCleanup(other.close)
        self.ai.answers = [("redirect", other.url)]
        self.assertEqual(self.fault().kind, "stop")
        self.assertEqual(other.seen, [])

    def test_an_answer_that_breaks_off(self):
        for how in ("hang up", "half"):
            self.ai.answers = [how]
            got = self.fault()
            self.assertEqual((got.kind, got.why, got.status), ("later", "it can't be reached", None), how)

    def test_the_line_may_be_closed_with_the_last_byte(self):
        """A newer Python (3.12.16, in the container) closes it itself as soon as the body is whole; here every one does."""
        read1 = http.client.HTTPResponse.read1

        def newer(response, n=-1):
            got = read1(response, n)
            if response.length == 0 and not response.isclosed():
                response._close_conn()
            return got
        with mock.patch.object(http.client.HTTPResponse, "read1", newer):
            for style in ("openai", "claude"):
                self.assertEqual(self.asked(style, "good"), Reply('{"first": [1]}', "", 120, 30))
            self.ai.answers = ["half"]
            self.assertEqual(self.fault().why, "it can't be reached", "a body that isn't whole is still none")

    def test_nobody_there(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.ai.url = f"http://127.0.0.1:{s.getsockname()[1]}"
        self.assertEqual((self.fault().kind, self.fault().why), ("later", "it can't be reached"))

    def test_a_slow_drip_ends_at_the_time_limit(self):
        self.ai.answers = [("drip", 0.05)]
        got = self.fault(timeout=0.5)
        self.assertEqual((got.kind, got.why, self.last_seconds < 2), ("later", "it took too long", True))

    def test_an_answer_of_any_length_is_not_read_to_its_end(self):
        self.ai.answers = ["x" * 5000]
        with mock.patch.object(styles, "MAX_ANSWER", 1000):
            self.assertEqual(self.fault().kind, "later")

    @contextlib.contextmanager
    def peer(self, ip):
        class Socket(socket.socket):
            def getpeername(self):
                return ip, 80

        def connect(address, timeout=None, source_address=None, **kw):
            s = Socket()
            s.settimeout(timeout)
            s.connect(address)
            return s
        with mock.patch("socket.create_connection", connect):
            yield

    def test_the_key_is_not_sent_in_the_clear_to_a_stranger(self):
        # The name was at home when it was entered and resolves elsewhere now: checked on the open socket, before a byte is sent.
        with self.peer("8.8.8.8"):
            got = self.fault()
        self.assertEqual((got.kind, got.why), ("stop", "without https it has to be inside the home network"))
        self.assertEqual(self.ai.seen, [])
        with self.peer("192.168.1.5"):
            self.assertEqual(self.ask()[0].why, "")

    def test_one_that_left_the_home_gets_nothing_over_https_either(self):
        # Nobody agreed to a company for it.
        def ask(home):
            return send(replace(conn("openai", self.ai.url.replace("http:", "https:")), home=home), KEY, "guides", "page", FORM, 10)[0]
        with mock.patch("http.client.HTTPSConnection", http.client.HTTPConnection), self.peer("8.8.8.8"):
            with self.assertRaises(Fault) as e:
                ask(home=True)
            self.assertEqual((e.exception.kind, e.exception.why, self.ai.seen), ("stop", "the address isn't inside the home network any more", []))
            self.assertEqual(ask(home=False).why, "", "one outside the home, agreed to")

    def test_a_proxy_in_the_settings_is_not_used(self):
        with mock.patch.dict("os.environ", {"http_proxy": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}):
            self.assertEqual(self.ask()[0].why, "")


if __name__ == "__main__":
    unittest.main()
