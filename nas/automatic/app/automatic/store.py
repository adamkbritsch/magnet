"""The gate's memory: what it decided about each torrent, and every transfer asked for."""

import hashlib
import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    hash TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL,            -- held | approved | rejected
    reason TEXT NOT NULL DEFAULT '',
    files TEXT NOT NULL DEFAULT '[]', -- offending paths for a rejection
    source TEXT NOT NULL DEFAULT '',  -- torrent-file | magnet | url | found
    sonarr_marked INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hash TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,             -- running | done | skipped | failed
    command_id INTEGER,
    message TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    hash TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    folder TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS nfo_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,            -- the .nfo's folder, as a relay path
    kind TEXT NOT NULL,
    hash TEXT NOT NULL DEFAULT '',   -- infohash, or the entry key (nfo/queue.py)
    body TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT 'queued',   -- queued | written | waiting | failed
    tries INTEGER NOT NULL DEFAULT 0,
    due REAL NOT NULL DEFAULT 0,
    created REAL NOT NULL, updated REAL NOT NULL,
    UNIQUE (target, kind, hash)
);
CREATE TABLE IF NOT EXISTS plays (       -- every play Plex reported; never pruned (more in PLAY_COLUMNS)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,                    -- when this poll first saw it
    session TEXT NOT NULL DEFAULT '', rating_key TEXT NOT NULL DEFAULT '',
    file TEXT NOT NULL DEFAULT '',       -- the Part file being played
    product TEXT NOT NULL DEFAULT '', platform TEXT NOT NULL DEFAULT '', device TEXT NOT NULL DEFAULT '',
    account TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS titles (      -- the films and shows that were played, by Plex's guid: they outlive the files
    guid TEXT PRIMARY KEY, kind TEXT NOT NULL,       -- movie | show
    title TEXT NOT NULL DEFAULT '', year INTEGER, imdb TEXT NOT NULL DEFAULT '', minutes INTEGER,
    seen REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tags (        -- titles that must stay on the NAS, by Plex's guid; their .nfo files say the same
    guid TEXT NOT NULL, reason TEXT NOT NULL,        -- watching
    start TEXT NOT NULL, until TEXT NOT NULL,        -- the owner's dates; the last day counts
    "by" TEXT NOT NULL, ended REAL,                  -- when the owner ended it
    state TEXT NOT NULL DEFAULT 'waiting',           -- how far it got: decider/tag.py
    folders TEXT NOT NULL DEFAULT '[]', told TEXT NOT NULL DEFAULT '',   -- where the entry was put, and its last day there
    looked REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guid, reason)
);
CREATE TABLE IF NOT EXISTS decider_runs (    -- every request to the AI; after a year only its numbers stay
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL, night TEXT NOT NULL,           -- the owner's date
    job TEXT NOT NULL, part TEXT NOT NULL DEFAULT '',
    connection TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
    versions TEXT NOT NULL DEFAULT '{}',             -- of the guides and the form
    text TEXT NOT NULL DEFAULT '',                   -- the fixed part, by its hash in decider_texts
    why TEXT NOT NULL DEFAULT '',                    -- why it was of no use; '' = it was
    dropped TEXT NOT NULL DEFAULT '[]',              -- what the check left out of a usable answer
    tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0, seconds REAL NOT NULL DEFAULT 0,
    page TEXT, form TEXT, answer TEXT                -- answer NULL: a fault, nothing came back
);
CREATE TABLE IF NOT EXISTS decider_texts (hash TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decider_orders (  -- what a night's row was, beside what the plain rule would have shown
    night TEXT NOT NULL, row TEXT NOT NULL,          -- films | shows
    why TEXT NOT NULL DEFAULT '',                    -- why there was no order; '' = there was
    plain TEXT NOT NULL, ordered TEXT,               -- the front of each: [[id, title, year], ...] and [id, ...]
    PRIMARY KEY (night, row)
);
CREATE TABLE IF NOT EXISTS decider_messages (  -- what the AI wrote to the owner: decider/writing.py
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL, night TEXT NOT NULL,           -- the owner's date
    model TEXT NOT NULL, title TEXT NOT NULL,
    text TEXT NOT NULL, titles TEXT NOT NULL, answers TEXT NOT NULL,     -- [a paragraph, ...], [{"id", "imdb", ...}, ...], [a button's words, ...]
    seen REAL, done REAL,                            -- when it was opened first, and when it was answered or closed
    answer TEXT NOT NULL DEFAULT ''                  -- the button's words; '' with done: they closed it
);
CREATE TABLE IF NOT EXISTS decider_week (    -- what may leave: decider/week.py
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    side TEXT NOT NULL,                              -- leave: may leave | ask: one that stays, and the owner is asked
    guid TEXT NOT NULL, folder TEXT NOT NULL, title TEXT NOT NULL,
    files TEXT NOT NULL,                             -- [{"path", "size"}], as the offload gave them; a yes is to exactly these
    units INTEGER NOT NULL,                          -- films' versions, or seasons
    "by" TEXT NOT NULL,                              -- ai | you
    waits TEXT NOT NULL, why TEXT NOT NULL, codes TEXT NOT NULL,     -- what the room is for (A to D), its line, the rules that gave way
    state TEXT NOT NULL, said TEXT NOT NULL,         -- listed or asked | moving | agreed | going | gone | off | refused, and why
    move INTEGER,                                    -- the library move that takes it out of the owner's own folder first
    at REAL NOT NULL, due REAL NOT NULL,             -- since when these files are on the list, and when they may go by themselves
    looked REAL NOT NULL, agreed REAL NOT NULL DEFAULT 0, changed REAL NOT NULL,
    yes TEXT NOT NULL DEFAULT ''                     -- whose yes it has: you | week
);
CREATE TABLE IF NOT EXISTS nfo_items (
    path TEXT PRIMARY KEY,           -- the .nfo file, relay path
    kind TEXT NOT NULL,              -- movie | show
    redownload INTEGER,              -- NULL until scored
    reason TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0, mtime REAL NOT NULL DEFAULT 0,   -- of the file as last written
    written REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nfo_links (     -- the writer's index of every link, rebuilt per .nfo on each write
    target TEXT NOT NULL, link_id TEXT NOT NULL,
    kind TEXT NOT NULL, covers TEXT NOT NULL DEFAULT '',
    infohash TEXT NOT NULL DEFAULT '', uri TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
    size INTEGER, status TEXT NOT NULL DEFAULT '', odds REAL,
    checked TEXT NOT NULL DEFAULT '', since TEXT NOT NULL DEFAULT '', recheck_until TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (target, link_id)
);
CREATE TABLE IF NOT EXISTS nfo_kept (      -- every link whole, as its .nfo has it: outlives the .nfo and its folder
    target TEXT NOT NULL, link_id TEXT NOT NULL,
    history INTEGER NOT NULL DEFAULT 0, body TEXT NOT NULL,
    gone REAL NOT NULL DEFAULT 0,          -- when its folder was found gone; 0 = it is there
    PRIMARY KEY (target, history, link_id)
);
CREATE TABLE IF NOT EXISTS nfo_ids (       -- the writer's index of each .nfo's ids ("imdb://tt..."), per write
    id TEXT NOT NULL, target TEXT NOT NULL,
    PRIMARY KEY (id, target)
);
CREATE TABLE IF NOT EXISTS nfo_lists (     -- each show's episode list, as last fetched, in Plex's order (nfo/lists.py)
    target TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'none',   -- sonarr | tvmaze | none
    fetched REAL NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
    body TEXT NOT NULL DEFAULT '',         -- the EpisodeList as JSON, with the keys held when it was fetched
    derived TEXT NOT NULL DEFAULT '{}',    -- key -> the missing value Magnet last wrote
    pins TEXT NOT NULL DEFAULT '{}'        -- key -> the missing value the owner set by hand
);
CREATE TABLE IF NOT EXISTS nfo_checks (    -- the check log: every result, never pruned
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded REAL NOT NULL,
    target TEXT NOT NULL, link_id TEXT NOT NULL, infohash TEXT NOT NULL DEFAULT '', units TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, seeders INTEGER NOT NULL, leechers INTEGER NOT NULL, completed INTEGER NOT NULL,
    trackers INTEGER NOT NULL, method TEXT NOT NULL, confirmed INTEGER NOT NULL
);
"""
NFO_ITEM_COLUMNS = {"missing": "TEXT NOT NULL DEFAULT ''"}      # a show's missing episodes, as JSON (nfo/lists.counts)


PLAY_COLUMNS = {                         # what a play became; a row from before them has none of it
    "source": "TEXT NOT NULL DEFAULT 'log'", "account_id": "TEXT NOT NULL DEFAULT ''",
    "section": "TEXT NOT NULL DEFAULT ''",           # Plex's library number
    "kind": "TEXT NOT NULL DEFAULT ''",              # movie | episode | other
    "guid": "TEXT NOT NULL DEFAULT ''",              # the film's, or the show's
    "episode_guid": "TEXT NOT NULL DEFAULT ''", "season": "INTEGER", "episode": "INTEGER",
    "duration_s": "REAL", "reached_s": "REAL",       # how long it is; the furthest point reached
    "watched_s": "REAL NOT NULL DEFAULT 0", "last": "REAL",
}


class Store:
    def __init__(self, path):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._columns("events", {"folder": "TEXT NOT NULL DEFAULT ''"})
            self._columns("nfo_items", NFO_ITEM_COLUMNS)
            self._columns("plays", PLAY_COLUMNS)
            self._columns("titles", {"imdb": "TEXT NOT NULL DEFAULT ''"})

    def close(self):
        with self._lock:
            self._db.close()

    def _columns(self, table, columns):
        """Adds the columns an older database lacks. An older service still works on it: its INSERTs name theirs."""
        have = {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns.items():
            if name not in have:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")

    def _rows(self, sql, args=()):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def _exec(self, sql, args=()):
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur.lastrowid

    # -- decisions ---------------------------------------------------------------
    def decision(self, h):
        rows = self._rows("SELECT * FROM decisions WHERE hash=?", (h.lower(),))
        return rows[0] if rows else None

    def decide(self, h, verdict, name="", reason="", files=(), source="", new_grab=False):
        """new_grab: this is a fresh grab of the hash (Sonarr sent it again), so a
        refusal must be reported to Sonarr again even if an earlier one was."""
        now = time.time()
        h = h.lower()
        old = self.decision(h)
        if old:
            report_again = verdict in ("rejected", "stalled") and (new_grab or old["verdict"] != verdict)
            self._exec("UPDATE decisions SET verdict=?, name=COALESCE(NULLIF(?, ''), name), reason=?, files=?,"
                       " source=COALESCE(NULLIF(?, ''), source), updated=?"
                       + (", sonarr_marked=0, attempts=0" if report_again else "") + " WHERE hash=?",
                       (verdict, name, reason, json.dumps(list(files)), source, now, h))
        else:
            self._exec("INSERT INTO decisions (hash, name, verdict, reason, files, source, created, updated)"
                       " VALUES (?,?,?,?,?,?,?,?)", (h, name, verdict, reason, json.dumps(list(files)), source, now, now))
        if not old or old["verdict"] != verdict:
            self.event(verdict, h, f"{name or h}: {verdict}" + (f" -- {reason}" if reason else ""))

    def set_marked(self, h, marked, attempts):
        self._exec("UPDATE decisions SET sonarr_marked=?, attempts=?, updated=? WHERE hash=?",
                   (marked, attempts, time.time(), h.lower()))

    def rejections(self, limit=100):
        return self._rows("SELECT * FROM decisions WHERE verdict IN ('rejected', 'stalled')"
                          " ORDER BY updated DESC LIMIT ?", (limit,))

    def unmarked_rejections(self):
        # Refused and stalled releases are both reported to Sonarr as failed, so it
        # blocklists them and takes the next best.
        return self._rows("SELECT * FROM decisions WHERE verdict IN ('rejected', 'stalled')"
                          " AND sonarr_marked=0 AND attempts<60")

    def decisions(self):
        return {r["hash"]: r for r in self._rows("SELECT * FROM decisions")}

    # -- transfers ---------------------------------------------------------------
    def add_transfer(self, h, name, command_id):
        now = time.time()
        return self._exec("INSERT INTO transfers (hash, name, status, command_id, created, updated)"
                          " VALUES (?,?,?,?,?,?)", (h.lower(), name, "running", command_id, now, now))

    def fail_transfer(self, h, name, message):
        """A copy that could not even be started, recorded so it is not retried at once."""
        now = time.time()
        return self._exec("INSERT INTO transfers (hash, name, status, command_id, message, created, updated)"
                          " VALUES (?,?,?,?,?,?,?)", (h.lower(), name, "failed", None, message, now, now))

    def retarget_transfer(self, tid, command_id, message=""):
        """The same copy, now waiting on another Sonarr command."""
        self._exec("UPDATE transfers SET command_id=?, message=?, updated=? WHERE id=?",
                   (command_id, message, time.time(), tid))

    def update_transfer(self, tid, status, message=""):
        self._exec("UPDATE transfers SET status=?, message=?, updated=? WHERE id=?", (status, message, time.time(), tid))

    def transfers(self, limit=100):
        return self._rows("SELECT * FROM transfers ORDER BY id DESC LIMIT ?", (limit,))

    def running_transfers(self):
        return self._rows("SELECT * FROM transfers WHERE status='running'")

    def active_transfer(self, h):
        rows = self._rows("SELECT * FROM transfers WHERE hash=? AND status='running'", (h.lower(),))
        return rows[0] if rows else None

    # -- small settings ----------------------------------------------------------
    def get(self, key, default=None):
        rows = self._rows("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def put(self, key, value):
        self._exec("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, json.dumps(value)))

    def update(self, key, fn):
        """Read, change and write one key under the lock: fn(old value or None) -> new value."""
        with self._lock:
            rows = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchall()
            value = fn(json.loads(rows[0]["value"]) if rows else None)
            self._db.execute("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                             "value=excluded.value", (key, json.dumps(value)))
            self._db.commit()
            return value

    # -- events ------------------------------------------------------------------
    def event(self, kind, h, message, folder=""):
        """folder: the title's, when the line is about one. Two titles can share a name."""
        self._exec("INSERT INTO events (at, kind, hash, message, folder) VALUES (?,?,?,?,?)", (time.time(), kind, h, message, folder))
        self._exec("DELETE FROM events WHERE id < (SELECT MAX(id) - 2000 FROM events)")

    def events(self, limit=200):
        return self._rows("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))


    # -- the .nfo queue: producers add rows, only the writer acts on them --------------
    def nfo_enqueue(self, target, kind, hash, body, due=0, over=False):
        """over: a row like it that is done makes way for this one; one still to do is enough."""
        now = time.time()
        with self._lock:
            if over:
                self._db.execute("DELETE FROM nfo_queue WHERE target=? AND kind=? AND hash=? "
                                 "AND state NOT IN ('queued','waiting')", (target, kind, hash))
            cur = self._db.execute(
                "INSERT OR IGNORE INTO nfo_queue (target, kind, hash, body, due, created, updated) "
                "VALUES (?,?,?,?,?,?,?)", (target, kind, hash, json.dumps(body), due, now, now))
            self._db.commit()
            return cur.rowcount == 1

    def nfo_moved(self, src, dest):
        """The number of the last row that moved src to dest; 0 when none is remembered."""
        return self._rows("SELECT COALESCE(MAX(id), 0) AS id FROM nfo_queue WHERE kind='moved' "
                          "AND json_extract(body, '$.src')=? AND json_extract(body, '$.dest')=?", (src, dest))[0]["id"]

    def nfo_ahead(self, target, kind, hash):
        """Puts a row before every other row still to do for its folder."""
        self._exec("UPDATE nfo_queue SET created = MIN(created, (SELECT MIN(created) FROM nfo_queue WHERE target=? "
                   "AND state IN ('queued','waiting')) - 0.001) WHERE target=? AND kind=? AND hash=?",
                   (target, target, kind, hash))

    def nfo_due(self, now, limit, but=()):
        """The rows to do now, oldest first. but: kinds, and reasons of `process` rows, to leave out; they don't
        count towards the limit."""
        marks = ",".join("?" * len(but))
        rows = self._rows("SELECT * FROM nfo_queue WHERE state IN ('queued','waiting') AND due <= ? "
                          f"AND kind NOT IN ({marks}) AND NOT (kind='process' AND "
                          f"COALESCE(json_extract(body,'$.reason'),'') IN ({marks})) "
                          "ORDER BY created, id LIMIT ?", (now, *but, *but, limit))
        for r in rows:
            r["body"] = json.loads(r["body"])
        return rows

    def nfo_add_magnet(self, target, kind, hash, body):
        """A second report of a queued file that knows its torrent: the row gains the magnet.
        A row already written goes back to the writer, which then adds the link."""
        with self._lock:
            rows = self._db.execute("SELECT id, body, state FROM nfo_queue WHERE target=? AND kind=? AND hash=?",
                                    (target, kind, hash)).fetchall()
            if not rows:
                return False
            rid, old, state = rows[0]["id"], json.loads(rows[0]["body"]), rows[0]["state"]
            if old.get("infohash") or not body.get("infohash"):
                return False
            for k in ("infohash", "magnet", "release", "via"):
                if body.get(k):
                    old[k] = body[k]
            back = ", state='queued', due=0, tries=0" if state == "written" else ""
            self._db.execute(f"UPDATE nfo_queue SET body=?, updated=?{back} WHERE id=?",
                             (json.dumps(old), time.time(), rid))
            self._db.commit()
            return True

    def nfo_waiting(self, target, kinds):
        """Is a row of one of these kinds still to do for this folder?"""
        marks = ",".join("?" * len(kinds))
        return bool(self._rows(f"SELECT 1 FROM nfo_queue WHERE target=? AND state IN ('queued','waiting') AND kind IN ({marks}) LIMIT 1",
                               (target, *kinds)))

    def nfo_pending_for(self, path):
        """The arrival / process rows still waiting for this file (a move takes their magnet over)."""
        rows = self._rows("SELECT * FROM nfo_queue WHERE state IN ('queued','waiting') AND kind IN "
                          "('arrival','process') AND (json_extract(body,'$.file')=? OR json_extract(body,'$.path')=?) "
                          "ORDER BY id", (path, path))
        for r in rows:
            r["body"] = json.loads(r["body"])
        return rows

    def nfo_mark(self, ids, state, due=0, bump=None):
        """bump: whether this counts as one of the rows' tries (waiting and failed do, unless told)."""
        if not ids:
            return
        bump = int(state in ("waiting", "failed") if bump is None else bool(bump))
        marks = ",".join("?" * len(ids))
        self._exec(f"UPDATE nfo_queue SET state=?, due=?, tries=tries+?, updated=? WHERE id IN ({marks})",
                   (state, due, bump, time.time(), *ids))

    _PATH_FIELDS = ("file", "path", "src", "dest", "dest_dir")

    def nfo_repath(self, old, new, skip=None):
        """A folder moved from old to new: the rows still to do under it (their target and their
        paths) follow it. A row that lands on one already there gives it its magnet and goes."""
        old, new = old.rstrip("/"), new.rstrip("/")

        def moved(p):
            return new + p[len(old):] if isinstance(p, str) and (p == old or p.startswith(old + "/")) else p
        with self._lock:
            rows = self._db.execute("SELECT * FROM nfo_queue WHERE state IN ('queued','waiting')").fetchall()
            for r in rows:
                body = json.loads(r["body"])
                target, changed = moved(r["target"]), {k: moved(body[k]) for k in self._PATH_FIELDS if k in body}
                if r["id"] == skip or (target == r["target"] and all(body[k] == v for k, v in changed.items())):
                    continue
                body.update(changed)
                try:
                    self._db.execute("UPDATE nfo_queue SET target=?, body=?, updated=? WHERE id=?",
                                     (target, json.dumps(body), time.time(), r["id"]))
                except sqlite3.IntegrityError:
                    there = self._db.execute("SELECT id, body FROM nfo_queue WHERE target=? AND kind=? AND hash=?",
                                             (target, r["kind"], r["hash"])).fetchone()
                    have = json.loads(there["body"])
                    if body.get("infohash") and not have.get("infohash"):
                        have.update({k: body[k] for k in ("infohash", "magnet", "release") if body.get(k)})
                        self._db.execute("UPDATE nfo_queue SET body=?, state='queued', due=0, updated=? WHERE id=?",
                                         (json.dumps(have), time.time(), there["id"]))
                    self._db.execute("DELETE FROM nfo_queue WHERE id=?", (r["id"],))
            self._db.commit()

    def nfo_prune(self, older_than):
        with self._lock:
            cur = self._db.execute("DELETE FROM nfo_queue WHERE state='written' AND updated < ?", (older_than,))
            self._db.commit()
            return cur.rowcount

    # -- the .nfo index ------------------------------------------------------------------
    def nfo_item(self, path):
        rows = self._rows("SELECT * FROM nfo_items WHERE path=?", (path,))
        return rows[0] if rows else None

    def nfo_index(self, path, kind, redownload, reason, size, mtime, missing=""):
        self._exec("INSERT INTO nfo_items (path, kind, redownload, reason, size, mtime, written, missing) "
                   "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET kind=excluded.kind, "
                   "redownload=excluded.redownload, reason=excluded.reason, size=excluded.size, "
                   "mtime=excluded.mtime, written=excluded.written, missing=excluded.missing",
                   (path, kind, redownload, reason, size, mtime, time.time(), missing))

    def nfo_unindex(self, path):
        """A folder that moved or went: its index row goes (its links: nfo_links_set(path, []))."""
        self._exec("DELETE FROM nfo_items WHERE path=?", (path,))

    def nfo_gone(self, path):
        """A folder that is no longer there leaves the index. Its whole links are kept, marked gone."""
        self.nfo_links_set(path, [])
        self.nfo_unindex(path)
        self._exec("UPDATE nfo_kept SET gone=? WHERE target=? AND gone=0", (time.time(), path))

    def nfo_keep(self, target, links):
        """Replace this target's whole links, [(link id, in history, body)], in one transaction."""
        with self._lock:
            with self._db:
                self._db.execute("DELETE FROM nfo_kept WHERE target=?", (target,))
                self._db.executemany("INSERT OR REPLACE INTO nfo_kept (target, link_id, history, body) "
                                     "VALUES (?,?,?,?)", [(target, i, int(h), b) for i, h, b in links])

    def nfo_kept(self, target):
        return self._rows("SELECT * FROM nfo_kept WHERE target=? ORDER BY history, rowid", (target,))

    def nfo_keep_move(self, old, new):
        """The whole links of a moved folder, and of every folder in it, follow it."""
        self._exec("UPDATE OR REPLACE nfo_kept SET target = ? || substr(target, ?) "
                   "WHERE target = ? OR substr(target, 1, ?) = ?",
                   (new, len(old) + 1, old, len(old) + 1, old + "/"))

    def nfo_ids_set(self, target, ids):
        """Replace this target's ids in one transaction (the writer, after each write)."""
        with self._lock:
            with self._db:
                self._db.execute("DELETE FROM nfo_ids WHERE target=?", (target,))
                self._db.executemany("INSERT OR IGNORE INTO nfo_ids (id, target) VALUES (?,?)",
                                     [(i, target) for i in ids])

    def nfo_ids_move(self, old, new):
        """The ids of a moved folder, and of every folder in it, follow it."""
        self._exec("UPDATE OR REPLACE nfo_ids SET target = ? || substr(target, ?) "
                   "WHERE target = ? OR substr(target, 1, ?) = ?",
                   (new, len(old) + 1, old, len(old) + 1, old + "/"))

    def nfo_ids(self, target):
        return [r["id"] for r in self._rows("SELECT id FROM nfo_ids WHERE target=? ORDER BY id", (target,))]

    def imdb_ids(self):
        """The IMDb id of every title that has one, each once."""
        return [r["id"] for r in self._rows("SELECT DISTINCT substr(id, 8) AS id FROM nfo_ids WHERE id LIKE 'imdb://tt%'")]

    def nfo_ids_elsewhere(self, ids, target):
        """The other targets whose .nfo carries any of these ids."""
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = self._rows(f"SELECT DISTINCT target FROM nfo_ids WHERE id IN ({marks}) AND target<>? ORDER BY target",
                          (*ids, target))
        return [r["target"] for r in rows]

    def nfo_list(self, target):
        """A show's episode list row (nfo/lists.py), or None."""
        rows = self._rows("SELECT * FROM nfo_lists WHERE target=?", (target,))
        return rows[0] if rows else None

    def nfo_list_set(self, target, **fields):
        """Sets these columns of a show's row; the others keep what they have."""
        names = list(fields)
        self._exec(f"INSERT INTO nfo_lists (target, {', '.join(names)}) VALUES ({', '.join('?' * (len(names) + 1))}) "
                   f"ON CONFLICT(target) DO UPDATE SET {', '.join(f'{n}=excluded.{n}' for n in names)}",
                   (target, *fields.values()))

    def nfo_list_move(self, old, new):
        self._exec("UPDATE OR REPLACE nfo_lists SET target=? WHERE target=?", (new, old))

    def nfo_lists_again(self):
        """Makes every show's list due now."""
        self._exec("UPDATE nfo_lists SET due=0")

    def nfo_lists_due(self, now, limit):
        """The shows whose list is due: never fetched first, then the oldest."""
        return [r["path"] for r in self._rows(
            "SELECT i.path FROM nfo_items i LEFT JOIN nfo_lists l ON l.target = i.path WHERE i.kind='show' "
            "AND COALESCE(l.due, 0) <= ? ORDER BY COALESCE(l.fetched, 0), i.path LIMIT ?", (now, limit))]

    def nfo_items(self, kind=None):
        if kind is None:
            return self._rows("SELECT * FROM nfo_items ORDER BY path")
        return self._rows("SELECT * FROM nfo_items WHERE kind=? ORDER BY path", (kind,))

    _LINK_COLS = ("link_id", "kind", "covers", "infohash", "uri", "name", "size", "status", "odds", "checked",
                  "since", "recheck_until")
    _LINK_DEFAULTS = {"covers": "", "infohash": "", "uri": "", "name": "", "size": None, "status": "",
                      "odds": None, "checked": "", "since": "", "recheck_until": ""}

    def nfo_links_set(self, target, links):
        """Replace this target's links in one transaction (the writer, after each write)."""
        rows = [(target, *(ln.get(c, self._LINK_DEFAULTS.get(c)) for c in self._LINK_COLS)) for ln in links]
        with self._lock:
            with self._db:
                self._db.execute("DELETE FROM nfo_links WHERE target=?", (target,))
                self._db.executemany(f"INSERT INTO nfo_links (target, {', '.join(self._LINK_COLS)}) "
                                     f"VALUES ({','.join('?' * (len(self._LINK_COLS) + 1))})", rows)

    def nfo_links(self, kind=None, target=None):
        where, args = [], []
        if kind is not None:
            where.append("kind=?")
            args.append(kind)
        if target is not None:
            where.append("target=?")
            args.append(target)
        sql = "SELECT * FROM nfo_links" + (" WHERE " + " AND ".join(where) if where else "")
        return self._rows(sql + " ORDER BY target, link_id", args)

    # -- the check log: every result, never pruned -----------------------------------------
    # -- the play log (never pruned) -----------------------------------------------------
    def play_add(self, at, **fields):
        """The new row's id. fields: columns of plays."""
        names = ", ".join(["at", *fields])
        return self._exec(f"INSERT INTO plays ({names}) VALUES ({', '.join('?' * (len(fields) + 1))})", (at, *fields.values()))

    def play_update(self, play, reached_s, watched_s, last):
        self._exec("UPDATE plays SET reached_s=?, watched_s=?, last=? WHERE id=?", (reached_s, watched_s, last, play))

    def plays(self, since=0):
        return self._rows("SELECT * FROM plays WHERE at>=? ORDER BY id", (since,))

    def played_since(self, guid, at):
        return bool(self._rows("SELECT 1 FROM plays WHERE guid=? AND COALESCE(last, at)>? LIMIT 1", (guid, at)))

    def episode_plays(self, account, since):
        """This account's plays of episodes, oldest first: all of a show's, when one was since then."""
        those = "kind='episode' AND account_id=? AND guid<>'' AND watched_s>0"
        return self._rows(f"SELECT * FROM plays WHERE {those} AND guid IN (SELECT guid FROM plays WHERE {those} AND COALESCE(last, at)>=?) "
                          "ORDER BY at, id", (account, account, since))

    # -- what was asked of the AI ----------------------------------------------------------
    def decider_run_add(self, *, text, versions, dropped=(), **fields):
        """The new row's id. text: the fixed part, kept once."""
        fields |= {"text": hashlib.sha256(text.encode()).hexdigest(), "versions": json.dumps(versions), "dropped": json.dumps(list(dropped))}
        with self._lock:
            with self._db:
                self._db.execute("INSERT OR IGNORE INTO decider_texts VALUES (?,?)", (fields["text"], text))
                return self._db.execute(f"INSERT INTO decider_runs ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
                                        tuple(fields.values())).lastrowid

    @staticmethod
    def _run(row):
        return {**row, "versions": json.loads(row["versions"]), "dropped": json.loads(row["dropped"])}

    def decider_runs(self, job=None, since=0, limit=50):
        """The newest first, without what was asked and answered."""
        return [self._run(r) for r in self._rows(
            "SELECT id, at, night, job, part, connection, model, versions, why, dropped, tokens_in, tokens_out, seconds FROM decider_runs "
            "WHERE at>=? AND (? IS NULL OR job=?) ORDER BY id DESC LIMIT ?", (since, job, job, limit))]

    def decider_run(self, run):
        """One run whole, or None. What is older than a year has None for its texts."""
        rows = self._rows("SELECT * FROM decider_runs WHERE id=?", (run,))
        if not rows:
            return None
        text = self._rows("SELECT body FROM decider_texts WHERE hash=?", (rows[0]["text"],))
        return {**self._run(rows[0]), "text": text[0]["body"] if text else None}

    def decider_nights(self, limit, but):
        """[(night, did it go well), ...], the newest first: something usable came, and it didn't end in a fault.
        but: a job that is no part of a night."""
        return [(r["night"], bool(r["good"] and not r["fault"])) for r in self._rows(
            "SELECT n.night, n.good, r.answer IS NULL fault FROM (SELECT night, SUM(why='') good, MAX(id) last FROM decider_runs "
            "WHERE job<>? GROUP BY night ORDER BY night DESC LIMIT ?) n JOIN decider_runs r ON r.id=n.last ORDER BY n.night DESC", (but, limit))]

    def decider_order_put(self, night, row, why, plain, ordered):
        self._exec("INSERT OR REPLACE INTO decider_orders VALUES (?,?,?,?,?)", (night, row, why, json.dumps(plain), json.dumps(ordered)))

    def decider_orders(self, since):
        """From that night on, the oldest first."""
        return [{**r, "plain": json.loads(r["plain"]), "ordered": json.loads(r["ordered"])} for r in self._rows(
            "SELECT * FROM decider_orders WHERE night>=? ORDER BY night, row", (since,))]

    def decider_week_add(self, **fields):
        names = ", ".join(f'"{k}"' for k in fields)
        return self._exec(f"INSERT INTO decider_week ({names}) VALUES ({', '.join('?' * len(fields))})", tuple(fields.values()))

    def decider_week_set(self, line, **fields):
        self._exec(f"UPDATE decider_week SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), line))

    def decider_week_line(self, line):
        rows = self._rows("SELECT * FROM decider_week WHERE id=?", (line,))
        return rows[0] if rows else None

    def decider_week(self, since=None):
        """The open lines; with since also those that changed from then on."""
        return self._rows("SELECT * FROM decider_week WHERE state NOT IN ('gone', 'off', 'refused') OR changed>=? ORDER BY id",
                          (since if since is not None else float("inf"),))

    def decider_message_add(self, **fields):
        return self._exec(f"INSERT INTO decider_messages ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})", tuple(fields.values()))

    def decider_message_set(self, message, **fields):
        self._exec(f"UPDATE decider_messages SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), message))

    def decider_messages(self):
        """The newest first."""
        return [{**r, **{k: json.loads(r[k]) for k in ("text", "titles", "answers")}} for r in self._rows("SELECT * FROM decider_messages ORDER BY id DESC")]

    def decider_trim(self, before):
        with self._lock:
            with self._db:
                self._db.execute("UPDATE decider_runs SET page=NULL, form=NULL, answer=NULL WHERE at<? AND page IS NOT NULL", (before,))
                self._db.execute("DELETE FROM decider_texts WHERE hash NOT IN (SELECT text FROM decider_runs WHERE page IS NOT NULL)")

    def tags(self):
        return [{**r, "folders": json.loads(r["folders"])} for r in self._rows("SELECT * FROM tags ORDER BY until, guid")]

    def tag_put(self, guid, reason, start, until, by):
        """A new tag or new dates: it is looked at again, and an end by the owner is over."""
        self._exec('INSERT INTO tags (guid, reason, start, until, "by") VALUES (?,?,?,?,?) ON CONFLICT (guid, reason) '
                   'DO UPDATE SET start=excluded.start, until=excluded.until, "by"=excluded."by", ended=NULL, looked=0',
                   (guid, reason, start, until, by))

    def tag_seen(self, guid, reason, state, folders, told, looked):
        self._exec("UPDATE tags SET state=?, folders=?, told=?, looked=? WHERE guid=? AND reason=?",
                   (state, json.dumps(list(folders)), told, looked, guid, reason))

    def tag_end(self, guid, reason, at):
        with self._lock:
            with self._db:
                return self._db.execute("UPDATE tags SET ended=? WHERE guid=? AND reason=? AND ended IS NULL",
                                        (at, guid, reason)).rowcount == 1

    def title_put(self, guid, kind, title, year, imdb, minutes):
        self._exec("INSERT OR REPLACE INTO titles (guid, kind, title, year, imdb, minutes, seen) VALUES (?,?,?,?,?,?,?)",
                   (guid, kind, title, year, imdb, minutes, time.time()))

    def titles(self):
        """{guid: row}."""
        return {r["guid"]: r for r in self._rows("SELECT * FROM titles")}

    def nfo_check_log(self, target, link_id, infohash, units, check):
        self._exec("INSERT INTO nfo_checks (recorded, target, link_id, infohash, units, at, seeders, leechers, "
                   "completed, trackers, method, confirmed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (time.time(), target, link_id, infohash, json.dumps(list(units)), check.at, check.seeders,
                    check.leechers, check.completed, check.trackers, check.method, check.confirmed))

    def nfo_check_history(self, target, link_id):
        rows = self._rows("SELECT * FROM nfo_checks WHERE target=? AND link_id=? ORDER BY id", (target, link_id))
        for r in rows:
            r["units"] = json.loads(r["units"]) if r["units"] else []
        return rows
