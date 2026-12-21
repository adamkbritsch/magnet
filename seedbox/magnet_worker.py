#!/usr/bin/env python3
"""Magnet's seedbox worker.

Cron starts it every 5 minutes:  magnet_worker.py <root>
<root>/jobs/*.json are jobs the NAS service dropped through the relay; each one becomes
<root>/results/<id>.json, and then the job file is removed. Every tracker scrape and every
automatable site search runs here, on the seedbox, never on the NAS or the Mac.

Python 3 standard library only, one thread, one process at a time (an flock on <root>/.lock).
Nothing is installed on the box: this file is the whole worker.
"""
import datetime
import fcntl
import glob
import json
import os
import sys
import time

RUN_BUDGET_S = 240          # finish before the next 5-minute run starts
JOB_GLOB = "jobs/*.json"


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


def _log(msg):
    print(msg, flush=True)      # cron appends stdout to worker.log


def _load_state(root):
    try:
        with open(os.path.join(root, "state.json")) as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def scrape(items, state, deadline):
    return []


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
