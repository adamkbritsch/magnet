"""Import the known-links TSV into the NAS service's .nfo links (W4 Task 13; I3 POST /v1/nfo/known).

    import_known.py <tsv> [--dry-run] [--chunk 200]

The TSV's columns: infohash name sources first_seen nas_path trackers magnet (trackers space-separated,
sources comma-separated). It prints totals only, never names or paths. --dry-run asks the service what it would
do: how many records find their file, how many don't and why. Nothing is imported. Without a `post` it sends
through Magnet's MCP client (mcp/magnet_mcp.py); that default is for the owner to run.
"""
import argparse
import csv
import os
import re
import sys
from collections import Counter

COLUMNS = ("infohash", "name", "sources", "first_seen", "nas_path", "trackers", "magnet")
CHUNK = 200
POST_TIMEOUT_S = 300        # the service reads every .nfo once per call, and asks Sonarr about each new show title
_HEX = re.compile(r"[0-9a-f]{40}")


def load_rows(path: str) -> list[dict]:
    with open(path, newline="") as f:
        return [{c: (r.get(c) or "").strip() for c in COLUMNS} for r in csv.DictReader(f, delimiter="\t")]


def payload(rows: list[dict]) -> list[dict]:
    """TSV rows -> I3 rows. Rows without a valid infohash are left out."""
    out = []
    for r in rows:
        h = (r.get("infohash") or "").strip().lower()
        if not _HEX.fullmatch(h):
            continue
        out.append({"infohash": h, "name": r.get("name") or "", "nas_path": r.get("nas_path") or "",
                    "trackers": (r.get("trackers") or "").split(),
                    "magnet": r.get("magnet") or "", "first_seen": r.get("first_seen") or "",
                    "sources": [s for s in (r.get("sources") or "").split(",") if s]})
    return out


def _mcp_post(body):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "mcp"))
    from magnet_mcp import _call
    return _call("automatic", "POST", "v1/nfo/known", body=body, timeout=POST_TIMEOUT_S)


def send(rows: list[dict], post, chunk: int = CHUNK, dry: bool = False) -> int:
    """POST rows in chunks and print the totals. Returns the exit code. Shared with import_visionary. dry: under a
    key of its own, which a service that has no dry run refuses instead of importing."""
    attached = unmatched = original = sent = 0
    why = Counter()
    for i in range(0, len(rows), chunk):
        part = rows[i:i + chunk]
        try:
            reply = post({"dry_run" if dry else "rows": part}) or {}
        except Exception as e:      # the NAS, the network or the client: say how far it got, never the rows
            print(f"stopped after {sent} of {len(rows)} rows: {type(e).__name__}")
            return 1
        sent += len(part)
        attached += int(reply.get("attached") or 0)
        unmatched += int(reply.get("unmatched") or 0)
        original += int(reply.get("original") or 0)
        why.update(reply.get("why") or {})
    if dry:
        print(f"dry run, nothing imported: rows {len(rows)}, attached {attached} ({original} original downloads), "
              f"unmatched {unmatched}")
        for reason, n in why.most_common():
            print(f"  {reason} {n}")
        return 0
    print(f"rows {len(rows)}, attached {attached}, unmatched {unmatched}")
    return 0


def main(argv, post=None) -> int:
    ap = argparse.ArgumentParser(prog="import_known.py")
    ap.add_argument("tsv")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--chunk", type=int, default=CHUNK)
    a = ap.parse_args(argv)
    rows = payload(load_rows(a.tsv))
    return send(rows, post or _mcp_post, max(a.chunk, 1), a.dry_run)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
