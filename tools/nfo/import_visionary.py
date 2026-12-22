"""Visionary masters' source links (W4 Task 14; N2 rows on POST /v1/nfo/known).

    import_visionary.py --history <history.json> [--masters <list file>] [--dry-run]

Visionary's history file pairs a movie master with its source's stem ("ep"). A master's own name can't give
its source: Visionary rewrites codec, resolution and bit depth in it. Episode rows keep only the SxxExx key,
so they give no source. The master is named by its basename alone. It reads Visionary's file and never
writes to it, and it prints counts only.
"""
import argparse
import json
import os
import re
import sys

from import_known import CHUNK, _mcp_post, send

MASTER_RE = re.compile(r"hdr10[\s._-]+dv[\s._-]+upscaled|sdr[\s._-]+upscaled", re.I)   # W1's is_visionary_master
_EPISODE_KEY = re.compile(r"S\d+E\d+(?:-?E\d+)*", re.I)


def is_master(name: str) -> bool:
    return bool(MASTER_RE.search(name or ""))


def _load(path):
    with open(path) as f:
        data = json.load(f)
    return data.get("items", []) if isinstance(data, dict) else data


def _split(history):
    """(pairs, episodes without a source, other rows). Newest row wins for one master."""
    found, episodes, other = {}, 0, 0
    for r in history:
        if not isinstance(r, dict):
            other += 1
            continue
        master = os.path.basename(str(r.get("nas_path") or ""))
        ep = str(r.get("ep") or "").strip()
        if r.get("kind") == "episode" and is_master(master):
            episodes += 1
        elif r.get("kind") == "movie" and is_master(master) and ep and not _EPISODE_KEY.fullmatch(ep):
            found.pop(master, None)
            found[master] = ep
        else:
            other += 1
    return list(found.items()), episodes, other


def pairs(history_path: str) -> list[tuple[str, str]]:
    return _split(_load(history_path))[0]


def rows(pairs) -> list[dict]:
    return [{"infohash": "", "name": src, "nas_path": master, "trackers": [], "magnet": "", "first_seen": "",
             "sources": ["visionary"], "made_from": {"release": src, "by": "visionary"}} for master, src in pairs]


def main(argv, post=None) -> int:
    ap = argparse.ArgumentParser(prog="import_visionary.py")
    ap.add_argument("--history", required=True)
    ap.add_argument("--masters")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    history = _load(a.history)
    found, episodes, other = _split(history)
    print(f"history rows {len(history)}: movie pairs {len(found)}, episodes without a source {episodes}, other {other}")
    if a.masters:
        with open(a.masters) as f:
            masters = {os.path.basename(line.strip()) for line in f if is_master(line.strip())}
        paired = {m for m, _ in found}
        print(f"masters {len(masters)}, with a source {len(masters & paired)}, source unknown {len(masters - paired)}")
        found = [(m, s) for m, s in found if m in masters]
    if a.dry_run:
        print("dry run: nothing sent")
        return 0
    return send(rows(found), post or _mcp_post, CHUNK)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
