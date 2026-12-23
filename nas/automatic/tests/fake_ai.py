"""A stand-in AI server: it speaks the OpenAI style and Claude's, and plays the bad answers."""
import http.server
import json
import threading

BLANK = {"blank": "", "spaces": "  \n \t "}
ENDS = {"openai": {"cut off": "length", "refused": "content_filter", "": "stop"},
        "claude": {"cut off": "max_tokens", "refused": "refusal", "": "end_turn"}}


class FakeAI:
    """answers: used in turn, and "good" once they run out. Each is one of:

        "good"                      self.good, whole
        "blank", "spaces"           an answer with nothing in it
        "cut off", "refused"        self.good, but the answer says it ended that way
        any other text              that text, whole
        a dict                      that body, as it is
        a number                    that status, with a body that repeats the request's headers
        ("redirect", address)       a 302 to there
        ("drip", seconds)           a body that comes one space at a time
        "hang up"                   the connection closes without an answer
        "half"                      it closes in the middle of the body

    good: a text, or a function that makes it from the request's body.
    refuses: words; a request whose body names one as a key or a value is answered with 400, before any answer is used.
    seen: every request as (path, headers in lower case, body)."""

    def __init__(self, style, good="ok"):
        self.style, self.answers, self.refuses, self.seen = style, [], set(), []
        self.make = good if callable(good) else lambda body: good
        self.good, self.closed = "", threading.Event()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                fake._answer(self)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.closed.set()                   # a drip ends too
        self.server.shutdown()
        self.server.server_close()

    def _names(self, value):
        if isinstance(value, dict):
            return any(k in self.refuses or self._names(v) for k, v in value.items())
        if isinstance(value, list):
            return any(map(self._names, value))
        return isinstance(value, str) and value in self.refuses

    def _body(self, how):
        text = BLANK.get(how, self.good if how in ("good", "cut off", "refused") else how)
        end = ENDS[self.style].get(how, ENDS[self.style][""])
        if self.style == "openai":
            return {"choices": [{"index": 0, "finish_reason": end, "message": {"role": "assistant", "content": text}}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 30}}
        return {"type": "message", "role": "assistant", "stop_reason": end, "usage": {"input_tokens": 120, "output_tokens": 30},
                "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}]}

    def _answer(self, request):
        body = json.loads(request.rfile.read(int(request.headers["Content-Length"])))
        self.seen.append((request.path, {k.lower(): v for k, v in request.headers.items()}, body))
        self.good = self.make(body)
        how = 400 if self._names(body) else self.answers.pop(0) if self.answers else "good"
        if how == "hang up":
            return
        status, headers, wait = 200, {}, None
        if isinstance(how, tuple) and how[0] == "redirect":
            status, headers, how = 302, {"Location": how[1]}, {}
        elif isinstance(how, tuple):
            how, wait = {}, how[1]
        elif isinstance(how, int):
            status, how = how, {"error": {"message": str(dict(request.headers))}}
        raw = b" " * 10_000 if wait else json.dumps(how if isinstance(how, dict) else self._body("good" if how == "half" else how)).encode()
        request.send_response(status)
        for name, value in {"Content-Type": "application/json", "Content-Length": str(len(raw)), **headers}.items():
            request.send_header(name, value)
        request.end_headers()
        try:
            if wait:
                for n in range(len(raw)):
                    request.wfile.write(raw[n:n + 1])
                    if self.closed.wait(wait):
                        return
            else:
                request.wfile.write(raw[:len(raw) // 2] if how == "half" else raw)
        except OSError:
            pass            # the asker had enough
