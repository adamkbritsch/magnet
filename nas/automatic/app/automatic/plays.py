"""The play log: every play Plex reports, recorded once with how far it got, never pruned.

One request a minute to Plex's /status/sessions, during streams too: it is one small read,
and the log is only useful if it never misses a play. The thread never waits on the stream
gate and runs whether or not the .nfo writer is on."""
import time

FAIL_LOG_EVERY_S = 3600
LOOK_MOST_S = 90             # a look is a minute after the last one; a longer gap counts this much
TITLES_AT_ONCE, TITLE_TRIES = 5, 3


def _seconds(ms):
    return ms / 1000 if isinstance(ms, (int, float)) else None


def _play(meta):
    """One session as a row: what plays, where, who plays it, and how far it is."""
    media = (meta.get("Media") or [{}])[0] or {}
    part = (media.get("Part") or [{}])[0] or {}
    player, user = meta.get("Player") or {}, meta.get("User") or {}
    text = lambda v: "" if v is None else str(v)
    kind = meta.get("type") if meta.get("type") in ("movie", "episode") else "other"
    episode = kind == "episode"
    return {"session": text(meta.get("sessionKey")), "rating_key": text(meta.get("ratingKey")),
            "file": text(part.get("file")), "product": text(player.get("product")),
            "platform": text(player.get("platform")), "device": text(player.get("title")),
            "account": text(user.get("title")), "account_id": text(user.get("id")),
            "section": text(meta.get("librarySectionID")), "kind": kind,
            "guid": text(meta.get("grandparentGuid" if episode else "guid")),
            "episode_guid": text(meta.get("guid")) if episode else "",
            "season": meta.get("parentIndex") if episode else None, "episode": meta.get("index") if episode else None,
            "duration_s": _seconds(meta.get("duration")), "reached_s": _seconds(meta.get("viewOffset"))}


def imdb_of(item):
    """The IMDb id of one of Plex's items, or ""."""
    ids = [str(g.get("id")) for g in item.get("Guid") or []]
    return next((i.removeprefix("imdb://") for i in ids if i.startswith("imdb://tt")), "")


class Libraries:
    """The libraries the owner named. A title is read and kept only when it is in one of them."""

    def __init__(self, names, sections):
        """sections() -> {library's name: Plex's number}, and it may raise."""
        self.names, self.sections, self._known = tuple(names), sections, {}

    def numbers(self):
        """Their numbers in Plex now. It raises when Plex doesn't answer."""
        self._known = self.sections()
        return {self._known[name] for name in self.names if name in self._known}

    def __contains__(self, section):
        """Plex is asked only about a number it hasn't named yet. No answer is a no."""
        if self.names and section and section not in self._known.values():
            try:
                self.numbers()
            except Exception:               # whatever Plex's client raises
                return False
        return any(self._known.get(name) == section for name in self.names)


def as_of(play, at):
    """How far a play that went on after that moment had got isn't known."""
    if (play["last"] or play["at"]) <= at:
        return play
    return {**play, "reached_s": None, "watched_s": min(play["watched_s"], at - play["at"])}


class PlayLog:
    """A play is (sessionKey, ratingKey). It is new when the previous poll did not list it; the
    plays under way are kept in kv plays.open, so a restart mid-stream goes on with the same rows.

    watched_s counts the time between two looks that both say "playing", so a paused play counts nothing."""

    def __init__(self, store, fetch, clock=time.time, log=print, details=None, after=None, libraries=None):
        """details(rating key) -> one item of Plex: a played title's year, IMDb id and length, read once and only
        while nobody watches, and only in libraries (Libraries; None: none). after(quiet): called after every look; quiet: no film or episode is open."""
        self.after, self.libraries = after, libraries or Libraries((), dict)
        self.store, self.fetch, self.clock, self.log, self.details = store, fetch, clock, log, details
        self._failed_logged = float("-inf")

    def tick(self):
        try:
            data = self.fetch() or {}
        except Exception as e:
            # The plays under way stay: one in progress across a Plex hiccup is not new afterwards.
            if self.clock() - self._failed_logged >= FAIL_LOG_EVERY_S:
                self.log(f"plays: Plex sessions not answering: {e}")
                self._failed_logged = self.clock()
            return 0
        now, current, new, before, quiet = self.clock(), {}, 0, self._open(self.clock()), True
        for meta in (data.get("MediaContainer") or {}).get("Metadata") or []:
            p, state = _play(meta), (meta.get("Player") or {}).get("state")
            quiet = quiet and p["kind"] == "other"
            key = f"{p['session']}|{p['rating_key']}"
            one = before.get(key)
            if one is None:
                one = {"id": self.store.play_add(now, last=now, **p), "watched": 0, "reached": p["reached_s"]}
                self._title_due(p, meta)
                new += 1
            else:
                if state == one["state"] == "playing":
                    one["watched"] += min(max(now - one["last"], 0), LOOK_MOST_S)
                one["reached"] = max((x for x in (one["reached"], p["reached_s"]) if x is not None), default=None)
                self.store.play_update(one["id"], one["reached"], one["watched"], now)
            current[key] = {**one, "last": now, "state": state}
        self.store.put("plays.open", current)
        if not current and self.details:
            self._read_titles()
        if self.after:
            self.after(quiet)
        return new

    def _open(self, now):
        """The plays under way at the last look. The first look of this version takes over the older one's list, whose
        rows are the newest with that session and item."""
        got = self.store.get("plays.open")
        if got is None:
            self.store.put("plays.detail_since", now)
            rows = {(r["session"], r["rating_key"]): r["id"] for r in self.store.plays()}
            got = {f"{k[0]}|{k[1]}": {"id": rows[tuple(k)], "watched": 0, "reached": None, "last": now, "state": ""}
                   for k in self.store.get("plays.seen", []) or [] if tuple(k) in rows}
        return got

    def _title_due(self, p, meta):
        key = meta.get("grandparentRatingKey") if p["kind"] == "episode" else p["rating_key"]
        if p["kind"] != "other" and p["guid"] and key and p["section"] in self.libraries and p["guid"] not in self.store.titles():
            self.store.update("plays.titles_due", lambda due: {**(due or {}), p["guid"]: [str(key), 0, p["section"]]})

    def _read_titles(self):
        due = self.store.get("plays.titles_due") or {}
        for guid, (key, tries, section) in list(due.items())[:TITLES_AT_ONCE]:
            if section not in self.libraries:               # no longer named
                del due[guid]
                continue
            try:
                m = self.details(key)
                self.store.title_put(guid, "show" if m.get("type") == "show" else "movie", m.get("title") or "", m.get("year"),
                                     imdb_of(m), round(m["duration"] / 60_000) if m.get("duration") else None)
                del due[guid]
            except Exception as e:
                due[guid] = [key, tries + 1, section]
                if tries + 1 >= TITLE_TRIES:
                    del due[guid]
                    self.log(f"plays: Plex gives nothing for a played title: {type(e).__name__}")
        if due != (self.store.get("plays.titles_due") or {}):
            self.store.put("plays.titles_due", due)

    def run(self, interval=60):
        while True:
            try:
                self.tick()
            except Exception as e:      # the thread must outlive any one bad answer
                self.log(f"plays: tick failed: {e}")
            time.sleep(interval)


def plex_sessions(url, token, timeout=10):
    """fetch() for PlayLog: Plex's current sessions as parsed JSON. The token is read by the
    caller at run time and never stored or printed."""
    import json
    import urllib.request

    def fetch():
        r = urllib.request.Request(url.rstrip("/") + "/status/sessions",
                                   headers={"Accept": "application/json", "X-Plex-Token": token})
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    return fetch
