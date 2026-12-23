"""The permanent record of every rename or move of an existing library file or folder, one line each. Another app
reads it on from the byte it stopped at, so its lines keep their form and are only ever added."""
import fcntl
import json
import os
import time

RENAMES_FILE = "renames.jsonl"
WRITERS, KINDS = ("rename", "organizer", "backfill"), ("file", "folder")


def record_rename(data_dir, old, new, by, kind, copy="", clock=time.time):
    """Adds the line for a change that has been made, and brings `copy`, the one the other app can reach, up to it.
    Called again for the same change (a restart, or a copy that could not be written), it adds no second line. One
    caller at a time, in whatever thread or process: the copy must get the lines in the record's order."""
    if by not in WRITERS or kind not in KINDS:
        raise ValueError(f"unknown writer or kind: {by}, {kind}")
    path = os.path.join(data_dir, RENAMES_FILE)
    lock = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _record(path, old, new, by, kind, copy, clock)
    finally:
        os.close(lock)


def _record(path, old, new, by, kind, copy, clock):
    have = _read(path)
    whole = have[:have.rfind(b"\n") + 1]
    if have != whole:                                       # a full disk cut its last line short; nobody read it
        os.truncate(path, len(whole))
        have = whole
    last = json.loads(have.splitlines()[-1]) if have else {}
    if (last.get("old"), last.get("new")) != (old, new):
        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock()))
        line = json.dumps({"at": at, "old": old, "new": new, "by": by, "kind": kind}) + "\n"
        _add(path, line.encode())
        have += line.encode()
    if copy:
        there = _read(copy)
        if not have.startswith(there):
            raise OSError(f"{copy} is not a copy of the rename record")
        if have != there:
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            _add(copy, have[len(there):])


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


def _add(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        if os.write(fd, data) != len(data):
            raise OSError(f"{path} could not be written whole")
        os.fsync(fd)
    finally:
        os.close(fd)
