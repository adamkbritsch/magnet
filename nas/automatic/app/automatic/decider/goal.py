"""How full each volume may get, and what that leaves for arrivals or asks to leave.

Everything on a volume counts, and so does what is on its way there and the coming month's episodes of the shows that get
new ones. A new title needs room under the goal; a new episode of a show that is here never asks for it."""
import os
from dataclasses import dataclass
from datetime import timedelta

GOALS = "decider.goals"                 # {path: percent}
EPISODES = "decider.episodes"           # {path: bytes}, as they were last counted
GOAL, LEAST, MOST = 90, 50, 95          # percent of a volume; the first until the owner sets another
EXTRA_RUN = 95                          # above it Choose runs that night too, for letting go only
DAYS_AHEAD, NEWEST = 30, 3


@dataclass(frozen=True)
class Volume:
    shelf: str                  # what a page for the AI calls it
    path: str
    size: int                   # bytes, like all that follow but the goal
    free: int
    goal: int                   # percent
    coming: int = 0             # already on its way here
    episodes: int = 0           # announced for the coming month

    @property
    def full(self):
        """Percent, as the disk is now."""
        return 100 * (self.size - self.free) / self.size

    @property
    def _over(self):
        return self.size - self.free + self.coming + self.episodes - self.size * self.goal // 100

    @property
    def room(self):
        return max(0, -self._over)

    @property
    def must_leave(self):
        return max(0, self._over)


def episodes_ahead(shows, today, days=DAYS_AHEAD):
    """{volume: bytes} the announced episodes will take. shows: [(folder, [air dates], [its episodes' sizes, the newest first])],
    only those that get new episodes."""
    first, last, out = today.isoformat(), (today + timedelta(days=days)).isoformat(), {}
    for folder, dates, sizes in shows:
        count, newest = sum(first <= (d or "") <= last for d in dates), sizes[:NEWEST]
        if count and newest:
            volume = "/".join(folder.split("/")[:3])
            out[volume] = out.get(volume, 0) + count * sum(newest) // len(newest)
    return out


class Goals:
    def __init__(self, store, paths, log, stat=os.statvfs, device=lambda path: os.stat(path).st_dev):
        """paths: where the volumes are seen here."""
        self.store, self.paths, self.log, self.stat, self.device = store, sorted(paths), log, stat, device
        self._unread = set()

    def expect(self, episodes):
        """episodes_ahead(), as it was counted just now."""
        self.store.put(EPISODES, episodes)

    def volumes(self, coming=None, episodes=None):
        """Each volume, both arguments being {path: bytes}; without episodes those of the last count. One that can't be read is left out:
        nothing comes to it or leaves it."""
        goals, seen, out = self.store.get(GOALS) or {}, set(), []
        episodes = self.store.get(EPISODES) if episodes is None else episodes
        for n, path in enumerate(self.paths):
            try:
                disk, device = self.stat(path), self.device(path)
            except OSError:
                disk = device = None
            if disk is None or not disk.f_blocks:
                if path not in self._unread:
                    self.log(f"decider: {path} can't be read; nothing is planned for it")
                    self._unread.add(path)
                continue
            self._unread.discard(path)
            if device in seen:
                continue
            seen.add(device)
            out.append(Volume(chr(ord("A") + n), path, disk.f_blocks * disk.f_frsize, disk.f_bavail * disk.f_frsize, goals.get(path, GOAL),
                              (coming or {}).get(path, 0), (episodes or {}).get(path, 0)))
        return out

    def set(self, path, percent):
        if path not in self.paths:
            raise ValueError("there is no such volume")
        if type(percent) is not int or not LEAST <= percent <= MOST:
            raise ValueError(f"a goal is a whole number from {LEAST} to {MOST}")
        self.store.update(GOALS, lambda goals: {**(goals or {}), path: percent})

    def listed(self):
        return {"volumes": [{"shelf": v.shelf, "path": v.path, "size": v.size, "free": v.free, "full": round(v.full, 1), "goal": v.goal,
                             "coming": v.coming, "episodes": v.episodes, "room": v.room, "must_leave": v.must_leave}
                            for v in self.volumes()]}
