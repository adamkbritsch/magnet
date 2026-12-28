"""Entry point: the gate for Sonarr, the API for Magnet, and their workers."""

import http.server
import os
import re
import sys
import threading
import time
from datetime import date

from .api import API, Server, make_handler as api_handler
from .gate import Gate, make_handler as gate_handler
from .match import SeasonMatch
from .mover import STREAMING_MBPS, Mover
from .sorter import Relay, Sorter
from .qbit import QBit
from .torrents import Torrents
from .space import SeedboxSpace
from .scout import Scout
from .seasons import LibraryMap, Plex, Seasons
from .plexmatch import PlexMatch
from .plays import Libraries, PlayLog, plex_sessions
from .sonarr import Sonarr, read_api_key
from .sources import Prowlarr, ProwlarrError, SourceSync, read_api_key as prowlarr_key
from .store import Store


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def env(name, default=None):
    v = os.environ.get(name, default)
    if v is None or v == "":
        sys.exit(f"{name} is not set")
    return v


def plex_access():
    prefs = os.environ.get("PLEX_PREFS")
    url = os.environ.get("PLEX_URL")
    if not prefs or not url:
        return None
    try:
        with open(prefs) as f:
            m = re.search(r'PlexOnlineToken="([^"]+)"', f.read())
        return (url.rstrip("/"), m.group(1)) if m else None
    except OSError:
        return None


def nfo_enabled():
    """The .nfo writer runs only when NFO_WRITE=true is set: missing or empty means off."""
    return os.environ.get("NFO_WRITE", "").strip().lower() == "true"


def nfo_check_enabled():
    """W4's checker (searches and link checks; it adds torrents on the seedbox) has its own
    switch: it runs only when NFO_CHECK=true is set and the writer is on too. Default off."""
    return nfo_enabled() and os.environ.get("NFO_CHECK", "").strip().lower() == "true"


def arrivals_enabled():
    """Arrivals from Offloaded (the arrivals design): the OFFLOADED lifecycle's reader, the LAST-LEGS
    shortlist (GET /v1/nfo/offloaded/last-legs) and the idempotent bring-back marks (POST /v1/nfo/bring-back).
    Its own switch, NFO_ARRIVALS=true, and the writer on too, like the checker's. Default off."""
    return nfo_enabled() and os.environ.get("NFO_ARRIVALS", "").strip().lower() == "true"


def arm_arrivals(api, ctx, store):
    """Put the arrivals reader on the .nfo service and tell the lists which titles are on their way back
    (ctx.bringing, nfo.lists._away's hook). Returns the Arrivals it attached."""
    from .nfo.arrivals import Arrivals
    api.nfo_api.arrivals = attached = Arrivals(store, ctx.read, clock=time.time, log=ctx.log)
    ctx.bringing = attached.arriving
    return attached


def library_move_enabled():
    """Moving whole shows and films between a library folder and its "-automated" twin, and renaming a show's
    folder: LIBRARY_MOVE=true."""
    return os.environ.get("LIBRARY_MOVE", "").strip().lower() == "true"


def trash_enabled():
    """A title its owner puts in the Trash is deleted for good after thirty days: TRASH=true. The mover takes it there
    and back, so it needs LIBRARY_MOVE=true too."""
    return os.environ.get("TRASH", "").strip().lower() == "true"


def organize_enabled():
    """Offering every loose film a folder of its own, and moving what was approved: ORGANIZE=true."""
    return os.environ.get("ORGANIZE", "").strip().lower() == "true"


def start_nfo(store, qbit, sorter, api, seasons, library, sonarr, sonarr_slow=None):
    """The .nfo files beside every film and show: one writer thread, fed by the sorter, Sonarr's
    imports, the mover, the season tidy, Files' notes, the relay's finished jobs and a sweep.
    sonarr_slow: a client with time to answer, for the episode lists; without it there are none.
    Returns the context W4's runners share."""
    from .nfo.episodes import TVMaze
    from .nfo.lists import Lists
    from .nfo.paths import Paths, Roots
    from .nfo.plexinfo import PlexLibrary
    from .nfo.rename import RENAME_KEY, Renamer
    from .nfo.service import Nfo, NfoContext, sonarr_imdb, sonarr_series
    from .nfo.watch import NfoHooks, watch_run
    from .nfo.writer import NfoWriter
    from .sorter import MOVIES, TV
    # The volumes are mounted at their relay paths (the mover's), so that is where files open.
    paths = Paths(sorter.relay_map, sorter.plex_map, library if library.roots else None, on_disk_at_relay=True)

    def roots():
        cats = sorter.categories()
        return Roots([f for c in cats if c["kind"] == MOVIES for f in c["folders"]],
                     [f for c in cats if c["kind"] == TV for f in c["folders"]])
    px = plex_access()
    plex = PlexLibrary(Plex(*px, timeout=10), paths) if px else None
    ctx = NfoContext(store=store, relay=sorter.relay, qbit=qbit, paths=paths, roots=roots, plex=plex, log=log,
                     streaming=api.streaming, clock=time.time, torrents=api.torrents, sonarr=sonarr, sorter=sorter)
    hooks = NfoHooks(store, roots, paths, log)
    sorter.nfo = api.nfo = api.mover.nfo = hooks
    if seasons:
        seasons.nfo = hooks
    rename = os.environ.get("NFO_RENAME", "0").strip().lower() in ("1", "true", "yes")
    api.nfo_api = Nfo(ctx, env_rename=rename, hooks=hooks, series_imdb=sonarr_imdb(sonarr, paths), checks=nfo_check_enabled())
    if arrivals_enabled():
        arm_arrivals(api, ctx, store)

    def moving(folders):
        from .library_move import in_flight
        others = (getattr(api, name, None) for name in ("library_move", "organize"))
        return in_flight(sorter.relay, api.mover)(folders) or next(filter(None, (o.busy(folders) for o in others if o)), "")
    if sonarr_slow:
        ctx.lists = Lists(ctx, sonarr_slow, TVMaze())
    if rename and store.get(RENAME_KEY) is None:
        store.put(RENAME_KEY, True)
    renamer = None
    if library_move_enabled() and px:
        from .library_move import LibraryMove, in_flight
        from .nfo.renames import record_rename
        from .nfo.visionary import Visionary
        copies = in_flight(sorter.relay, api.mover)
        data = env("DATA_DIR", "/data")
        shared = os.environ.get("RENAMES_COPY", "").strip()
        api.library_move = LibraryMove(
            store, paths, roots, Plex(*px, timeout=60), hooks, sonarr=sonarr, streaming=api.streaming,
            copying=lambda folders: copies(folders) or sorter.will_replace(folders) or (
                api.organize.busy(folders) if api.organize else ""),
            tidying=seasons.busy if seasons else lambda: (), log=log,
            visionary=Visionary(store, os.environ.get("VISIONARY_URL", ""), os.environ.get("VISIONARY_KEY", ""),
                                follows=bool(shared), log=log),
            record=lambda old, new, kind: record_rename(data, old, new, "rename" if kind == "file" else "organizer",
                                                        kind, copy=shared),
            holds_dir=os.environ.get("AUTOEMPTY_HOLDS_DIR") or os.path.join(data, "autoempty-holds"),
            journal_dir=os.path.join(data, "library-moves"))
        # New films get their names through it too.
        api.nfo_api.renamer = renamer = Renamer(store, paths, api.library_move, log)
    writer = NfoWriter(store, roots, plex, qbit, log, paths=paths, streaming=api.streaming, lists=ctx.lists,
                       created_log=os.path.join(env("DATA_DIR", "/data"), "nfo-created.jsonl"),
                       series=sonarr_series(sonarr, paths), moving=moving, rename=renamer.offer if renamer else None)
    threading.Thread(target=writer.run, name="nfo", daemon=True).start()
    threading.Thread(target=watch_run, args=(ctx,), name="nfo-watch", daemon=True, kwargs={
        "finder": sorter.torrent_for, "archive_dir": os.path.join(env("DATA_DIR", "/data"), "nfo-archive")}).start()
    if ctx.lists:
        threading.Thread(target=ctx.lists.run, name="nfo-lists", daemon=True).start()
    if nfo_check_enabled():
        from .nfo import check, search
        threading.Thread(target=search.run, args=(ctx,), name="nfo-check", daemon=True).start()
        threading.Thread(target=check.run, args=(ctx,), name="nfo-links", daemon=True).start()
    if renamer:
        from .removals import Removals
        from .trash import Trash, import_room
        on = trash_enabled()                            # before the mover goes on: it may not have heard of a yes yet, or of the switch
        trash = Trash(store, paths, roots, api.library_move, Removals("/jobs", log=log) if on else None,
                      libraries=api.library_move.items.folders, streaming=api.streaming, log=log,
                      zone=owner_clock()[0].zone, read=ctx.read, on=on)
        api.library_move.trash, trash.week = lambda: trash, lambda: api.decider.week if api.decider else None
        if on:
            api.trash = trash
            trash.floor = api.mover.floor               # and what is new may ask it for room
            sorter.make_room = api.mover.make_room = trash.make_room
            api.make_room = import_room(sonarr, paths, trash)
        threading.Thread(target=api.library_move.run, name="library-move", daemon=True).start()
        if api.trash:
            threading.Thread(target=api.trash.run, name="trash", daemon=True).start()
    if trash_enabled() and not api.trash:
        log("trash: off: it needs LIBRARY_MOVE=true and Plex")
    return ctx


def start_catalogue(store, api, data):
    """Genres, scores, makers and film series of the library's titles, for whoever asks api.catalogue. It reads IMDb's and
    Wikidata's lists at night with CATALOGUE=true, and knows nothing before the first time."""
    from .catalogue import Catalogue, Weekly
    api.catalogue = Catalogue(data)
    if os.environ.get("CATALOGUE", "").strip().lower() == "true":
        weekly = Weekly(api.catalogue, store, store.imdb_ids, api.streaming, log, owner_clock()[0])
        threading.Thread(target=weekly.run, name="catalogue", daemon=True).start()


def start_organize(ctx, api):
    """The folder organizer, beside the .nfo writer. It checks every batch in Plex, so without Plex it is off."""
    px = plex_access()
    if not organize_enabled() or not px:
        return None
    from .library_move import in_flight
    from .nfo.organize import from_parts
    lib, copies = api.library_move, in_flight(ctx.relay, api.mover)
    api.organize = from_parts(ctx.store, ctx.paths, ctx.roots, Plex(*px, timeout=60), api.nfo, api.streaming,
                              lambda paths: copies(paths) or ctx.sorter.will_replace(paths) or (
                                  lib.busy(paths) if lib else ""), log)
    threading.Thread(target=api.organize.run, name="organize", daemon=True).start()
    return api.organize


def titles_enabled():
    """The titles, their pages and pictures, and the room: only when TITLES=true is set."""
    return os.environ.get("TITLES", "").strip().lower() == "true"


def start_titles(ctx, api, data):
    """What Magnet's screens show of the NAS. Off, nothing is read for it and its routes answer 404."""
    if not titles_enabled():
        return
    from .posters import Posters
    from .titles import Titles
    px, posters = plex_access(), None
    if px:
        plex = Plex(*px, timeout=20)
        posters = Posters(plex, os.path.join(data, "posters"), named_libraries(plex), log)
        threading.Thread(target=posters.run, name="posters", daemon=True).start()
    clock, _ = owner_clock()
    api.titles = Titles(ctx, posters, lambda: api.library_move, lambda: clock.now().date())
    threading.Thread(target=api.titles.warm, name="titles", daemon=True).start()


def owner_clock():
    """(the owner's clock, its time zone's name); UTC and "" when OWNER_TZ names none."""
    from .decider.clock import OwnerClock
    zone = os.environ.get("OWNER_TZ", "").strip()
    try:
        return OwnerClock(zone), zone
    except ValueError as e:
        log(f"OWNER_TZ: {e}; days are counted in UTC")
        return OwnerClock(), ""


def owner_account():
    return os.environ.get("OWNER_ACCOUNT", "").strip() or "1"       # Plex gives the server's owner account 1


def named_libraries(plex):
    names = [name.strip() for name in os.environ.get("DECIDER_LIBRARIES", "").split("|") if name.strip()]
    return Libraries(names, lambda: {d["title"]: d["key"] for d in plex.get("/library/sections").get("Directory") or []})


def choose_limit(trash=None):
    """How far the list of what may leave can go here: DECIDER_CHOOSE is off, paper, ask or auto. trash: the Trash, or None. A title
    leaves only through it, so without it no yes could do anything, and paper is the most."""
    limit = os.environ.get("DECIDER_CHOOSE", "").strip().lower()
    if limit in ("ask", "auto") and not trash:
        log(f"DECIDER_CHOOSE is {limit}, but titles leave only through the Trash, and that is off; it goes as far as paper")
        return "paper"
    if limit in ("off", "paper", "ask", "auto"):
        return limit
    log(f"DECIDER_CHOOSE is off, paper, ask or auto, not {limit}; it stays off" if limit else "DECIDER_CHOOSE isn't set, so it is off")
    return "off"


def make_decider(store, data, plex, catalogue, trash=None):
    """The owner's AI, if one is connected. plex: its client, or None; catalogue: what its pages say of a title's genres and score;
    trash: the Trash, or None."""
    from .decider.ask import Asker
    from .decider.connect import KeyFile
    from .decider.known import Known
    from .decider.service import Decider
    clock, zone = owner_clock()
    keys, limit = KeyFile(data), choose_limit(trash)
    return Decider(store, keys, Asker(store, keys, clock, log), clock, zone=zone, libraries=named_libraries(plex), log=log,
                   private=os.path.join(data, "decider"), owner=owner_account(), known=Known(catalogue), limit=limit,
                   switches={"rows": os.environ.get("DECIDER_ROWS", "").strip().lower() == "on", "choose": limit != "off",
                             "message": os.environ.get("DECIDER_MESSAGE", "").strip().lower() == "on"})


def coming_days():
    """DECIDER_DAYS, or "" for the usual ones."""
    from .decider.clock import today_line
    days = os.environ.get("DECIDER_DAYS", "").strip()
    try:
        today_line(date(2024, 1, 1), days or "Easter=easter")
    except (ValueError, IndexError) as e:
        log(f"DECIDER_DAYS can't be read ({e}); the usual days are used")
        return ""
    return days


def make_rows(decider):
    """The nightly job for the two rows, or None: it is off, or it has no folder to meet the rows' script in."""
    from .decider.ask import NOTICE
    from .decider.rows import RowsJob
    from .nfo.writer import attention_clear
    if not any(decider.switches.values()):
        attention_clear(decider.store, NOTICE)          # nobody asks the AI now
    if not decider.switches["rows"]:
        return None
    folder = os.environ.get("ROWS_DIR", "").strip()
    if not folder:
        log("DECIDER_ROWS is on, but ROWS_DIR names no folder; the rows keep their plain order")
        return None
    return RowsJob(decider.store, decider.asker, decider.clock, folder, decider.viewer, decider.ready, log, private=decider.private, known=decider.known,
                   days=coming_days())


def make_fresh(decider, nfo, plex, sessions, tags):
    """What is known about every title at this moment (around.Surroundings), or None without the .nfo files or Plex. nfo: the .nfo
    files' context; sessions() -> Plex's."""
    if not (nfo and plex):
        return None
    from .decider.around import Surroundings, changed
    from .decider.facts import Gatherer
    from .library_move import _listing
    from .nfo.numbers import other_films
    from .nfo.visionary import Visionary
    store, url = decider.store, os.environ.get("VISIONARY_URL", "").strip()

    def followed():
        paths = [nfo.paths.from_sonarr(s["path"]) for s in nfo.sonarr.get("series") or [] if s.get("monitored") and s.get("path")] if nfo.sonarr else []
        return {path.rstrip("/") for path in paths if path}

    def size(folder):
        """As the week's list counts it: every file but the .nfo."""
        try:
            return sum(n for path, (n, _) in _listing(nfo.paths.to_disk(folder) or "").items() if not path.endswith(".nfo"))
        except OSError:                                 # a file left while it was looked at
            return 0
    gatherer = Gatherer(store, plex.get, decider.libraries, nfo.paths, nfo.roots, nfo.read, tags, decider.owner, decider.clock, decider.known,
                        wait=lambda: time.sleep(1 if nfo.streaming() else 0), size=size,
                        films=lambda told: other_films(store, told, decider.clock.clock))
    return Surroundings(gatherer, sessions, lambda folder: nfo.lists.get(folder)[0] if nfo.lists else None, followed,
                        Visionary(store, url, os.environ.get("VISIONARY_KEY", ""), log=log) if url else None,
                        lambda folder: changed(_listing(nfo.paths.to_disk(folder) or "")), coming_days())


def make_keeping(decider, fresh, mover, trash=None):
    """Keep and Stop Keeping, or None. mover: the LibraryMove, or None when it is off. trash: trash.Trash, or None."""
    if not fresh:
        return None
    from .decider.keeping import Keeping
    return Keeping(decider.store, decider.clock, fresh, lambda: decider.week, mover, log, trash)


def make_choose(decider, nfo, fresh, trash=None):
    """The weekly job for the list of what may leave, or None. nfo: the .nfo files' context; fresh: make_fresh's. trash: trash.Trash,
    where a yes takes a title; without it the list says which files each one has, and refuses every yes. The list is there while
    choosing is off too, for what the owner puts on it themselves: then no AI is asked and nothing leaves by itself."""
    store, clock = decider.store, decider.clock
    if fresh:
        from .decider.trashed import IntoTheTrash
        from .decider.week import OnlyPlans, Week
        decider.week = Week(store, clock, IntoTheTrash(trash) if trash else OnlyPlans(nfo.paths.to_disk), fresh, decider.stage, log, whole=fresh.whole)
    if decider.limit == "off":
        return None
    if not (fresh and decider.goals):
        log("DECIDER_CHOOSE is on, but it needs the .nfo files, Plex and the volumes; nothing is asked")
        return None
    from .decider.sunday import ChooseJob
    return ChooseJob(store, decider.asker, clock, fresh, decider.goals, decider.week, decider.viewer, decider.ready, log, private=decider.private, days=fresh.days)


def start_choose(decider, nfo, fresh, trash):
    """The weekly job looks after its list too. While choosing is off, the list has a thread of its own."""
    decider.choose = make_choose(decider, nfo, fresh, trash)
    if decider.choose or decider.week:
        name, run = ("choose", decider.choose.run) if decider.choose else ("week", decider.week.run)
        threading.Thread(target=run, name=name, daemon=True).start()


def make_writing(decider):
    """The AI's own message, or None. It comes after make_choose, whose question goes first."""
    if not decider.switches["message"]:
        return None
    if not decider.switches["rows"]:
        log("DECIDER_MESSAGE is on, but its messages are about the two rows, and DECIDER_ROWS is off; it writes none")
        return None
    from .decider.writing import Writing
    decider.writing = Writing(decider.store, decider.asker, decider.clock, decider.viewer, decider.played, decider.ready, decider.known, log,
                              choose=decider.choose, days=coming_days())
    return decider.writing


def make_tags(store, nfo, plex):
    """The shows their owner is watching stay on the NAS. nfo: the .nfo files' context, or None: then the tags are
    in the database alone."""
    from .decider.tag import ShowFolders, Tags
    clock, _ = owner_clock()
    owner = owner_account()
    if not nfo:
        return Tags(store, owner, clock=clock, log=log)
    folders = ShowFolders(plex.get, nfo.paths, nfo.roots, lambda ids: store.nfo_ids_elsewhere(ids, ""))
    return Tags(store, owner, folders, nfo.enqueue, nfo.read, clock, log)


def main():
    data = env("DATA_DIR", "/data")
    os.makedirs(data, exist_ok=True)
    store = Store(os.path.join(data, "automatic.db"))
    qbit = QBit(env("QB_URL"), os.path.join(data, "secrets.json"))
    # Short timeout: a Sonarr frozen by stream-guard must not stall the watcher.
    sonarr = Sonarr(env("SONARR_URL"), read_api_key(env("SONARR_CONFIG")), timeout=10)
    # Its own client, with time to answer: listing a long show's files takes a while.
    sonarr_slow = Sonarr(env("SONARR_URL"), read_api_key(env("SONARR_CONFIG")), timeout=120)
    # New folders as Sonarr makes them: group-writable, like the rest of the library.
    os.umask(0o002)
    gate = Gate(qbit, sonarr, store, env("QB_CATEGORY", "TV"), env("GATE_USER"), env("GATE_PASS"),
                int(float(env("MIN_FREE_GB", "100")) * 1024 ** 3), log)
    src, _, dst = env("PATH_MAP", "/downloads/=/seedbox/downloads/").partition("=")
    sources = None
    prowlarr = None
    if os.environ.get("PROWLARR_URL") and os.environ.get("PROWLARR_CONFIG"):
        try:
            key = prowlarr_key(os.environ["PROWLARR_CONFIG"])
            prowlarr = Prowlarr(os.environ["PROWLARR_URL"], key)
            sources = SourceSync(prowlarr, store, log,
                                 sonarr_app=os.environ.get("PROWLARR_SONARR_APP", ""))
        except (OSError, ProwlarrError) as e:
            log(f"magnet-automatic: no Prowlarr ({e}); the site list will not decide sources")
    scout = Scout(gate, sonarr, store, log,
                  window_days=float(env("SCOUT_WINDOW_DAYS", "7")),
                  upgrade_every_hours=float(env("SCOUT_UPGRADE_EVERY_HOURS", "6")),
                  stall_hours=float(env("SCOUT_STALL_HOURS", "3")),
                  remove_superseded=env("SCOUT_REMOVE_SUPERSEDED", "true").lower() == "true",
                  first_copy_max_hours=float(env("SCOUT_FIRST_COPY_MAX_HOURS", "4")))
    # Season folders: only with the library mounted (deploy.sh mounts what Sonarr and
    # Plex both see, at Sonarr's paths) and not switched off.
    seasons = None
    library = LibraryMap(os.environ.get("LIBRARY_MAP", ""))
    if library.roots and os.environ.get("SEASON_FOLDERS", "true").lower() == "true":
        px = plex_access()
        seasons = Seasons(sonarr_slow, Plex(*px) if px else None, library, store, log,
                          skip=os.environ.get("SEASON_SKIP", "").split("|"), data_dir=data)
    # Matching a season reads whole seasons and searches at length: the patient client.
    match = None
    if env("SEASON_MATCH", "true").lower() == "true":
        match = SeasonMatch(sonarr_slow, store, log, paused=lambda: store.get("paused", False))
        scout.matching = match.hashes
    # Categories: finished torrents to the NAS folders their category names, copied by
    # the Files relay. Off when deploy.sh found no relay.
    sorter = None
    if os.environ.get("RELAY_URL") and os.environ.get("RELAY_TOKEN"):
        def pairs(spec):
            return dict(p.split("=", 1) for p in (spec or "").split("|") if "=" in p)
        px = plex_access()
        sorter = Sorter(qbit, Relay(os.environ["RELAY_URL"], os.environ["RELAY_TOKEN"]), store, sonarr_slow,
                        library if library.roots else None, relay_map=pairs(os.environ.get("RELAY_MAP")),
                        plex=Plex(*px) if px else None, plex_map=pairs(os.environ.get("PLEX_MAP")),
                        seedbox_map=tuple(env("RELAY_SEEDBOX", "/downloads/=/seedbox/downloads/").split("=", 1)),
                        log=log)
    api = API(gate, sonarr, store, env("API_TOKEN"), (src, dst), plex_access(),
              int(env("SUGGEST_WATCHED_DAYS", "30")), log, sources, scout,
              auto_copy=env("AUTO_COPY", "true").lower() == "true", seasons=seasons,
              remove_after_copy=env("REMOVE_AFTER_COPY", "true").lower() == "true", match=match,
              sorter=sorter, torrents=Torrents(qbit, prowlarr, log),
              stream_guard_status=env("STREAM_GUARD_STATUS", ""))
    if sorter:
        sorter.finder = api.torrents.find
        # Whether Plex will match a Movies or TV download, asked before it is copied.
        if px:
            sorter.matcher = PlexMatch(px[1])
    # The seedbox plan's real room: for the gate's "enough space to start" and for
    # superseeding, which gives way when the room runs short.
    space = SeedboxSpace(qbit, store, Relay(os.environ["RELAY_URL"], os.environ["RELAY_TOKEN"], timeout=900)
                         if os.environ.get("RELAY_URL") and os.environ.get("RELAY_TOKEN") else None, log)
    api.space = space
    gate.free_fn = space.free
    if sorter:
        sorter.space = space
        sorter.reserve = gate.min_free

    if seasons:
        scout.placing = seasons.busy
    threading.Thread(target=gate.run, name="watcher", daemon=True).start()
    threading.Thread(target=api.watch_transfers, name="transfers", daemon=True).start()
    if sources:
        threading.Thread(target=sources.run, name="sources", daemon=True).start()
    threading.Thread(target=scout.run, name="scout", daemon=True).start()
    if sorter:
        threading.Thread(target=sorter.run, name="sorter", daemon=True).start()
    # Moves between the NAS's volumes, which the relay cannot do: each volume it serves
    # is mounted here at its relay path by deploy.sh. Off when none is mounted.
    api.mover = None
    if env("MOVE_ACROSS_VOLUMES", "true").lower() == "true":
        roots = [r for r in (p.split("=", 1)[0] for p in os.environ.get("RELAY_MAP", "").split("|") if "=" in p)
                 if r.startswith("/queue/") and os.path.isdir(r)]
        if roots:
            api.mover = Mover(roots, store, log, streaming=api.streaming,
                              streaming_mbps=float(env("MOVE_STREAMING_MBPS", str(STREAMING_MBPS))))
    threading.Thread(target=space.run, name="space", daemon=True).start()
    # The .nfo files need the sorter (its categories are the library's roots) and the volumes
    # mounted at their relay paths (the mover's), where the files can be read. Off: /v1/nfo is 404.
    nfo = None
    if nfo_enabled() and sorter and api.mover:
        nfo = start_nfo(store, qbit, sorter, api, seasons, library, sonarr, sonarr_slow)
        start_organize(nfo, api)
        start_titles(nfo, api, data)
    if api.mover:                                       # only now: a move that waits for room asks the Trash
        threading.Thread(target=api.mover.run, name="mover", daemon=True).start()
    start_catalogue(store, api, data)
    if seasons:
        threading.Thread(target=seasons.run, name="seasons", daemon=True).start()
    # The play log: every Plex play, once a minute, during streams too; with or without .nfo files.
    px = plex_access()
    item = Plex(*px, timeout=20) if px else None
    api.decider = make_decider(store, data, item, api.catalogue, api.trash)
    if api.mover:
        from .decider.goal import Goals
        api.decider.goals = Goals(store, api.mover.roots, log)
    rows = api.decider.job = make_rows(api.decider)
    if rows:
        threading.Thread(target=rows.run, name="rows", daemon=True).start()
    if px:
        api.tags = make_tags(store, nfo, item)
        plays = PlayLog(store, plex_sessions(*px), log=log, after=api.tags.tick, libraries=api.decider.libraries,
                        details=lambda key: item.get(f"/library/metadata/{key}?includeGuids=1")["Metadata"][0])
        threading.Thread(target=plays.run, name="plays", daemon=True).start()
        fresh = make_fresh(api.decider, nfo, item, plex_sessions(*px), api.tags)
        api.decider.keeping = make_keeping(api.decider, fresh, api.library_move, api.trash)
        if api.decider.keeping:
            threading.Thread(target=api.decider.keeping.run, name="keeping", daemon=True).start()
        start_choose(api.decider, nfo, fresh, api.trash)
        if make_writing(api.decider):
            threading.Thread(target=api.decider.writing.run, name="message", daemon=True).start()
    gate_srv = http.server.ThreadingHTTPServer(("0.0.0.0", int(env("GATE_PORT", "8791"))), gate_handler(gate))
    api_srv = Server(("0.0.0.0", int(env("API_PORT", "8790"))), api_handler(api), log)
    threading.Thread(target=gate_srv.serve_forever, name="gate", daemon=True).start()
    log(f"magnet-automatic: gate on :{gate_srv.server_address[1]}, API on :{api_srv.server_address[1]};"
        f" seedbox login {'present' if qbit.configured else 'NOT SET'};"
        f" season folders {'on, ' + str(len(library.roots)) + ' library folders' if seasons else 'off'};"
        f" moves between volumes {'on, ' + str(len(api.mover.roots)) + ' volumes' if api.mover else 'off'};"
        f" .nfo files {'on' if nfo else 'off'}; organizer {'on' if api.organize else 'off'}")
    api_srv.serve_forever()


if __name__ == "__main__":
    main()
