"""How much room the seedbox really has.

qBittorrent's free_space_on_disk is the whole server's disk: a shared seedbox reports
terabytes free while the plan is a fraction of that. With the plan's size set (Magnet's
Settings), the room is the plan minus what the account holds there: every torrent's
downloaded bytes, from qBittorrent and current to the minute, plus everything else stored
on the seedbox (tools, folders outside any torrent), counted by walking the seedbox
through the Files relay every half hour. Without a plan size, qBittorrent's figure is all
there is, and it is used as before.
"""
import threading
import time

from .qbit import AuthRejected, UpstreamError

GB = 1000 ** 3


class SeedboxSpace:
    def __init__(self, qbit, store, relay=None, log=print, clock=time.time, every=1800):
        self.qbit = qbit
        self.store = store
        self.relay = relay        # a sorter.Relay with a long timeout, or None
        self.log = log
        self.now = clock
        self.every = every
        self._torrents = (0.0, None)
        self._lock = threading.Lock()

    # -- the plan -------------------------------------------------------------------------
    def quota(self):
        q = self.store.get("seedbox.quota_bytes")
        return int(q) if q else None

    def set_quota(self, quota_bytes):
        """The plan's size in bytes; None or 0 forgets it."""
        if quota_bytes:
            quota_bytes = int(quota_bytes)
            if not GB <= quota_bytes <= 1000 * 1000 * GB:
                raise ValueError("a seedbox plan is between 1 GB and 1,000 TB")
        self.store.put("seedbox.quota_bytes", quota_bytes or None)
        if quota_bytes:
            threading.Thread(target=self.measure, name="space", daemon=True).start()
        return self.view()

    # -- what is held -------------------------------------------------------------------
    def torrent_bytes(self):
        """Bytes every torrent has on the seedbox, at most a minute old."""
        with self._lock:
            when, value = self._torrents
            if value is not None and self.now() - when < 60:
                return value
        rows = self.qbit.get_json("/api/v2/torrents/info") or []
        value = sum(int(r.get("completed") or 0) for r in rows)
        with self._lock:
            self._torrents = (self.now(), value)
        return value

    def measure(self):
        """Count everything on the seedbox; what torrents do not explain is kept as `other`."""
        if not self.relay or not self.quota():
            return
        try:
            total = int(self.relay.call("GET", "v1/stat", params={"path": "/seedbox/downloads"}).get("bytes") or 0)
            torrents = self.torrent_bytes()
        except Exception as e:      # the relay or the seedbox busy: the last count stands
            self.log(f"space: could not count the seedbox: {e}")
            return
        self.store.put("seedbox.other_bytes", max(0, total - torrents))
        self.store.put("seedbox.counted_at", self.now())

    def used(self):
        return self.torrent_bytes() + int(self.store.get("seedbox.other_bytes") or 0)

    def free(self):
        """Bytes free on the plan, or qBittorrent's disk figure when no plan size is set.
        None when neither can be read."""
        try:
            quota = self.quota()
            if quota:
                return max(0, quota - self.used())
            return self.qbit.free_space()
        except (UpstreamError, AuthRejected, ValueError):
            return None

    def view(self):
        quota = self.quota()
        out = {"quotaBytes": quota, "countedAt": self.store.get("seedbox.counted_at")}
        try:
            if quota:
                torrents = self.torrent_bytes()
                other = int(self.store.get("seedbox.other_bytes") or 0)
                out.update(usedBytes=torrents + other, torrentBytes=torrents, otherBytes=other,
                           freeBytes=max(0, quota - torrents - other))
            else:
                out.update(freeBytes=self.qbit.free_space())
        except (UpstreamError, AuthRejected, ValueError) as e:
            out["error"] = str(e)
        return out

    def run(self):
        while True:
            try:
                self.measure()
            except Exception as e:
                self.log(f"space: {e}")
            time.sleep(self.every)
