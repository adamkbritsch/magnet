"""G1's dry run (W1 Task 12): what step 1 would do to every movie (or episode) file in the library.
It writes nothing to the library: only its plan, in the service's data folder, and with --capture
the Plex streams of each file, which the golden runner (nfo_golden.py) reads on the Mac.

    docker exec magnet-automatic python3 -m automatic.nfo.dryrun movies|tv [--capture PATH]

A planned name is the one the renamer (rename.py) would give: without an HDR or DV word the file's header does not
prove ("unproven" when that leaves the name it has), and none where the header says the opposite of the name
("contradicted") or where the folder has an .idx of several tracks ("idx"). The last two are listed under "kept".

Each planned rename says why: "hdr-dv" (a canonical name gains only HDR/DV words its streams
prove), "scene" (a name not yet in the library's form) or "parse" (a canonical name step 1 would
write differently otherwise). G1's gate counts only "parse", and it must be 0.

Plex is asked at most PLEX_PER_S times a second, and the run waits while someone is watching."""
import json
import os
import sys
import time
from dataclasses import asdict, replace

from .constants import VIDEO_EXTS, is_extra_video, is_extras_dir, is_hidden
from .release import CANONICAL, HDRS, parse_release
from .rename import header_of, name_for
from .step1 import describe
from .subtitles import idx_trouble

PLEX_PER_S = 4
STREAM_WAIT_S = 60          # a stream is going: look again in a minute
STREAM_CHECK_S = 30         # how often it asks whether someone is watching


def _base(path):
    return path.rstrip("/").rsplit("/", 1)[-1]


def _dir(path):
    return path.rstrip("/").rsplit("/", 1)[0]


def movie_files(roots, paths):
    """Every movie file under the Movies roots (relay paths), sorted: no samples, no extras, nothing
    in a hidden folder."""
    out = []
    for root in roots:
        host = paths.to_disk(root) if paths else root
        if not host or not os.path.isdir(host):
            continue
        for here, dirs, files in os.walk(host):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not is_extras_dir(d))
            for f in files:
                if f.lower().endswith(VIDEO_EXTS) and not is_extra_video(f) and not is_hidden(f):
                    rel = os.path.relpath(os.path.join(here, f), host)
                    out.append(root.rstrip("/") + "/" + rel.replace(os.sep, "/"))
    return sorted(out)


def rename_kind(name, planned):
    """Why step 1 would rename `name` to `planned`: hdr-dv, scene or parse (see the module)."""
    if not CANONICAL.match(os.path.splitext(name)[0]):
        return "scene"
    a, b = parse_release(name), parse_release(planned)
    rank = (lambda h: HDRS.index(h) if h in HDRS else len(HDRS))      # lower is more specific
    gains = (rank(b.hdr) < rank(a.hdr)) or (bool(b.dv) and not a.dv)
    keeps = rank(b.hdr) <= rank(a.hdr) and (bool(b.dv) or not a.dv)
    if gains and keeps and replace(a, hdr="", dv=None) == replace(b, hdr="", dv=None):
        return "hdr-dv"
    return "parse"


def run(files, find, streaming, sleep=time.sleep, clock=time.monotonic, capture=None, exists=os.path.lexists,
        kind="movie", header=lambda f: {}, trouble=lambda folder: "", kept=None):
    """(summary, plan). find(relay file) -> PlexStreams or None; header(relay file) -> what its header shows;
    trouble(relay folder) -> why its files stay as they are, or ""; kept, when a list, gains {"file", "why"} for each
    file that something about it keeps from its name; capture, when a dict, gains
    {file name: {"folder", "streams"}} for each file Plex lists. A planned name already in
    the folder (`exists`, given a relay path: in the container the relay paths are on disk),
    or one an earlier file of the run is planned to take, is a collision: kept, never renamed."""
    summary = {"files": 0, "would_rename": 0, "renames": {}, "keep_name": {}, "no_plex": 0}
    plan = []
    taken = set()
    last_call = last_check = float("-inf")
    for f in files:
        if clock() - last_check >= STREAM_CHECK_S:
            while streaming():
                sleep(STREAM_WAIT_S)
            last_check = clock()
        wait = last_call + 1 / PLEX_PER_S - clock()
        if wait > 0:
            sleep(wait)
        last_call = clock()
        streams = find(f)
        name, folder = _base(f), _base(_dir(f))
        if streams is None:
            summary["no_plex"] += 1
        elif capture is not None:
            capture[name] = {"folder": folder, "streams": asdict(streams)}
        d = describe(name, folder, streams, kind)
        summary["files"] += 1
        keep, planned = d.keep_name, d.planned_name
        if not keep and planned and planned != name:
            planned, why = name_for(name, planned, lambda: header(f))
            held = trouble(_dir(f)) if planned and planned != name else ""
            target = f"{_dir(f)}/{planned}"
            if not planned or held:
                keep = "idx" if held else "contradicted"
                if kept is not None:
                    kept.append({"file": f, "why": held or why})
            elif planned == name:
                keep = "unproven"
            elif target in taken or exists(target):
                keep = "collision"
            else:
                taken.add(target)
                why = rename_kind(name, planned)
                summary["would_rename"] += 1
                summary["renames"][why] = summary["renames"].get(why, 0) + 1
                plan.append({"file": f, "planned": planned, "why": why})
        if keep:
            summary["keep_name"][keep] = summary["keep_name"].get(keep, 0) + 1
    return summary, plan


def report(files, find, streaming, data_dir, capture_path, day, sleep=time.sleep, clock=time.monotonic,
           kind="movie", **looks):
    """Runs the dry run, writes /data/nfo-dryrun-<day>.json (nfo-dryrun-tv-<day>.json for TV, and
    the capture), returns the summary line."""
    capture, kept = {} if capture_path else None, []
    summary, plan = run(files, find, streaming, sleep=sleep, clock=clock, capture=capture, kind=kind, kept=kept,
                        **looks)
    name = f"nfo-dryrun-{day}.json" if kind == "movie" else f"nfo-dryrun-tv-{day}.json"
    _write(os.path.join(data_dir, name), {"summary": summary, "plan": plan, "kept": kept})
    if capture_path:
        _write(capture_path, capture)
    return json.dumps(summary, sort_keys=True)


def _write(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(value, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def movie_categories(db):
    """The sorter's categories, read without writing: the service may be running on this file."""
    import sqlite3
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT value FROM kv WHERE key='sorter.categories'").fetchone()
    finally:
        con.close()
    return json.loads(row[0]) if row else []


def library(data):
    """The service's path maps and library folders for a program beside it, as __main__ sets them up."""
    from ..seasons import LibraryMap
    from .paths import Paths, Roots
    from .service import NfoContext

    def pairs(spec):
        return dict(p.split("=", 1) for p in (spec or "").split("|") if "=" in p)
    seasons = LibraryMap(os.environ.get("LIBRARY_MAP", ""))
    paths = Paths(pairs(os.environ.get("RELAY_MAP")), pairs(os.environ.get("PLEX_MAP")),
                  seasons if seasons.roots else None, on_disk_at_relay=True)
    roots = Roots.roots_from(movie_categories(os.path.join(data, "automatic.db")))
    return NfoContext(store=None, relay=None, qbit=None, paths=paths, roots=lambda: roots, plex=None, log=print,
                      streaming=lambda: False, clock=time.time)


def _from_env(kind="movie"):
    """The service's own Movies (or TV) folders, path maps and Plex."""
    from ..__main__ import plex_access
    from ..plays import plex_sessions
    from ..seasons import Plex
    from .plexinfo import PlexLibrary
    data = os.environ.get("DATA_DIR", "/data")
    here = library(data)
    paths, roots = here.paths, here.roots().movies if kind == "movie" else here.roots().tv
    px = plex_access()
    if not px:
        raise SystemExit("no Plex: PLEX_URL and PLEX_PREFS are needed")
    plex = PlexLibrary(Plex(*px, timeout=10), paths)
    sessions = plex_sessions(*px)

    def streaming():
        try:
            return int((sessions().get("MediaContainer") or {}).get("size", 0)) > 0
        except Exception:
            return False

    def header(f):
        try:
            return header_of(paths.to_disk(f) or "")
        except OSError:
            return {}
    looks = {"header": header, "trouble": lambda folder: idx_trouble(paths.to_disk(folder))}
    return data, movie_files(roots, paths), (lambda f: plex.find(f, kind)), streaming, looks


def main(argv):
    if not argv or argv[0] not in ("movies", "tv"):
        print("usage: python3 -m automatic.nfo.dryrun movies|tv [--capture PATH]", file=sys.stderr)
        return 2
    kind = "movie" if argv[0] == "movies" else "show"
    capture = argv[argv.index("--capture") + 1] if "--capture" in argv else None
    data, files, find, streaming, looks = _from_env(kind)
    print(report(files, find, streaming, data, capture, time.strftime("%Y%m%d"), kind=kind, **looks))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
