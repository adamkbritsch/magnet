"""Arrivals from Offloaded (the arrivals design): reads the OFFLOADED lifecycle from the marks already built —
the known index, the .nfo's own link history (nfo.bars) and Plex's play record — and holds the bring-back marks.
It answers three questions and nothing else: which offloaded titles are on their last legs, what to tell the
about them (title, year, type, days since last play, one health word), and whether a bring-back is already
open. The pull itself (grab, mover, placement) is W9's; a mark is all this writes."""
import time

from . import bars
from .doc import MovieDoc, NfoUnreadable
from .lists import OFFLOADED

ARRIVALS_KEY = "nfo.arrivals"          # {folder: {"at": when, "by": who, "state": arriving|arrived|failed}}
DAY = 86400


def offloaded_folder(path):
    """Is this a title's folder under an offloaded root? A root's own name ends in "-offloaded" (lists.OFFLOADED);
    a folder deeper in that merely contains the word is not one."""
    return any(seg.lower().endswith(OFFLOADED) for seg in str(path or "").split("/"))


class Arrivals:
    """The OFFLOADED lifecycle's reader and its marks. read() gives a folder's MovieDoc or ShowDoc, or None
    when it has none (NfoContext.read); clock() is the owner's clock."""

    def __init__(self, store, read, clock=time.time, log=None):
        self.store, self.read, self.clock = store, read, clock
        self.log = log or (lambda _m: None)

    # -- the lifecycle -------------------------------------------------------------------------
    def offloaded(self):
        """Every known-index row whose folder is under an offloaded root: gate D1's whole point — an
        offloaded title nobody indexes is a title that can never arrive."""
        return [row for row in self.store.nfo_items() if offloaded_folder(row["path"])]

    def state_of(self, item, doc):
        """Where this offloaded title is in the lifecycle: arriving (an open bring-back mark), last-legs
        (the lever's trigger set), link-rotting (no link alive), dying (a link died beside healthy ones),
        checked (weekly checks continue), or offloaded (nothing readable to judge yet). The design's
        link-rotting waits for a search that found none; from the marks alone an all-dead title reads
        link-rotting either way — noted, since the search that would tell the difference is W4's."""
        if item["path"] in self.arriving():
            return "arriving"
        if doc is None:
            return "offloaded"
        links = doc.links
        alive = [ln for ln in links if bars.link_alive(ln)]
        if not links or not alive:
            return "link-rotting"
        legs, _ = self._reading(item, doc)
        if legs:
            return "last-legs"
        return "dying" if len(alive) < len(links) else "checked"

    def _reading(self, item, doc):
        """(on its last legs?, health word) for the whole title: one unit of the doc's own kind (a show is
        read at its season's bar, design A2), scored by the index's keep score. The design's last-legs is
        per unit; at title level a title reads last-legs when any of its links is decaying, which is what
        the shortlist offers."""
        kind = "movie" if isinstance(doc, MovieDoc) else "season"
        return bars.last_legs(doc.links, kind, item.get("redownload"))

    # -- the shortlist -----------------------------------------------------------------------------
    def shortlist(self):
        """The LAST-LEGS titles the lever and the Offloaded list offer: played titles first (the guide's
        rule), then the most decaying health word, then the path. The AI sees title, year, type,
        days-since-last-play and the health word (A2); the rest is for code and the list."""
        rows = []
        for item in self.offloaded():
            doc = self._doc(item["path"])
            if doc is None:
                continue
            legs, health = self._reading(item, doc)
            if not legs:
                continue
            played = self._played(doc)
            days = None if played is None else max(0, int((self.clock() - played) // DAY))
            rows.append({"path": item["path"], "title": doc.title or item["path"].rsplit("/", 1)[-1],
                         "year": doc.year, "type": "movie" if isinstance(doc, MovieDoc) else "show",
                         "days_since_play": days, "health": health, "state": "last-legs",
                         "_decayed": _decay_rank(health)})
        rows.sort(key=lambda r: (r["days_since_play"] is None, r["_decayed"], r["path"]))
        for row in rows:
            del row["_decayed"]
        return rows

    def _doc(self, path):
        """The title's document, or None when it cannot be read for any reason: an unreadable .nfo, a row whose
        path left the library (Paths.to_disk gives None, and join on None raises), or an I/O error. Like every
        other ctx.read caller (check.py's, levers.py's), one bad row must not take the whole request down."""
        try:
            return self.read(path)
        except Exception as e:
            self.log(f"nfo: an arrivals read of {path} failed: {e}")
            return None

    def _played(self, doc):
        """When the owner last saw this title played, from the titles table by its IMDb id (the same join
        the Mac's search uses), or None when Plex never saw it or the .nfo names no id."""
        imdb = next((u.value for u in doc.ids if u.type == "imdb" and u.value), "")
        if not imdb:
            return None
        return max((r["seen"] for r in self.store.titles().values() if r["imdb"] == imdb and r["seen"]), default=None)

    # -- the bring-back marks ------------------------------------------------------------------------
    def bring_back(self, body):
        """One pull, whoever pulls (the owner's Offloaded-list button, the lever): an idempotent mark that the
        folder is ARRIVING. A second pull while it is open returns that open row and starts nothing else.
        The grab and the move are W9's, watching this mark."""
        path = str((body or {}).get("path") or "").rstrip("/")
        if not path or not any(item["path"] == path for item in self.offloaded()):
            raise ValueError("that is not an offloaded title")
        by = str((body or {}).get("by") or "owner")[:40]
        row, fresh = {}, {}

        def decide(marks):
            marks = marks or {}
            open_row = marks.get(path)
            if open_row and open_row.get("state") == "arriving":
                row["row"] = open_row
                return marks
            fresh["row"] = {"at": self.clock(), "by": by, "state": "arriving"}
            row["row"] = fresh["row"]
            return {**marks, path: fresh["row"]}

        self.store.update(ARRIVALS_KEY, decide)
        if fresh:
            self.store.event("arrivals", path, f"bring-back by {by}")
        return row["row"]

    def settle(self, path, state):
        """Closes a mark when W9's mover is done with it: "arrived" (it is back) or "failed" (its .nfo
        went back to the offloaded folder and the title can be pulled again)."""
        if state not in ("arrived", "failed"):
            raise ValueError("a bring-back settles as arrived or failed")
        key = str(path).rstrip("/")

        def decide(marks):
            marks = dict(marks or {})
            row = marks.get(key)
            if row is None:
                self.log(f"nfo: a settle of {key} found no mark; nothing changed")
                return marks
            if row.get("state") != "arriving":
                # Idempotent: a second settle of a settled mark keeps the first's time and state, and a late
                # "failed" never downgrades a mark that arrived since.
                return marks
            marks[key] = {**row, "state": state, "settled": self.clock()}
            return marks

        self.store.update(ARRIVALS_KEY, decide)

    def arriving(self):
        """The folders with an open bring-back mark: what lists._away reads as "on its way back"."""
        marks = self.store.get(ARRIVALS_KEY) or {}
        return {path for path, row in marks.items() if row.get("state") == "arriving"}


def _decay_rank(health):
    """The shortlist's order among equals: the most decaying health word first (design: titles the AI has
    seen the owner play beat ones new to them; among equals, the most-decaying link first)."""
    return {bars.ONE_LEFT: 0, bars.FADING: 1, bars.STRONG: 2, bars.NONE: 3}.get(health, 3)