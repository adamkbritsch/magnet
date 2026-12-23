#!/usr/bin/env python3
"""The plays Tautulli kept, one JSON line each, for the service's one-time copy. It runs on the NAS and only reads:

    python3 tautulli_plays.py <tautulli.db> --owner <user id> --sections <n,n> \\
        | docker exec -i magnet-automatic python -m automatic.plays_import --dry-run

The lines hold titles: they go into the pipe, not onto a screen or into a file."""
import argparse
import itertools
import json
import sqlite3

ROWS = """SELECT h.reference_id ref, h.started, h.stopped, h.paused_counter paused, h.view_offset, h.user_id, h.section_id,
    h.rating_key, h.grandparent_rating_key show_key, h.media_type kind, m.title, m.grandparent_title show, m.media_index episode,
    m.parent_media_index season, m.year, m.duration, m.guid, m.genres
    FROM session_history h JOIN session_history_metadata m ON m.id = h.id
    WHERE h.media_type IN ('movie', 'episode') AND h.section_id IN ({marks}) AND h.started IS NOT NULL AND COALESCE(h.live, 0) = 0
    ORDER BY h.reference_id, h.started"""


def _int(v):
    return v if isinstance(v, int) else None


def _seconds(ms):
    return ms // 1000 if isinstance(ms, int) else None


def play(ref, rows, owner):
    """A play that was resumed is several rows with one reference_id."""
    r, episode = rows[0], rows[0]["kind"] == "episode"
    return {"ref": ref, "at": r["started"], "last": max(max(x["stopped"] or 0, x["started"]) for x in rows),
            "watched_s": sum(max((x["stopped"] or 0) - x["started"] - (x["paused"] or 0), 0) for x in rows),
            "reached_s": _seconds(max((x["view_offset"] for x in rows if isinstance(x["view_offset"], int)), default=None)),
            "duration_s": _seconds(r["duration"]), "section": str(r["section_id"]), "rating_key": str(r["rating_key"]), "kind": r["kind"],
            "guid": "" if episode else r["guid"], "episode_guid": r["guid"] if episode else "",
            "season": _int(r["season"]) if episode else None, "episode": _int(r["episode"]) if episode else None,
            "title": r["show"] if episode else r["title"], "year": _int(r["year"]),
            "genres": [g for g in (r["genres"] or "").split(";") if g], "show_key": str(r["show_key"]) if episode else "",
            "owner": r["user_id"] == owner, "user": r["user_id"]}


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("db")
    a.add_argument("--owner", type=int, required=True, help="the owner's user id in Tautulli")
    a.add_argument("--sections", required=True, help="Plex's library numbers, with commas")
    a = a.parse_args(argv)
    sections = [int(s) for s in a.sections.split(",")]
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    try:
        db.row_factory = sqlite3.Row
        rows = db.execute(ROWS.format(marks=",".join("?" * len(sections))), sections).fetchall()
    finally:
        db.close()
    for ref, group in itertools.groupby(rows, key=lambda r: r["ref"]):
        print(json.dumps(play(ref, list(group), a.owner)))


if __name__ == "__main__":
    main()
