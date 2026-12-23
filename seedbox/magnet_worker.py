#!/usr/bin/env python3
"""Magnet's seedbox worker.

A screen loop on the box runs it every 5 minutes, each run under `timeout 285`:  magnet_worker.py <root>
The loop appends its output to <root>/worker.log, which the worker trims to its last LOG_KEEP bytes.
<root>/jobs/*.json are jobs the NAS service dropped through the relay; each one becomes
<root>/results/<id>.json, and then the job file is removed. Every tracker scrape, every
automatable site search and every detail-page read runs here, on the seedbox, never on the NAS or the Mac.

Python 3 standard library only, one thread, one process at a time (an flock on <root>/.lock).
Nothing is installed on the box: this file is the whole worker.
"""
import base64
import contextlib
import email.utils
import datetime
import fcntl
import glob
import html
import http.client
import json
import os
import random
import re
import signal
import socket
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

RUN_BUDGET_S = 240          # finish well inside the loop's `timeout 285`
JOBS_WAIT = 75              # a run's exit code when jobs are left: the loop then rests 20 s, after any other 5 minutes
HALF_S = 120                # a job younger than this that is no JSON yet is still being written
TASKS_WAIT_ABOVE = 125      # the account's cap is 150 tasks (threads too): above this no job starts
_TASK_FILES = ("/sys/fs/cgroup/pids.current", "/sys/fs/cgroup/pids/pids.current")
LOG_NAME = "worker.log"     # where the loop appends each run's output
LOG_MAX = 1 << 20           # past 1 MiB ...
LOG_KEEP = 256 << 10        # ... keep the last 256 KiB, from a line start
JOB_GLOB = "jobs/*.json"
FIRST = "now-"              # a job the owner asked for by hand: before every other
HEAD_BYTES = 4 << 20        # a head job copies this much of a file's start: the relay's fetch limit
HEAD_RESULTS_MAX = 256 << 20    # uncollected heads in results/: no new copy past this (Seedbox, 12-22)
CHECK_DIR = "magnet-check"  # the NAS checker's torrents, each in its own magnet-check/<hash>, beside the root

DEFAULT_TRACKERS = (        # asked for every hash; in the 2026-12 spike these five answered for all of them
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://open.demonii.com:1337/announce",
)
UDP_BATCH = 70              # hashes per BEP 15 scrape packet
HTTP_BATCH = 40             # info_hash parameters per /scrape request
TIMEOUT_S = 3               # per UDP try, and per read of an HTTP request
HTTP_TOTAL_S = 10           # one whole HTTP /scrape request, however its bytes arrive
TRIES = 2                   # UDP sends per request
SKIP_AFTER_RUNS = 3         # a tracker with no answer in 3 runs in a row is skipped ...
SKIP_RETRY_DAYS = 7         # ... and tried again once a week
PROTOCOL_ID = 0x41727101980
CONN_TTL_S = 55             # a BEP 15 connection id lasts a minute
USER_AGENT = "magnet-worker/1"

QUERY_GAP_S = 3             # one query every 3 s per site, unless its own "gap" says longer
SLOW_SURE = 3               # a job's first questions to such a site are asked even when that holds the job up
RESULT_KEEP_S = 3 * 86400   # a result is taken away once it is saved; one still here after this was missed
LOOP_TIMEOUT_S = 285        # the screen loop's `timeout` on each run (w4-seedbox.md); a run must end before it
COOLDOWN_S = 3600           # a site that rate-limits or challenges rests this long, across runs ...
COOLDOWN_MAX_S = 86400      # ... doubling on each repeat, up to a day
RETRY_AFTER_MAX_S = 7 * 86400   # a site's own Retry-After is honoured, up to a week
SEARCH_TIMEOUT_S = 15       # per read
SEARCH_TOTAL_S = 30         # one whole site request
SEARCH_MAX_BYTES = 2 << 20
SEARCH_UA = "Mozilla/5.0 (X11; Linux x86_64) magnet-worker/1"
# Only interstitial pages carry these. A bare "challenge-platform" is not one: Cloudflare puts
# /cdn-cgi/challenge-platform/scripts/jsd/ on ordinary pages too (seen on LimeTorrents, 2026-12).
CHALLENGE_MARKERS = ("__cf_chl_", "_cf_chl_opt", "/cdn-cgi/challenge-platform/h/", "<title>just a moment",
                     "cf-browser-verification")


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


class _Overtime(TimeoutError):
    """A whole request ran past its limit (an OSError, so callers treat it as no answer)."""


@contextlib.contextmanager
def _time_limit(seconds):
    """Bound one whole request: connect, headers and a body that may drip in a byte at a time.
    A socket timeout only bounds each read. Single-threaded, so the one interval timer is ours."""
    def _overtime(signum, frame):
        raise _Overtime()
    old = signal.signal(signal.SIGALRM, _overtime)
    signal.setitimer(signal.ITIMER_REAL, max(seconds, 0.01))
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def _clock():
    return time.time()      # one wall clock for deadlines and the skip list


def _log(msg):
    print(msg, flush=True)      # the screen loop appends stdout to worker.log


def _tasks():
    """The account's tasks in use (its cgroup's pids.current), or None when that can't be read."""
    for path in _TASK_FILES:
        try:
            with open(path) as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            continue
    return None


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
            with _time_limit(HTTP_TOTAL_S), urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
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


def _new_run():
    """What lasts for one whole run of the worker, across its jobs."""
    return {"failed": set(), "answered": False, "next_ok": {}, "stopped": {}}


def _settle_skip(state, run):
    """End of a run: one more failure for each tracker that never answered in it, unless no
    tracker answered at all (then the box was offline, not the trackers)."""
    if not run["answered"]:
        return
    skip = state.setdefault("skip", {})
    for url in sorted(run["failed"]):
        entry = skip.get(url) or {}
        skip[url] = {"fails": entry.get("fails", 0) + 1, "since": _iso(_clock())}


def scrape(items, state, deadline, run=None):
    """I4 scrape: each item {"infohash", "trackers"} is asked of its own trackers plus
    DEFAULT_TRACKERS, each tracker once. Returns [{"infohash", "per_tracker": [...]}]; a
    tracker that gave no answer is {"tracker", "ok": False} with no counts, never zeros.
    run: the run's shared state from main(); a direct call is a run of its own."""
    own_run = run is None
    run = _new_run() if own_run else run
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
        try:
            if scheme == "udp":
                asked, answered, counts = _udp(url, hashes, deadline)
            elif scheme in ("http", "https"):
                asked, answered, counts = _http(url, hashes, deadline)
            else:
                asked, answered, counts = False, False, {}
        except Exception:               # a malformed URL or reply is one tracker with no answer
            asked, answered, counts = False, False, {}
        if answered:
            skip.pop(url, None)
            run["failed"].discard(url)
            run["answered"] = True
        elif asked:
            run["failed"].add(url)      # counted once per run, in _settle_skip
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
    if own_run:
        _settle_skip(state, run)
    return out


def _q(s):
    return urllib.parse.quote(s, safe="")


def _req_apibay(base, q, item=None):
    return base + "/q.php?q=" + _q(q) + "&cat=0", None, {}


def _req_torrents_csv(base, q, item=None):
    return base + "/service/search?q=" + _q(q) + "&size=50", None, {}


def _req_limetorrents(base, q, item=None):
    return base + "/search/all/" + _q(q.replace(" ", "-")) + "/seeds/1/", None, {}


def _req_knaben(base, q, item=None):
    # "100%": every word of the query must match; "score" ignored the query (2026-12 capture).
    body = {"search_type": "100%", "search_field": "title", "query": q, "order_by": "seeders",
            "order_direction": "desc", "size": 50, "hide_unsafe": True, "hide_xxx": True}
    return base + "/v1", json.dumps(body).encode(), {"Content-Type": "application/json"}


EZTV_PAGE = 100             # rows per EZTV API page, its maximum


def _eztv_want(item):
    """(IMDb digits, season, episode) for an episode query that carries an IMDb id, else None.
    EZTV (hub ruling N5) is optional: its own API only, episodes only, and it fails closed."""
    item = item if isinstance(item, dict) else {}
    m = re.fullmatch(r"(?:tt)?(\d{5,10})", str(item.get("imdb") or "").strip())
    e = re.search(r"\bS(\d{1,2})E(\d{1,3})\b", str(item.get("query") or ""), re.I)
    return (m.group(1), int(e.group(1)), int(e.group(2))) if m and e else None


def _req_eztv(base, q, item=None):
    imdb = _eztv_want(item)[0]
    return base + "/api/get-torrents?imdb_id=%s&limit=%d&page=1" % (imdb, EZTV_PAGE), None, {"Accept": "application/json"}


def _result(name, infohash, seeders, leechers, size, page="", magnet="", size_tol=0):
    """size_tol: bytes either side of size that a rounded display can't tell apart; 0 = exact."""
    return {"name": name, "infohash": infohash, "magnet": magnet, "seeders": seeders,
            "leechers": leechers, "size": size, "size_tol": size_tol, "page": page}


def _int(v):
    try:
        return int(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0


_UNITS = {"B": 1, "KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30, "TB": 1 << 40}


def _size(text):
    """A shown size like "1.51 GB" (binary units) -> (bytes, half a unit of its last digit); (0, 0) if not a size."""
    m = re.match(r"^\s*([\d,]+)(?:\.(\d+))?\s*([KMGT]?B)\s*$", text or "", re.I)
    if not m:
        return 0, 0
    unit, decimals = _UNITS[m.group(3).upper()], m.group(2) or ""
    value = float(m.group(1).replace(",", "") + ("." + decimals if decimals else ""))
    return int(round(value * unit)), (int(round(0.5 * 10 ** -len(decimals) * unit)) if unit > 1 else 0)


def _rounded(b, base, max_decimals=2):
    """When b is v * base**n for a v with at most max_decimals decimals: (v, n, decimals), fewest first."""
    if not isinstance(b, int) or b < base:
        return None
    n = 1
    while n < 4 and b >= base ** (n + 1):
        n += 1
    unit = base ** n
    for d in range(max_decimals + 1):
        v = round(b / unit, d)
        if abs(v * unit - b) < 1:          # rounded or truncated to whole bytes
            return v, n, d
    return None


def _knaben_size(b, tracker):
    """Knaben rebuilds most byte counts from its sources' rounded displays (2026-12 capture: 34 of 44 TPB rows
    off by up to ~1 MB). TPB and YTS show two decimals in binary units. 1337x shows binary units too, but
    Knaben scales its number by 1000 ("40.7 GB" -> 40,700,000,000), so those rows are rescaled."""
    b = _int(b)
    if tracker == "1337x":
        r = _rounded(b, 1000)
        if r:
            v, n, d = r
            return int(round(v * 1024 ** n)), int(round(0.5 * 10 ** -d * 1024 ** n))
    r = _rounded(b, 1024)
    if r:
        return b, int(round(0.005 * 1024 ** r[1]))
    return b, 0


def _parse_apibay(data, base, item=None):
    rows = json.loads(data)
    if not isinstance(rows, list) or not rows:
        return None                         # apibay says "no results" with its placeholder row, never []
    out = []
    for r in rows:
        if not isinstance(r, dict) or "info_hash" not in r or "name" not in r:
            return None
        hx = _hex_hash(r["info_hash"])
        if not hx or hx == "0" * 40:        # the "No results returned" placeholder row
            continue
        out.append(_result(r["name"], hx, _int(r.get("seeders")), _int(r.get("leechers")), _int(r.get("size")),
                           page="https://thepiratebay.org/description.php?id=%s" % r.get("id", "")))
    return out


def _parse_torrents_csv(data, base, item=None):
    d = json.loads(data)
    if not isinstance(d, dict) or not isinstance(d.get("torrents"), list):
        return None
    out = []
    for r in d["torrents"]:
        hx = _hex_hash(r.get("infohash")) if isinstance(r, dict) else None
        if hx:
            out.append(_result(r.get("name") or "", hx, _int(r.get("seeders")), _int(r.get("leechers")),
                               _int(r.get("size_bytes"))))
    return out if out or not d["torrents"] else None    # rows we can't read are a shape we don't know


def _parse_knaben(data, base, item=None):
    d = json.loads(data)
    if not isinstance(d, dict) or not isinstance(d.get("hits"), list):
        return None
    out = []
    for r in d["hits"]:
        hx = _hex_hash(r.get("hash")) if isinstance(r, dict) else None
        if not hx:
            continue
        magnet = r.get("magnetUrl") if str(r.get("magnetUrl") or "").startswith("magnet:") else ""
        size, tol = _knaben_size(r.get("bytes"), r.get("tracker"))
        out.append(_result(r.get("title") or "", hx, _int(r.get("seeders")), _int(r.get("peers")), size,
                           page=r.get("details") or "", magnet=magnet, size_tol=tol))
    return out if out or not d["hits"] else None        # rows we can't read are a shape we don't know


_LIME_ROW = re.compile(r'<tr[^>]*>\s*<td class="tdleft">.*?</tr>', re.S)


def _parse_limetorrents(data, base, item=None):
    text = data.decode("utf-8", "replace")
    start = text.find('class="table2"')
    if start < 0:
        return [] if re.search(r"<h2[^>]*>\s*No results found\s*</h2>", text) else None
    end = text.find("</table>", start)
    table = text[start:end if end > 0 else len(text)]
    out = []
    for m in _LIME_ROW.finditer(table):
        row = m.group(0)
        hm = re.search(r'/torrent/([0-9A-Fa-f]{40})\.torrent(?:\?title=([^"]*))?"', row)
        pm = re.search(r'<a href="(/[^"]+?\.html)">([^<]*)</a>', row)
        if not (hm and pm):
            continue
        name = html.unescape(pm.group(2)).strip()
        if name.endswith("..") and hm.group(2):     # the list cuts long names; the link's title doesn't
            name = re.sub(r"\s+", " ", urllib.parse.unquote(hm.group(2)).replace("-", " ")).strip()
        seeds = re.search(r'class="tdseed">([^<]*)<', row)
        leech = re.search(r'class="tdleech">([^<]*)<', row)
        size, tol = next((_size(c) for c in re.findall(r'class="tdnormal">([^<]*)<', row) if _size(c)[0]), (0, 0))
        out.append(_result(name, hm.group(1).lower(), _int(seeds and seeds.group(1)), _int(leech and leech.group(1)),
                           size, page=base + pm.group(1), size_tol=tol))
    return out or None          # a table with no row we can read is a shape we don't know


def _parse_eztv(data, base, item=None):
    """EZTV's API lists a whole show, newest first: keep the asked episode's rows. The domain and the
    no-match reply are from the box's 2026-12-21 capture; the row fields are from third-party wrappers'
    docs, not a capture, so any other shape reads as unrecognised."""
    d = json.loads(data)
    if not isinstance(d, dict):
        return None
    rows = d.get("torrents")
    if rows is None:                        # no match: the reply carries no torrents at all
        return [] if str(d.get("torrents_count")).strip() == "0" else None
    if not isinstance(rows, list):
        return None
    _, season, episode = _eztv_want(item)
    out, readable = [], 0
    for r in rows:
        hx = _hex_hash(r.get("hash")) if isinstance(r, dict) else None
        if not hx:
            continue
        readable += 1
        if _int(r.get("season")) != season or _int(r.get("episode")) != episode:
            continue
        magnet = r.get("magnet_url") if str(r.get("magnet_url") or "").startswith("magnet:") else ""
        name = re.sub(r"\s+EZTV\s*$", "", str(r.get("title") or ""), flags=re.I).strip()
        out.append(_result(name, hx, _int(r.get("seeds")), _int(r.get("peers")), _int(r.get("size_bytes")),
                           page=r.get("episode_url") or "", magnet=magnet))
    if rows and not readable:
        return None                         # rows we can't read are a shape we don't know
    if not out and _int(d.get("torrents_count")) > len(rows):
        return "incomplete"                 # only the first page was read: not finding it here isn't "none"
    return out


SITES = {
    # It answered one question every 3 s for 80 minutes, then 429 (2026-12-23).
    "apibay": {"base": "https://apibay.org", "request": _req_apibay, "parse": _parse_apibay, "gap": 10},
    "torrents-csv": {"base": "https://torrents-csv.com", "request": _req_torrents_csv, "parse": _parse_torrents_csv},
    "limetorrents": {"base": "https://www.limetorrents.fun", "request": _req_limetorrents, "parse": _parse_limetorrents},
    "knaben": {"base": "https://api.knaben.org", "request": _req_knaben, "parse": _parse_knaben},
    # Optional (N5). eztvx.to answered from the box on 2026-12-21; the domain has moved before (eztv.ag, eztv.re).
    "eztv": {"base": "https://eztvx.to", "request": _req_eztv, "parse": _parse_eztv,
             "accepts": lambda item: _eztv_want(item) is not None},
}


def _fetch(site, url, body=None, headers=None):
    """One HTTP request. Returns (status, lowercased headers, body bytes); raises OSError,
    ValueError or http.client.HTTPException when there is no HTTP answer at all."""
    h = {"User-Agent": SEARCH_UA, "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=h)
    with _time_limit(SEARCH_TOTAL_S):
        try:
            with urllib.request.urlopen(req, timeout=SEARCH_TIMEOUT_S) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(SEARCH_MAX_BYTES)
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(SEARCH_MAX_BYTES)


def _is_challenge(headers, data):
    if headers.get("cf-mitigated", "").strip().lower() == "challenge":
        return True
    text = data[:300000].decode("utf-8", "replace").lower()
    return any(m in text for m in CHALLENGE_MARKERS)


def _search_row(item, error, results=()):
    return {"query": item.get("query"), "site": item.get("site"), "error": error, "results": list(results)}


def _retry_after(value, now):
    """Seconds a Retry-After header asks for (a number, or an HTTP date), or None when unreadable."""
    value = (value or "").strip()
    if not value:
        return None
    if value.isdigit():
        return min(int(value), RETRY_AFTER_MAX_S)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    return min(max(when.timestamp() - now, 0), RETRY_AFTER_MAX_S)


def _cooldown_s(strikes, retry_after):
    if retry_after is not None:
        return retry_after
    return min(COOLDOWN_S * 2 ** max(strikes - 1, 0), COOLDOWN_MAX_S)


def _gap(key):
    """Seconds between two requests to a site (SITES), or to any other host."""
    return (SITES.get(key) or {}).get("gap", QUERY_GAP_S)


def _per_site(items):
    """I4 items {"query", "sites": [...], "imdb"?} -> one {"query", "site", "imdb"} per site."""
    rows = []
    for it in items:
        it = it if isinstance(it, dict) else {}
        sites = it.get("sites")
        for site in (sites if isinstance(sites, list) else [it.get("site")]):
            rows.append({"query": it.get("query"), "site": site, "imdb": it.get("imdb")})
    return rows


def search(items, deadline, sleep=time.sleep, now=time.time, run=None, state=None):
    """I4 search: each item {"query", "sites": [...]} (or one "site") gives one
    {"query", "site", "error", "results"} per site, in item order.
    Sites are taken round-robin, one query every _gap per site; one with a longer gap holds up no other: what
    it had no time for when they are done is "skipped", after its first SLOW_SURE. A challenge page or a
    429 stops that site for the rest of the run (run: main()'s, across jobs) and rests it across
    runs (state["site_cooldown"]: Retry-After, else COOLDOWN_S doubling per repeat); a reply whose
    shape the parser doesn't recognise is an error, never an empty result. error "" means
    the site really answered."""
    items = _per_site(items)
    run = _new_run() if run is None else run
    out = [None] * len(items)
    queues, first_seen = {}, {}
    for i, it in enumerate(items):
        site, q = it.get("site"), it.get("query")
        spec = SITES.get(site) if isinstance(site, str) else None
        accepts = spec.get("accepts") if spec else None
        if spec is None or not isinstance(q, str) or not q.strip() or (accepts and not accepts(it)):
            out[i] = _search_row(it, "skipped")
            continue
        first_seen.setdefault(site, len(first_seen))
        queues.setdefault(site, []).append(i)
    next_ok, stopped, asked = run["next_ok"], run["stopped"], {}
    cool = state.setdefault("site_cooldown", {}) if state is not None else {}
    for site, c in list(cool.items()):
        if not isinstance(c, dict):
            del cool[site]
        elif site not in stopped and float(c.get("until") or 0) > now():
            stopped[site] = c.get("why") or "rate-limited"     # still resting from an earlier run
    while any(queues.values()):
        site = min((s for s in queues if queues[s]), key=lambda s: (next_ok.get(s, 0.0), first_seen[s]))
        i = queues[site].pop(0)
        it = items[i]
        if site in stopped:
            out[i] = _search_row(it, stopped[site])
            continue
        wait = next_ok.get(site, 0.0) - now()
        if wait > QUERY_GAP_S and asked.get(site, 0) >= SLOW_SURE and not any(q for s, q in queues.items() if s != site):
            out[i] = _search_row(it, "skipped")
            continue
        asked[site] = asked.get(site, 0) + 1
        if wait > 0:
            sleep(wait)
        if now() >= deadline:
            out[i] = _search_row(it, "skipped")
            continue
        spec = SITES[site]
        url, body, headers = spec["request"](spec["base"], it["query"].strip(), it)
        try:
            status, hdrs, data = _fetch(site, url, body, headers)
        except (OSError, ValueError, http.client.HTTPException):
            stopped[site] = "network"
            out[i] = _search_row(it, "network")
            continue
        finally:
            next_ok[site] = now() + _gap(site)
        if _is_challenge(hdrs, data) or status == 429:
            stopped[site] = out_err = "challenge" if status != 429 else "rate-limited"
            strikes = int((cool.get(site) or {}).get("strikes") or 0) + 1
            rest = _cooldown_s(strikes, _retry_after(hdrs.get("retry-after"), now()))
            cool[site] = {"until": now() + rest, "strikes": strikes, "why": out_err}
            out[i] = _search_row(it, out_err)
            continue
        cool.pop(site, None)            # the site answered: no rest owed
        if status >= 500:
            out_err = "network"
        elif status != 200:
            out_err = "unrecognised"
        else:
            try:
                rows = spec["parse"](data, spec["base"], it)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                rows = None
            if rows is None:
                out_err = "unrecognised"
            elif isinstance(rows, str):     # a parser's own error word, e.g. "incomplete"
                out_err = rows
            else:
                out[i] = _search_row(it, "", rows)
                continue
        out[i] = _search_row(it, out_err)
    return out


DETAIL_TEXT_MAX = 32 << 10      # characters of a page's description sent back: a whole mediainfo dump fits
DETAIL_SKIP_HOSTS = ("1337x", "eztv", "nyaa")   # FlareSolverr-tagged indexers: never asked (the hub's rule)
_TPB_PAGE = re.compile(r"description\.php\?id=(\d+)")
_PRE = re.compile(r"<(pre|textarea)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)
_DROP = re.compile(r"<(script|style|head|noscript)\b.*?</\1\s*>", re.S | re.I)
_BREAK = re.compile(r"<\s*(?:br|/p|/div|/tr|/li|/h\d|/td|/dd|/dt)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]*>")


def _lines(text):
    return "\n".join(ln.strip() for ln in text.splitlines() if ln.strip())[:DETAIL_TEXT_MAX]


def _page_text(data):
    """A detail page's own description: its <pre> and <textarea> blocks (where a mediainfo dump or a
    .nfo sits) when it has any, else the page's text, scripts and styles dropped."""
    page = data.decode("utf-8", "replace")
    blocks = [m.group(2) for m in _PRE.finditer(page)]
    src = "\n".join(blocks) if blocks else _DROP.sub(" ", page)
    return _lines(html.unescape(_TAG.sub("", _BREAK.sub("\n", src))))


def _detail_request(url):
    """(URL to fetch, how to read it, the key it paces and rests under), or None for a page never asked:
    not http(s), or on a FlareSolverr-tagged site. A Pirate Bay page is read through apibay's API, whose
    "descr" is the uploader's description; pages on a search site share that site's pacing and rest."""
    if not isinstance(url, str) or not url:
        return None
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or any(s in host for s in DETAIL_SKIP_HOSTS):
        return None
    m = _TPB_PAGE.search(url)
    if m and ("thepiratebay" in host or "apibay" in host or "/thepiratebay/" in u.path.lower()):
        return SITES["apibay"]["base"] + "/t.php?id=" + m.group(1), "apibay", "apibay"   # knaben: /thepiratebay/...
    key = next((name for name, spec in SITES.items() if url.startswith(spec["base"] + "/")), host)
    # Sites hand out page URLs with spaces in them (LimeTorrents); http.client refuses those unescaped.
    fetch = urllib.parse.urlunsplit((u.scheme, u.netloc, urllib.parse.quote(u.path, safe="/%:@!$&'()*+,;=-._~"),
                                     urllib.parse.quote(u.query, safe="/?%:@!$&'()*+,;=-._~"), ""))
    return fetch, "html", key


def _detail_text(how, data):
    if how == "apibay":
        d = json.loads(data)
        if not isinstance(d, dict) or not isinstance(d.get("descr"), str):
            return None
        return _lines(d["descr"])
    return _page_text(data)


def detail(items, deadline, sleep=time.sleep, now=time.time, run=None, state=None):
    """W4 Task 21: each item {"infohash", "url"} gives {"infohash", "url", "error", "text"}, in item
    order: the page's description, for what a link's name leaves out. Paced and rested like search
    (one request every _gap per site or host; a challenge page or a 429 stops it for the run and
    rests it across runs). A bot check is never solved: it is only reported."""
    run = _new_run() if run is None else run
    next_ok, stopped = run["next_ok"], run["stopped"]
    cool = state.setdefault("site_cooldown", {}) if state is not None else {}
    out = []
    for it in items:
        it = it if isinstance(it, dict) else {}
        row = {"infohash": it.get("infohash"), "url": it.get("url"), "error": "skipped", "text": ""}
        out.append(row)
        req = _detail_request(it.get("url"))
        if req is None:
            continue
        url, how, key = req
        c = cool.get(key)
        if key not in stopped and isinstance(c, dict) and float(c.get("until") or 0) > now():
            stopped[key] = c.get("why") or "rate-limited"     # still resting from an earlier run
        if key in stopped:
            row["error"] = stopped[key]
            continue
        wait = next_ok.get(key, 0.0) - now()
        if wait > 0:
            sleep(wait)
        if now() >= deadline:
            continue
        try:
            status, hdrs, data = _fetch(key, url)
        except (OSError, ValueError, http.client.HTTPException):
            stopped[key] = row["error"] = "network"
            continue
        finally:
            next_ok[key] = now() + _gap(key)
        if _is_challenge(hdrs, data) or status == 429:
            stopped[key] = row["error"] = "challenge" if status != 429 else "rate-limited"
            strikes = int((cool.get(key) or {}).get("strikes") or 0) + 1
            rest = _cooldown_s(strikes, _retry_after(hdrs.get("retry-after"), now()))
            cool[key] = {"until": now() + rest, "strikes": strikes, "why": row["error"]}
            continue
        cool.pop(key, None)
        if status != 200:
            row["error"] = "network" if status >= 500 else "unrecognised"
            continue
        try:
            text = _detail_text(how, data)
        except ValueError:
            text = None
        if text is None:
            row["error"] = "unrecognised"
        else:
            row["error"], row["text"] = "", text
    return out


def head(job, root):
    """W4 Task 21 step 4: the start of one file of a check torrent, to results/<id>.head (written before
    the result). Only a file inside that torrent's own magnet-check/<hash> is ever read."""
    h, jid = str(job.get("hash") or "").lower(), str(job.get("id") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", h) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", jid):
        return {"error": "bad job"}
    own = os.path.realpath(os.path.join(os.path.dirname(os.path.realpath(root)), CHECK_DIR, h))
    name = os.path.join(own, str(job.get("file") or ""))
    if not os.path.isfile(name) and os.path.isfile(name + ".!qB"):
        name += ".!qB"          # qB's mark on an incomplete file, when it is set to add one
    path = os.path.realpath(name)
    if not path.startswith(own + os.sep):
        return {"error": "not in its own folder"}
    if path != os.path.normpath(name):
        return {"error": "not a plain file"}        # a link, even one that stays inside
    if not os.path.isfile(path):
        return {"error": "not found"}
    res = os.path.join(root, "results")
    held = sum(os.path.getsize(os.path.join(res, n)) for n in os.listdir(res) if n.endswith(".head"))
    if held >= HEAD_RESULTS_MAX:
        _log(f"head job {jid} refused: results full ({held} bytes of heads not yet collected)")
        return {"error": "results full"}
    with open(path, "rb") as f:
        data = f.read(HEAD_BYTES)
    if not data[:4096].strip(b"\0"):
        return {"error": "not downloaded yet"}      # qB sizes a file before its first piece is in
    out = os.path.join(res, jid + ".head")
    with open(out + ".tmp", "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(out + ".tmp", out)
    return {"bytes": len(data)}


def run_job(job, state, deadline, run=None, root=None):
    """One job dict in, its I4 result dict out. Never raises. run: main()'s run-wide state."""
    kind = job.get("kind")
    out = {"id": job.get("id")}
    try:
        if kind == "scrape":
            out["items"] = scrape(job.get("items") or [], state, deadline, run)
        elif kind == "search":
            out["items"] = search(job.get("items") or [], deadline, run=run, state=state)
        elif kind == "detail":
            out["items"] = detail(job.get("items") or [], deadline, run=run, state=state)
        elif kind == "head" and root:
            out.update(head(job, root))
        else:
            out["error"] = "unknown kind"
    except Exception as e:      # a bug in one job must not wedge the queue
        out.pop("items", None)
        out["error"] = "crash: " + type(e).__name__
    out["finished"] = _iso(time.time())
    return out


def _clear_results(root):
    """Removes this worker's own results older than RESULT_KEEP_S, by their names, and nothing else."""
    folder, before = os.path.join(root, "results"), time.time() - RESULT_KEEP_S
    try:
        with os.scandir(folder) as found:
            old = [e.path for e in found if re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.(json|head)", e.name)
                   and e.is_file(follow_symlinks=False) and e.stat(follow_symlinks=False).st_mtime < before]
        for path in old:
            os.remove(path)
    except OSError:
        pass                    # the next run tries again


def _trim_log(root):
    """Keep worker.log small. In place, so the loop's `>>` still points at the same file."""
    path = os.path.join(root, LOG_NAME)
    try:
        if os.path.getsize(path) <= LOG_MAX:
            return
        with open(path, "rb") as f:
            f.seek(-LOG_KEEP, os.SEEK_END)
            tail = f.read()
        cut = tail.find(b"\n")
        tail = tail[cut + 1:] if cut >= 0 else tail
        with open(path, "r+b") as f:
            f.truncate(0)
            f.write(tail)
    except OSError:
        pass                    # no log yet, or not ours to trim: never a reason to skip the jobs


def _next_job(root, taken):
    """The next job's path, or None: the owner's own first, then the oldest. Looked up before each job, so one that
    comes during a run is taken in it. taken: this run's."""
    paths = [p for p in glob.glob(os.path.join(root, JOB_GLOB)) if p not in taken]

    def order(p):
        try:
            at = os.path.getmtime(p)
        except OSError:
            at = 0.0            # gone since: opening it says so
        return not os.path.basename(p).startswith(FIRST), at, p
    return min(paths, key=order, default=None)


def _still_coming(path):
    """Is a job that can't be read a new one, or gone? It comes up under its own name: the next run looks again."""
    try:
        return time.time() - os.path.getmtime(path) < HALF_S
    except OSError:
        return True


def _settle(path, state):
    """A job that is done: its file goes. One that can't be removed is remembered, so it never runs again, holds up no
    other job and is no work that waits; the next run tries to remove it again."""
    stem, done = os.path.basename(path)[:-len(".json")], set(state.get("done") or ())
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        if stem not in done:
            _log(f"the file of job {stem} can't be removed: {e.strerror}")
        state["done"] = sorted(done | {stem})
        return
    if stem in done:
        state["done"] = sorted(done - {stem})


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
        _trim_log(root)
        _clear_results(root)
        deadline = now() + RUN_BUDGET_S
        state = _load_state(root)
        run = _new_run()
        done, busy, taken = 0, None, set()
        while now() < deadline:
            path = _next_job(root, taken)
            if path is None:
                break
            taken.add(path)
            stem = os.path.basename(path)[:-len(".json")]
            result = os.path.join(root, "results", stem + ".json")
            if stem in (state.get("done") or ()) or os.path.exists(result):
                _settle(path, state)       # done before, by a run that was stopped or couldn't remove it
                continue
            n = _tasks()
            if n is not None and n > TASKS_WAIT_ABOVE:
                busy = n                # the box is near its cap: the job waits for a later run
                break
            try:
                with open(path) as f:
                    job = json.load(f)
                if not isinstance(job, dict):
                    raise ValueError("job is not an object")
            except (OSError, ValueError):
                if not _still_coming(path):
                    os.replace(path, path + ".bad")
                continue
            job.setdefault("id", stem)
            _write_json(result, run_job(job, state, deadline, run, root))
            _settle(path, state)
            _write_json(os.path.join(root, "state.json"), state)
            done += 1
        _settle_skip(state, run)
        _write_json(os.path.join(root, "state.json"), state)
        left = len({os.path.basename(p)[:-len(".json")] for p in glob.glob(os.path.join(root, JOB_GLOB))}
                   - set(state.get("done") or ()))
        waited = f", waited at {busy} tasks" if busy is not None else ""
        _log(f"{_iso(now())} jobs done {done}, left {left}, tasks {_tasks()}{waited}")
        return JOBS_WAIT if left and busy is None else 0    # a busy box gets the long rest
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: magnet_worker.py <root>", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
