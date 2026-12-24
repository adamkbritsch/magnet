"""A show its owner is watching stays on the NAS until four months after the last episode.

It is worked out from the play log alone, with no AI and no library's name: a show is what lies under a TV root."""
import os
import threading
import urllib.parse
from datetime import datetime, timedelta

from ..nfo import queue
from ..nfo.constants import NFO_SHOW
from ..nfo.doc import Keep, NfoUnreadable
from ..plays import as_of

TAG_DAYS, LONG_ENOUGH_S = 122, 600
WATCHING, MOVED = "watching", "moved"       # moved: the owner put it into Visiting themselves (keeping.py)
LOOK_S, SOON_S = 86400, 3600        # a tag's folders are looked at once a day; after an entry was queued, an hour later
LOOKS = 5                           # a tick: each may wait for Plex, and the play log runs in the same thread
WAITING, QUEUED, WRITTEN = "waiting", "queued", "in the .nfo"
NO_NFO, NO_FOLDER, OUTSIDE = "no .nfo yet", "no folder found", "outside"      # outside: no TV show, so no tag


class ShowFolders:
    """(guid, a played file) -> (the show's folders under the TV roots, True when no folder can be missing)."""

    def __init__(self, get, paths, roots, elsewhere):
        """get(path): Plex's answer. elsewhere(ids): the folders whose .nfo has one of them."""
        self.get, self.paths, self.roots, self.elsewhere = get, paths, roots, elsewhere

    def __call__(self, guid, file=""):
        places, ids, sure = [os.path.dirname(file)] if file else [], [], False
        try:
            hits = self.get("/library/all?type=2&guid=" + urllib.parse.quote(guid, safe="")).get("Metadata") or []
            for hit in hits:
                show = self.get(f"/library/metadata/{hit['ratingKey']}")["Metadata"][0]
                places += [loc["path"] for loc in show["Location"]]
                ids += [g["id"] for g in show.get("Guid") or []]
            sure = bool(hits)
        except (OSError, ValueError, LookupError, AttributeError, TypeError):
            pass                                    # no answer, or one without folders: what was found counts
        relays = [self.paths.from_plex(p) for p in places]
        roots, found = self.roots(), set()
        for folder in [*filter(None, relays), *self.elsewhere(ids)]:
            got = roots.target(folder.rstrip("/") + "/" + NFO_SHOW)
            if got and got[1] == "show":
                found.add(got[0])
        return sorted(found), sure and all(relays)


class Tags:
    def __init__(self, store, owner, folders=None, enqueue=None, read=None, clock=None, log=print):
        """owner: Plex's account number. folders: ShowFolders, enqueue(row) and read(folder) -> doc or None; without
        them (no .nfo files) the tags are kept in the database alone."""
        self.store, self.owner, self.folders, self.enqueue, self.read = store, owner, folders, enqueue, read
        self.clock, self.log, self._lock = clock, log, threading.Lock()

    # -- what counts -----------------------------------------------------------------------
    def _watched(self, plays, ended):
        """{guid: (start, until, file, when)} of the last run of episodes that counted. ended: {guid: when}."""
        out, sums = {}, {}
        for p in plays:                                             # oldest first
            if p["at"] <= (ended.get(p["guid"]) or 0):
                continue
            one = (p["guid"], p["episode_guid"] or p["rating_key"])
            sums[one] = sums.get(one, 0) + p["watched_s"]
            if sums[one] < min(LONG_ENOUGH_S, (p["duration_s"] or 2 * LONG_ENOUGH_S) / 2):
                continue
            sums[one] = 0
            when = p["last"] or p["at"]
            day = datetime.fromtimestamp(when, self.clock.zone).date()
            start, until, _, _ = out.get(p["guid"], ("", "", "", 0))
            if day.isoformat() > until:                             # the first one, or after a long break
                start = day.isoformat()
            out[p["guid"]] = (start, max(until, (day + timedelta(days=TAG_DAYS)).isoformat()), p["file"], when)
        return out

    def preview(self, plays):
        """(shows that would have a tag, those of them without a folder) for plays that are not in the log yet."""
        today, ended = self.clock.now().date().isoformat(), {t["guid"]: t["ended"] for t in self.store.tags()}
        mine = [p for p in sorted(plays, key=lambda p: p["at"])
                if p["kind"] == "episode" and p["account_id"] == self.owner and p["guid"]]
        found = [self.folders(guid, file) for guid, (_, until, file, _) in self._watched(mine, ended).items() if until >= today]
        found = [folders for folders, sure in found if folders or not sure]
        return len(found), found.count([])

    # -- each minute -----------------------------------------------------------------------
    def tick(self, quiet):
        """quiet: nobody watches. Plex is asked and .nfo files are changed only then."""
        now, today = self.clock.clock(), self.clock.now().date().isoformat()
        with self._lock:
            have = {t["guid"]: t for t in self.store.tags() if t["reason"] == WATCHING}
            recent = self.store.episode_plays(self.owner, now - (TAG_DAYS + 2) * 86400)     # an older one keeps nothing now
            watched = self._watched(recent, {g: t["ended"] for g, t in have.items()})
            for guid, (start, until, _, _) in watched.items():
                old = have.get(guid)
                if until >= today and (not old or old["ended"] or until > old["until"]):
                    self.store.tag_put(guid, WATCHING, start, until, "magnet")
        if not quiet or not self.folders:
            return
        looks = 0
        for t in self.store.tags():
            if t["ended"] or t["until"] and t["until"] < today:
                self._take_out(t, today)
            elif t["reason"] in (WATCHING, MOVED) and looks < LOOKS and now - t["looked"] >= (SOON_S if t["state"] == QUEUED else LOOK_S):
                looks += 1
                _, _, file, when = watched.get(t["guid"], ("", "", "", 0))
                if t["reason"] == MOVED:            # set twice on one day, it is put in twice
                    when = 0 if t["looked"] else now
                self._look(t, file, f"{t['until']}/{int(when)}/{today}", now)

    def _look(self, t, file, stamp, now):
        """Finds the title's folders and puts the entry into every .nfo that lacks it. Where one lies that was moved is known."""
        folders, sure = (t["folders"], True) if t["reason"] == MOVED else self.folders(t["guid"], file)
        keep, states = Keep(t["reason"], t["start"], t["until"], t["by"]), set()
        for folder in folders:
            try:
                doc = self.read(folder)
            except (OSError, ValueError, NfoUnreadable):
                doc = None
            if doc is None:
                states.add(NO_NFO)
            elif keep in doc.keeps:
                states.add(WRITTEN)
            else:
                self.enqueue(queue.keep(folder, keep, stamp))
                states.add(QUEUED)
        state = next((s for s in (NO_NFO, QUEUED, WRITTEN) if s in states), OUTSIDE if sure else NO_FOLDER)
        if state == NO_FOLDER and t["state"] != NO_FOLDER:
            self.log("tag: a show that is being watched has no known folder; tried again every day")
        self.store.tag_seen(t["guid"], t["reason"], state, sorted({*folders, *t["folders"]}),
                            t["until"] if states - {NO_NFO} else t["told"], now)

    def _take_out(self, t, today):
        if t["told"]:
            for folder in t["folders"]:
                self.enqueue(queue.unkeep(folder, t["reason"], f"out/{t['until']}/{int(t['ended'] or 0)}/{today}"))
            self.store.tag_seen(t["guid"], t["reason"], t["state"], t["folders"], "", t["looked"])

    # -- the owner -------------------------------------------------------------------------
    def listed(self):
        """The tags that hold today."""
        today, titles = self.clock.now().date().isoformat(), self.store.titles()
        return [{"guid": t["guid"], "title": titles.get(t["guid"], {}).get("title", ""),
                 **{k: t[k] for k in ("reason", "start", "until", "by", "state", "folders")}}
                for t in self.store.tags() if not t["ended"] and (not t["until"] or t["until"] >= today) and t["state"] != OUTSIDE]

    def then(self, at):
        """{guid: [(reason, last day or "")]} of what held at that moment. What the owner watches is counted again from the plays until
        then: a later episode has moved the dates that are kept."""
        day, tags, out = datetime.fromtimestamp(at, self.clock.zone).date().isoformat(), self.store.tags(), {}
        over = {(t["guid"], t["reason"]): t["ended"] for t in tags if t["ended"] and t["ended"] <= at}
        for t in tags:
            if t["reason"] != WATCHING and (t["guid"], t["reason"]) not in over and t["start"] <= day and (not t["until"] or t["until"] >= day):
                out.setdefault(t["guid"], []).append((t["reason"], t["until"]))
        plays = [as_of(p, at) for p in self.store.episode_plays(self.owner, at - (TAG_DAYS + 2) * 86400) if p["at"] <= at]
        for guid, (_, until, _, _) in self._watched(plays, {g: ended for (g, reason), ended in over.items() if reason == WATCHING}).items():
            if until >= day:
                out.setdefault(guid, []).append((WATCHING, until))
        return out

    def end(self, guid, reason):
        """Over until an episode that starts after this one counts. False when there is none to end."""
        with self._lock:
            return self.store.tag_end(guid, reason, self.clock.clock())
