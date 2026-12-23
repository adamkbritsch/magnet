"""Every show's episode list (episodes.py): asked for daily while the show runs and weekly once it has ended, kept in
the database in Plex's order, and applied to its tvshow.nfo by the writer, which calls apply() before it derives and
saved() after it wrote. It only lists what is missing; nothing here downloads anything."""
import copy
import json
import time
import urllib.error
from collections import Counter
from dataclasses import asdict, replace

from ..sonarr import SonarrError
from ..sorter import _is_automated_folder
from . import queue
from .doc import NfoUnreadable, render
from .episodes import (EpisodeList, Held, Listed, ListUnavailable, _numbers, aired_by, align, another_show, apply_list,
                       from_sonarr, from_tvmaze, same_show, unnumbered)
from .units import key_parts

CHECK_EVERY_DAYS = 7            # a show that has ended, or that neither source knows; one that runs, every day
PER_TICK = 20                   # shows refreshed in one tick
RETRY_S = 3600                  # after a source that could not answer
DAY_S = 86400
OFFLOADED = "-offloaded"        # a TV root of shows that are off the NAS on purpose
LOGGED_KEY = "nfo.lists.logged"     # {source: when its last failure was logged}
FILLED_KEY = "nfo.lists.filled"     # True once every list kept before they said whether the show has ended was made due


class _Down(Exception):
    """A source that could not answer: it is left alone for the rest of the tick."""

    def __init__(self, source, why):
        super().__init__(str(why))
        self.source = source


def _entries(doc):
    return [e for s in doc.seasons for e in s.episodes]


def _here(doc):
    """The entries of this show's files that say which episode they are, a short extra's too."""
    return [e for e in _entries(doc) + list(doc.extras) if e.on_nas and e.key]


def _off(doc):
    return {e.key: e.missing for e in _entries(doc) if not e.on_nas}


def _id(doc, kind):
    return next((str(i.value) for i in doc.ids if i.type == kind and i.value), "")


def counts(doc):
    """What the index says of a show's missing episodes, as JSON. `bytes` takes each at its smallest link: an
    episode's own size, or a pack's divided by the entries it covers."""
    entries = _entries(doc)
    gone = [e for e in entries if not e.on_nas and not e.missing]
    links = {ln.id: ln for ln in doc.links if ln.size}
    shared = Counter(i for e in entries for i in e.covered_by.split())

    def estimate(e):
        return min((links[i].size // shared[i] for i in e.covered_by.split() if i in links), default=0)
    return json.dumps({"n": len(gone), "linked": sum(bool(e.covered_by) for e in gone),
                       "bytes": sum(map(estimate, gone)),
                       "unconfirmed": sum(not e.on_nas and e.missing == "unconfirmed" for e in entries)})


class Lists:
    def __init__(self, ctx, sonarr, tvmaze, every_days=CHECK_EVERY_DAYS):
        self.ctx, self.store, self.sonarr, self.tvmaze = ctx, ctx.store, sonarr, tvmaze
        self.every_s = every_days * DAY_S
        self._refused = set()           # folders where Sonarr has another show, once the log says so

    # ---- what is kept ------------------------------------------------------------------------
    def get(self, target):
        """(the show's EpisodeList, or None while it has none; {key: the missing value set by hand})."""
        row = self.store.nfo_list(target.rstrip("/"))
        if row is None:
            return None, {}
        return self._list(row), json.loads(row["pins"])

    @staticmethod
    def _list(row):
        if not row["body"]:
            return None
        body = json.loads(row["body"])
        return EpisodeList(row["source"], body["fetched"], body["usual_runtime"],
                           tuple(Listed(**e) for e in body["episodes"]), body.get("ended"))

    @staticmethod
    def _was(row, rows):
        """The episodes of the list before the one with these rows, where it said otherwise: the .nfo may still say it."""
        kept = json.loads(row["body"]) if row and row["body"] else {}
        said = lambda es: [(e["key"], e["title"], e["aired"], e["abs"]) for e in es]
        return kept.get("was", []) if not kept or said(kept["episodes"]) == said(rows) else kept["episodes"]

    # ---- what the writer calls ---------------------------------------------------------------
    def apply(self, target, doc):
        """Bring the show's entries off the NAS in line with its list, what was set by hand first."""
        target = target.rstrip("/")
        row = self.store.nfo_list(target)
        pins = self._pin(target, doc, row)      # before anything can go wrong: saved() takes this doc as Magnet's own
        away = self._away(target)
        others = {} if away or doc.cuts else self._others(target, doc)
        if others is None:
            return                              # what another folder of the show holds is unknown
        pins = self._unpin(target, pins, others.values())
        fetched = bool(row and row["fetched"])
        if not (fetched or away or doc.cuts):
            return                              # not asked for yet
        source = doc.episode_list
        was = tuple(Listed(**e) for e in json.loads(row["body"]).get("was", ())) if fetched and row["body"] else ()
        apply_list(doc, self._list(row) if fetched else None, aired_by(self.ctx.clock()),
                   pins, tuple(others.values()), self._carries(target, others), away, was)
        if not fetched:
            doc.episode_list = source

    def _pin(self, target, doc, row):
        """An entry off the NAS that says other than what Magnet wrote last was set by hand: that stays until its
        episode lands. ("offloaded" is a state of its own, which apply_list keeps.)"""
        if row is None:
            return {}
        derived, pins = json.loads(row["derived"]), json.loads(row["pins"])
        now = dict(pins)
        for key, missing in _off(doc).items():
            if missing != "offloaded" and key in derived and missing != derived[key]:
                now[key] = missing
        if now != pins:
            self.store.nfo_list_set(target, pins=json.dumps(now))
        return self._unpin(target, now, (doc,))

    def _unpin(self, target, pins, docs):
        """What stays set by hand: not what has landed in one of these folders."""
        present = {n for d in docs for e in _here(d) for n in _numbers(e.key)}
        now = {k: v for k, v in pins.items() if not _numbers(k) or not _numbers(k) <= present}
        if now != pins:
            self.store.nfo_list_set(target, pins=json.dumps(now))
        return now

    def pin_hand_edits(self, target, doc):
        """Whether an edit by hand changes what is missing: its .nfo is then written, so that its counts follow."""
        before = self.get(target)[1]
        new = copy.deepcopy(doc)
        self.apply(target, new)
        return self.get(target)[1] != before or render(new) != render(doc)

    def saved(self, target, doc, wrote):
        """After the writer saved a show: what Magnet wrote of each entry is kept, an arrival the list doesn't have
        makes the show due (once a day), and the show's folders in the other roots look again."""
        target = target.rstrip("/")
        row = self.store.nfo_list(target)
        self.store.nfo_list_set(target, derived=json.dumps(_off(doc)))
        if row and row["body"]:
            body = json.loads(row["body"])
            known = {n for k in [e["key"] for e in body["episodes"]] + body["held"] for n in _numbers(k)}
            if row["due"] == row["fetched"] + self.every_s and (
                    any(n not in known for e in _here(doc) for n in _numbers(e.key))
                    or any(e.file not in body["unnumbered"] for e in unnumbered(doc))):
                self.store.nfo_list_set(target, due=row["fetched"] + DAY_S)
        if wrote:
            for t in self.siblings(target, doc):
                self.store.nfo_enqueue(*queue.episodes(t, f"{target}@{self.ctx.clock()}"))

    # ---- the show's other folders ------------------------------------------------------------
    def _root(self, target):
        return next((r for r in self.ctx.roots().tv if target.startswith(r + "/")), "")

    def siblings(self, target, doc):
        """The show's other folders under the TV roots, by its TVDB and IMDb ids; its special versions' too."""
        ids = [f"{kind}://{_id(doc, kind)}" for kind in ("tvdb", "imdb") if _id(doc, kind)]
        return tuple(t for t in self.store.nfo_ids_elsewhere(ids, target) if self._root(t) and self.store.nfo_item(t))

    def _others(self, target, doc):
        """{folder: its document} of the show's other folders that hold the same version of it; None when one can't
        be read."""
        out = {}
        for t in self.siblings(target, doc):
            try:
                out[t] = self.ctx.read(t)
            except NfoUnreadable:
                return None
            if out[t] is None:
                return None
        return {t: d for t, d in out.items() if d.edition == doc.edition}

    def _away(self, target):
        """Off the NAS on purpose, or on its way back: nothing of it is missing."""
        return self._root(target).lower().endswith(OFFLOADED) or target in (self.ctx.bringing() if self.ctx.bringing else ())

    def _carries(self, target, others):
        """Whether this folder has the show's missing entries: the first by path outside the automated roots, else
        the first."""
        here = [t for t in (target, *others) if t == target or not self._away(t)]
        return target == min(here, key=lambda t: (_is_automated_folder(self._root(t)), t))

    # ---- asking ------------------------------------------------------------------------------
    def run(self, interval=300):
        while True:
            try:
                self.tick()
            except Exception as e:              # the thread must outlive any one bad answer
                self.ctx.log(f"nfo: the episode lists failed: {type(e).__name__}: {e}")
            time.sleep(interval)

    def tick(self):
        """Refresh the shows whose list is due, never-fetched first, then the oldest; how many were."""
        if self.store.get("paused", False):
            return 0
        if not self.store.get(FILLED_KEY):
            self.store.nfo_lists_again()
            self.store.put(FILLED_KEY, True)
        done, down, series = 0, set(), None
        for target in self.store.nfo_lists_due(self.ctx.clock(), PER_TICK):
            if self.ctx.streaming():
                break
            try:
                if series is None:
                    series = self._series()
                got = self._refresh(target, series, down)
            except _Down as e:
                down.add(e.source)
                self._log_down(e)
                self._later(target)
                if e.source in ("Plex", "Sonarr's series"):
                    break                       # every show needs these
                continue
            except Exception as e:
                self.ctx.log(f"nfo: the episode list of {target}: {type(e).__name__}: {e}")
                self._later(target)
                continue
            done += got
        return done

    def _later(self, target):
        self.store.nfo_list_set(target, due=self.ctx.clock() + RETRY_S)

    def _log_down(self, e):
        logged, now = self.store.get(LOGGED_KEY) or {}, self.ctx.clock()
        if now - logged.get(e.source, float("-inf")) >= DAY_S:
            self.store.put(LOGGED_KEY, {**logged, e.source: now})
            self.ctx.log(f"nfo: {e.source} gave no episode list ({e}); the last ones stay")

    def _series(self):
        """Sonarr's series by show folder (relay path) and by TVDB id."""
        try:
            series = self.sonarr.get("series") or []
        except SonarrError as e:
            raise _Down("Sonarr's series", e) from None
        by_path = {(self.ctx.paths.from_sonarr(s.get("path") or "") or "").rstrip("/"): s for s in series}
        return by_path, {str(s["tvdbId"]): s for s in series if s.get("tvdbId")}

    def _refresh(self, target, series, down):
        """Ask for one show's list and keep it, in Plex's order. False when its source is down."""
        doc = self.ctx.read(target)
        others = self._others(target, doc) if doc is not None else None
        if others is None:
            self._later(target)                 # its .nfo, or one of its other folders', can't be read now
            return False
        ids = {"tvdb": _id(doc, "tvdb"), "imdb": _id(doc, "imdb")}
        mine = series[0].get(target)
        if mine and not same_show(mine, doc):
            if target not in self._refused:
                self._refused.add(target)
                self.ctx.log(f"nfo: Sonarr has another show in {target}: {another_show(mine, doc)}")
            mine = None
        mine = mine or series[1].get(ids["tvdb"])
        source, now = "Sonarr" if mine else "TVmaze", self.ctx.clock()
        if source in down:
            return False
        try:
            lst = from_sonarr(self.sonarr, mine, now) if mine else from_tvmaze(self.tvmaze, ids, now)
        except (SonarrError, ListUnavailable) as e:
            raise _Down(source, e) from None
        if lst is not None and not lst.episodes:
            if mine:
                self._later(target)             # Sonarr has only just added it
                return False
            lst = None
        docs = {target: doc, **others}
        held = [h for t, d in docs.items() for h in self._held(t, d)]
        loose = {f"{t}/{e.file}": e.file for t, d in docs.items() for e in unnumbered(d)}
        at = {h.key: loose[h.file] for h in held if h.file in loose}
        body = ""
        if lst is not None:
            rows = [replace(r, file=r.file and (self.ctx.paths.from_sonarr(r.file) or r.file)) for r in lst.episodes]
            lst = align(replace(lst, episodes=tuple(rows)), held)
            kept = [{**asdict(r), "file": at.get(r.key, "")} for r in lst.episodes]
            body = json.dumps({"fetched": lst.fetched, "usual_runtime": lst.usual_runtime, "ended": lst.ended,
                               "episodes": kept, "was": self._was(self.store.nfo_list(target), kept),
                               "held": sorted({h.key for h in held}), "unnumbered": sorted(loose.values())})
        due = now + (self.every_s if lst is None or lst.ended else DAY_S)
        self.store.nfo_list_set(target, source=lst.source if lst else "none", fetched=now, due=due, body=body)
        self.store.nfo_enqueue(*queue.episodes(target, f"list@{now}"))
        return True

    def _held(self, target, doc):
        """The episodes the show's files here hold, with what Plex calls each. The .nfo's own title and date may
        have come from an earlier list, so they are no evidence."""
        try:
            plex = self.ctx.plex.episodes(target) if self.ctx.plex else {}
        except (OSError, urllib.error.HTTPError, ValueError) as e:
            raise _Down("Plex", e) from None
        out = []
        for e in _here(doc):
            file = f"{target}/{e.file}"
            try:
                season, numbers, day = key_parts(e.key)
            except ValueError:
                continue
            said = plex.get(file) or ()
            for n in numbers or (None,):
                p = next((p for p in said if n is not None and p[:2] == (season, n)),
                         said[0] if len(said) == 1 and len(numbers or (1,)) == 1 else (None, None, "", ""))
                out.append(Held(None if day else season, n, day or "", p[2], p[3], file))
        for e in unnumbered(doc):               # its name doesn't say which it is; Plex may
            file = f"{target}/{e.file}"
            out += [Held(p[0], p[1], "", p[2], p[3], file) for p in plex.get(file) or () if None not in p[:2]]
        return out
