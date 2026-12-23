"""Path mapping between the relay (/queue/<Volume>/...), the NAS host, Plex and Sonarr, and
which folder a file's .nfo belongs to."""
from .constants import is_extras_dir


def overlap(these, those):
    """Whether one of these paths is one of those, is in it, or has it in it."""
    return any(a == b or a.startswith(b + "/") or b.startswith(a + "/") for a in these if a for b in those)


def _swap(path, pairs):
    """Replace the longest matching prefix; a prefix only matches whole path segments."""
    if not path:
        return None
    best = None
    for a, b in pairs:
        a = a.rstrip("/")
        if (path == a or path.startswith(a + "/")) and (best is None or len(a) > len(best[0])):
            best = (a, b.rstrip("/"))
    return best[1] + path[len(best[0]):] if best else None


class Paths:
    """"host" is the NAS's own path (what Plex's and Sonarr's maps start from); "disk" is where
    this process opens the file. In the container deploy.sh mounts each relay volume at its
    relay path, so there a relay path is the file's own path (on_disk_at_relay)."""

    def __init__(self, relay_map, plex_map, library=None, on_disk_at_relay=False):
        self.relay_map = dict(relay_map or {})     # relay prefix -> host
        self.plex_map = dict(plex_map or {})       # host -> Plex
        self.library = library                      # seasons.LibraryMap (host > Sonarr > Plex), TV only
        self.on_disk_at_relay = on_disk_at_relay

    def to_disk(self, relay):
        """Where to open a relay path's file."""
        if self.on_disk_at_relay:
            return relay if _swap(relay, [(r, r) for r in self.relay_map]) else None
        return self.to_host(relay)

    def from_disk(self, path):
        """A path this process saw (the mover's relay paths; the season tidy's Sonarr paths) as a
        relay path, or None outside the library."""
        if not self.on_disk_at_relay:
            return self.to_relay(path)
        if _swap(path, [(r, r) for r in self.relay_map]):
            return path
        host = self.library.to_host(path) if self.library and path else None
        return self.to_relay(host) if host else None

    def to_host(self, relay):
        return _swap(relay, self.relay_map.items())

    def to_relay(self, host):
        return _swap(host, [(h, r) for r, h in self.relay_map.items()])

    def to_plex(self, relay):
        host = self.to_host(relay)
        plex = _swap(host, self.plex_map.items())
        if plex is None and host and self.library:
            here = self.library.from_host(host)
            plex = self.library.to_plex(here) if here else None
        return plex

    def from_plex(self, plex):
        host = _swap(plex, [(p, h) for h, p in self.plex_map.items()])
        if host is None and plex and self.library:
            here = self.library.from_plex(plex)
            host = self.library.to_host(here) if here else None
        return self.to_relay(host)

    def from_sonarr(self, path):
        if not self.library or not path:
            return None
        return self.to_relay(self.library.to_host(path))


class Roots:
    """The Movies and TV library folders, as relay paths."""

    def __init__(self, movies, tv):
        self.movies = [m.rstrip("/") for m in movies]
        self.tv = [t.rstrip("/") for t in tv]

    @classmethod
    def roots_from(cls, categories):
        movies = [f for c in categories if c.get("kind") == "movies" for f in c.get("folders") or []]
        tv = [f for c in categories if c.get("kind") == "tv" for f in c.get("folders") or []]
        return cls(movies, tv)

    def target(self, file_relay):
        """(folder, "movie" | "show") for a file. Movies: the file's own folder at any depth
        (a film folder can sit inside a collection folder), an extras folder counting as its
        film's; whether that folder really is one film is the writer's check. TV: the show
        folder (the first folder). None for a file loose in a root (its .nfo waits) and for a
        file outside every root."""
        best = None
        for roots, kind in ((self.movies, "movie"), (self.tv, "show")):
            for root in roots:
                if file_relay.startswith(root + "/") and (best is None or len(root) > len(best[0])):
                    best = (root, kind)
        if best is None:
            return None
        root, kind = best
        parts = file_relay[len(root) + 1:].split("/")
        if len(parts) < 2 or not parts[0]:
            return None
        if kind == "show":
            return f"{root}/{parts[0]}", kind
        folders = parts[:-1]
        while folders and is_extras_dir(folders[-1]):
            folders.pop()
        if not folders:
            return None
        return f"{root}/{'/'.join(folders)}", kind


roots_from = Roots.roots_from
