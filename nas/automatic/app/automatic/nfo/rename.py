"""New films get the library's own form of name (step1.describe), and the owner can have it done for one film, or
undone. This only decides; the library mover (library_move.py) gives a file its name, checks Plex and undoes it.

A name never gains an HDR or Dolby Vision word that the file's own header does not prove, because what Plex says can
be old. When the header says the opposite of a word the name has, the name stays, and that is reported."""
import hashlib
import os
from dataclasses import replace

from .constants import AUTOMATIC, OWNER, RENAME_GUARD_MAX
from .probe import HEAD_BYTES, evidence, read_header
from .release import HDRS, format_movie_name, parse_release
from .step1 import dv_takes_proof_away
from .writer import attention_clear, attention_post

RENAME_KEY, HALTED_KEY = "nfo.rename", "nfo.rename.halted"
STOPPED_KEY, GUARD_KEY = "nfo-rename-halted", "nfo-rename-guard"        # what the owner is told, by its key


def off(store):
    """Why new films keep their names now, or ""."""
    if not store.get(RENAME_KEY):
        return "renaming new films is switched off"
    halted = store.get(HALTED_KEY)
    return f"renaming new films has stopped: {halted['reason']}" if halted else ""


def _rank(hdr):
    return HDRS.index(hdr) if hdr in HDRS else len(HDRS)            # lower is more specific


def header_words(attrs):
    """(hdr, dv) as a file's header shows them: "HDR10", "HDR", "none" or "" when it doesn't say; True, False or None."""
    profile = attrs.get("dv_profile")
    dv = None if profile is None else profile != "none"
    number = int(profile) if dv and profile.isdigit() else None
    compat = int(attrs["dv_compat"]) if attrs.get("dv_compat", "").isdigit() else None
    transfer = attrs.get("transfer")
    if not transfer or dv_takes_proof_away(dv, number, compat):
        return "", dv
    return {"smpte2084": "HDR10", "arib-std-b67": "HDR"}.get(transfer, "none"), dv


def proven_name(old, new, attrs):
    """(name, why): `new` without the HDR and DV words `old` does not have and the header does not prove. name is
    None, and why says it, when the header contradicts a word of `old`."""
    a, b = parse_release(old), parse_release(new)
    hdr, dv = header_words(attrs)
    if a.dv and dv is False:
        return None, "its name says Dolby Vision, and its video has none"
    if a.hdr in HDRS and hdr == "none" and not dv:
        return None, f"its name says {a.hdr}, and its video is not HDR"
    keep = {}
    if _rank(b.hdr) < _rank(a.hdr) and not (b.hdr == hdr or b.hdr == "HDR10+" and hdr == "HDR10"):
        keep["hdr"] = a.hdr
    if b.dv and not a.dv and not dv:
        keep["dv"] = a.dv
    if not keep:
        return new, ""
    ext = os.path.splitext(new)[1]
    if format_movie_name(b, ext) != new:                            # its words can't be taken out one by one
        return None, "its header does not prove the HDR or Dolby Vision that Plex tells of"
    return format_movie_name(replace(b, **keep), ext), ""


def name_for(old, new, header):
    """proven_name's answer for a file. header() -> what header_of tells; asked only when HDR or Dolby Vision is in a
    name."""
    a, b = parse_release(old), parse_release(new)
    if a.hdr in HDRS or b.hdr in HDRS or a.dv or b.dv:
        return proven_name(old, new, header())
    return new, ""


def header_of(path):
    """What the start of a file on disk shows of its video; {} for one that is not Matroska."""
    with open(path, "rb") as f:
        return evidence(read_header(f.read(HEAD_BYTES)))


class Renamer:
    def __init__(self, store, paths, mover, log=print):
        """mover: the LibraryMove."""
        self.store, self.paths, self.mover, self.log = store, paths, mover, log

    def offer(self, folder, file, new, by, keeps=None):
        """The writer has described this file of a film's folder: `new` is the name it should have, or None, with why
        it keeps its own in `keeps`. by: AUTOMATIC for one that has just arrived, OWNER when the owner asked."""
        if by == AUTOMATIC and (off(self.store) or self._too_many()):
            return
        if not new:
            self.store.event("nfo_name", "", f"{folder}/{file} keeps its name: {keeps or 'nothing says what it is'}")
            return
        old = file
        name, why = name_for(old, new, lambda: self._header(f"{folder}/{old}"))
        key = "nfo-name-" + hashlib.sha1(f"{folder}/{old}".encode()).hexdigest()[:8]
        if not name:
            attention_post(self.store, key, f"{old} keeps its name", f"{why[0].upper()}{why[1:]}. It is in {folder}.")
            return
        attention_clear(self.store, key)
        if name != old:
            self.mover.enqueue_names(folder, {old: name}, by)
        elif by == OWNER:
            self.store.event("nfo_name", "", f"{folder}/{old} has its name already")

    def _header(self, path):
        try:
            return header_of(self.paths.to_disk(path) or "")
        except OSError as e:
            self.log(f"nfo: {path} could not be read for its name: {e}")
            return {}

    def _too_many(self):
        """More new films than ever arrive at once are a mistake somewhere: none gets a name until it is looked at."""
        waiting = sum(1 for j in self.mover.names() if j["by"] == AUTOMATIC and j["state"] in ("queued", "running"))
        if waiting < RENAME_GUARD_MAX:
            return False
        why = f"more than {RENAME_GUARD_MAX} files were to get a new name at once"
        self.store.put(HALTED_KEY, {"reason": why, "at": self.mover.clock()})
        self.store.event("nfo_rename_guard", "", why)
        attention_post(self.store, GUARD_KEY, "Renaming new films has stopped",
                       f"{why[0].upper()}{why[1:]}. None of them does until renaming is switched on again.")
        return True

    def undo(self, path):
        """The names of this folder's last rename back, as a rename of its own; or, with the path of one of its videos, that file's
        name alone. Returns {"id": it}."""
        path = str(path).rstrip("/")
        folder, _, file = path.rpartition("/")
        last = next((j["name"] for j in self.mover.names(path) if j["state"] == "moved"), None)
        if last:
            folder = path
        else:
            last = next(({old: new} for j in self.mover.names(folder) if j["state"] == "moved" for old, new in j["name"].items() if new == file), None)
        if not last:
            raise ValueError("no rename of files in this folder is remembered")
        return self.mover.enqueue_names(folder, {new: old for old, new in last.items()}, OWNER)
