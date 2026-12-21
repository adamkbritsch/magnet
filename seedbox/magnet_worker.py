#!/usr/bin/env python3
"""Magnet's seedbox worker.

Cron starts it every 5 minutes:  magnet_worker.py <root>
<root>/jobs/*.json are jobs the NAS service dropped through the relay; each one becomes
<root>/results/<id>.json, and then the job file is removed. Every tracker scrape and every
automatable site search runs here, on the seedbox, never on the NAS or the Mac.

Python 3 standard library only, one thread, one process at a time (an flock on <root>/.lock).
Nothing is installed on the box: this file is the whole worker.
"""
import base64
import datetime
import fcntl
import glob
import http.client
import json
import os
import random
import socket
import struct
import sys
import time
import urllib.parse
import urllib.request

RUN_BUDGET_S = 240          # finish before the next 5-minute run starts
JOB_GLOB = "jobs/*.json"

DEFAULT_TRACKERS = (        # asked for every hash; in the 2026-12 spike these five answered for all of them
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://open.demonii.com:1337/announce",
)
UDP_BATCH = 70              # hashes per BEP 15 scrape packet
HTTP_BATCH = 40             # info_hash parameters per /scrape request
TIMEOUT_S = 3               # per UDP try or HTTP request
TRIES = 2                   # UDP sends per request
SKIP_AFTER_RUNS = 3         # a tracker with no answer in 3 runs in a row is skipped ...
SKIP_RETRY_DAYS = 7         # ... and tried again once a week
PROTOCOL_ID = 0x41727101980
CONN_TTL_S = 55             # a BEP 15 connection id lasts a minute
USER_AGENT = "magnet-worker/1"


def _iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat(timespec="seconds")


def _write_json(path, obj):
    """Write obj to path atomically: a dot-tmp beside it, then os.replace."""
    d, name = os.path.split(path)
    tmp = os.path.join(d, "." + name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _clock():
    return time.time()      # one wall clock for deadlines and the skip list


def _log(msg):
    print(msg, flush=True)      # cron appends stdout to worker.log


def _load_state(root):
    try:
        with open(os.path.join(root, "state.json")) as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _bdec(data, i):
    c = data[i:i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return int(data[i + 1:j]), j + 1
    if c == b"l":
        i, out = i + 1, []
        while data[i:i + 1] != b"e":
            v, i = _bdec(data, i)
            out.append(v)
        return out, i + 1
    if c == b"d":
        i, out = i + 1, {}
        while data[i:i + 1] != b"e":
            k, i = _bdec(data, i)
            v, i = _bdec(data, i)
            out[k] = v
        return out, i + 1
    if c.isdigit():
        j = data.index(b":", i)
        n = int(data[i:j])
        if len(data) < j + 1 + n:
            raise ValueError("short string")
        return data[j + 1:j + 1 + n], j + 1 + n
    raise ValueError("bad bencode")


def bdecode(data):
    """Bencode to Python (bytes keys and strings). ValueError on anything malformed."""
    try:
        v, end = _bdec(data, 0)
    except (IndexError, RecursionError) as e:
        raise ValueError(str(e))
    if end != len(data):
        raise ValueError("trailing data")
    return v


def _hex_hash(v):
    """A 40-hex or 32-base32 infohash as lowercase hex, else None."""
    if not isinstance(v, str):
        return None
    v = v.strip()
    if len(v) == 40:
        try:
            bytes.fromhex(v)
            return v.lower()
        except ValueError:
            return None
    if len(v) == 32:
        try:
            return base64.b32decode(v.upper()).hex()
        except (ValueError, base64.binascii.Error):
            return None
    return None


def _days_since(iso, now):
    try:
        t = datetime.datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError):
        return float("inf")
    return (now - t) / 86400


def _udp_request(sock, addr, packet, tid, action, deadline):
    """Send up to TRIES times; return (action, data) of the matching reply, or None."""
    for _ in range(TRIES):
        if _clock() >= deadline:
            return None
        try:
            sock.sendto(packet, addr)
        except OSError:
            return None
        end = time.monotonic() + TIMEOUT_S
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            sock.settimeout(left)
            try:
                data, _ = sock.recvfrom(65536)
            except socket.timeout:
                break
            except OSError:
                return None
            if len(data) >= 8:
                a, t = struct.unpack(">II", data[:8])
                if t == tid and a in (action, 3):
                    return a, data
    return None


def _udp(url, hashes, deadline):
    """BEP 15. Returns (asked, answered, {hash: (seeders, completed, leechers)})."""
    u = urllib.parse.urlsplit(url)
    try:
        host, port = u.hostname, u.port
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM) if host and port else []
    except (OSError, ValueError, UnicodeError):
        infos = []
    if not infos:
        return True, False, {}          # a name that doesn't resolve is a tracker that doesn't answer
    family, _, _, _, addr = infos[0]
    asked, answered, counts = False, False, {}
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        conn, conn_at = None, 0.0
        for i in range(0, len(hashes), UDP_BATCH):
            if _clock() >= deadline:
                break
            batch = hashes[i:i + UDP_BATCH]
            if conn is None or time.monotonic() - conn_at > CONN_TTL_S:
                tid = random.getrandbits(32)
                asked = True
                r = _udp_request(sock, addr, struct.pack(">QII", PROTOCOL_ID, 0, tid), tid, 0, deadline)
                if r is None or r[0] != 0 or len(r[1]) < 16:
                    break
                conn, conn_at = struct.unpack(">Q", r[1][8:16])[0], time.monotonic()
                answered = True
            tid = random.getrandbits(32)
            packet = struct.pack(">QII", conn, 2, tid) + b"".join(bytes.fromhex(x) for x in batch)
            r = _udp_request(sock, addr, packet, tid, 2, deadline)
            if r is None:
                conn = None             # the next batch connects again
                continue
            action, data = r
            if action != 2:             # 3: the tracker's error for this batch
                continue
            for j, x in enumerate(batch):
                off = 8 + 12 * j
                if off + 12 > len(data):
                    break
                counts[x] = struct.unpack(">III", data[off:off + 12])
    return asked, answered, counts


def _scrape_url(url):
    u = urllib.parse.urlsplit(url)
    head, _, last = u.path.rpartition("/")
    if not last.startswith("announce"):
        return None                     # BEP 48: no /announce, no scrape
    path = head + "/scrape" + last[len("announce"):]
    return urllib.parse.urlunsplit((u.scheme, u.netloc, path, u.query, ""))


def _http(url, hashes, deadline):
    """HTTP(S) /scrape. Returns (asked, answered, {hash: (seeders, completed, leechers)})."""
    surl = _scrape_url(url)
    if not surl:
        return False, False, {}
    asked, answered, counts = False, False, {}
    for i in range(0, len(hashes), HTTP_BATCH):
        if _clock() >= deadline:
            break
        batch = hashes[i:i + HTTP_BATCH]
        query = "&".join("info_hash=" + urllib.parse.quote_from_bytes(bytes.fromhex(x), safe="") for x in batch)
        full = surl + ("&" if "?" in surl else "?") + query
        asked = True
        try:
            req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                reply = bdecode(r.read(4 << 20))
        except (OSError, ValueError, http.client.HTTPException):
            continue
        if not isinstance(reply, dict):
            continue
        answered = True
        files = reply.get(b"files")
        if not isinstance(files, dict):
            continue                    # "failure reason": answered, nothing usable
        for x in batch:
            f = files.get(bytes.fromhex(x))
            if not isinstance(f, dict):
                counts[x] = (0, 0, 0)   # answered without it: it doesn't know the hash
                continue
            try:
                counts[x] = (int(f.get(b"complete", 0)), int(f.get(b"downloaded", 0)), int(f.get(b"incomplete", 0)))
            except (TypeError, ValueError):
                pass
    return asked, answered, counts


def scrape(items, state, deadline):
    """I4 scrape: each item {"infohash", "trackers"} is asked of its own trackers plus
    DEFAULT_TRACKERS, each tracker once. Returns [{"infohash", "per_tracker": [...]}]; a
    tracker that gave no answer is {"tracker", "ok": False} with no counts, never zeros."""
    skip = state.setdefault("skip", {})
    want = {}                           # lowercased url -> [url as first seen, [hashes]]
    per_item = []
    for it in items:
        raw = it.get("infohash") if isinstance(it, dict) else None
        hx = _hex_hash(raw)
        keys = []
        if hx:
            for t in list(it.get("trackers") or []) + list(DEFAULT_TRACKERS):
                if not isinstance(t, str) or not t.strip():
                    continue
                t = t.strip()
                k = t.lower()
                if k in keys:
                    continue
                keys.append(k)
                want.setdefault(k, [t, []])[1].append(hx)
        per_item.append((raw, hx, keys))

    defaults = {t.strip().lower() for t in DEFAULT_TRACKERS}
    order = sorted(want, key=lambda k: (k not in defaults, -len(want[k][1]), k))
    found = {}
    for k in order:
        url, hashes = want[k][0], list(dict.fromkeys(want[k][1]))
        entry = skip.get(url) or {}
        if entry.get("fails", 0) >= SKIP_AFTER_RUNS and _days_since(entry.get("since"), _clock()) < SKIP_RETRY_DAYS:
            continue
        if _clock() >= deadline:
            continue
        scheme = url.split(":", 1)[0].lower()
        if scheme == "udp":
            asked, answered, counts = _udp(url, hashes, deadline)
        elif scheme in ("http", "https"):
            asked, answered, counts = _http(url, hashes, deadline)
        else:
            asked, answered, counts = False, False, {}
        if answered:
            skip.pop(url, None)
        elif asked:
            skip[url] = {"fails": entry.get("fails", 0) + 1, "since": _iso(_clock())}
        found[k] = counts

    out = []
    for raw, hx, keys in per_item:
        rows = []
        for k in keys:
            c = found.get(k, {}).get(hx)
            if c is None:
                rows.append({"tracker": want[k][0], "ok": False})
            else:
                rows.append({"tracker": want[k][0], "ok": True,
                             "seeders": c[0], "leechers": c[2], "completed": c[1]})
        out.append({"infohash": raw, "per_tracker": rows})
    return out


def search(items, deadline, sleep=time.sleep, now=time.time):
    return []


def run_job(job, state, deadline):
    """One job dict in, its I4 result dict out. Never raises."""
    kind = job.get("kind")
    out = {"id": job.get("id")}
    try:
        if kind == "scrape":
            out["items"] = scrape(job.get("items") or [], state, deadline)
        elif kind == "search":
            out["items"] = search(job.get("items") or [], deadline)
        else:
            out["error"] = "unknown kind"
    except Exception as e:      # a bug in one job must not wedge the queue
        out.pop("items", None)
        out["error"] = "crash: " + type(e).__name__
    out["finished"] = _iso(time.time())
    return out


def main(root, now=time.time):
    for sub in ("jobs", "results"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)
    lock = open(os.path.join(root, ".lock"), "a")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return 0                # another run holds it; this one has nothing to do
    try:
        deadline = now() + RUN_BUDGET_S
        state = _load_state(root)
        paths = sorted(glob.glob(os.path.join(root, JOB_GLOB)),
                       key=lambda p: (os.path.getmtime(p), p))
        done = 0
        for path in paths:
            if now() >= deadline:
                break
            stem = os.path.basename(path)[:-len(".json")]
            try:
                with open(path) as f:
                    job = json.load(f)
                if not isinstance(job, dict):
                    raise ValueError("job is not an object")
            except (OSError, ValueError):
                os.replace(path, path + ".bad")
                continue
            job.setdefault("id", stem)
            result = run_job(job, state, deadline)
            _write_json(os.path.join(root, "results", stem + ".json"), result)
            os.remove(path)
            _write_json(os.path.join(root, "state.json"), state)
            done += 1
        left = len(glob.glob(os.path.join(root, JOB_GLOB)))
        _log(f"{_iso(now())} jobs done {done}, left {left}")
        return 0
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: magnet_worker.py <root>", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
