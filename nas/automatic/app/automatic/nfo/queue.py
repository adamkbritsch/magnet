"""Builders for the .nfo queue's rows. Each returns (target, kind, hash, body); producers pass it to
Store.nfo_enqueue, and only the writer acts on the rows.

The target is the .nfo's folder: a movie's `Title (Year)` folder or a show's folder (Roots works
it out). A loose movie file has none: its rows use the file's own folder, with body["loose"] = True.

A file row (arrival, process, moved, removed) is keyed by the file, not the torrent: a season
pack's files are separate rows, and the sorter, the relay watcher and a Mac note about one file
are one row. A retry of the same file is no new row; a replaced file (new size or mtime) is."""
import hashlib
from dataclasses import asdict

from .magnets import public_magnet


def file_key(relpath, size, mtime):
    return hashlib.sha1(f"{relpath}|{size}|{mtime}".encode()).hexdigest()[:16]


def _rel(target, path):
    base = target.rstrip("/") + "/"
    return path[len(base):] if path.startswith(base) else path


def _body(loose, **fields):
    if loose:
        fields["loose"] = True
    return fields


# ---- W1 kinds ----------------------------------------------------------------------------
def arrival(target, file, infohash, magnet, release, via, replaced=False, size=0, mtime=0, loose=False):
    return target, "arrival", file_key(_rel(target, file), size, mtime), _body(
        loose, file=file, infohash=infohash or "",
        magnet=public_magnet(infohash, release, magnet) if magnet else "", release=release or "", via=via,
        replaced=replaced, size=size, mtime=mtime)


def moved(target, src, dest, is_dir, replaced=False, size=0, mtime=0, loose=False, named=False):
    # named: the new name was made from the entry itself, which so keeps everything else.
    # Keyed by both ends, so moving a file back to where it was is a new row.
    key = file_key(f"{_rel(target, src)}>{_rel(target, dest)}", size, mtime)
    body = _body(loose, src=src, dest=dest, is_dir=is_dir, replaced=replaced, size=size, mtime=mtime)
    return target, "moved", key, {**body, "named": True} if named else body


def removed(target, path, size=0, mtime=0, loose=False):
    return target, "removed", file_key(_rel(target, path), size, mtime), _body(loose, path=path, size=size,
                                                                               mtime=mtime)


def expect(target, src, dest_dir, dest_name, infohash):
    return target, "expect", infohash, {"src": src, "dest_dir": dest_dir, "dest_name": dest_name or "",
                                        "infohash": infohash}


def process(target, path, reason, size=0, mtime=0, loose=False):
    return target, "process", file_key(_rel(target, path), size, mtime), _body(loose, path=path, reason=reason,
                                                                               size=size, mtime=mtime)


DESCRIBED = 3       # raise it when a file's description gains something: again() then brings every file once more


def again(target, path, size=0, mtime=0, loose=False):
    """A file already written, described once more under this version of the description."""
    return target, "process", f"v{DESCRIBED}:" + file_key(_rel(target, path), size, mtime), \
        _body(loose, path=path, reason="again", size=size, mtime=mtime)


NAME = "name"
MANUAL = "manual"   # the owner has a title done over: described again, its links left as they are


def name(target, path, stamp):
    """The owner wants this film's file named as its .nfo describes it. Asked again (another stamp), it is a new row."""
    key = f"name@{stamp}:" + file_key(_rel(target, path), 0, 0)
    return target, "process", key, _body(False, path=path, reason=NAME)


def refresh(target, path, size=0, mtime=0, by_hand=False):
    """A file written from its name alone that Plex's index now lists: once more, with its streams.
    Its own key, so the file's first row (written) does not swallow it, and it comes once. by_hand: it ends a
    job of the owner's."""
    return target, "process", "plex:" + file_key(_rel(target, path), size, mtime), \
        _body(False, path=path, reason=MANUAL if by_hand else "plex-listed", size=size, mtime=mtime)


def reread(target, nfo_path, size=0, mtime=0):
    return target, "reread", file_key(_rel(target, nfo_path), size, mtime), {"path": nfo_path, "size": size,
                                                                             "mtime": mtime}


# ---- W6 kinds ----------------------------------------------------------------------------
def episodes(target, why):
    """A show whose episode list, or whose other folder, changed: its missing entries are worked out again.
    why: what changed and when, so that each change is one row."""
    return target, "episodes", why, {}


def mark(target, at, cuts=None, wanted=None):
    """What the owner decided about a show: cuts "kept" (merged cuts: no episode is looked for) or "", wanted a
    covers list ("" = every episode). None leaves it as it is."""
    body = {k: v for k, v in (("cuts", cuts), ("wanted", wanted)) if v is not None}
    return target, "mark", f"{at}:{cuts}:{wanted}", {**body, "at": at}


# ---- the owner's own word on a link --------------------------------------------------------
OWNER_KINDS = ("mark", "remove_link", "put_back", "choose", "links")     # what the owner decided: it waits for a first file


def links(target, at, edit):
    """The owner's whole edited list (arrange.edit): {"remove", "put_back", "add": [link], "order": {list: [infohash]}, "sort": [list]}."""
    return target, "links", at, dict(edit, at=at)


def remove_link(target, infohash, at):
    """The owner took it off: kept in the .nfo with the date, and used or found again only once they put it back."""
    return target, "remove_link", f"{infohash}@{at}", {"infohash": infohash, "at": at}


def put_back(target, infohash, at):
    return target, "put_back", f"{infohash}@{at}", {"infohash": infohash, "at": at}


def choose(target, unit, infohash, at, file="", link=None):
    """The link the owner wants first for a film (unit "", file: for one copy of it), a whole show ("all"), a season or an
    episode; infohash "": Magnet's own pick again. link: the link itself, for one the .nfo may not have."""
    return target, "choose", f"{at}:{unit}:{file}:{infohash}", {"unit": unit, "infohash": infohash, "file": file, "link": link,
                                                                              "at": at}


# ---- W4 kinds ----------------------------------------------------------------------------
def link(target, unit, link):
    # A known record of a master's source with no torrent (P9) has no infohash: keyed by its file,
    # so two of them in one folder are two rows.
    key = link.get("infohash", "") or f"made_from:{link.get('for_file', '')}"
    return target, "link", key, {"unit": unit, "link": link}


def check(target, infohash, check, status, odds):
    return target, "check", f"{infohash}@{check.at}", {"infohash": infohash, "check": asdict(check),
                                                        "status": status, "odds": odds}


def keep(target, keep, stamp):
    """This folder's title stays on the NAS (doc.Keep); it replaces the entry with the same reason. A stamp of its
    own puts an entry back that was written before and is gone."""
    return target, "keep", f"{keep.reason}@{stamp}", {"reason": keep.reason, "keep": asdict(keep)}


def unkeep(target, reason, stamp):
    return target, "keep", f"{reason}@{stamp}", {"reason": reason, "keep": None}


def abandon(target, infohash, reason, since, recheck_until, fake=False):
    """fake: its files say that it is no release at all, so it goes even where the owner chose it."""
    return target, "abandon", f"{infohash}@{since}", {"infohash": infohash, "reason": reason, "since": since,
                                                       "recheck_until": recheck_until, **({"fake": True} if fake else {})}


def evidence(target, infohash, payload):
    """A W4 finding for what a link's name left out (W4 Task 21): payload {"name", "attrs":
    {attr: {"value", "source"}}, "at"[, "covers": what a pack's file list holds]}. Keyed by infohash and time, so a
    repeat is one row."""
    h = (infohash or "").lower()
    return target, "evidence", f"{h}@{payload.get('at', '')}", {"infohash": h, **payload}


def rejudge(target, infohash, match, rules, states=None):
    """A link an older version of the match rules chose, judged by today's: still a match. states: match_detail's,
    or None to leave the link's own."""
    h = (infohash or "").lower()
    return target, "rejudge", f"{h}@{rules}", {"infohash": h, "match": match, "rules": rules, "states": states}


def search(target, unit, last, result, next, rules=None):
    return target, "search", f"{unit}@{last}", {"unit": unit, "last": last, "result": result, "next": next,
                                                "rules": rules}
