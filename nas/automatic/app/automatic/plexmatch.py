"""Will Plex match it? Asked before a Movies or TV download goes into the library.

Plex reads a loose movie's title and year from its file name, and a show's from its
folder. A name it cannot place lands in the library unmatched, or matched to the wrong
thing. So before copying, the sorter asks Plex's own search (the Discover search the
Plex apps use, signed in with the NAS's Plex account) whether something by that title,
and that year, exists. Only an exact title counts: a fuzzy search always returns
something, and "something" is how a film ends up matched to another one.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

SEARCH = "https://discover.provider.plex.tv/library/search"
KINDS = {"movie": ("movies", "movie"), "show": ("tv", "show")}


class MatchUnavailable(Exception):
    """Plex's search did not answer: no verdict either way."""


def norm(title):
    """Titles compared without case, punctuation, a leading "The" or a "(Year)"."""
    t = re.sub(r"\((?:19|20)\d{2}\)", " ", (title or "").lower())
    t = re.sub(r"[^a-z0-9]+", " ", t.replace("&", " and ").replace("'", ""))
    t = re.sub(r"^the ", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def pick(hits, title, year=None):
    """The hit that is the same title (and, with a year, the same year give or take one),
    as (title, year), or None."""
    want = norm(title)
    if not want:
        return None
    for t, y in hits:
        if norm(t) != want:
            continue
        if year is None or y is None or abs(int(y) - int(year)) <= 1:
            return t, y
    return None


class PlexMatch:
    def __init__(self, token, timeout=15, ttl=6 * 3600, clock=time.time):
        self.token = token
        self.timeout = timeout
        self.ttl = ttl
        self.now = clock
        self._cache = {}

    def search(self, query, kind):
        """[(title, year)] of Plex's movies (kind "movie") or shows ("show") for a query."""
        key = (kind, norm(query))
        hit = self._cache.get(key)
        if hit and self.now() - hit[0] < self.ttl:
            return hit[1]
        types, want = KINDS[kind]
        url = SEARCH + "?" + urllib.parse.urlencode({
            "query": query, "limit": 20, "searchTypes": types,
            "searchProviders": "discover", "includeMetadata": 1})
        req = urllib.request.Request(url, headers={
            "Accept": "application/json", "X-Plex-Token": self.token,
            "X-Plex-Client-Identifier": "magnet-sorter", "X-Plex-Product": "Magnet"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = json.load(r).get("MediaContainer", {})
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise MatchUnavailable(f"Plex's search did not answer: {getattr(e, 'reason', e)}") from None
        out = []
        for group in body.get("SearchResults", []):
            for r in group.get("SearchResult", []):
                m = r.get("Metadata") or {}
                if m.get("type") == want and m.get("title"):
                    out.append((m["title"], m.get("year")))
        self._cache[key] = (self.now(), out)
        return out

    def find(self, title, year, kind):
        """(title, year) Plex knows for this title, or None."""
        return pick(self.search(title, kind), title, year)
