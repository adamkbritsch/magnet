"""The HTTP API behind Magnet's Automatic mode. Everything that mode shows comes from here.

Following a show monitors only episodes that have not aired yet: this is a machine
for NEW episodes, and a back catalogue appearing in an RSS feed must never turn into
a season of surprise downloads. Unfollowing only stops monitoring; nothing on disk
is ever touched from here.

An episode that passed the gate is copied to the NAS as soon as it finishes on the
seedbox. Sonarr does the copy and names the file into the right show folder; a better
copy found later replaces the file, and one that is not better is left out. Once the
copy is there -- Sonarr's import recorded, or the library's own copy as good -- the
torrent and its files leave the seedbox. Bring to NAS is the same copy by hand, for
when the automatic one has given up.
"""

import datetime as dt
import hashlib
import hmac
import http.server
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request

from . import match as matching
from .decider.connect import over_tailnet
from .decider.service import Conflict
from . import qbstate, rules
from .qbit import AuthRejected, UpstreamError
from .nfo.levers import Doubts, Refused
from .nfo.service import WEAK_BELOW, NotBuilt
from .nfo.writer import attention_clear, attention_post
from .posters import NoPicture
from .sonarr import SonarrError
from .sorter import _is_automated_folder

VERSION = "1.3.0"
PROFILE_NAME = "Magnet"
# How choosy a show is about its first copy. Each is a Sonarr profile, so every search
# -- Sonarr's own, the scout's, a search asked for by hand -- holds to it.
LEVELS = {"first": PROFILE_NAME, "4k": PROFILE_NAME + " 4K", "dv": PROFILE_NAME + " Dolby Vision"}
LEVEL_TEXT = {"first": "the first good copy, then better ones", "4k": "only 4K",
              "dv": "only Dolby Vision"}
SETTLED_EPISODE = re.compile(r"^episode (\d+):")
# Sonarr's refusals that are about score alone, not about the file being wrong.
SCORE_ONLY = re.compile(r"(?i)^not a custom format upgrade|^not an upgrade for existing")


def _norm(title):
    title = re.sub(r"\(\d{4}\)", "", title or "").lower()
    return re.sub(r"[^a-z0-9]+", "", title.replace("&", "and"))


def _ts(iso):
    try:
        return dt.datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if ts and ts > 0 else None


STREAM_GUARD_FRESH_S = 180     # stream-guard writes its status every poll: older than this, it says nothing
PAUSED_COUNTS_S = 20 * 60      # stream_guard.py's paused_counts_minutes


def stream_guard_state(path, now):
    """stream-guard's own word from its status file (the hub, 12-22: one source of truth, its grace period
    after the last stream included): True or False when the file is fresh, None when stale or missing."""
    if not path:
        return None
    try:
        with open(path) as f:
            st = json.load(f)
        updated = float(st.get("updated") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if now - updated > STREAM_GUARD_FRESH_S:
        return None
    return st.get("mode") == "stream"


def counts_as_streaming(sessions, paused_since, now):
    """stream_guard.py's rule for Plex's /status/sessions, for when its file says nothing: any video counts,
    a paused one for 20 minutes; music only while Plex transcodes it. paused_since: {session: first seen
    paused}, kept by the caller between calls."""
    seen, counted = set(), False
    for m in (sessions.get("MediaContainer") or {}).get("Metadata") or []:
        kind = m.get("type")
        if kind == "photo" or kind == "track" and not m.get("TranscodeSession"):
            continue
        key = str(m.get("sessionKey") or m.get("key") or m.get("title"))
        seen.add(key)
        if (m.get("Player") or {}).get("state") == "paused":
            if now - paused_since.setdefault(key, now) > PAUSED_COUNTS_S:
                continue                    # left paused too long: it no longer holds the NAS
        else:
            paused_since.pop(key, None)
        counted = True
    for key in [k for k in paused_since if k not in seen]:
        paused_since.pop(key)
    return counted


class NoRoomYet(ValueError):
    """An import that waits while the Trash makes room for it."""


def is_streaming(status_path, fetch_sessions, paused_since, now):
    """stream-guard's status file when it is fresh, else its rule over Plex's sessions (False when Plex
    cannot be asked)."""
    said = stream_guard_state(status_path, now)
    if said is not None:
        return said
    try:
        return counts_as_streaming(fetch_sessions(), paused_since, now)
    except Exception:
        return False


class API:
    # How long the automatic copy waits after each failed try; after the last, the
    # episode is left to the Bring to NAS button. About two days in all, because
    # Sonarr refuses an episode still titled "TBA" for two days after it airs.
    AUTO_RETRY_DELAYS = (15 * 60, 30 * 60, 3600, 2 * 3600, 4 * 3600, 8 * 3600, 12 * 3600, 24 * 3600)
    # Such a refusal is not a failure to count: it ends two days after the episode airs,
    # and the copy is simply tried again then.
    TBA = "Sonarr will not import an episode still titled TBA"

    def __init__(self, gate, sonarr, store, token, path_map, plex=None, watched_days=30, log=print, sources=None,
                 scout=None, auto_copy=True, seasons=None, remove_after_copy=True, match=None, sorter=None,
                 torrents=None, stream_guard_status=""):
        self.auto_copy = auto_copy
        self.make_room = lambda shows, size: False      # trash.import_room, when there is a Trash
        self.stream_guard_status = stream_guard_status   # stream-guard's status file; "" asks Plex alone
        self._paused_since = {}   # Plex session -> when it was first seen paused (stream_guard.py's rule)
        self.torrents = torrents  # Torrents: the seedbox's torrents and search, for Magnet's MCP server
        self.space = None         # SeedboxSpace: the room the seedbox plan really has
        self.mover = None         # Mover: moves between the NAS's volumes
        self.organize = None     # nfo.organize.Organizer: films without a folder of their own; None = off (404)
        self.library_move = None  # LibraryMove: a show or film between a library folder and its automated twin
        self.trash = None        # trash.Trash: titles their owner doesn't want any more; None = off (404)
        self.sorter = sorter      # Sorter, or None: categories are not sorted
        self.match = match        # SeasonMatch, or None: seasons are not matched
        self.remove_after_copy = remove_after_copy
        self._not_home = {}       # hash -> when it was last found not wholly in the library
        self._home_cache = (0.0, None, set())
        if sorter is not None:
            # Automatic's own wait out their superseeding in Seeding once they are in the library.
            sorter.automatic_done = self._finished_with
            sorter.streaming = self.streaming
        self.seasons = seasons    # Seasons, or None: Sonarr's own folder is kept
        self.nfo = None          # nfo.watch.NfoHooks: each import queued for its .nfo; None = off
        self.tags = None         # decider.tag.Tags: the titles that must stay on the NAS; None = no play log
        self.decider = None      # decider.service.Decider: the /v1/decider routes; None = off (they answer 404)
        self.titles = None       # titles.Titles: every title on the NAS; None = off (its routes answer 404)
        self.nfo_api = None      # nfo.service.Nfo: the /v1/nfo routes; None = off (they answer 404)
        self._transfer_lock = threading.Lock()
        self._episodes = {}       # episode id -> (when, episode record), for naming seedbox rows
        self.sources = sources    # SourceSync, or None when Prowlarr is not configured
        self.scout = scout        # Scout, or None in tests
        self._grabs = (0.0, {})   # (when, hash -> grab records), cached briefly
        self.gate = gate
        self.qbit = gate.qbit
        self.sonarr = sonarr
        self.store = store
        self.token = token
        self.path_map = path_map  # (seedbox prefix, Sonarr prefix)
        self.plex = plex          # (url, token) or None
        self.watched_days = watched_days
        self.log = log
        self._lookups = {}
        self._login_attempts = []
        self._profiles = (0.0, {})
        self._titles = (0.0, {})
        self._library_shows = (0.0, [])   # (when, shows), for Files' Category column

    # -- Sonarr helpers ----------------------------------------------------------
    def profile_id(self):
        return self.profile_ids().get(PROFILE_NAME)

    def profile_ids(self, fresh=False):
        """{profile name: id}, looked up again every ten minutes or on request."""
        when, cached = self._profiles
        if fresh or not cached or time.time() - when > 600:
            cached = {p["name"]: p["id"] for p in self.sonarr.get("qualityprofile") or []}
            self._profiles = (time.time(), cached)
        return cached

    def level_of(self, profile_id):
        """Which of Magnet's levels a profile is, or None for any other profile."""
        names = {i: n for n, i in self.profile_ids().items()}
        return next((lvl for lvl, name in LEVELS.items() if names.get(profile_id) == name), None)

    def lookup(self, term):
        hit = self._lookups.get(term)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        res = self.sonarr.get("series/lookup", term=term) or []
        self._lookups[term] = (time.time(), res)
        return res

    @staticmethod
    def _poster(series):
        for img in series.get("images", []):
            if img.get("coverType") == "poster":
                return img.get("remoteUrl") or img.get("url")
        return None

    def _show(self, s):
        return {"id": s.get("id"), "tvdbId": s.get("tvdbId"), "title": s.get("title"), "year": s.get("year"),
                "status": s.get("status"), "network": s.get("network"), "monitored": s.get("monitored", False),
                "nextAiring": s.get("nextAiring"), "previousAiring": s.get("previousAiring"),
                "poster": self._poster(s), "overview": (s.get("overview") or "")[:600],
                "path": s.get("path"), "magnetProfile": self.level_of(s.get("qualityProfileId")) is not None,
                "quality": self.level_of(s.get("qualityProfileId"))}

    # -- the views ---------------------------------------------------------------
    def overview(self):
        # stream-guard freezes Sonarr (docker pause) while Plex is streaming, and a
        # frozen container accepts connections and then never answers. Each part is
        # fetched on its own so the seedbox view still works while Sonarr is frozen.
        following, upcoming, sonarr_error, titles = [], [], "", {}
        try:
            if not self.sonarr.alive():
                raise SonarrError("Sonarr is not answering")
            series = self.sonarr.get("series")
            titles = {s.get("id"): s.get("title") for s in series}
            following = [self._show(s) for s in series if s.get("monitored") and s.get("status") != "ended"]
            following.sort(key=lambda s: (s["nextAiring"] is None, s["nextAiring"] or "", s["title"].lower()))
            now = dt.datetime.now(dt.timezone.utc)
            cal = self.sonarr.get("calendar", start=(now - dt.timedelta(days=3)).isoformat(),
                                  end=(now + dt.timedelta(days=28)).isoformat(), includeSeries="true")
            upcoming = [{"id": e.get("id"), "seriesId": e["seriesId"], "series": e.get("series", {}).get("title"),
                         "season": e.get("seasonNumber"), "episode": e.get("episodeNumber"), "title": e.get("title"),
                         "airDateUtc": e.get("airDateUtc"), "hasFile": e.get("hasFile", False),
                         "monitored": e.get("monitored", False)}
                        for e in cal if e.get("monitored")]
        except SonarrError as e:
            sonarr_error = str(e)
        health = self.health(sonarr_error or None)
        return {"version": VERSION, "paused": self.paused(), "following": following, "upcoming": upcoming,
                "seedbox": self.seedbox(sonarr_up=not sonarr_error, titles=titles), "blocked": self.blocked(),
                "transfers": self.store.transfers(30), "health": health,
                "sources": self.sources.status() if self.sources else None,
                "scout": self.scout.status() if self.scout else None}

    def seedbox(self, sonarr_up=True, titles=None):
        queue = {}
        try:
            if sonarr_up:
                q = self.sonarr.get("queue", pageSize=200, includeSeries="true", includeEpisode="true")
                for r in q.get("records", []):
                    if r.get("downloadId"):
                        queue[r["downloadId"].lower()] = r
        except SonarrError:
            pass
        grabs = self._grabs_by_hash() if sonarr_up else {}
        decisions = self.store.decisions()
        running = {t["hash"] for t in self.store.running_transfers()}
        done = {h for h, tr in self._transfer_history()[0].items() if tr["status"] == "done"}
        copies = self.copy_states(decisions, grabs if sonarr_up else None)
        # A finished download leaves Sonarr's queue, so its episode is named from the
        # grab instead -- otherwise the row shows only the torrent's own name.
        named = self._name_episodes(grabs, titles) if sonarr_up else {}
        out = []
        for h, t in sorted(self.gate.known.items(), key=lambda kv: -kv[1].get("added_on", 0)):
            d = decisions.get(h, {})
            r = queue.get(h, {})
            recs = grabs.get(h, [])
            ep = r.get("episode") or {}
            series_title = (r.get("series") or {}).get("title")
            if not ep and h in named:
                series_title, ep = named[h]
            score = max((g.get("customFormatScore") or 0) for g in recs) if recs else r.get("customFormatScore")
            formats = sorted({f["name"].removeprefix("Magnet: ") for g in recs for f in (g.get("customFormats") or [])}
                             | {f["name"].removeprefix("Magnet: ") for f in (r.get("customFormats") or [])})
            ends = self.scout.window_end({g["episodeId"] for g in recs if g.get("episodeId")}) if self.scout else None
            out.append({"hash": h, "name": t.get("name"), "state": t.get("state"), "progress": t.get("progress", 0),
                        "stateLabel": qbstate.label(t), "progressText": qbstate.progress_text(t),
                        "finished": qbstate.is_finished(t), "checking": qbstate.is_checking(t),
                        "size": t.get("size") or t.get("total_size"), "dlspeed": t.get("dlspeed", 0),
                        "eta": t.get("eta"), "addedOn": _iso(t.get("added_on")), "completedOn": _iso(t.get("completion_on")),
                        "verdict": d.get("verdict", "held"), "reason": d.get("reason", ""),
                        "series": series_title, "season": ep.get("seasonNumber"),
                        "episode": ep.get("episodeNumber"), "episodeTitle": ep.get("title"),
                        "transferring": h in running, "onNAS": h in done,
                        "copyStatus": copies.get(h, (None, ""))[0], "copyMessage": copies.get(h, (None, ""))[1],
                        "score": score, "formats": formats, "betterUntil": _iso(ends)})
        return {"torrents": out, "freeBytes": self.gate.free_bytes, "minFreeBytes": self.gate.min_free,
                "autoCopy": self.auto_copy, "removeAfterCopy": self.remove_after_copy}

    def _name_episodes(self, grabs, titles):
        """Torrent hash -> (series title, episode) for the torrents on the seedbox, from
        the episodes Sonarr grabbed them for. A pack names its season, not one episode."""
        wanted = {h: {g["episodeId"] for g in grabs.get(h, []) if g.get("episodeId")} for h in self.gate.known}
        now = time.time()
        missing = sorted({e for eps in wanted.values() for e in eps
                          if now - self._episodes.get(e, (0, None))[0] > 3600})
        try:
            for i in range(0, len(missing), 50):
                for e in self.sonarr.get("episode", episodeIds=missing[i:i + 50]) or []:
                    self._episodes[e["id"]] = (now, e)
        except SonarrError:
            pass
        out = {}
        for h, eps in wanted.items():
            found = [self._episodes[e][1] for e in eps if e in self._episodes]
            if not found:
                continue
            first = min(found, key=lambda e: (e.get("seasonNumber") or 0, e.get("episodeNumber") or 0))
            series = (titles or {}).get(first.get("seriesId"))
            if len(found) > 1:
                first = {"seasonNumber": first.get("seasonNumber")}
            out[h] = (series, first)
        return out

    def _grabs_by_hash(self):
        when, cached = self._grabs
        if time.time() - when < 60:
            return cached
        try:
            recs = self.sonarr.get("history", eventType=1, pageSize=500, sortKey="date", sortDirection="descending")
            recs = recs.get("records", []) if isinstance(recs, dict) else (recs or [])
        except SonarrError:
            return cached
        out = {}
        for g in recs:
            if g.get("downloadId"):
                out.setdefault(g["downloadId"].lower(), []).append(g)
        self._grabs = (time.time(), out)
        return out

    def blocked(self):
        return [{"hash": d["hash"], "name": d["name"], "reason": d["reason"], "files": json.loads(d["files"])[:12],
                 "at": _iso(d["updated"]), "blocklisted": bool(d["sonarr_marked"]),
                 "telling": not d["sonarr_marked"] and d["attempts"] < 60}
                for d in self.store.rejections(50)]

    def streaming(self):
        """Whether someone is watching, as stream-guard counts it (it freezes Sonarr then): its status file
        when fresh, else its rule over Plex's sessions. Direct-play music is not a stream (the hub, 12-22)."""
        return is_streaming(self.stream_guard_status, self._plex_sessions, self._paused_since, time.time())

    def _plex_sessions(self):
        if not self.plex:
            return {}
        url, token = self.plex
        req = urllib.request.Request(f"{url}/status/sessions",
                                     headers={"Accept": "application/json", "X-Plex-Token": token})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    def health(self, sonarr_error=None):
        if sonarr_error is None:
            sonarr_error = "" if self.sonarr.alive() else "Sonarr is not answering"
        streaming = self.streaming()
        if sonarr_error and streaming:
            sonarr_error = "Sonarr is paused while Plex is streaming; it catches up when the stream ends"
        return {"seedboxLogin": self.qbit.configured, "seedboxBlocked": self.qbit.blocked,
                "seedboxError": self.qbit.last_error or self.gate.last_error, "streaming": streaming,
                "lastPoll": _iso(self.gate.last_poll), "sonarr": not sonarr_error, "sonarrError": sonarr_error,
                "freeBytes": self.gate.free_bytes,
                "quotaBytes": self.space.quota() if self.space else None}

    def need_sonarr(self):
        """Fail fast, and say why, when Sonarr cannot answer -- usually because
        stream-guard has frozen it for a Plex stream. A frozen container accepts the
        connection and never replies, so without this every call waits out a timeout."""
        if not self.sonarr.alive():
            raise SonarrError("Sonarr is paused while Plex is streaming; try again when the stream ends"
                              if self.streaming() else "Sonarr is not answering")

    # -- following ---------------------------------------------------------------
    def search(self, term):
        self.need_sonarr()
        followed = {s["tvdbId"]: s for s in self.sonarr.get("series")}
        out = []
        for s in self.lookup(term)[:12]:
            mine = followed.get(s.get("tvdbId"))
            show = self._show(mine or s)
            show["inSonarr"] = mine is not None
            show["following"] = bool(mine and mine.get("monitored") and mine.get("status") != "ended")
            out.append(show)
        return out

    def library(self):
        """What Files tags its rows with: each category's NAS folders, every show Sonarr
        has at the folder Files sees it in, and where each seedbox torrent's copy stands.
        The shows are the last ones read while Sonarr is frozen for a stream."""
        out = {"automatic": os.environ.get("QB_CATEGORY", "TV"), "categories": [], "free": {},
               "torrents": {}, "shows": [], "sonarr_error": None}
        if self.sorter:
            view = self.sorter.view()
            out["automatic"] = self.sorter.automatic_category()
            out["free"] = view["free"]
            out["categories"] = [{"name": c["name"], **{k: c[k] for k in ("label",) if k in c},
                                  "kind": c["kind"], "folders": c["folders"],
                                  "automated": bool(c.get("automated")),
                                  "remove_after": c.get("remove_after", True),
                                  "check_files": c.get("check_files", True),
                                  "superseed_seconds": c.get("superseed_seconds", 7 * 86400)}
                                 for c in view["categories"]]
            out["torrents"] = {h: {"status": e.get("status"), "why": e.get("why"), "category": e.get("category")}
                               for h, e in view["torrents"].items()}
        when, shows = self._library_shows
        try:
            if time.time() - when > 20 or not shows:
                self.need_sonarr()
                shows = [{"id": s["id"], "tvdbId": s.get("tvdbId"), "title": s.get("title"), "year": s.get("year"),
                          "folder": self.sorter.relay_folder(s.get("path")) if self.sorter else None,
                          # Following = what the Following tab lists: monitored and still airing.
                          "following": bool(s.get("monitored")) and s.get("status") != "ended",
                          "ended": s.get("status") == "ended"}
                         for s in self.sonarr.get("series") or []]
                self._library_shows = (time.time(), shows)
        except SonarrError as e:
            out["sonarr_error"] = str(e)
        out["shows"] = shows
        return out

    def follow(self, tvdb_id, folder=None):
        """Follow a show for its new episodes. `folder` is the NAS folder (as Files sees
        it) that already holds the show, when the follow came from that folder."""
        self.need_sonarr()
        self._library_shows = (0.0, self._library_shows[1])
        here = None
        if folder:
            here = self.sorter.sonarr_folder(folder) if self.sorter else None
            if not here:
                raise ValueError("that folder is not in one of the TV folders Sonarr can see")
        profile = self.profile_id()
        if profile is None:
            raise SonarrError(f"Sonarr has no '{PROFILE_NAME}' quality profile; run setup_sonarr.py")
        existing = next((s for s in self.sonarr.get("series") if s.get("tvdbId") == tvdb_id), None)
        if existing:
            # Following again keeps a level chosen before; anything else gets Magnet's.
            if self.level_of(existing.get("qualityProfileId")) is None:
                existing["qualityProfileId"] = profile
            existing.update(monitored=True, monitorNewItems="all")
            self.sonarr.call("PUT", f"series/{existing['id']}", body=existing)
            self.sonarr.call("POST", "seasonpass", body={"series": [{"id": existing["id"], "monitored": True}],
                                                          "monitoringOptions": {"monitor": "future"}})
            self.store.event("follow", "", f"following {existing['title']} (new episodes only)")
            return self._show(self.sonarr.get(f"series/{existing['id']}"))
        found = self.lookup(f"tvdb:{tvdb_id}")
        if not found:
            raise SonarrError(f"no show with TVDB id {tvdb_id}")
        s = found[0]
        roots = self.sonarr.get("rootfolder")
        path = here
        want = _norm(s["title"]) if not here else None
        for root in roots if want else []:
            for unmapped in root.get("unmappedFolders", []):
                if _norm(unmapped["name"]) == want and (not s.get("year") or str(s["year"]) in unmapped["name"]
                                                        or "(" not in unmapped["name"]):
                    path = unmapped["path"]
        body = dict(s, qualityProfileId=profile, monitored=True, seasonFolder=True, monitorNewItems="all",
                    addOptions={"monitor": "future", "searchForMissingEpisodes": False,
                                "searchForCutoffUnmetEpisodes": False})
        if path:
            body["path"] = path
        else:
            # What is in an automated folder may leave by itself: a show starts there only when the owner puts it there.
            mine = [r for r in roots if not _is_automated_folder(r["path"])] or roots
            body["rootFolderPath"] = max(mine, key=lambda r: r.get("freeSpace", 0))["path"]
        added = self.sonarr.call("POST", "series", body=body)
        self.store.event("follow", "", f"following {added['title']} (new episodes only) in {added['path']}")
        return self._show(added)

    def unfollow(self, series_id):
        self.need_sonarr()
        self._library_shows = (0.0, self._library_shows[1])
        s = self.sonarr.get(f"series/{series_id}")
        s["monitored"] = False
        self.sonarr.call("PUT", f"series/{series_id}", body=s)
        self.store.event("unfollow", "", f"stopped following {s['title']}")
        return self._show(s)

    # -- controls ----------------------------------------------------------------
    def paused(self):
        return bool(self.store.get("paused", False))

    def set_paused(self, paused):
        paused = bool(paused)
        if paused != self.paused():
            self.store.put("paused", paused)
            self.store.event("paused" if paused else "resumed", "",
                             "Automatic paused: nothing new is searched for, started or copied" if paused
                             else "Automatic resumed")
        return {"paused": paused}

    def set_quality(self, series_id, level):
        """Moves a show onto one of Magnet's levels. The profile is made the first time
        a level is chosen, from Magnet's own."""
        if level not in LEVELS:
            raise ValueError(f"unknown quality level {level!r}")
        self.need_sonarr()
        pid = self.level_profile(level)
        s = self.sonarr.get(f"series/{series_id}")
        if s.get("qualityProfileId") != pid:
            s["qualityProfileId"] = pid
            self.sonarr.call("PUT", f"series/{series_id}", body=s)
            self.store.event("quality", "", f"{s['title']}: {LEVEL_TEXT[level]}")
        return self._show(s)

    def level_profile(self, level):
        name = LEVELS[level]
        have = self.profile_ids()
        if name in have:
            return have[name]
        base_id = have.get(PROFILE_NAME) or self.profile_ids(fresh=True).get(PROFILE_NAME)
        if base_id is None:
            raise SonarrError(f"Sonarr has no '{PROFILE_NAME}' quality profile; run setup_sonarr.py")
        prof = self.sonarr.get(f"qualityprofile/{base_id}")
        prof.pop("id", None)
        prof["name"] = name
        if level == "4k":
            # No 720p group, and the 1080p format banned: only 2160p qualifies.
            for item in prof.get("items", []):
                kids = item.get("items") or []
                if kids and all((k.get("quality") or {}).get("resolution", 0) < 1080 for k in kids):
                    item["allowed"] = False
            for f in prof.get("formatItems", []):
                if f.get("name") == PROFILE_NAME + ": 1080p":
                    f["score"] = -100000
        elif level == "dv":
            # Dolby Vision adds 10000; nothing without it comes near 8000.
            prof["minFormatScore"] = 8000
        made = self.sonarr.call("POST", "qualityprofile", body=prof)
        self.profile_ids(fresh=True)
        return made["id"]

    def search_now(self, episode_id):
        if not self.scout:
            raise ValueError("the scout is not running on the NAS")
        if self.paused():
            raise ValueError("Automatic is paused; resume it first")
        self.need_sonarr()
        return self.scout.search_now(int(episode_id))

    def season_match(self, series_id, season, target=None):
        """Every episode of a season the library has, in one format: the format of its
        biggest episodes, or `target`."""
        if not self.match:
            raise ValueError("season matching is not running on the NAS")
        if self.paused():
            raise ValueError("Automatic is paused; resume it first")
        self.need_sonarr()
        return self.match.start(series_id, season, target)

    # -- activity ----------------------------------------------------------------
    def _series_titles(self):
        when, cached = self._titles
        if not cached or time.time() - when > 600:
            cached = {s["id"]: s.get("title") for s in self.sonarr.get("series") or []}
            self._titles = (time.time(), cached)
        return cached

    def _episode_info(self, eids):
        """{episode id: episode record}, from the cache the seedbox rows use."""
        now = time.time()
        missing = sorted({e for e in eids if now - self._episodes.get(e, (0, None))[0] > 3600})
        try:
            for i in range(0, len(missing), 50):
                for e in self.sonarr.get("episode", episodeIds=missing[i:i + 50]) or []:
                    self._episodes[e["id"]] = (now, e)
        except SonarrError:
            pass
        return {e: self._episodes[e][1] for e in eids if e in self._episodes}

    def activity(self, limit=300, since=0):
        """What Automatic did, newest first, each event tied to its show and episode
        where it has one. An episode's second arrival in the library is an upgrade."""
        rows = self.store.events(1000)[::-1]                 # oldest first, for upgrades
        try:
            grabs = self._grabs_by_hash() if self.sonarr.alive() else {}
            titles = self._series_titles() if grabs else {}
        except SonarrError:
            grabs, titles = {}, {}
        eps_of = {}
        for r in rows:
            recs = grabs.get((r["hash"] or "").lower(), [])
            eids = [g["episodeId"] for g in recs if g.get("episodeId")]
            m = SETTLED_EPISODE.match(r["message"] or "")
            if m:
                eids.append(int(m.group(1)))
            eps_of[r["id"]] = (eids, recs)
        info = self._episode_info({e for eids, _ in eps_of.values() for e in eids}) if grabs else {}
        arrived, out = set(), []
        for r in rows:
            eids, recs = eps_of[r["id"]]
            first = info.get(eids[0]) if eids else None
            upgrade = False
            if r["kind"] == "transferred":
                # A copy that replaced the library's file is an upgrade even when the file
                # it replaced came from somewhere else.
                upgrade = any(e in arrived for e in eids) or "in place of" in (r["message"] or "")
                arrived.update(eids)
            message = r["message"] or ""
            name, sep, rest = message.partition(": ")
            out.append({"id": r["id"], "at": _iso(r["at"]), "kind": r["kind"], "hash": r["hash"] or None,
                        "message": message, "detail": rest if sep else message, "subject": name if sep else None,
                        "folder": r["folder"] or None,
                        "seriesId": first.get("seriesId") if first else None,
                        "series": titles.get(first.get("seriesId")) if first else None,
                        "season": first.get("seasonNumber") if first else None,
                        "episode": first.get("episodeNumber") if first and len(set(eids)) == 1 else None,
                        "episodeTitle": first.get("title") if first and len(set(eids)) == 1 else None,
                        "formats": sorted({f["name"].removeprefix(PROFILE_NAME + ": ")
                                           for g in recs for f in (g.get("customFormats") or [])}),
                        "upgrade": upgrade})
        out = [a for a in out if a["id"] > since][::-1][:limit]
        return {"events": out, "latest": rows[-1]["id"] if rows else 0, "attention": self.attention()}

    def attention(self):
        """What needs a person: the NAS cannot download, or a copy has given up."""
        items = []
        if not self.qbit.configured:
            items.append({"key": "seedbox-login", "title": "The NAS needs the seedbox sign-in",
                          "detail": "Nothing downloads until Magnet sends it (Automatic \u2192 Send Sign-In)."})
        elif self.qbit.blocked:
            items.append({"key": "seedbox-blocked", "title": "The seedbox refused the NAS's sign-in",
                          "detail": self.qbit.last_error or "Send the sign-in again from Automatic."})
        try:
            states = self.copy_states() if self.gate.known else {}
        except SonarrError:
            states = {}
        for h, (status, message) in states.items():
            if status == "failed":
                name = (self.gate.known.get(h) or {}).get("name") or h
                items.append({"key": f"copy-{h}", "title": f"Could not copy {name} to the NAS",
                              "detail": message or "Bring it to the NAS by hand from the Seedbox tab."})
        # Then what other parts posted (the poster guard, the .nfo writer), oldest first.
        posted = sorted((self.store.get("attention.posted") or {}).values(), key=lambda p: p.get("at") or 0)
        items += [{"key": p["key"], "title": p.get("title", ""), "detail": p.get("detail", "")} for p in posted]
        return items

    def post_attention(self, body):
        """{key, title, detail} adds or replaces an item; {key, clear: true} removes it."""
        key = str((body or {}).get("key") or "")
        if not key:
            raise ValueError("an attention item needs a key")
        if body.get("clear"):
            attention_clear(self.store, key)
        else:
            if not body.get("title"):
                raise ValueError("an attention item needs a title")
            attention_post(self.store, key, str(body["title"]), str(body.get("detail") or ""))
        return {"ok": True}

    # -- a show ------------------------------------------------------------------
    def show(self, series_id):
        """One show: its episodes season by season, what the library holds of each and
        how good it is, what is on the seedbox, and what Automatic has done for it."""
        self.need_sonarr()
        s = self.sonarr.get(f"series/{series_id}")
        files = {f["id"]: f for f in self.sonarr.get("episodefile", seriesId=series_id) or []}
        seasons, records = {}, {}
        for e in self.sonarr.get("episode", seriesId=series_id) or []:
            records.setdefault(e.get("seasonNumber", 0), []).append(e)
            f = files.get(e.get("episodeFileId")) if e.get("hasFile") else None
            ends = self.scout.window_end([e["id"]]) if self.scout else None
            seasons.setdefault(e.get("seasonNumber", 0), []).append({
                "id": e["id"], "season": e.get("seasonNumber"), "episode": e.get("episodeNumber"),
                "title": e.get("title"), "airDateUtc": e.get("airDateUtc"), "monitored": e.get("monitored", False),
                "hasFile": bool(f),
                "file": {"quality": ((f.get("quality") or {}).get("quality") or {}).get("name"),
                         "formats": sorted(c["name"].removeprefix(PROFILE_NAME + ": ")
                                           for c in f.get("customFormats") or []),
                         "score": f.get("customFormatScore"), "size": f.get("size"),
                         "path": f.get("relativePath")} if f else None,
                "betterUntil": _iso(ends)})
        order = sorted(seasons, key=lambda n: (n == 0, -n))     # newest first, specials last
        # Each season's formats, and which episodes are not in its main one.
        orders = self.match.orders() if self.match else {}
        formats = {n: matching.summarize(records[n], files, orders=orders) for n in order}
        for n in order:
            per = {r["id"]: r for r in formats[n]["episodes"]}
            for e in seasons[n]:
                r = per.get(e["id"]) or {}
                e.update(format=r.get("format"), formatState=r.get("state"), matching=r.get("matching", False))
        torrents = [t for t in self.seedbox(titles={s["id"]: s.get("title")})["torrents"]
                    if t.get("series") == s.get("title")]
        events = [a for a in self.activity(limit=1000)["events"] if a["seriesId"] == series_id][:80]
        return {"show": self._show(s), "profile": next((n for n, i in self.profile_ids().items()
                                                         if i == s.get("qualityProfileId")), None),
                "levels": [{"id": k, "title": LEVEL_TEXT[k]} for k in LEVELS],
                "seasons": [{"season": n, "episodes": sorted(seasons[n], key=lambda e: e["episode"] or 0),
                             "match": {"target": formats[n]["target"],
                                       "groups": [{k: g[k] for k in ("label", "episodes", "size")}
                                                  for g in formats[n]["groups"]]}}
                            for n in order],
                "seedbox": torrents, "activity": events, "paused": self.paused()}

    # -- suggestions -------------------------------------------------------------
    def suggestions(self, picks):
        """Shows to follow: ones picked by hand in Magnet, then ones being watched in Plex."""
        self.need_sonarr()
        series = self.sonarr.get("series")
        following = {s["tvdbId"] for s in series if s.get("monitored") and s.get("status") != "ended"}
        out, seen = [], set()

        def offer(show, why):
            tid = show.get("tvdbId")
            if not tid or tid in following or tid in seen or show.get("status") == "ended":
                return
            seen.add(tid)
            item = self._show(show)
            item["why"] = why
            out.append(item)

        for name in picks[:60]:
            try:
                p = self.sonarr.get("parse", title=name) or {}
            except SonarrError:
                continue
            if p.get("series"):
                offer(p["series"], f"you picked {name} in Magnet")
                continue
            title = (p.get("parsedEpisodeInfo") or {}).get("seriesTitle")
            if title and (p.get("parsedEpisodeInfo") or {}).get("seasonNumber") is not None:
                hits = self.lookup(title)
                if hits:
                    offer(hits[0], f"you picked {name} in Magnet")
        for tvdb, days in self.watching():
            hits = self.lookup(f"tvdb:{tvdb}")
            if hits:
                offer(hits[0], "watched today" if days == 0 else f"watched {days} day{'s' if days != 1 else ''} ago")
        return out

    def watching(self):
        if not self.plex:
            return []
        url, token = self.plex

        def get(path):
            req = urllib.request.Request(f"{url}{path}", headers={"Accept": "application/json", "X-Plex-Token": token})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)["MediaContainer"]
        try:
            sections = [d for d in get("/library/sections").get("Directory", []) if d.get("type") == "show"]
            now = time.time()
            out = []
            for sec in sections:
                for m in get(f"/library/sections/{sec['key']}/all?includeGuids=1").get("Metadata", []):
                    last = m.get("lastViewedAt")
                    if not last or now - last > self.watched_days * 86400:
                        continue
                    for g in m.get("Guid", []):
                        if g["id"].startswith("tvdb://"):
                            out.append((int(g["id"][7:]), int((now - last) // 86400)))
            out.sort(key=lambda x: x[1])
            return out
        except Exception as e:
            self.log(f"plex: {e}")
            return []

    # -- transfers ---------------------------------------------------------------
    def transfer(self, h):
        # By hand and by itself at the same moment must not start two copies.
        with self._transfer_lock:
            return self._transfer(h)

    def _transfer(self, h):
        h = h.lower()
        t = self.gate.known.get(h)
        if not t:
            raise ValueError("that torrent is not on the seedbox under the TV category")
        d = self.store.decision(h) or {}
        if d.get("verdict") != "approved":
            raise ValueError("only approved releases can be brought to the NAS")
        if qbstate.is_checking(t):
            raise ValueError("qBittorrent is still checking it")
        if not qbstate.is_finished(t):
            raise ValueError("still downloading")
        self.need_sonarr()
        if self.store.active_transfer(h):
            raise ValueError("already on its way")
        if self.seasons and {g.get("seriesId") for g in self._grabs_by_hash().get(h, [])} & self.seasons.busy():
            raise ValueError("its show's season folders are being sorted out; try again in a minute")
        # The file list is checked again at the last door, not just the first.
        files = self.qbit.files(h)
        ok, reason, bad = rules.judge((f["name"], f.get("size", 0)) for f in files)
        if not ok:
            self.gate._reject(h, t["name"], reason, bad, d.get("source", ""))
            raise ValueError(f"refused: {reason}")
        content = t.get("content_path") or ""
        src, dst = self.path_map
        if not content.startswith(src):
            raise ValueError(f"cannot map {content!r} to a path Sonarr can see")
        # A copy taken to match its season replaces the library's file even where Sonarr
        # rates that file as good; its own scan would keep it.
        order = self.match.hashes(self._grabs_by_hash()).get(h) if self.match else None
        path = dst + content[len(src):]
        shows = sorted({g.get("seriesId") for g in self._grabs_by_hash().get(h, [])} - {None})
        if self.make_room(shows, sum(int(f.get("size") or 0) for f in files if f.get("priority", 1) != 0)):
            itself = self.auto_copy and self.copy_states().get(h, ("",))[0] == "waiting"
            raise NoRoomYet("the Trash makes room for it; " + ("it is copied after that" if itself else "try again in a few minutes"))
        cmd = self.match.import_copy(path, order) if order else self.sonarr.import_path(path, h)
        tid = self.store.add_transfer(h, t["name"], cmd["id"])
        self.store.event("transfer", h, f"{t['name']}: copying to the NAS")
        return {"id": tid, "commandId": cmd["id"]}

    def check_transfers(self):
        running = self.store.running_transfers()
        orders = self.match.hashes(self._grabs_by_hash()) if self.match and running else {}
        overrides = self.store.get("copy.override", {})
        for tr in running:
            try:
                c = self.sonarr.command(tr["command_id"])
            except SonarrError:
                continue
            ov = overrides.get(tr["hash"])
            if ov and ov.get("command") == tr["command_id"] and c.get("status") in (
                    "completed", "failed", "aborted", "cancelled", "orphaned"):
                try:
                    landed = self._override_landed(ov, tr["created"])
                except SonarrError:
                    continue
                overrides.pop(tr["hash"], None)
                self.store.put("copy.override", overrides)
                if landed:
                    if self.seasons and self.seasons.enabled():
                        for eid, path in landed.items():
                            self.seasons.queue(ov["series"], path, [eid])
                    if self.nfo:
                        self.nfo.sonarr_done(tr["hash"], list(landed.values()))
                    self.store.update_transfer(tr["id"], "done", next(iter(landed.values())))
                    self.store.event("transferred", tr["hash"], f"{tr['name']}: on the NAS -- imported although "
                                                                f"Sonarr scored its file's name lower ({ov['why']})")
                else:
                    why = "Sonarr did not take it even when asked to import it directly"
                    self.store.update_transfer(tr["id"], "failed", why)
                    self.store.event("transfer", tr["hash"], f"{tr['name']}: {why}")
                continue
            if c.get("status") == "completed" and tr["hash"] in orders:
                # A manual import leaves no record against the download: the episode's
                # file, now in the season's format and newer than the copy, is the proof.
                order = orders[tr["hash"]]
                try:
                    f = self.match.arrived(order, tr["created"])
                except SonarrError:
                    continue
                if f:
                    if self.seasons and self.seasons.enabled() and f.get("path"):
                        self.seasons.queue(order["series"], f["path"], [order["episodeId"]])
                    if self.nfo and f.get("path"):
                        self.nfo.sonarr_done(tr["hash"], [f["path"]])
                    self.store.update_transfer(tr["id"], "done", f.get("path") or "imported")
                    self.store.event("transferred", tr["hash"], f"{tr['name']}: on the NAS, in place of the old file")
                else:
                    why = "Sonarr did not put it in place of the library's file"
                    self.store.update_transfer(tr["id"], "failed", why)
                    self.store.event("transfer", tr["hash"], f"{tr['name']}: {why}")
                continue
            if c.get("status") == "completed":
                # "Completed" is the scan finishing, not the file arriving: Sonarr also
                # completes when it decides the file is not wanted. Only an import
                # recorded against this download counts as on the NAS.
                try:
                    imported = self._imported(tr["hash"], tr["created"])
                except SonarrError:
                    continue
                paths = {}
                for r in imported:
                    p = (r.get("data") or {}).get("importedPath")
                    if p and r.get("episodeId"):
                        paths.setdefault((r.get("seriesId"), p), []).append(r["episodeId"])
                # Done only when every episode it was grabbed for arrived (a pack Sonarr
                # partly took is tried again for the rest), or the library already has the
                # rest as good. Anything else is a failure, and is tried again.
                try:
                    status, why, until = self._why_not_imported(tr["hash"], {r.get("episodeId") for r in imported})
                except SonarrError:
                    continue
                if self.seasons and self.seasons.enabled():
                    for (series, p), eps in paths.items():
                        self.seasons.queue(series, p, eps)
                if self.nfo and paths:
                    # Each pass, done or not: a pack Sonarr only partly took still has these
                    # files on the NAS, and the torrent's magnet is only certain while it is here.
                    self.nfo.sonarr_done(tr["hash"], [p for _, p in paths])
                if status == "done":
                    self.store.update_transfer(tr["id"], "done", next(iter(paths), (None, "imported"))[1])
                    self.store.event("transferred", tr["hash"], f"{tr['name']}: on the NAS")
                    continue
                if status == "failed" and not until and not imported:
                    try:
                        started = self._import_anyway(tr)
                    except SonarrError:
                        started = None
                    if isinstance(started, str):
                        why = f"Sonarr refused it: {started}"
                    elif started:
                        self.store.retarget_transfer(tr["id"], started, "importing it although Sonarr scored "
                                                                        "its file's name lower")
                        continue
                if until:
                    wait = self.store.get("copy.wait", {})
                    wait[tr["hash"]] = until
                    self.store.put("copy.wait", {h: t for h, t in wait.items() if t > time.time() - 7 * 86400})
                self.store.update_transfer(tr["id"], status, why)
                self.store.event("kept" if status == "skipped" else "transfer", tr["hash"], f"{tr['name']}: {why}")
            elif c.get("status") in ("failed", "aborted", "cancelled", "orphaned"):
                self.store.update_transfer(tr["id"], "failed",
                                           c.get("message") or c.get("exception") or c["status"])

    def _import_anyway(self, tr):
        """Sonarr's scan imported nothing. Its reasons, from a manual-import look at the
        download: when the only one is the score it gives the FILE -- lower than the
        release it grabbed, as when an uploader's tag on the file name ("-4P") sets off
        a banned format -- the copy is imported anyway, by a manual import, because
        Sonarr's own judgment of the release was that it beats the library's file.
        Returns the new command's id, Sonarr's reason (a string) when it is something
        else, or None."""
        h = tr["hash"]
        t = self.gate.known.get(h) or {}
        content = t.get("content_path") or ""
        src, dst = self.path_map
        if not content.startswith(src):
            return None
        grabs = self._grabs_by_hash().get(h, [])
        eps = {r["episodeId"] for r in grabs if r.get("episodeId")}
        if not eps:
            return None
        grab_score = max((r.get("customFormatScore") or 0) for r in grabs)
        items = self.sonarr.get("manualimport", folder=dst + content[len(src):], filterExistingFiles="false") or []
        files, reasons, sizes, series = [], [], {}, None
        for it in items:
            ids = [e["id"] for e in it.get("episodes") or [] if e.get("id") in eps]
            why = [str(r.get("reason") if isinstance(r, dict) else r) for r in it.get("rejections") or []]
            if not ids or any(w.strip().lower().startswith("sample") for w in why):   # a sample file, not the episode
                continue
            reasons += why
            if not why or not all(SCORE_ONLY.search(w) for w in why):
                continue
            files.append({"path": it["path"], "seriesId": (it.get("series") or {}).get("id"), "episodeIds": ids,
                          "quality": it.get("quality"), "languages": it.get("languages") or [],
                          "releaseGroup": it.get("releaseGroup"), "indexerFlags": it.get("indexerFlags") or 0,
                          "releaseType": it.get("releaseType") or "singleEpisode"})
            sizes.update({str(e): it.get("size") or 0 for e in ids})
            series = (it.get("series") or {}).get("id")
        other = [w for w in reasons if not SCORE_ONLY.search(w)]
        if other:
            return other[0]
        if not files:
            return None
        have = self.sonarr.library_scores([int(e) for e in sizes])
        if any(grab_score < have.get(int(e), float("-inf")) + self.sonarr.min_upgrade() for e in sizes):
            return None                 # the library's copy is as good by Sonarr's own reckoning
        cmd = self.sonarr.call("POST", "command", body={"name": "ManualImport", "importMode": "copy", "files": files})
        overrides = self.store.get("copy.override", {})
        overrides[h] = {"command": cmd["id"], "sizes": sizes, "series": series,
                        "why": "; ".join(dict.fromkeys(w.split(".")[0] for w in reasons))[:160]}
        self.store.put("copy.override", overrides)
        return cmd["id"]

    def _override_landed(self, ov, since):
        """{episode: library path} when every episode's file is now the one imported
        (its size), else None."""
        out = {}
        for eid, size in ov["sizes"].items():
            eps = self.sonarr.get("episode", episodeIds=[int(eid)]) or []
            e = eps[0] if eps else {}
            if not e.get("hasFile") or not e.get("episodeFileId"):
                return None
            f = self.sonarr.get(f"episodefile/{e['episodeFileId']}") or {}
            if not size or f.get("size") != size:
                return None
            out[int(eid)] = f.get("path") or f.get("relativePath")
        return out

    def _imported(self, h, since):
        """Sonarr's import records for this download from after `since` (one for each
        episode it filed), or [] when it imported nothing."""
        recs = self.sonarr.get("history", downloadId=h.upper(), eventType=3, pageSize=50,
                               sortKey="date", sortDirection="descending")
        recs = recs.get("records", []) if isinstance(recs, dict) else (recs or [])
        return [r for r in recs if (_ts(r.get("date")) or 0) >= since - 60]

    def _why_not_imported(self, h, got=()):
        """After a scan, given the episodes it imported (`got`): ("done", ...) when every
        episode the torrent was grabbed for arrived, or the rest already have a library
        file this copy does not beat by the profile's minimum upgrade; ("skipped", why)
        for that when nothing arrived; else ("failed", why). The third value is when to
        try again for a TBA refusal, or None."""
        recs = self._grabs_by_hash().get(h, [])
        grabbed = {r["episodeId"] for r in recs if r.get("episodeId")}
        eps = sorted(grabbed - set(got))
        if got and not eps:
            return "done", "", None
        if not eps:
            return "failed", "Sonarr finished without importing it", None
        score = max((r.get("customFormatScore") or 0) for r in recs)
        need = self.sonarr.min_upgrade()
        episodes = self.sonarr.get("episode", episodeIds=eps) or []
        short = []                      # episodes the library does not already hold as good
        for e in episodes:
            f = (self.sonarr.get(f"episodefile/{e['episodeFileId']}") or {}) \
                if e.get("hasFile") and e.get("episodeFileId") else None
            if f is None or score >= (f.get("customFormatScore") or 0) + need:
                short.append(e)
        kept = len(episodes) == len(eps) and not short
        if kept:
            if got:
                return "done", "", None
            return "skipped", "Sonarr kept the library's copy: this one is not better by enough to replace it", None
        part = f" ({len(got)} of {len(grabbed)} episodes arrived)" if got else ""
        # Sonarr's rule: no title, or "TBA", and aired less than two days ago.
        now = time.time()
        tba = [e for e in short if e.get("title") is not None and e["title"].strip().upper() in ("TBA", "")
               and now - (_ts(e.get("airDateUtc")) or now) < 48 * 3600]
        if tba:
            aired = max((_ts(e.get("airDateUtc")) or time.time()) for e in tba)
            return ("failed", f"{self.TBA} until two days after it airs; Magnet tries again then{part}",
                    max(aired + 48 * 3600 + 15 * 60, time.time() + 15 * 60))
        return "failed", f"Sonarr finished without importing it{part}", None

    def copy_states(self, decisions=None, grabs=None):
        """Torrent hash -> (copy status, message) for each finished, approved torrent:
        waiting (the automatic copy will take it), running, done, skipped (the library's
        copy is as good), failed (the automatic copy has given up), or None (it never
        will take this one: Bring to NAS). The same rule auto_transfer acts on."""
        decisions = decisions if decisions is not None else self.store.decisions()
        grabs = grabs if grabs is not None else self._grabs_by_hash()
        latest, failures = self._transfer_history()
        finished = [h for h, t in self.gate.known.items()
                    if decisions.get(h, {}).get("verdict") == "approved" and qbstate.is_finished(t)]
        given_up = {h for h in finished if failures.get(h, 0) > len(self.AUTO_RETRY_DELAYS)}
        # Only what Sonarr grabbed has an episode to go to.
        cover = {}
        for h in finished:
            if grabs.get(h):
                cover[h] = (max((r.get("customFormatScore") or 0) for r in grabs[h]),
                            {r["episodeId"] for r in grabs[h] if r.get("episodeId")})

        settled = {h for h in cover if latest.get(h) and latest[h]["status"] in ("running", "done", "skipped")}
        # Copies already on the NAS and gone from the seedbox still count as rivals --
        # while the library still has them.
        away = {h: {r["episodeId"] for r in grabs[h] if r.get("episodeId")} for h, d in decisions.items()
                if d["verdict"] == "imported" and grabs.get(h) and h not in cover} if finished else {}
        home = self._home_episodes(set().union(*away.values())) if away else {}
        need = self.sonarr.min_upgrade() if away else 1
        lowered = {}                    # imported rival -> {episode: what the library still holds}
        for h, eps in away.items():
            if eps and eps <= set(home):
                score = max((r.get("customFormatScore") or 0) for r in grabs[h])
                cover[h] = (score, eps)
                # Only as good as the library's file -- where that is worse by a real
                # margin; Sonarr scores a file a little apart from its release.
                lowered[h] = {e: home[e] if home[e] + need <= score else score for e in eps}
                settled.add(h)

        def beaten(h):
            """Every episode in it has a better finished copy, or one as good that is in
            the library or on its way there (between two untouched equals, one goes)."""
            score, eps = cover[h]

            def rival(o, s, e):
                return lowered.get(o, {}).get(e, s)
            return bool(eps) and all(any(o != h and o not in given_up and e in oe
                                         and (rival(o, s, e) > score
                                              or (rival(o, s, e) == score and (o in settled or o < h)))
                                         for o, (s, oe) in cover.items()) for e in eps)
        # A copy taken to match its season is wanted whatever the library holds.
        ordered = self.match.hashes(grabs) if self.match else {}
        out = {}
        for h in finished:
            tr = latest.get(h)
            message = tr["message"] if tr else ""
            if tr and tr["status"] in ("running", "done", "skipped"):
                out[h] = (tr["status"], message)
            elif tr and tr["status"] == "failed" and (h in given_up or not self.auto_copy):
                out[h] = ("failed", message)
            elif self.auto_copy and h in cover and h not in ordered and beaten(h):
                out[h] = ("skipped", "A copy at least as good is in the library or on its way there")
            elif self.auto_copy and h in cover:
                out[h] = ("waiting", message)
            else:
                out[h] = (None, message)
        return out

    def auto_transfer(self):
        """Every finished episode the gate approved goes to its show folder by itself.

        Only torrents Sonarr grabbed, so each has an episode to go to; the best copy
        first; and not one whose episodes all have a better copy finished already --
        the scout removes that one from the seedbox instead."""
        if not self.auto_copy or not self.gate.last_poll or time.time() - self.gate.last_poll > 300:
            return
        if self.paused():
            return
        if not self.sonarr.alive():
            return              # frozen while Plex streams; it catches up afterwards
        grabs = self._grabs_by_hash()
        states = self.copy_states(self.store.decisions(), grabs)
        latest, failures = self._transfer_history()
        wait = self.store.get("copy.wait", {})
        now = time.time()
        # One import per episode at a time: Sonarr deletes the old file before copying
        # the new one, so two at once leave the episode without a file twice over.
        importing = {r.get("episodeId") for h, (status, _) in states.items() if status == "running"
                     for r in grabs.get(h, [])}
        # And one import per show at a time, so each is in its season folder before
        # Sonarr writes the next one into its own.
        shows = {r.get("seriesId") for h, (status, _) in states.items() if status == "running"
                 for r in grabs.get(h, [])} - {None}
        # Nor while an episode of the same show is still being put in its season folder:
        # an import then would act on files about to move.
        placing = self.seasons.busy() if self.seasons else set()
        waiting = [h for h, (status, _) in states.items() if status == "waiting"]
        for h in sorted(waiting, key=lambda h: -max((r.get("customFormatScore") or 0) for r in grabs[h])):
            eps = {r.get("episodeId") for r in grabs[h]}
            series = {r.get("seriesId") for r in grabs[h]} - {None}
            if eps & importing or series & (placing | shows):
                continue
            tries = failures.get(h, 0)
            if tries and now - latest[h]["updated"] < self.AUTO_RETRY_DELAYS[min(tries, len(self.AUTO_RETRY_DELAYS)) - 1]:
                continue
            if wait.get(h, 0) > now:
                continue                # a TBA refusal: not before Sonarr will take it
            t = self.gate.known.get(h) or {}
            importing |= eps
            shows |= series
            try:
                self.transfer(h)
            except NoRoomYet:
                continue                # asked again at the next pass; no try of it has failed
            except ValueError as e:
                self.store.fail_transfer(h, t.get("name", h), str(e))
                self.store.event("transfer", h, f"{t.get('name', h)}: could not copy it to the NAS -- {e}")
            except (SonarrError, UpstreamError, AuthRejected):
                return          # nothing to record: Sonarr or the seedbox is not answering

    def retire_copied(self):
        """A copy on the NAS -- or one Sonarr left out because the library's is as good --
        has nothing more to do on the seedbox: the torrent and its files are removed."""
        if not self.remove_after_copy or not self.gate.last_poll or time.time() - self.gate.last_poll > 300:
            return
        if self.paused():
            return
        decisions = self.store.decisions()
        latest = self._transfer_history()[0]
        for h, t in list(self.gate.known.items()):
            tr = latest.get(h)
            if not tr or tr["status"] not in ("done", "skipped") or decisions.get(h, {}).get("verdict") != "approved":
                continue
            # Only the copy of this very download: one added again since is not finished
            # with, and its old record says nothing about it.
            if not qbstate.is_finished(t) or tr["created"] < (t.get("added_on") or 0):
                continue
            if time.time() - self._not_home.get(h, 0) < 600 or not self._all_home(h):
                continue
            # Every finished torrent superseeds for a while first (the sorter's); it gives
            # way by itself when the seedbox needs the room.
            if self.sorter and self.sorter.superseeding(h):
                continue
            name = t.get("name") or h
            try:
                self.qbit.delete([h])
            except (UpstreamError, AuthRejected, ValueError) as e:
                self.log(f"transfers: could not remove {name} from the seedbox: {e}")
                continue
            self.store.decide(h, "imported", name, "on the NAS; removed from the seedbox" if tr["status"] == "done"
                              else "the library's copy is as good; removed from the seedbox")

    def _home_episodes(self, eids):
        """{episode: score of the library's file} for those of these episodes that have
        one (asked at most once a minute for the same set). Unanswerable counts as every
        one there and unbeatable: nothing is assumed lost."""
        key = frozenset(eids)
        when, cached_key, cached = self._home_cache
        if key == cached_key and time.time() - when < 60:
            return cached
        try:
            have = self.sonarr.library_scores(eids)
        except SonarrError:
            return {e: float("inf") for e in eids}
        self._home_cache = (time.time(), key, have)
        return have

    def _transfer_history(self):
        """Per torrent: its newest transfer row, and how many tries failed (a TBA refusal
        is not one) -- counting only rows from its present stay on the seedbox. One added
        again after an earlier copy starts afresh: that copy's rows say nothing about it."""
        latest, failures = {}, {}
        for tr in self.store.transfers(500):              # newest first
            t = self.gate.known.get(tr["hash"])
            if t and tr["created"] < (t.get("added_on") or 0):
                continue
            latest.setdefault(tr["hash"], tr)
            if tr["status"] == "failed" and not (tr["message"] or "").startswith(self.TBA):
                failures[tr["hash"]] = failures.get(tr["hash"], 0) + 1
        return latest, failures

    def _finished_with(self, h):
        """Automatic has no more use for this download where it is: approved, copied (or
        left out because the library's copy is as good), and every episode it was grabbed
        for is in the library. Removal waits only for its superseeding after this."""
        h = h.lower()
        if self.store.decisions().get(h, {}).get("verdict") != "approved":
            return False
        tr = self._transfer_history()[0].get(h)
        if not tr or tr["status"] not in ("done", "skipped"):
            return False
        if time.time() - self._not_home.get(h, 0) < 600:
            return False
        return self._all_home(h)

    def _all_home(self, h):
        """Every episode the torrent was grabbed for is in the library: imported from it,
        or already there. A pack Sonarr only partly took keeps the rest on the seedbox."""
        eps = {g["episodeId"] for g in self._grabs_by_hash().get(h, []) if g.get("episodeId")}
        try:
            recs = self.sonarr.get("history", downloadId=h.upper(), eventType=3, pageSize=200)
            recs = recs.get("records", []) if isinstance(recs, dict) else (recs or [])
            # Brought over by hand, never grabbed by Sonarr: the episodes it was filed under.
            eps = eps or {r["episodeId"] for r in recs if r.get("episodeId")}
            missing = eps - {r.get("episodeId") for r in recs}
            if missing:
                missing -= {e["id"] for e in self.sonarr.get("episode", episodeIds=sorted(missing)) or []
                            if e.get("hasFile")}
        except SonarrError:
            return False
        if missing or not eps:
            self._not_home[h] = time.time()
            return False
        return True

    def watch_transfers(self, interval=10):
        while True:
            try:
                self.check_transfers()
                if self.match:
                    self.match.tick(self._grabs_by_hash(), self.store.decisions(),
                                    {t["hash"] for t in self.store.running_transfers()})
                self.retire_copied()
                self.auto_transfer()
            except Exception as e:
                # A worker that dies silently leaves every transfer "on its way" forever.
                self.log(f"transfers: {type(e).__name__}: {e}")
            time.sleep(interval)

    # -- seedbox login -----------------------------------------------------------
    def seedbox_login(self, username, password):
        if not username.strip() or not password:
            raise ValueError("both a username and a password are needed")
        now = time.time()
        self._login_attempts = [t for t in self._login_attempts if now - t < 3600]
        if len(self._login_attempts) >= 3:
            raise ValueError("three tries in the last hour; waiting so the seedbox does not ban the NAS")
        self._login_attempts.append(now)
        self.qbit.login(username, password)
        self.qbit.save_credentials(username, password)
        self.store.event("login", "", "seedbox login saved")
        return {"ok": True}


class Server(http.server.ThreadingHTTPServer):
    """An app that quits, or a Mac that falls asleep, leaves its connection in the middle. That is one line in the log."""
    def __init__(self, address, handler, log=print):
        self.log = log
        super().__init__(address, handler)

    def handle_error(self, request, client_address):
        if isinstance(sys.exception(), ConnectionError):
            return self.log("api: an app hung up in the middle")
        return super().handle_error(request, client_address)


def make_handler(api):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "magnet-automatic"

        def log_message(self, fmt, *args):
            """Nothing: http.server's lines repeat the request's words, and they can have a key in them."""

        def send_error(self, code, message=None, explain=None):
            """For what is no request. http.server's own message repeats its words, in the first line and on the page."""
            super().send_error(code)

        def parse_request(self):
            """Whatever is answered, the connection closes until _body() has read the body to its end: what is left of one would be read as
            the next request, and it can have a key in it. A POST or PUT that doesn't say how long it is may have a body too."""
            if not super().parse_request():
                return False
            self._closes = self.close_connection
            if self.headers.get_all("Content-Length", ["0"] if self.command == "GET" else []) != ["0"] or "Transfer-Encoding" in self.headers:
                self.close_connection = True
            return True

        def _key_may_come(self):
            return over_tailnet(self.headers.get("Host"), self.headers.get("X-Forwarded-Proto"))

        def _status(self, now):
            """The page of the owner's AI, also as the answer to a change of it. keys: whether a key can come the way this was asked."""
            return self._json(200, {**now, "keys": self._key_may_come()})

        def _json(self, status, obj):
            body = json.dumps(obj, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _changed(self, obj):
            """The answer, or 304 when the Mac has this very one already: for what is asked often and seldom changes."""
            body = json.dumps(obj, default=str).encode()
            tag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
            same = self.headers.get("If-None-Match") == tag
            self.send_response(304 if same else 200)
            self.send_header("ETag", tag)
            self.send_header("Cache-Control", "private, no-cache")
            if not same:
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not same:
                self.wfile.write(body)

        def _picture(self, key, width):
            """A title's poster. Its key changes with the picture, so the Mac may keep it."""
            try:
                data = api.titles.posters.picture(key, int(width) if width.isdigit() else 320)
            except NoPicture:
                return self._json(502, {"error": "Plex gave no picture"})
            if data is None:
                return self._json(404, {"error": "no such picture"})
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=31536000, immutable")
            self.end_headers()
            self.wfile.write(data)

        def _authed(self):
            auth = self.headers.get("Authorization", "")
            return auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].encode(), api.token.encode())

        def _body(self):
            said = self.headers.get_all("Content-Length", ["0"])
            if len(said) > 1 or not said[0].strip().isdecimal():
                raise ValueError("the request doesn't say how long it is")
            n = int(said[0])
            if n > 1024 * 1024:
                raise ValueError("request too large")
            try:
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            except ValueError:                      # cut off, perhaps: the rest is still to come
                raise ValueError("the request is no JSON") from None    # json's own words can have a piece of it
            if n and "Transfer-Encoding" not in self.headers:
                self.close_connection = self._closes
            return body

        def _route(self, method):
            path, _, query = self.path.partition("?")
            q = dict(urllib.parse.parse_qsl(query))
            if path == "/healthz":
                return self._json(200, {"ok": True, "version": VERSION})
            if not self._authed():
                return self._json(401, {"error": "missing or wrong token"})
            try:
                if method == "GET" and path == "/v1/overview":
                    return self._json(200, api.overview())
                if method == "GET" and path == "/v1/search":
                    return self._json(200, api.search(q.get("term", "")))
                if method == "GET" and path == "/v1/events":
                    return self._json(200, api.store.events(int(q.get("limit", 200))))
                if method == "GET" and path == "/v1/activity":
                    return self._json(200, api.activity(int(q.get("limit", 300)), int(q.get("since", 0))))
                if method == "GET" and path == "/v1/show":
                    return self._json(200, api.show(int(q["id"])))
                body = self._body() if method in ("POST", "PUT") else {}
                if path.startswith("/v1/nfo/"):
                    n = api.nfo_api
                    if n is None:
                        # Off, or the volumes are not mounted: the Mac reads this as an older NAS.
                        return self._json(404, {"error": "no such endpoint"})
                    if path == "/v1/nfo/settings" and method == "GET":
                        return self._json(200, n.settings())
                    if path == "/v1/nfo/settings" and method == "PUT":
                        return self._json(200, n.set_settings(body))
                    if path == "/v1/nfo/rename" and n.renamer and method == "GET":
                        return self._json(200, n.renames())
                    if path == "/v1/nfo/rename" and n.renamer and method == "POST":
                        return self._json(202, n.rename(body))
                    if path == "/v1/nfo/first" and method == "PUT":
                        return self._json(200, n.set_first((body or {}).get("targets")))
                    if path == "/v1/nfo/notes" and method == "POST":
                        return self._json(200, n.notes(body))
                    if path == "/v1/nfo/process" and method == "POST":
                        return self._json(200, n.process(body))
                    if path == "/v1/nfo/known" and method == "POST":
                        return self._json(200, n.known(body))
                    if path == "/v1/nfo/weak" and method == "GET":
                        return self._json(200, n.weak(int(q.get("below") or WEAK_BELOW)))
                    if path == "/v1/nfo/missing" and method == "GET":
                        return self._json(200, n.missing())
                    # Arrivals (NFO_ARRIVALS): off, the two routes answer as if they were not there (404 below).
                    if path == "/v1/nfo/offloaded/last-legs" and method == "GET" and n.arrivals:
                        return self._json(200, n.offloaded_last_legs())
                    if path == "/v1/nfo/bring-back" and method == "POST" and n.arrivals:
                        return self._json(200, n.bring_back(body))
                    if path == "/v1/nfo/links" and method == "GET":
                        return self._json(200, n.links(q.get("target")))
                    if path == "/v1/nfo/links/look" and method == "GET":
                        return self._json(200, n.links_seen(q.get("infohash")))
                    what = path[len("/v1/nfo/links/"):] if path.startswith("/v1/nfo/links/") else ""
                    if what and method == ("PUT" if what in ("choice", "list") else "POST"):
                        try:
                            got = n.links_do(what, body or {})
                        except Doubts as e:         # the owner's to decide: the same call with "anyway": true
                            return self._json(409, {"error": str(e), "doubts": e.doubts})
                        except Refused as e:
                            return self._json(409, {"error": str(e)})
                        if got is not None:
                            return self._json(200, got)
                    try:
                        if path == "/v1/nfo/live/next" and method == "GET":
                            return self._json(200, n.live_next(str(q.get("site") or ""), int(q.get("limit") or 10)))
                        if path == "/v1/nfo/live/result" and method == "POST":
                            return self._json(200, n.live_result(body))
                    except NotBuilt as e:
                        return self._json(404, {"error": str(e)})
                    return self._json(404, {"error": "no such endpoint"})
                if path == "/v1/tags" or path.startswith("/v1/tags/"):
                    if api.tags is None:
                        return self._json(404, {"error": "no such endpoint"})
                    if path == "/v1/tags" and method == "GET":
                        return self._json(200, {"tags": api.tags.listed()})
                    if path == "/v1/tags/end" and method == "POST":
                        return self._json(200, {"ended": api.tags.end(str(body["guid"]), str(body["reason"]))})
                if path == "/v1/decider" or path.startswith("/v1/decider/"):
                    d = api.decider
                    if d is None:
                        return self._json(404, {"error": "no such endpoint"})
                    if path == "/v1/decider" and method == "GET":
                        return self._status(d.status())
                    if path == "/v1/decider/connection" and method == "PUT":
                        return self._status(d.connect(body))
                    if path == "/v1/decider/key" and method == "PUT":
                        if not self._key_may_come():
                            return self._json(409, {"error": "The key can only be sent over Tailscale."})
                        return self._status(d.set_key(body))
                    if path == "/v1/decider/words" and method in ("GET", "PUT"):
                        return self._json(200, d.words() if method == "GET" else d.set_words(body))
                    if path == "/v1/decider/disconnect" and method == "POST":
                        return self._status(d.disconnect())
                    if path == "/v1/decider/test" and method == "POST":
                        return self._json(202, d.start_test())
                    if path == "/v1/decider/rows" and method == "POST":
                        return self._json(202, d.order_now())
                    if path == "/v1/decider/stage" and method == "PUT":
                        return self._status(d.set_stage(body))
                    if path == "/v1/decider/choose" and method == "POST":
                        return self._json(202, d.choose_now())
                    if path == "/v1/decider/room" and method == "POST":
                        return self._json(202, d.make_room(body))
                    if path == "/v1/decider/keep" and d.keeping and method in ("GET", "POST"):
                        return self._json(200, d.keeping.view() if method == "GET" else d.keeping.act(body))
                    if path == "/v1/decider/goals" and d.goals:
                        if method == "PUT":
                            if not isinstance(body, dict):
                                raise ValueError("a goal has a path and a percentage")
                            d.goals.set(body.get("path"), body.get("goal"))
                        if method in ("GET", "PUT"):
                            return self._json(200, d.goals.listed())
                    if path == "/v1/decider/week" and d.week:
                        return self._json(200, d.week.view() if method == "GET" else d.week.act(body))
                    if path == "/v1/decider/message" and d.writing:
                        return self._json(200, d.writing.view() if method == "GET" else d.writing.allow(body) if method == "PUT" else d.writing.act(body))
                    if path == "/v1/decider/runs" and method == "GET":
                        return self._json(200, d.runs(q.get("job"), float(q.get("since") or 0), int(q.get("limit") or 50)))
                    if path.startswith("/v1/decider/runs/") and method == "GET":
                        run = api.store.decider_run(int(path.rsplit("/", 1)[1]))
                        return self._json(200, run) if run else self._json(404, {"error": "no such run"})
                    return self._json(404, {"error": "no such endpoint"})
                if method == "POST" and path == "/v1/attention":
                    return self._json(200, api.post_attention(body))
                if method == "GET" and path == "/v1/titles" and api.titles:
                    return self._changed(api.titles.listed())
                if method == "GET" and path == "/v1/title" and api.titles:
                    page = api.titles.page(q.get("id", ""))
                    return self._changed(page) if page else self._json(404, {"error": "the NAS has no such title"})
                if method == "GET" and path.startswith("/v1/poster/") and api.titles and api.titles.posters:
                    return self._picture(path[len("/v1/poster/"):], q.get("w", ""))
                if method == "GET" and path == "/v1/room" and api.titles:
                    return self._changed(api.titles.room())
                if method == "GET" and path == "/v1/library":
                    return self._json(200, api.library())
                if method == "POST" and path == "/v1/follow":
                    return self._json(200, api.follow(int(body["tvdbId"]), body.get("folder") or None))
                if method == "POST" and path == "/v1/unfollow":
                    return self._json(200, api.unfollow(int(body["id"])))
                if method == "POST" and path == "/v1/suggestions":
                    return self._json(200, api.suggestions([str(t) for t in body.get("picks", [])]))
                if method == "POST" and path == "/v1/transfer":
                    return self._json(200, api.transfer(str(body["hash"])))
                if method == "POST" and path == "/v1/pause":
                    return self._json(200, api.set_paused(bool(body["paused"])))
                if method == "POST" and path == "/v1/search-now":
                    return self._json(200, api.search_now(int(body["episodeId"])))
                if method == "POST" and path == "/v1/copy-when-done":
                    if not api.sorter:
                        return self._json(404, {"error": "waiting copies need the Files relay on the NAS"})
                    return self._json(200, api.sorter.copy_when_done(str(body["src"]), str(body["dest_dir"]),
                                                                    body.get("dest_name") or None,
                                                                    body.get("on_conflict") or None))
                if method == "POST" and path == "/v1/replace-candidates":
                    if not api.sorter:
                        return self._json(404, {"error": "replacing needs the Files relay on the NAS"})
                    return self._json(200, api.sorter.replace_candidates(str(body.get("hash") or ""),
                                                                        str(body.get("category") or "")))
                if path == "/v1/replace-when-done":
                    if not api.sorter:
                        return self._json(404, {"error": "replacing needs the Files relay on the NAS"})
                    if method == "POST":
                        return self._json(200, api.sorter.replace_when_done(str(body.get("hash") or ""),
                                                                           body.get("target") or None,
                                                                           str(body.get("mode") or "replace")))
                    return self._json(200, api.sorter.replacements())
                if path == "/v1/categories":
                    if not api.sorter:
                        return self._json(404, {"error": "categories need the Files relay on the NAS"})
                    if method == "POST":
                        return self._json(200, api.sorter.change(body))
                    return self._json(200, api.sorter.view())
                if path == "/v1/seedbox-space":
                    if not api.space:
                        return self._json(404, {"error": "the seedbox's room is not measured here"})
                    if method == "POST":
                        return self._json(200, api.space.set_quota(body.get("quota_bytes")))
                    return self._json(200, api.space.view())
                if method == "GET" and path == "/v1/superseeding":
                    return self._json(200, {"hashes": api.sorter.superseeding_now() if api.sorter else []})
                if path == "/v1/review":
                    if not api.sorter:
                        return self._json(404, {"error": "review needs the Files relay on the NAS"})
                    if method == "POST":
                        return self._json(200, api.sorter.review(str(body.get("hash") or ""), str(body.get("action") or "")))
                    return self._json(200, api.sorter.review_items())
                if path == "/v1/unmatched":
                    if not api.sorter:
                        return self._json(404, {"error": "categories need the Files relay on the NAS"})
                    if method == "POST":
                        return self._json(200, api.sorter.unmatched_action(
                            str(body.get("hash") or ""), str(body.get("action") or ""),
                            name=body.get("name"), category=body.get("category")))
                    return self._json(200, api.sorter.unmatched_items())
                if path == "/v1/organize" or path.startswith("/v1/organize/"):
                    return self._json(*(api.organize.answer(method, path, q, body) if api.organize
                                        else (404, {"error": "no such endpoint"})))
                if path == "/v1/trash":
                    return self._json(*(api.trash.answer(method, body) if api.trash else (404, {"error": "no such endpoint"})))
                if path == "/v1/departed" and method == "GET" and api.trash:
                    return self._json(200, api.trash.departed())
                if path == "/v1/library/move" or path.startswith("/v1/library/move/"):
                    if not api.library_move:
                        return self._json(404, {"error": "no such endpoint"})
                    if method == "POST" and path == "/v1/library/move":
                        return self._json(202, api.library_move.enqueue(
                            str(body["path"]), str(body.get("by") or ""), to=str(body.get("to") or "library"),
                            name=str(body["name"]) if "name" in body else None))
                    jid = path.rpartition("/")[2]
                    got = api.library_move.view(jid) if method == "GET" and jid.isdigit() else None
                    return self._json(200, got) if got else self._json(404, {"error": "no such move"})
                if path == "/v1/moves":
                    if not api.mover:
                        return self._json(404, {"error": "moving between volumes needs the NAS's volumes "
                                                         "mounted for Automatic (deploy.sh does it)"})
                    if method == "POST":
                        if body.get("action"):
                            return self._json(200, api.mover.act(int(body["id"]), str(body["action"])))
                        return self._json(200, api.mover.enqueue(str(body["src"]), str(body["dest_dir"]),
                                                                 body.get("dest_name") or None,
                                                                 overwrite=bool(body.get("overwrite")),
                                                                 keep=bool(body.get("keep"))))
                    return self._json(200, api.mover.view())
                if path.startswith("/v1/torrents"):
                    if not api.torrents:
                        return self._json(404, {"error": "torrents need the seedbox login on the NAS"})
                    t = api.torrents
                    if method == "GET" and path == "/v1/torrents":
                        return self._json(200, t.list(q.get("category"), q.get("state"), q.get("search"),
                                                      int(q.get("limit") or 100)))
                    if method == "GET" and path == "/v1/torrents/files":
                        return self._json(200, {"files": t.files(str(q["hash"]))})
                    if method == "POST" and path == "/v1/torrents/add":
                        return self._json(200, t.add(body.get("urls"), body.get("category"), bool(body.get("paused")),
                                                     bool(body.get("metadata_only"))))
                    if method == "POST" and path == "/v1/torrents/file-priority":
                        return self._json(200, t.file_priority(str(body["hash"]), body.get("files") or [],
                                                               int(body.get("priority", 1))))
                    if method == "POST" and path == "/v1/torrents/action":
                        return self._json(200, t.act(body.get("hashes"), str(body.get("action")), body.get("category")))
                    if method == "POST" and path == "/v1/torrents/search":
                        return self._json(200, t.search(str(body.get("query") or ""), body.get("source") or "plugins",
                                                        int(body.get("wait") or 60), int(body.get("limit") or 50)))
                    if method == "POST" and path == "/v1/torrents/grab":
                        return self._json(200, t.grab(str(body.get("id")), body.get("category"),
                                                      bool(body.get("paused"))))
                    return self._json(404, {"error": "no such endpoint"})
                if method == "POST" and path == "/v1/place":
                    if not api.sorter:
                        return self._json(404, {"error": "placing episodes needs the Files relay on the NAS"})
                    return self._json(200, api.sorter.place(body))
                if method == "POST" and path == "/v1/season-match":
                    return self._json(200, api.season_match(int(body["seriesId"]), int(body["season"]),
                                                            body.get("target") or None))
                if method == "POST" and path == "/v1/show-quality":
                    return self._json(200, api.set_quality(int(body["id"]), str(body["level"])))
                if path == "/v1/sources":
                    if not api.sources:
                        return self._json(404, {"error": "Prowlarr is not configured on the NAS side"})
                    if method == "POST":
                        return self._json(200, api.sources.want(body.get("sites", [])))
                    return self._json(200, api.sources.status())
                if method == "POST" and path == "/v1/seedbox-login":
                    return self._json(200, api.seedbox_login(str(body["username"]), str(body["password"])))
                return self._json(404, {"error": "no such endpoint"})
            except (ValueError, KeyError) as e:
                return self._json(400, {"error": str(e)})
            except Conflict as e:
                return self._json(409, {"error": str(e)})
            except AuthRejected as e:
                return self._json(403, {"error": str(e)})
            except (SonarrError, UpstreamError) as e:
                return self._json(502, {"error": str(e)})
            except Exception as e:
                api.log("api: " + traceback.format_exc().strip().splitlines()[-1])
                return self._json(500, {"error": f"{type(e).__name__}: {e}"})

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def do_PUT(self):
            self._route("PUT")

    return Handler
