#!/usr/bin/env python3
"""G1's golden sets (W1 Task 12), run on the Mac: the private golden TSVs against step 1.

    python3 nas/automatic/nfo_golden.py --tsv PATH [--tsv PATH ...] --capture PATH [--show]

Each TSV is read by its header: old_name and new_name, and where present outcome
(renamed | skipped-...) and note. A file without an outcome column holds renames only. The
capture is the dry run's (python3 -m automatic.nfo.dryrun movies --capture ...): each file's Plex
streams, by file name. All of these files are private and stay out of the repo.

For a renamed row: the new name is stable (it formats back to itself), and when its file is in the
capture, step 1 plans the new name from the old one and keeps the new one. A Visionary master's
name is kept by step 1, never formatted, so a master row checks only that. For a skipped row whose
file is in the capture: step 1 plans no rename. History-only rows are skipped. It prints only the
counts, per file (names with --show, on stderr), and exits 1 on any failure."""
import csv
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app"))

from automatic.nfo.plexinfo import PlexStreams  # noqa: E402
from automatic.nfo.release import format_movie_name, is_visionary_master, parse_release  # noqa: E402
from automatic.nfo.step1 import describe  # noqa: E402

USAGE = "usage: nfo_golden.py --tsv PATH [--tsv PATH ...] --capture PATH [--show]"


def _streams(d):
    return PlexStreams(**{**d, "guids": tuple(d.get("guids") or ())})


def _planned(name, got):
    d = describe(name, got["folder"], _streams(got["streams"]), "movie")
    return d.planned_name if not d.keep_name else name


def check(rows, capture):
    """(counts, failures): each failure is (old, new, what went wrong)."""
    counts, failures = {"rows": len(rows), "pass": 0, "fail": 0, "skipped": 0}, []
    for r in rows:
        old, new = r["old_name"], r["new_name"]
        if (r.get("note") or "").startswith("[golden: history only]"):
            counts["skipped"] += 1
            continue
        problems = []
        if is_visionary_master(new):
            # Visionary names its masters and step 1 keeps them: no format round trip applies.
            folder = (capture.get(new) or {}).get("folder", "")
            for name in dict.fromkeys((old, new)):
                kept = describe(name, folder, None, "movie").keep_name
                if kept != "visionary-master":
                    problems.append(f"{name} -> not kept as a master ({kept})")
        elif (r.get("outcome") or "renamed") == "renamed":
            again = format_movie_name(parse_release(new), os.path.splitext(new)[1])
            if again != new:
                problems.append(f"unstable: {again}")
            if new in capture:
                for name, want in ((old, new), (new, new)):
                    got = _planned(name, capture[new])
                    if got != want:
                        problems.append(f"{name} -> {got}")
        elif old in capture:
            got = _planned(old, capture[old])
            if got != old:
                problems.append(f"{old} -> {got}")
        counts["fail" if problems else "pass"] += 1
        failures += [(old, new, p) for p in problems]
    return counts, failures


def _args(argv):
    tsvs, capture, show = [], None, False
    it = iter(argv)
    for a in it:
        if a == "--show":
            show = True
        elif a in ("--tsv", "--capture"):
            v = next(it, None)
            if v is None:
                raise SystemExit(USAGE)
            if a == "--tsv":
                tsvs.append(v)
            else:
                capture = v
        else:
            raise SystemExit(USAGE)
    if not tsvs or not capture:
        raise SystemExit(USAGE)
    return tsvs, capture, show


def main(argv):
    tsvs, capture_path, show = _args(argv)
    with open(capture_path) as f:
        capture = json.load(f)
    report, failed = {}, False
    for path in tsvs:
        with open(path, newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        counts, failures = check(rows, capture)
        report[os.path.basename(path)] = counts
        failed |= bool(counts["fail"])
        if show:
            for old, new, problem in failures:
                print(f"{os.path.basename(path)}\t{old}\t{new}\t{problem}", file=sys.stderr)
    print(json.dumps(report, sort_keys=True))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
