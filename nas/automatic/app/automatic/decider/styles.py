"""One question to the owner's AI, in the OpenAI style or in Claude's, and what each error means.

A request never offers a tool. What comes back is text for the job's own check to read; no part of it gets into a
fault's words, for a provider's error can repeat what it was sent."""
import http.client
import json
import re
import socket
import time
import urllib.parse
from dataclasses import dataclass

from .connect import home_ip

CLAUDE_VERSION = "2026-10-21"
TEMPERATURE = 0.3
MAX_ANSWER = 2 * 1024 * 1024
KEEPALIVE_S = 60            # an answer can take minutes without a byte: this shows a dead line
NOT_IN_CLAUDE = ("maxItems", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf")
FAULTS = {401: ("stop", "the key was refused"), 402: ("stop", "there is no credit left"),
          403: ("stop", "the key was refused"), 404: ("stop", "it doesn't know this model or address"),
          408: ("later", "it took too long"), 413: ("stop", "the page is too long for this model"),
          429: ("stop", "it got too many requests, or its spending limit is reached"), 504: ("later", "it took too long")}


@dataclass(frozen=True)
class Reply:
    text: str
    why: str                # "", or why it can't be used: blank | cut off | refused
    tokens_in: int = 0
    tokens_out: int = 0


class Fault(Exception):
    """No answer. kind: "later" may be over by tomorrow; "stop" needs the owner. status: the HTTP one, if there was one. what: for the
    log, that status or an error's name and number, never its words."""

    def __init__(self, kind, why, status=None, what=""):
        super().__init__(why)
        self.kind, self.why, self.status, self.what = kind, why, status, what or (f"HTTP {status}" if status else "")


def claude_shape(form):
    """The form without the limits Claude's API answers with 400; the job's check holds those."""
    out = {}
    for key, value in form.items():
        if key in NOT_IN_CLAUDE or (key == "minItems" and value > 1):
            continue
        if key == "properties":                         # its keys are the form's own field names
            value = {name: claude_shape(field) for name, field in value.items()}
        elif isinstance(value, dict):
            value = claude_shape(value)
        out[key] = value
    return out


def request(conn, key, system, page, form):
    """(path, headers, body)."""
    path = urllib.parse.urlsplit(conn.address).path
    path += "" if re.search(r"/v\d[^/]*(/|$)", path) else "/v1"          # some end otherwise: /v1beta/openai
    headers = {"Content-Type": "application/json"}
    if conn.style == "claude":
        if key:
            headers["x-api-key"] = key
        headers["anthropic-version"] = CLAUDE_VERSION
        return path + "/messages", headers, {
            "model": conn.model, "max_tokens": conn.max_tokens, "system": system, "messages": [{"role": "user", "content": page}],
            "output_config": {"format": {"type": "json_schema", "schema": claude_shape(form)}}}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    shape = {"type": conn.shape}
    if conn.shape == "json_schema":
        shape["json_schema"] = {"name": "answer", "strict": True, "schema": form}
    body = {"model": conn.model, conn.limit: conn.max_tokens, "response_format": shape,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": page}]}
    if conn.temperature:
        body["temperature"] = TEMPERATURE
    return path + "/chat/completions", headers, body


def _dict(v):
    return v if isinstance(v, dict) else {}


def reply(style, body):
    """What an answer's body holds. One of another shape is a blank answer."""
    body = _dict(body)
    usage = _dict(body.get("usage"))
    if style == "claude":
        parts = body.get("content")
        texts = [b.get("text") for b in (parts if isinstance(parts, list) else ()) if _dict(b).get("type") == "text"]
        text, end = texts[-1] if texts else "", body.get("stop_reason")
        whole, cut = end == "end_turn", end in ("max_tokens", "model_context_window_exceeded")
        tokens, known = ("input_tokens", "output_tokens"), "stop_reason" in body
    else:
        choices = body.get("choices")
        choice = _dict(choices[0] if isinstance(choices, list) and choices else None)
        message, end = _dict(choice.get("message")), choice.get("finish_reason")
        text, whole, cut = message.get("content"), end == "stop" and not message.get("refusal"), end == "length"
        tokens, known = ("prompt_tokens", "completion_tokens"), "finish_reason" in choice
    text = text if isinstance(text, str) else ""
    if cut:
        why = "cut off"
    elif known and not whole:
        why = "refused"
    else:
        why = "" if known and text.strip() else "blank"
    used = [n if type(n) is int and n > 0 else 0 for n in map(usage.get, tokens)]
    return Reply("" if why == "blank" else text, why, *used)


def _read(sock, response, end):
    """The whole body, in pieces against one time limit: some providers send blanks to keep the line open."""
    pieces, size = [], 0
    # With its last byte the answer may let go of the line, and a line that is gone takes no time limit.
    while not response.isclosed() and (piece := _until(sock, end, lambda: response.read1(65536))):
        pieces.append(piece)
        size += len(piece)
        if size > MAX_ANSWER:
            raise http.client.HTTPException("too long")
    if response.length:
        raise http.client.HTTPException("it broke off")
    return b"".join(pieces)


def _until(sock, end, do):
    left = end - time.monotonic()
    if left <= 0:
        raise TimeoutError
    sock.settimeout(left)
    return do()


def _open(conn, timeout):
    """A connection that is open and may be sent to. http.client follows no redirect and reads no proxy setting."""
    parts = urllib.parse.urlsplit(conn.address)
    secure = parts.scheme == "https"
    http_ = (http.client.HTTPSConnection if secure else http.client.HTTPConnection)(parts.hostname, parts.port, timeout=timeout)
    http_.connect()
    http_.auto_open = 0                 # never a second connection that nobody checked
    if (conn.home or not secure) and not home_ip(http_.sock.getpeername()[0]):
        http_.close()
        raise Fault("stop", "the address isn't inside the home network any more" if secure else "without https it has to be inside the home network")
    http_.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for name in ("TCP_KEEPIDLE", "TCP_KEEPINTVL"):
        if hasattr(socket, name):
            http_.sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), KEEPALIVE_S)
    return http_


def send(conn, key, system, page, form, timeout=900):
    """(Reply, seconds). Raises Fault when there is no answer to read."""
    path, headers, body = request(conn, key, system, page, form)
    start, http_ = time.monotonic(), None
    try:
        http_ = _open(conn, timeout)
        sock = http_.sock               # http_ lets go of it once the answer begins
        _until(sock, start + timeout, lambda: http_.request("POST", path, json.dumps(body).encode(), headers))
        with _until(sock, start + timeout, http_.getresponse) as response:
            status = response.status
            if status // 100 != 2:
                kind, why = FAULTS.get(status) or (("stop", "the address sends requests elsewhere") if status // 100 == 3 else
                                                   ("later", "it can't run now, or doesn't take this request") if status < 500 else
                                                   ("later", "it can't be reached"))
                raise Fault(kind, why, status)
            raw = _read(sock, response, start + timeout)
    except TimeoutError:
        raise Fault("later", "it took too long") from None
    except (OSError, http.client.HTTPException) as e:
        raise Fault("later", "it can't be reached", what=f"{type(e).__name__} {getattr(e, 'errno', None) or ''}".strip()) from None
    finally:
        if http_ is not None:
            http_.close()
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = None
    return reply(conn.style, answer), time.monotonic() - start
