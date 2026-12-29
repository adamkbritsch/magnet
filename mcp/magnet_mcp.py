"""Magnet's tools as an MCP server (stdio).

Everything Magnet does outside its browser, for an AI client:

  torrents   the seedbox's qBittorrent: list, files, add, start/stop/delete, category,
             search (qBittorrent's search plugins or the NAS's Prowlarr) and grab
  files      the Files relay: browse and search the seedbox and NAS, stat, make
             folders, rename, move, delete, copy (a transfer job), and download to or
             upload from this Mac
  transfers  the relay's job queue: list, start, retry, cancel, dismiss, log, verify
  automatic  the NAS service: shows (Sonarr), follow, episode search, season match,
             quality, activity, suggestions, pause, categories, TV placement, library

It reads the same settings Magnet does, so there is nothing to configure:

  Files relay   ~/Library/Application Support/Shuttle/relay.json and token
  Automatic     the `automatic.server` default of Magnet's bundle id (from MAGNET_BUNDLE_ID,
                or local.env beside this folder) and
                ~/Library/Application Support/Magnet/automatic-token

MAGNET_RELAY_URL, MAGNET_RELAY_TOKEN, MAGNET_AUTOMATIC_URL and MAGNET_AUTOMATIC_TOKEN
override them. Tokens are read when a tool runs and never returned.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

HOME = Path.home()
SUPPORT = HOME / "Library" / "Application Support"
REPO = Path(__file__).resolve().parent.parent

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)
DESTROY = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)

mcp = MCPServer(
    "magnet",
    instructions=(
        "Magnet: the seedbox (qBittorrent), the NAS (Files relay paths under /queue/<Volume>/...), "
        "the seedbox's files (/seedbox/downloads/...), and Automatic (Sonarr on the NAS). "
        "Paths are the relay's: /queue/<Volume>/... for the NAS, /seedbox/downloads/... for the seedbox. "
        "A torrent's category is a folder on the seedbox (/seedbox/downloads/<Category>); TV and Movies "
        "torrents are copied to the NAS by the NAS sorter when they finish, which skips a copy whose name "
        "is already there. Search with magnet_torrents_search, then send a result with magnet_torrents_grab. "
        "Deletes on the NAS and seedbox are permanent."
    ),
)


# -- settings -------------------------------------------------------------------------
class MagnetError(ToolError):
    """An expected failure: its message reaches the caller, saying what to do."""


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError as e:
        raise MagnetError(f"cannot read {path} ({e.strerror}); is Magnet set up on this Mac?") from None


def _bundle_id() -> str:
    if os.environ.get("MAGNET_BUNDLE_ID"):
        return os.environ["MAGNET_BUNDLE_ID"]
    try:
        m = re.search(r'MAGNET_BUNDLE_ID:=([^}"]+)', (REPO / "local.env").read_text())
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    raise MagnetError("set MAGNET_BUNDLE_ID (Magnet's bundle id) so the NAS service's address can be found")


def relay() -> tuple[str, str]:
    base = os.environ.get("MAGNET_RELAY_URL")
    if not base:
        try:
            base = json.loads(_read(SUPPORT / "Shuttle" / "relay.json"))["base_url"]
        except (ValueError, KeyError):
            raise MagnetError("relay.json has no base_url; open Files in Magnet once") from None
    token = os.environ.get("MAGNET_RELAY_TOKEN") or _read(SUPPORT / "Shuttle" / "token")
    return base.rstrip("/"), token


def automatic() -> tuple[str, str]:
    base = os.environ.get("MAGNET_AUTOMATIC_URL")
    if not base:
        r = subprocess.run(["defaults", "read", _bundle_id(), "automatic.server"],
                           capture_output=True, text=True, timeout=10)
        base = r.stdout.strip()
        if not base:
            raise MagnetError("Magnet has no NAS service address (Settings -> Automatic)")
    token = os.environ.get("MAGNET_AUTOMATIC_TOKEN") or _read(SUPPORT / "Magnet" / "automatic-token")
    return base.rstrip("/"), token


# -- HTTP -----------------------------------------------------------------------------
def _call(service: str, method: str, path: str, params: dict | None = None, body: Any = None,
          timeout: float = 60) -> Any:
    base, token = relay() if service == "relay" else automatic()
    url = f"{base}/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    name = "the Files relay" if service == "relay" else "the NAS service"
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read()[:500].decode("utf-8", "replace") if e.fp else ""
        try:
            detail = json.loads(detail).get("error") or detail
        except (ValueError, AttributeError):
            pass
        if e.code == 401:
            raise MagnetError(f"{name} refused the token; check Magnet's settings") from None
        raise MagnetError(f"{name}: {detail or e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise MagnetError(f"cannot reach {name} ({getattr(e, 'reason', e)}); is Tailscale up?") from None
    if not raw:
        return {"ok": True}
    try:
        return json.loads(raw)
    except ValueError:
        return {"text": raw.decode("utf-8", "replace")[:2000]}


async def call(service: str, method: str, path: str, params: dict | None = None, body: Any = None,
               timeout: float = 60) -> Any:
    return await asyncio.to_thread(_call, service, method, path, params, body, timeout)


Path_ = Annotated[str, Field(description="Relay path: /queue/<Volume>/... (NAS) or /seedbox/downloads/... (seedbox)")]
Hashes = Annotated[list[str], Field(description="Torrent info hashes", min_length=1)]


# -- what a category is called -----------------------------------------------------------
async def _labels() -> dict[str, str]:
    """{category: what Magnet calls it}, for those with a label; {} when the NAS doesn't say."""
    try:
        got = await call("automatic", "GET", "v1/categories")
    except ToolError:
        return {}
    return {c["name"]: c["label"] for c in got.get("categories", []) if c.get("label")}


async def _category(name: str | None) -> str | None:
    """A category's own name, for one given by what Magnet calls it: under the label, qBittorrent
    would make a new category."""
    if not name:
        return name
    labels = await _labels()
    said = " ".join(name.lower().split())
    return name if name in labels else next(
        (own for own, label in labels.items() if " ".join(label.lower().split()) == said), name)


async def _named(rows: list[dict]) -> None:
    """Adds category_label to each row whose category is called something else."""
    labels = await _labels() if any(r.get("category") for r in rows) else {}
    for r in rows:
        if r.get("category") in labels:
            r["category_label"] = labels[r["category"]]


# -- torrents (the seedbox's qBittorrent, through the NAS service) ----------------------
@mcp.tool(annotations=READ)
async def magnet_torrents_list(
    category: Annotated[str | None, Field(description="Only this category ('' for none)")] = None,
    state: Annotated[Literal["all", "downloading", "seeding", "completed", "stopped", "active", "inactive",
                             "stalled", "errored"] | None, Field(description="qBittorrent's state filter")] = None,
    search: Annotated[str | None, Field(description="Words that must all be in the name")] = None,
    limit: Annotated[int, Field(ge=1, le=1000)] = 100,
) -> dict:
    """The seedbox's torrents, newest first: hash, name, state, progress (0-1), size, category
    (and category_label, what Magnet calls it), content_path (qBittorrent's), seeds, speeds, eta."""
    got = await call("automatic", "GET", "v1/torrents",
                     {"category": await _category(category), "state": state, "search": search, "limit": limit})
    await _named(got.get("torrents", []))
    return got


@mcp.tool(annotations=READ)
async def magnet_torrent_files(hash: Annotated[str, Field(description="Torrent info hash")]) -> dict:
    """The files inside one torrent: index, name, size, progress and priority (0 = skipped)."""
    return await call("automatic", "GET", "v1/torrents/files", {"hash": hash})


@mcp.tool(annotations=WRITE)
async def magnet_torrent_file_priority(
    hash: Annotated[str, Field(description="Torrent info hash")],
    files: Annotated[list[int], Field(description="File indexes from magnet_torrent_files", min_length=1)],
    priority: Annotated[Literal[0, 1, 6, 7], Field(description="0 skip, 1 normal, 6 high, 7 maximum")],
) -> dict:
    """Choose which of a torrent's files download, e.g. one episode from a season pack
    (skip the rest with 0). Skipped files are never copied to the NAS."""
    return await call("automatic", "POST", "v1/torrents/file-priority",
                      body={"hash": hash, "files": files, "priority": priority})


@mcp.tool(annotations=WRITE)
async def magnet_torrents_add(
    urls: Annotated[list[str], Field(description="Magnet links or .torrent URLs", min_length=1)],
    category: Annotated[str | None, Field(description="Category, e.g. TV, Movies, Audiobooks. TV and Movies "
                                                      "are copied to the NAS when finished")] = None,
    paused: bool = False,
    metadata_only: Annotated[bool, Field(description="Stop once the file list is known, to choose files "
                                                     "with magnet_torrent_file_priority before downloading")] = False,
) -> dict:
    """Add torrents to the seedbox. A category puts the torrent in that category's folder."""
    return await call("automatic", "POST", "v1/torrents/add", body={"urls": urls, "category": await _category(category),
                                                                   "paused": paused,
                                                                   "metadata_only": metadata_only})


@mcp.tool(annotations=DESTROY)
async def magnet_torrents_action(
    hashes: Hashes,
    action: Literal["start", "stop", "recheck", "reannounce", "top_priority", "set_category",
                    "delete", "delete_with_files"],
    category: Annotated[str | None, Field(description="For set_category ('' clears it)")] = None,
) -> dict:
    """Start, stop, recheck, reannounce, prioritise, re-categorise or delete torrents.
    delete keeps the downloaded files; delete_with_files removes them from the seedbox for good.
    set_category also moves the torrent into that category's folder."""
    return await call("automatic", "POST", "v1/torrents/action",
                      body={"hashes": hashes, "action": action, "category": await _category(category)})


@mcp.tool(annotations=READ)
async def magnet_torrents_search(
    query: Annotated[str, Field(description="e.g. 'Show Name S02E05 1080p'", min_length=1)],
    source: Annotated[Literal["plugins", "prowlarr"], Field(
        description="plugins: qBittorrent's search plugins on the seedbox; prowlarr: the NAS's indexers")] = "plugins",
    wait: Annotated[int, Field(ge=5, le=240, description="Seconds to let the search run")] = 60,
    limit: Annotated[int, Field(ge=1, le=200)] = 30,
) -> dict:
    """Search for torrents, best-seeded first. Each result has an id for magnet_torrents_grab
    (kept 6 hours), title, seeders, size and the site."""
    return await call("automatic", "POST", "v1/torrents/search",
                      body={"query": query, "source": source, "wait": wait, "limit": limit}, timeout=wait + 60)


@mcp.tool(annotations=WRITE)
async def magnet_torrents_grab(
    id: Annotated[str, Field(description="A result id from magnet_torrents_search")],
    category: Annotated[str | None, Field(description="Category, e.g. TV or Movies")] = None,
    paused: bool = False,
) -> dict:
    """Send a search result to the seedbox."""
    return await call("automatic", "POST", "v1/torrents/grab", body={"id": id, "category": await _category(category),
                                                                    "paused": paused}, timeout=120)


# -- files (the Files relay) -------------------------------------------------------------
@mcp.tool(annotations=READ)
async def magnet_volumes() -> dict:
    """The NAS volumes the relay can write to, with free space, plus the seedbox."""
    return await call("relay", "GET", "v1/targets")


@mcp.tool(annotations=READ)
async def magnet_files_browse(path: Path_, limit: Annotated[int | None, Field(ge=1, le=5000)] = None) -> dict:
    """List a folder on the NAS or the seedbox: name, path, is_dir, size, mtime."""
    return await call("relay", "GET", "v1/browse", {"path": path, "limit": limit}, timeout=120)


@mcp.tool(annotations=READ)
async def magnet_files_search(
    query: Annotated[str, Field(min_length=1)],
    side: Literal["nas", "seedbox"] = "nas",
    limit: Annotated[int | None, Field(ge=1, le=2000)] = None,
) -> dict:
    """Find files and folders by name, across every NAS volume or the whole seedbox."""
    return await call("relay", "GET", "v1/search", {"q": query, "side": side, "limit": limit}, timeout=180)


@mcp.tool(annotations=READ)
async def magnet_files_stat(path: Path_) -> dict:
    """Size (bytes) and file count of a file or folder."""
    return await call("relay", "GET", "v1/stat", {"path": path}, timeout=120)


@mcp.tool(annotations=WRITE)
async def magnet_files_mkdir(parent: Path_, name: str) -> dict:
    """Make a folder (joining it when it is already there)."""
    return await call("relay", "POST", "v1/mkdir", body={"parent": parent, "name": name, "exist_ok": True})


@mcp.tool(annotations=WRITE)
async def magnet_files_rename(path: Path_, new_name: Annotated[str, Field(description="New name, no slashes")]) -> dict:
    """Rename on the NAS. On the seedbox this makes a renamed copy, so the original keeps seeding."""
    reply = await call("relay", "POST", "v1/rename", body={"path": path, "new_name": new_name})
    _note("rename", path, reply=reply)
    return reply


@mcp.tool(annotations=WRITE)
async def magnet_files_move(
    path: Path_,
    dest_dir: Annotated[str, Field(description="NAS folder to move it into, on any volume")],
    new_name: str | None = None,
    overwrite: bool = False,
) -> dict:
    """Move on the NAS. Within one volume it is instant (the relay renames it). To another
    volume the NAS copies it, checks every file's size, and only then deletes the original;
    that returns the queued move (follow it with magnet_moves_list), or {"conflict": ...}
    when the name is taken there and overwrite is not set (only a file replaces a file)."""
    def volume(p: str) -> str:
        bits = p.strip("/").split("/")
        return bits[1] if len(bits) > 1 and bits[0] == "queue" else ""
    if volume(path) and volume(dest_dir) and volume(path) != volume(dest_dir):
        body = {"src": path, "dest_dir": dest_dir, "overwrite": overwrite}
        if new_name:
            body["dest_name"] = new_name
        return await call("automatic", "POST", "v1/moves", body=body, timeout=120)
    body: dict[str, Any] = {"path": path, "dest_dir": dest_dir}
    if new_name:
        body["new_name"] = new_name
    if overwrite:
        body["overwrite"] = "1"
    reply = await call("relay", "POST", "v1/move", body=body)
    _note("move", path, dest_dir=dest_dir, new_name=new_name, overwrite=overwrite)
    return reply


@mcp.tool(annotations=DESTROY)
async def magnet_files_delete(path: Path_) -> dict:
    """Delete a file or folder on the NAS or seedbox. Permanent: there is no trash."""
    reply = await call("relay", "POST", "v1/delete", body={"path": path}, timeout=300)
    _note("delete", path)
    return reply


@mcp.tool(annotations=WRITE)
async def magnet_files_copy(
    src: Path_,
    dest_dir: Annotated[str, Field(description="NAS or seedbox folder to copy into")],
    on_conflict: Annotated[Literal["skip", "overwrite", "overwrite_newer", "overwrite_size",
                                   "overwrite_size_or_newer", "rename"] | None,
                           Field(description="What to do when the name is taken; unset refuses")] = None,
    dest_name: Annotated[str | None, Field(description="Name on arrival")] = None,
    replace: Annotated[str | None, Field(description="A path to delete once the copy has landed and verified")] = None,
) -> dict:
    """Copy as a transfer job (seedbox to NAS, NAS to NAS, NAS to seedbox). Returns the job;
    follow it with magnet_transfers_list."""
    body: dict[str, Any] = {"src": src, "dest_dir": dest_dir}
    for k, v in (("on_conflict", on_conflict), ("dest_name", dest_name), ("replace", replace)):
        if v:
            body[k] = v
    return await call("relay", "POST", "v1/jobs", body=body)


CHUNK = 1 << 20


class _Stopped(Exception):
    """The call was cancelled, so the copy ends here. Nobody waits for this any more."""


async def _copy(work: Callable[[threading.Event], dict]) -> dict:
    """`work` in a thread. A thread goes on when the call that waits for it is cancelled, so
    `work` gets an event that says so and looks at it before each chunk."""
    stop = threading.Event()
    try:
        return await asyncio.to_thread(work, stop)
    except asyncio.CancelledError:
        stop.set()
        raise


@mcp.tool(annotations=WRITE)
async def magnet_files_download_to_mac(
    path: Annotated[str, Field(description="A FILE on the NAS or seedbox")],
    dest_dir: Annotated[str, Field(description="Folder on this Mac")] = str(HOME / "Downloads"),
) -> dict:
    """Download one file to this Mac (never overwrites: a taken name gets a number)."""
    base, token = relay()
    folder = Path(os.path.expanduser(dest_dir))
    folder.mkdir(parents=True, exist_ok=True)
    name = path.rstrip("/").rsplit("/", 1)[-1]
    target, n = folder / name, 1
    while target.exists():
        stem, dot, ext = name.rpartition(".")
        target = folder / (f"{stem} ({n}).{ext}" if dot else f"{name} ({n})")
        n += 1

    def pull(stop: threading.Event) -> dict:
        req = urllib.request.Request(f"{base}/v1/fetch?" + urllib.parse.urlencode({"path": path}),
                                     headers={"Authorization": f"Bearer {token}"})
        part = target.with_name(target.name + ".part")
        try:
            with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:
                size, got = r.headers.get("Content-Length"), 0      # the seedbox's files come without it
                while chunk := r.read(CHUNK):
                    if stop.is_set():
                        raise _Stopped
                    f.write(chunk)
                    got += len(chunk)
            if stop.is_set():
                raise _Stopped
            if size is not None and got != int(size):       # read() doesn't tell a closed connection from the end
                raise MagnetError(f"the Files relay sent {got} of {size} bytes")
        except urllib.error.HTTPError as e:
            part.unlink(missing_ok=True)
            raise MagnetError(f"the Files relay: {e.read()[:300].decode('utf-8', 'replace') or e.code}") from None
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        part.rename(target)
        return {"saved": str(target), "bytes": target.stat().st_size}

    return await _copy(pull)


@mcp.tool(annotations=WRITE)
async def magnet_files_upload_from_mac(
    local_path: Annotated[str, Field(description="A FILE on this Mac")],
    dest_dir: Annotated[str, Field(description="NAS or seedbox folder")],
) -> dict:
    """Upload one file from this Mac into a NAS or seedbox folder."""
    base, token = relay()
    src = Path(os.path.expanduser(local_path))
    if not src.is_file():
        raise MagnetError(f"{src} is not a file")
    dest = dest_dir.rstrip("/") + "/" + src.name

    def push(stop: threading.Event) -> dict:
        def chunks():
            while chunk := f.read(CHUNK):
                if stop.is_set():
                    raise _Stopped          # the connection closes before the length it announced
                yield chunk

        with open(src, "rb") as f:
            req = urllib.request.Request(f"{base}/v1/upload?" + urllib.parse.urlencode({"path": dest}), data=chunks(),
                                         method="POST", headers={"Authorization": f"Bearer {token}",
                                                                 "Content-Type": "application/octet-stream",
                                                                 "Content-Length": str(src.stat().st_size)})
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    return json.loads(r.read() or b"{}") | {"path": dest}
            except urllib.error.HTTPError as e:
                raise MagnetError(f"the Files relay: {e.read()[:300].decode('utf-8', 'replace') or e.code}") from None

    reply = await _copy(push)
    _note("upload", dest)
    return reply


# -- moves between NAS volumes (done by the NAS service; the relay cannot) -----------------
@mcp.tool(annotations=READ)
async def magnet_moves_list() -> dict:
    """Moves between NAS volumes (from magnet_files_move): each one's state, progress, and
    any note, such as waiting for Plex to finish streaming."""
    return await call("automatic", "GET", "v1/moves")


@mcp.tool(annotations=WRITE)
async def magnet_move_action(id: int, action: Literal["cancel", "retry", "dismiss"]) -> dict:
    """Stop a move between NAS volumes (its partial copy is removed; the original was never
    touched), queue a failed or stopped one again, or forget a finished one."""
    return await call("automatic", "POST", "v1/moves", body={"id": id, "action": action})


# -- transfers (the relay's jobs) ---------------------------------------------------------
@mcp.tool(annotations=READ)
async def magnet_transfers_list() -> dict:
    """The transfer queue: each job's id, source, destination, state and progress."""
    return await call("relay", "GET", "v1/jobs")


@mcp.tool(annotations=WRITE)
async def magnet_transfer_action(id: int, action: Literal["start", "retry", "cancel", "dismiss"]) -> dict:
    """Start a waiting job now, retry a failed one, cancel one, or dismiss a finished one."""
    return await call("relay", "POST", f"v1/jobs/{id}/{action}")


@mcp.tool(annotations=READ)
async def magnet_transfer_log(id: int) -> dict:
    """A transfer job's log."""
    return await call("relay", "GET", f"v1/jobs/{id}/log")


@mcp.tool(annotations=READ)
async def magnet_transfer_verify(id: int) -> dict:
    """Compare a finished job's copy with its source."""
    return await call("relay", "GET", f"v1/jobs/{id}/verify", timeout=300)


# -- automatic (Sonarr and the NAS sorter) -------------------------------------------------
@mcp.tool(annotations=READ)
async def magnet_automatic_overview() -> dict:
    """Automatic at a glance: followed shows, what is downloading or copying, coming up, health."""
    return await call("automatic", "GET", "v1/overview", timeout=90)


@mcp.tool(annotations=READ)
async def magnet_shows_search(term: Annotated[str, Field(min_length=1)]) -> list:
    """Look a show up (Sonarr/TVDB): tvdbId, title, year, network, and whether it is followed."""
    return await call("automatic", "GET", "v1/search", {"term": term}, timeout=90)


@mcp.tool(annotations=READ)
async def magnet_show(id: Annotated[int, Field(description="Sonarr series id")]) -> dict:
    """A followed show's page: seasons, episodes (with episode ids), files and quality."""
    return await call("automatic", "GET", "v1/show", {"id": id}, timeout=90)


@mcp.tool(annotations=WRITE)
async def magnet_show_follow(
    tvdb_id: int,
    folder: Annotated[str | None, Field(description="The show's existing NAS folder (relay path), if any")] = None,
) -> dict:
    """Follow a show: Sonarr gets it, and new episodes download and land on the NAS."""
    body: dict[str, Any] = {"tvdbId": tvdb_id}
    if folder:
        body["folder"] = folder
    return await call("automatic", "POST", "v1/follow", body=body, timeout=120)


@mcp.tool(annotations=DESTROY)
async def magnet_show_unfollow(id: Annotated[int, Field(description="Sonarr series id")]) -> dict:
    """Stop following a show (its files stay)."""
    return await call("automatic", "POST", "v1/unfollow", body={"id": id})


@mcp.tool(annotations=WRITE)
async def magnet_episode_search_now(episode_id: Annotated[int, Field(description="From magnet_show")]) -> dict:
    """Search for one episode now and grab the best release."""
    return await call("automatic", "POST", "v1/search-now", body={"episodeId": episode_id}, timeout=120)


@mcp.tool(annotations=WRITE)
async def magnet_season_match(series_id: int, season: int,
                              target: Annotated[str | None, Field(description="Quality to match to")] = None) -> dict:
    """Bring a whole season to one quality."""
    return await call("automatic", "POST", "v1/season-match",
                      body={"seriesId": series_id, "season": season, "target": target}, timeout=300)


@mcp.tool(annotations=WRITE)
async def magnet_show_quality(id: int, level: str) -> dict:
    """Set the quality a show downloads at."""
    return await call("automatic", "POST", "v1/show-quality", body={"id": id, "level": level})


@mcp.tool(annotations=READ)
async def magnet_activity(since: int = 0, limit: Annotated[int, Field(ge=1, le=1000)] = 100) -> dict:
    """What Automatic and the sorter have done: grabs, copies, refusals, categories."""
    return await call("automatic", "GET", "v1/activity", {"since": since, "limit": limit})


@mcp.tool(annotations=READ)
async def magnet_suggestions(
    picks: Annotated[list[str] | None, Field(description="Titles to base it on")] = None,
) -> list:
    """Shows you might follow, from what is watched in Plex (or from `picks`)."""
    return await call("automatic", "POST", "v1/suggestions", body={"picks": picks or []}, timeout=120)


@mcp.tool(annotations=WRITE)
async def magnet_automatic_pause(paused: bool) -> dict:
    """Pause or resume Automatic and the sorter (nothing new is copied while paused)."""
    return await call("automatic", "POST", "v1/pause", body={"paused": paused})


@mcp.tool(annotations=WRITE)
async def magnet_bring_to_nas(hash: str) -> dict:
    """Copy one of Automatic's finished episodes to the NAS now."""
    return await call("automatic", "POST", "v1/transfer", body={"hash": hash}, timeout=120)


@mcp.tool(annotations=WRITE)
async def magnet_copy_when_done(
    src: Annotated[str, Field(description="Seedbox path of something still downloading")],
    dest_dir: str,
    dest_name: str | None = None,
    on_conflict: str | None = None,
) -> dict:
    """Copy a seedbox item to the NAS once its torrent finishes."""
    return await call("automatic", "POST", "v1/copy-when-done",
                      body={"src": src, "dest_dir": dest_dir, "dest_name": dest_name, "on_conflict": on_conflict})


@mcp.tool(annotations=READ)
async def magnet_library() -> dict:
    """Categories (and their NAS folders), followed shows with folders, NAS free space, copies."""
    return await call("automatic", "GET", "v1/library", timeout=90)


@mcp.tool(annotations=READ)
async def magnet_categories() -> dict:
    """The download categories, their NAS folders and whether torrents leave the seedbox after.
    label is what Magnet calls one: say that to the user, and send its name."""
    return await call("automatic", "GET", "v1/categories")


@mcp.tool(annotations=DESTROY)
async def magnet_category_change(
    action: Literal["add", "update", "delete"],
    name: str,
    folders: Annotated[list[str] | None, Field(description="NAS folders (relay paths under /queue)")] = None,
    remove_after: Annotated[bool | None, Field(description="Remove the torrent from the seedbox once copied")] = None,
    check_files: Annotated[bool | None, Field(description="Refuse downloads with a program in them (on by default). "
                                                          "Off: the whole download is copied as it is, folder and all")] = None,
    superseed_hours: Annotated[float | None, Field(ge=1, le=8760, description="How long to super-seed (default "
                                                                               "168, a week); removal waits for it")] = None,
) -> dict:
    """Add, change or delete a category (kept in step with qBittorrent's)."""
    body: dict[str, Any] = {"action": action, "name": await _category(name)}
    if folders is not None:
        body["folders"] = folders
    if remove_after is not None:
        body["remove_after"] = remove_after
    if check_files is not None:
        body["check_files"] = check_files
    if superseed_hours is not None:
        body["superseed_seconds"] = int(superseed_hours * 3600)
    return await call("automatic", "POST", "v1/categories", body=body)


@mcp.tool(annotations=READ)
async def magnet_tv_place(
    name: Annotated[str, Field(description="The download's name, e.g. Show.S02.1080p.WEB")],
    files: Annotated[list[str], Field(description="Its files' paths", min_length=1)],
    volume: Annotated[str | None, Field(description="/queue/<Volume> for a new show's folder")] = None,
) -> dict:
    """Where TV would put a download's episodes: the show's folder and each episode's season
    folder. Only asks; nothing is made or moved."""
    return await call("automatic", "POST", "v1/place", body={
        "category": next((c["name"] for c in (await call("automatic", "GET", "v1/categories"))["categories"]
                          if c["kind"] == "tv"), "TV"),
        "name": name, "files": [{"path": f, "size": 0} for f in files], "volume": volume, "dry": True},
        timeout=300)


@mcp.tool(annotations=READ)
async def magnet_seedbox_space() -> dict:
    """The seedbox plan's real room: its size, what the seedbox holds (torrents plus
    everything else), and what is free. Without a plan size, qBittorrent's figure, which
    on a shared seedbox is the whole server's disk."""
    return await call("automatic", "GET", "v1/seedbox-space")


@mcp.tool(annotations=WRITE)
async def magnet_seedbox_plan(gb: Annotated[float, Field(ge=0, le=1_000_000, description="The plan's size in GB "
                                                                                         "(1 GB = 10^9 bytes); 0 forgets it")]) -> dict:
    """Set the seedbox plan's size, so free space is the plan less what it holds."""
    return await call("automatic", "POST", "v1/seedbox-space", body={"quota_bytes": int(gb * 1e9)})


@mcp.tool(annotations=READ)
async def magnet_review() -> dict:
    """Category torrents held on the seedbox because they carry a program (.exe and the
    like): each item's key, name, category, the programs found, and status (held,
    replacing, unreplaced)."""
    got = await call("automatic", "GET", "v1/review")
    await _named(got.get("items", []))
    return got


@mcp.tool(annotations=DESTROY)
async def magnet_review_action(
    key: Annotated[str, Field(description="The item's key from magnet_review")],
    action: Annotated[Literal["approve", "replace", "dismiss"], Field(
        description="approve: it downloads and is copied, program and all; replace: it is deleted from the "
                    "seedbox and another release without a program is found automatically; dismiss: forget "
                    "an item whose replacement search found nothing")],
) -> dict:
    """Decide on a held torrent. Approving lets a program reach the NAS: only on the user's word."""
    return await call("automatic", "POST", "v1/review", body={"hash": key, "action": action})


@mcp.tool(annotations=READ)
async def magnet_sources() -> dict:
    """Which torrent sites Sonarr searches (through Prowlarr) and their health."""
    return await call("automatic", "GET", "v1/sources")


# -- .nfo (the NAS service writes movie.nfo and tvshow.nfo) --------------------------------
@mcp.tool(annotations=READ)
async def magnet_nfo_weak(below: Annotated[int, Field(ge=0, le=100)] = 60) -> list:
    """Movies and shows whose .nfo re-download score is below `below` (0-100):
    path, kind (movie|show), redownload, reason."""
    return await call("automatic", "GET", "v1/nfo/weak", {"below": below})


def nfo_notes_for(op: str, path: str, *, is_dir: bool = False, reply: dict | None = None,
                  dest_dir: str | None = None, new_name: str | None = None,
                  overwrite: bool = False) -> list[dict]:
    """The notes for `POST /v1/nfo/notes` after a file tool changed `path` outside a relay
    job, in the shapes Files sends. Only NAS paths (/queue/...) have a .nfo to keep right,
    and a seedbox rename the relay deferred has not happened yet."""
    if not path.startswith("/queue/"):
        return []
    parent, _, last = path.rstrip("/").rpartition("/")
    if op == "rename":
        if not reply or reply.get("deferred") or not reply.get("name"):
            return []
        return [{"op": "moved", "from": path, "to": f"{parent}/{reply['name']}", "is_dir": is_dir}]
    if op == "move":
        note = {"op": "moved", "from": path, "to": f"{(dest_dir or '').rstrip('/')}/{new_name or last}",
                "is_dir": is_dir}
        if overwrite:
            note["replaced"] = True
        return [note]
    if op == "delete":
        return [{"op": "removed", "path": path}]
    if op == "upload":
        return [{"op": "arrived", "path": path, "is_dir": False, "via": "mac"}]
    return []


async def _send_notes(notes: list[dict]) -> None:
    """Hand the notes to the NAS service. A failure here (an older NAS's 404, the writer off,
    no Automatic set up, no answer) is only logged: it never fails the file tool that already
    did its work."""
    if not notes:
        return
    try:
        await call("automatic", "POST", "v1/nfo/notes", body={"notes": notes}, timeout=15)
    except Exception as e:
        _not_sent(notes, str(e) or type(e).__name__)


def _not_sent(notes: list[dict], why: str) -> None:
    """One line on stderr (stdout is the protocol), which the client keeps in its log."""
    what = ", ".join(f"{n['op']} {n.get('to') or n['path']}" for n in notes)
    print(f"magnet: .nfo note not sent ({what}): {why}", file=sys.stderr, flush=True)


DIR_WAITS = (5, 30)      # seconds before each new try at telling a file from a folder
_notes: asyncio.Queue | None = None      # (op, path, kw), drained in order by one worker
_notes_worker: asyncio.Task | None = None


def _note(op: str, path: str, **kw: Any) -> None:
    """After a file tool succeeded: queue its notes and return at once, since a note never
    delays the operation it describes. One worker sends them in order. Never raises."""
    global _notes, _notes_worker
    try:
        if not nfo_notes_for(op, path, **kw):
            return
        if _notes is None:
            _notes = asyncio.Queue()
        _notes.put_nowait((op, path, kw))
        if _notes_worker is None or _notes_worker.done():
            _notes_worker = asyncio.get_running_loop().create_task(_send_queued_notes())
    except Exception:
        pass


async def _send_queued_notes() -> None:
    while True:
        op, path, kw = await _notes.get()
        try:
            notes = nfo_notes_for(op, path, **kw)
            if op in ("rename", "move"):
                is_dir = await _is_dir(notes[0]["to"])
                for wait in DIR_WAITS:
                    if is_dir is not None:
                        break
                    await asyncio.sleep(wait)
                    is_dir = await _is_dir(notes[0]["to"])
                if is_dir is None:
                    _not_sent(notes, "the relay would not say whether it is a file or a folder")
                    continue
                notes = nfo_notes_for(op, path, is_dir=is_dir, **kw)
            await _send_notes(notes)
        except Exception:
            pass
        finally:
            _notes.task_done()


async def _is_dir(path: str) -> bool | None:
    """One folder level, not v1/stat's walk of the whole tree: a folder lists, and a file
    is the relay's 404 "no such folder". Anything else (busy, no answer) is unknown."""
    try:
        await call("relay", "GET", "v1/browse", {"path": path, "limit": 1, "stat": 0}, timeout=30)
        return True
    except MagnetError as e:
        return False if "no such folder" in str(e) else None
    except Exception:
        return None


def main():
    mcp.run("stdio")


if __name__ == "__main__":
    main()
