"""Which episodes a show really has (design 5): from Sonarr for the shows it manages, else from TVmaze,
which needs no key. Sources only read; the runner (lists.py) keeps what they said."""
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from .units import episode_key

TVMAZE = "https://api.tvmaze.com"
TVMAZE_TIMEOUT_S = 30
TVMAZE_KINDS = {"regular": "regular", "significant_special": "special", "insignificant_special": "extra"}


class ListUnavailable(Exception):
    """A source could not answer now (busy, down, or not JSON): the last list stays."""


@dataclass(frozen=True)
class Listed:
    """One episode a source lists."""
    key: str                        # in Plex's order once align() has run
    season: int
    number: int | None              # the source's own; None when it numbers it by date only
    abs: int | None
    title: str
    aired: str                      # YYYY-MM-DD, "" when not known
    runtime: int | None             # minutes
    kind: str                       # regular | special | extra (a short one: never counted)
    confirmed: bool
    listed: str = ""                # the source's own number, when key is another
    file: str = ""                  # the path Sonarr has for it


@dataclass(frozen=True)
class EpisodeList:
    source: str                     # sonarr | tvmaze
    fetched: str
    usual_runtime: int | None
    episodes: tuple


def _iso(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")


# ---- Sonarr ------------------------------------------------------------------------------
def from_sonarr(sonarr, series, now):
    """Every episode of one of Sonarr's series. A season-0 one is a real episode when it runs at least half as
    long as the show's usual, and unsure when either length is missing."""
    usual = series.get("runtime") or None
    files = {f["id"]: f.get("path") or "" for f in sonarr.get("episodefile", seriesId=series["id"]) or []}
    out = []
    for e in sonarr.get("episode", seriesId=series["id"]) or []:
        season, number, runtime = e["seasonNumber"], e["episodeNumber"], e.get("runtime") or None
        kind, sure = "regular", True
        if season == 0:
            sure = bool(usual and runtime)
            kind = "extra" if sure and runtime < usual / 2 else "special"
        out.append(Listed(episode_key(season, (number,), None), season, number, e.get("absoluteEpisodeNumber"),
                          e.get("title") or "", e.get("airDate") or "", runtime, kind, sure,
                          file=files.get(e.get("episodeFileId"), "")))
    return EpisodeList("sonarr", _iso(now), usual, tuple(out))


# ---- TVmaze ------------------------------------------------------------------------------
def _http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Magnet", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TVMAZE_TIMEOUT_S) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


class TVMaze:
    """TVmaze's public API, at most one call every min_gap_s (it allows 20 in 10 s)."""

    def __init__(self, get=_http_get, clock=time.time, sleep=time.sleep, min_gap_s=1.0):
        self._get, self.clock, self.sleep, self.gap = get, clock, sleep, min_gap_s
        self._last = float("-inf")

    def _json(self, path):
        wait = self._last + self.gap - self.clock()
        if wait > 0:
            self.sleep(min(wait, self.gap))
        self._last = self.clock()
        try:
            status, body = self._get(TVMAZE + path)
        except (OSError, http.client.HTTPException) as e:
            raise ListUnavailable(f"TVmaze: {e}") from None
        if status == 404:
            return None
        if status != 200:
            raise ListUnavailable(f"TVmaze answered {status}")
        try:
            return json.loads(body)
        except ValueError:
            raise ListUnavailable("TVmaze sent no JSON") from None

    def show(self, tvdb, imdb):
        """Its record for a show, by TVDB id, then IMDb id; None when it knows neither."""
        for name, value in (("thetvdb", tvdb), ("imdb", imdb)):
            got = self._json("/lookup/shows?" + urllib.parse.urlencode({name: value})) if value else None
            if got:
                return got
        return None

    def episodes(self, show_id):
        return self._json(f"/shows/{int(show_id)}/episodes?specials=1") or []


def from_tvmaze(tvmaze, ids, now):
    """The list of the show with these ids ({"tvdb", "imdb"}), or None when TVmaze doesn't know it. Its specials
    have no number: each is keyed by its air date and unsure."""
    show = tvmaze.show(ids.get("tvdb") or "", ids.get("imdb") or "")
    if show is None:
        return None
    out = []
    for e in tvmaze.episodes(show["id"]):
        kind, number, aired = TVMAZE_KINDS.get(e.get("type"), "extra"), e.get("number"), e.get("airdate") or ""
        if kind == "regular" and number is not None:
            key, season, sure = episode_key(e["season"], (number,), None), e["season"], True
        elif aired:
            key, season, number, sure = aired, 0, None, kind == "regular"
        else:
            continue
        out.append(Listed(key, season, number, None, e.get("name") or "", aired, e.get("runtime") or None, kind, sure))
    return EpisodeList("tvmaze", _iso(now), show.get("averageRuntime") or show.get("runtime") or None, tuple(out))
