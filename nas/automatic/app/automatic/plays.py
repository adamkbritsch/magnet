"""The play log: every play Plex reports, recorded once, never pruned.

One request a minute to Plex's /status/sessions, during streams too: it is one small read,
and the log is only useful if it never misses a play. The thread never waits on the stream
gate and runs whether or not the .nfo writer is on."""
import time

FAIL_LOG_EVERY_S = 3600


def _play(meta):
    media = (meta.get("Media") or [{}])[0] or {}
    part = (media.get("Part") or [{}])[0] or {}
    player, user = meta.get("Player") or {}, meta.get("User") or {}
    text = lambda v: "" if v is None else str(v)
    return {"session": text(meta.get("sessionKey")), "rating_key": text(meta.get("ratingKey")),
            "file": text(part.get("file")), "product": text(player.get("product")),
            "platform": text(player.get("platform")), "device": text(player.get("title")),
            "account": text(user.get("title"))}


class PlayLog:
    """A play is (sessionKey, ratingKey). It is new when the previous poll did not list it; the
    set seen last is kept in kv plays.seen, so a restart mid-stream records nothing twice."""

    def __init__(self, store, fetch, clock=time.time, log=print):
        self.store, self.fetch, self.clock, self.log = store, fetch, clock, log
        self._failed_logged = float("-inf")

    def tick(self):
        try:
            data = self.fetch() or {}
        except Exception as e:
            # The seen set stays: a play in progress across a Plex hiccup is not new afterwards.
            if self.clock() - self._failed_logged >= FAIL_LOG_EVERY_S:
                self.log(f"plays: Plex sessions not answering: {e}")
                self._failed_logged = self.clock()
            return 0
        seen = {tuple(k) for k in self.store.get("plays.seen", []) or []}
        now, current, new = self.clock(), set(), 0
        for meta in (data.get("MediaContainer") or {}).get("Metadata") or []:
            p = _play(meta)
            key = (p["session"], p["rating_key"])
            current.add(key)
            if key not in seen:
                self.store.play_add(now, **p)
                new += 1
        self.store.put("plays.seen", sorted(list(k) for k in current))
        return new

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
