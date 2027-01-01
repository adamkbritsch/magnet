"""The seedbox's torrents, for Magnet's MCP server and anything else holding the API token.

qBittorrent is reached with this service's own seedbox login, and Prowlarr with its own
key, so a caller never needs either. Search results are kept here under short ids and
grabbed by id: a Prowlarr result's download link carries Prowlarr's key, and it never
leaves the NAS.
"""
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .bencode import BencodeError, torrent_info
from .qbit import UpstreamError

ACTIONS = ("start", "stop", "recheck", "reannounce", "top_priority", "set_category",
           "delete", "delete_with_files")
FIELDS = ("hash", "name", "state", "progress", "size", "category", "content_path", "save_path",
          "added_on", "completion_on", "num_seeds", "num_leechs", "dlspeed", "upspeed", "eta", "ratio",
          "amount_left")

# The first magnet link inside a result's page, which ends at a quote, an angle bracket,
# a backslash or a space.
_MAGNET_IN_PAGE = re.compile(rb"magnet:\?xt=[^\"'<>\\\s]+")


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    """Prowlarr answers some downloads with a redirect to a magnet link, which urllib
    cannot follow; keep the Location instead."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if newurl.lower().startswith("magnet:"):
            raise _Magnet(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Magnet(Exception):
    def __init__(self, url):
        super().__init__(url)
        self.url = url


class Torrents:
    def __init__(self, qbit, prowlarr=None, log=print, clock=time.time):
        self.qbit = qbit
        self.prowlarr = prowlarr      # sources.Prowlarr, or None
        self.log = log
        self.now = clock
        self._found = {}              # id -> (when, result with its links)
        self._lock = threading.Lock()

    # -- what is there ---------------------------------------------------------------
    def list(self, category=None, state=None, search=None, limit=100):
        params = {}
        if category is not None:
            params["category"] = category
        if state:
            params["filter"] = state
        rows = self.qbit.get_json("/api/v2/torrents/info", params) or []
        if search:
            words = search.lower().split()
            rows = [r for r in rows if all(w in (r.get("name") or "").lower() for w in words)]
        rows.sort(key=lambda r: r.get("added_on") or 0, reverse=True)
        return {"total": len(rows), "torrents": [{k: r.get(k) for k in FIELDS} for r in rows[:max(1, int(limit))]]}

    def files(self, h):
        return [{"index": f.get("index", i), "name": f.get("name"), "size": f.get("size"),
                 "progress": f.get("progress"), "priority": f.get("priority")}
                for i, f in enumerate(self.qbit.files(h))]

    def file_priority(self, h, indexes, priority):
        """Which of a torrent's files download: 0 skips a file, 1 normal, 6 high, 7 maximum."""
        if priority not in (0, 1, 6, 7):
            raise ValueError("priority must be 0 (skip), 1 (normal), 6 (high) or 7 (maximum)")
        indexes = [int(i) for i in (indexes if isinstance(indexes, list) else [indexes])]
        if not indexes:
            raise ValueError("give at least one file index (from the torrent's files)")
        self.qbit.post("/api/v2/torrents/filePrio", {"hash": h, "id": "|".join(map(str, indexes)),
                                                    "priority": str(priority)})
        return {"hash": h, "files": indexes, "priority": priority}

    # -- changing them ---------------------------------------------------------------
    def add(self, urls, category=None, paused=False, metadata_only=False):
        """Add magnet links or .torrent URLs (the seedbox fetches them). `metadata_only`
        stops once the file list is known, so files can be chosen before any download."""
        urls = [u.strip() for u in (urls if isinstance(urls, list) else [urls]) if u and u.strip()]
        if not urls:
            raise ValueError("give at least one magnet link or .torrent URL")
        for u in urls:
            if not (u.lower().startswith("magnet:") or u.lower().startswith(("http://", "https://"))):
                raise ValueError(f"not a magnet link or http(s) URL: {u[:60]}")
        fields = {"urls": "\n".join(urls)}
        self._common(fields, category, paused)
        if metadata_only and not paused:
            fields["stopCondition"] = "MetadataReceived"
        self.qbit.post("/api/v2/torrents/add", fields)
        return {"added": len(urls), "category": category or ""}

    def _common(self, fields, category, paused):
        if category:
            if category not in (self.qbit.get_json("/api/v2/torrents/categories") or {}):
                self.qbit.post("/api/v2/torrents/createCategory", {"category": category, "savePath": ""})
            fields["category"] = category
            # The category is a place: automatic management keeps it in that folder.
            fields["autoTMM"] = "true"
        if paused:
            fields["paused"] = "true"
            fields["stopped"] = "true"

    def act(self, hashes, action, category=None):
        hashes = [h for h in (hashes if isinstance(hashes, list) else [hashes]) if h]
        if not hashes:
            raise ValueError("give at least one torrent hash")
        if action not in ACTIONS:
            raise ValueError(f"action must be one of {', '.join(ACTIONS)}")
        joined = "|".join(hashes)
        if action == "start":
            self.qbit.start(hashes)
        elif action == "stop":
            self.qbit.stop(hashes)
        elif action == "recheck":
            self.qbit.post("/api/v2/torrents/recheck", {"hashes": joined})
        elif action == "reannounce":
            self.qbit.post("/api/v2/torrents/reannounce", {"hashes": joined})
        elif action == "top_priority":
            self.qbit.post("/api/v2/torrents/topPrio", {"hashes": joined})
        elif action == "set_category":
            if category is None:
                raise ValueError("set_category needs a category ('' for none)")
            if category and category not in (self.qbit.get_json("/api/v2/torrents/categories") or {}):
                self.qbit.post("/api/v2/torrents/createCategory", {"category": category, "savePath": ""})
            self.qbit.post("/api/v2/torrents/setCategory", {"hashes": joined, "category": category})
            if category:
                self.qbit.post("/api/v2/torrents/setAutoManagement", {"hashes": joined, "enable": "true"})
        else:
            self.qbit.post("/api/v2/torrents/delete",
                           {"hashes": joined, "deleteFiles": "true" if action == "delete_with_files" else "false"})
        return {"done": action, "hashes": hashes}

    # -- finding new ones --------------------------------------------------------------
    def search(self, query, source="plugins", wait=60, limit=50):
        """Results best-seeded first, each with an `id` for `grab`. `plugins` searches
        with qBittorrent's search plugins on the seedbox; `prowlarr` with the NAS's
        indexers (slower, and the one Sonarr uses)."""
        query = (query or "").strip()
        if not query:
            raise ValueError("give something to search for")
        wait = max(5, min(int(wait or 60), 240))
        found = self._prowlarr(query, wait) if source == "prowlarr" else self._plugins(query, wait)
        found.sort(key=lambda r: r.get("seeders") or 0, reverse=True)
        out = []
        with self._lock:
            cutoff = self.now() - 6 * 3600
            self._found = {k: v for k, v in self._found.items() if v[0] > cutoff}
            for r in found[:max(1, int(limit))]:
                rid = uuid.uuid4().hex[:10]
                self._found[rid] = (self.now(), r)
                out.append({"id": rid, **{k: v for k, v in r.items() if not k.startswith("_")}})
        return {"query": query, "source": source, "results": out}

    def find(self, query, wait=45):
        """Raw results with their links, for the NAS's own use (a replacement for a held
        torrent): [{title, seeders, url}]. Never handed to a caller."""
        return [{"title": r["title"], "seeders": r.get("seeders") or 0, "url": r.get("_url")}
                for r in self._plugins(query, wait)]

    def _plugins(self, query, wait):
        sid = json.loads(self.qbit.post("/api/v2/search/start",
                                        {"pattern": query, "plugins": "enabled", "category": "all"}))["id"]
        try:
            end = self.now() + wait
            while self.now() < end:
                st = self.qbit.get_json("/api/v2/search/status", {"id": sid}) or []
                if st and st[0].get("status") == "Stopped":
                    break
                time.sleep(2)
            res = self.qbit.get_json("/api/v2/search/results", {"id": sid, "limit": 500}) or {}
        finally:
            try:
                self.qbit.post("/api/v2/search/delete", {"id": sid})
            except UpstreamError:
                pass
        return [{"title": r.get("fileName"), "seeders": r.get("nbSeeders"), "leechers": r.get("nbLeechers"),
                 "size": r.get("fileSize"), "site": r.get("siteUrl"), "page": r.get("descrLink"),
                 "_url": r.get("fileUrl")} for r in res.get("results", [])
                if r.get("fileUrl") and not self._plugin_error(r)]

    @staticmethod
    def _plugin_error(r):
        """A plugin reporting its own failure as a result row (rutracker's "[...][Error]: ...",
        Jackett's "malformed configuration file") rather than a torrent."""
        name = r.get("fileName") or ""
        return "][Error]" in name or name.startswith("Jackett:") or (r.get("fileSize") or 0) < 0

    def _prowlarr(self, query, wait):
        if not self.prowlarr:
            raise ValueError("Prowlarr is not configured on the NAS")
        rows = self.prowlarr.call("GET", "search", timeout=wait, query=query, type="search") or []
        return [{"title": r.get("title"), "seeders": r.get("seeders"), "leechers": r.get("leechers"),
                 "size": r.get("size"), "site": r.get("indexer"), "page": r.get("infoUrl"),
                 "_magnet": r.get("magnetUrl"), "_download": r.get("downloadUrl")}
                for r in rows if r.get("protocol", "torrent") == "torrent"
                and (r.get("magnetUrl") or r.get("downloadUrl"))]

    def grab(self, rid, category=None, paused=False):
        """Send a search result to the seedbox."""
        with self._lock:
            hit = self._found.get(rid)
        if not hit:
            raise ValueError(f"no search result {rid}; search again (results are kept 6 hours)")
        r = hit[1]
        url = r.get("_url") or r.get("_magnet")
        if url:
            if url.lower().startswith(("http://", "https://")) and not url.lower().endswith(".torrent"):
                # Some plugins hand back the result's page rather than its torrent, and
                # qBittorrent drops a page without a word; resolve it here first.
                data = self._resolve(url)
                if isinstance(data, bytes):
                    fields = {}
                    self._common(fields, category, paused)
                    self.qbit.add_file(data, "release.torrent", fields)
                    return {"sent": r.get("title"), "category": category or ""}
                url = data
            self.add([url], category, paused)
            return {"sent": r.get("title"), "category": category or ""}
        data = self._fetch(r["_download"])
        if isinstance(data, str):
            self.add([data], category, paused)
        else:
            fields = {}
            self._common(fields, category, paused)
            self.qbit.add_file(data, "release.torrent", fields)
        return {"sent": r.get("title"), "category": category or ""}

    def _resolve(self, url):
        """A plugin link that is neither a magnet nor a .torrent file, fetched here because
        qBittorrent cannot parse it and would drop the grab without a word. Torrent bytes
        come back as they are; a page stands by its first magnet link."""
        opener = urllib.request.build_opener(_KeepRedirect())
        try:
            with opener.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                             timeout=60) as resp:
                data = resp.read()
        except _Magnet as m:
            return m.url
        except urllib.error.HTTPError as e:
            raise UpstreamError(f"that result's link answered {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise UpstreamError(f"cannot reach that result's link: {getattr(e, 'reason', e)}") from None
        try:
            torrent_info(data)
        except BencodeError:
            m = _MAGNET_IN_PAGE.search(data)
            if not m:
                raise UpstreamError("that result's link carried neither a torrent nor a magnet link") from None
            return html.unescape(m.group(0).decode("utf-8", "replace"))
        return data

    def _fetch(self, url):
        """A Prowlarr download: the .torrent's bytes, or the magnet link it redirects to."""
        opener = urllib.request.build_opener(_KeepRedirect())
        try:
            with opener.open(url, timeout=60) as resp:
                return resp.read()
        except _Magnet as m:
            return m.url
        except urllib.error.HTTPError as e:
            raise UpstreamError(f"Prowlarr could not fetch that release ({e.code})") from None
        except (urllib.error.URLError, OSError) as e:
            raise UpstreamError(f"Prowlarr unreachable: {getattr(e, 'reason', e)}") from None
