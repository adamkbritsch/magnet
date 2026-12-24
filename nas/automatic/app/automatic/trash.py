"""The Trash: a title its owner doesn't want any more leaves Plex, waits thirty days in its volume's magnet-trash folder, and
is then deleted for good by the remover. Until then the owner can put it back or have it deleted now.

Nothing here picks a title, and no timer here puts one in. The owner does, and so does the week's list (decider/week.py):
with the owner's yes to a line, or without one at its stage "auto" only. A yes covers what the question named, every copy of the
title with its exact files, so it carries the question's own checksum; when anything has changed since, it is asked again.
The library mover does the moving (streams first, its journal, its way back), and may wait for hours. As long as it has begun
with none of a title's folders, that yes can be taken back, and right before it begins it asks whether the yes still holds.
What is deleted is the list from that yes.
Whatever isn't as it was stops the thirty days for that title, and it waits for the owner. The thirty days are days in which the
service ran, for only then could the owner have it put back.
The Trash gives way to what is new: when a copy doesn't fit on a volume, or less is free there than every volume keeps, the
oldest in that volume's trash folder are deleted before their time, as many as it takes. Only titles whose folders all came from
automated folders: what the owner took out of their own has all of its thirty days.
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager, suppress
from datetime import datetime, timezone

from .library_move import NFO_MOVIE, NFO_SHOW, Refused, exact_files, first_change, trash_of
from .nfo.paths import overlap
from .nfo.release import is_visionary_master
from .nfo.subtitles import idx_tracks
from .nfo.writer import attention_clear, attention_post
from .sorter import _is_automated_folder

ITEMS_KEY, ID_KEY, DEPARTED_KEY, HOME_KEY, LOOK_KEY = "trash.items", "trash.id", "trash.departed", "trash.home", "trash.ticked"
SHORT_KEY = "trash.short"
DAYS, DAY = 30, 86400
SANE, PAUSE_S = 1577836800, 3600        # the start of 2020: a clock before that was never set. PAUSE_S: longer between two looks is time off
HOME_DAYS = 56                  # how long a no keeps a title (decider/week.py): after that nobody needs to know that it came home
DEPARTED = 500                  # titles that have left, as many as are remembered
TOLD_S = 2 * DAY                # how long a move into it that didn't work is shown
EVERY_S = 60
FRESH_S = 15 * 60               # who needs room asks again before that; after it nobody does any more
SPARE = 1000 ** 3               # an import that leaves less than this doesn't fit
OWN_UPSCALE = "This is your own upscale. Once it's deleted, it has to be made again."
TWO_TRACKS = "One of its subtitle files holds more than one language. After Put Back, Plex may show only one of them."
NO_STOP = "it can't be stopped any more: once it is in the Trash, use Put Back there"
NOT_WAITING = "nothing of it waits for the Trash"
AWAY, GONE = "its volume is not there now", "its folder is not there any more"
UNREAD = "its folder can't be read now"
OFF = "the Trash is off"


@contextmanager
def later(store, key, now):
    """For dates that only count time in which the service ran and its clock was set; to be asked at every look. It gives a function (a date,
    the whole time that led to it) -> that date now, or None while the clock isn't set: then nothing is due. The dates go on by what lies
    between two looks when that is more than an hour, or when there was no clock in between. A clock that goes back makes none earlier.
    A date from an unset clock has its whole time from now, and so has one that was over before the first look there ever was.
    The look is written down last, when the dates are: after a cut they are later still, and never too early."""
    last = store.get(key) or {}
    if now < SANE:
        yield None
        return store.put(key, {**last, "set": False})
    off = max(now - last.get("at", now), 0)
    if off <= PAUSE_S and last.get("set", True):
        off = 0
    yield lambda date, whole: now + whole if date < SANE or date <= now and "at" not in last else date + off
    store.put(key, {"at": now, "set": True})


def import_room(sonarr, paths, trash):
    """(ids of Sonarr's shows, bytes) -> whether the Trash makes room on the volume where an import of theirs goes. One that fits goes
    at once: when less than the floor is left then, the Trash frees that again by itself."""
    def asks(shows, size):
        for one in shows:
            show = sonarr.get(f"series/{one}")
            folder = paths.from_sonarr(show.get("path"))
            if folder and trash.make_room([] if trash.fits(folder, size) else [folder], size, show.get("title") or "a new episode"):
                return True
        return False
    return asks


class Trash:
    def __init__(self, store, paths, roots, mover, remove, *, libraries, streaming, log=print, clock=time.time,
                 zone=timezone.utc, read=lambda folder: None, on=True):
        """mover: library_move.LibraryMove. remove: removals.Removals. libraries: () -> the folders Plex's libraries read,
        as Plex calls them. zone: the owner's. read(folder) -> its .nfo's document. on: False when it is switched off. Then this
        only takes back what waits for it, now and when the mover asks."""
        self.store, self.paths, self.roots, self.mover, self.remove = store, paths, roots, mover, remove
        self.libraries, self.streaming, self.log, self.clock = libraries, streaming, log, clock
        self.zone, self.read, self.on = zone, read, on
        self.week = lambda: None                        # the week.Week, which is made after this
        self.floor, self.free = 0, lambda disk: shutil.disk_usage(disk).free        # bytes that every volume keeps free, and what one has
        self._wanted = {}                               # {(trash folder, title): (bytes that have to be free there, when it was asked)}
        self._lock, self._wake = threading.RLock(), threading.Event()
        self._items = list(store.get(ITEMS_KEY) or [])
        self.removing = None                            # the folder the remover has now
        for item in self._items if not on else ():
            with self._alone(item):
                self._switched_off(item)
        for item in self._items if on else ():          # a restart came before the mover heard of these
            if item["state"] == "moving" and item["move"] is None:
                try:
                    self._go(item)
                except Exception as e:                  # tick() asks again
                    log(f"trash: {item['from']}: {type(e).__name__}: {e}")

    # -- asking ----------------------------------------------------------------------------
    @contextmanager
    def asking(self):
        """Nothing else happens in the Trash between two questions, and its worker looks right after."""
        with self._lock:
            yield
        self._wake.set()

    def answer(self, method, body):
        """(status, answer) for /v1/trash."""
        if method == "GET":
            return 200, self.view()
        if method != "POST":
            return 404, {"error": "no such endpoint"}
        do = {"in": self.put_in, "stop": self.stop, "back": self.put_back, "now": self.delete_now}.get(body.get("do"))
        if not do:
            return 400, {"error": '"do" is in, stop, back or now'}
        try:
            with self.asking():
                got = do(str(body.get("folder") or "").rstrip("/"), body.get("confirm"))
        except Refused as e:
            return 409, {"error": without_paths(str(e))}
        except OSError as e:
            self._said(f"{body.get('folder')}: {type(e).__name__}: {e}")
            return 409, {"error": UNREAD}
        return 200 if got["state"] in ("ask", "called off") else 202, got

    def view(self):
        """lists: the question of a delete names each file."""
        with self._lock:
            items = [{**_seen(i), **({"why": halves} if (halves := self.halves(i)) else {})} for i in self._items]
        try:
            off = without_paths(self._shown_in_plex(sorted({trash_of(r) for r in self._roots()})))
        except Exception as e:
            self._said(f"the library folders: {type(e).__name__}: {e}")
            off = "which library folders there are can't be read now"
        return {"days": DAYS, "off": off, "lists": True, "items": items}

    def items(self):
        with self._lock:
            return [dict(i) for i in self._items]

    def departed(self):
        """What has left through it, the newest first, also what it has deleted since. bytes: of its
        folders that were in here when it left; None for one from before that was kept."""
        return {"titles": [{**{k: e[k] for k in ("title", "year", "kind", "at", "by", "why")}, "bytes": e.get("bytes")}
                           for e in reversed(self.store.get(DEPARTED_KEY) or [])]}

    def question(self, folder):
        """(what is asked before this title goes, {each of its folders: its exact files}). Refused when it can't go."""
        name, copies = os.path.basename(folder), self._copies(folder)
        for c in copies:
            if any(i["from"] == c and i["state"] in ("moving", "going back") for i in self._items):
                raise Refused("it is on its way already")
        if shown := self._shown_in_plex([trash_of(c) for c in copies]):
            raise Refused(shown)
        lists = {c: self._list(c) for c in copies}
        files = [(c, f) for c in copies for f in lists[c]]
        tracks = any(f["path"].lower().endswith(".idx") and idx_tracks(self._disk(f"{c}/{f['path']}")) > 1
                     for c, f in files)
        warnings = self._two_titles(copies) + [OWN_UPSCALE] * any(is_visionary_master(f["path"]) for _, f in files) + [TWO_TRACKS] * tracks
        return {**_question("in", name, lists), "warnings": warnings}, lists

    def _two_titles(self, copies):
        """A warning when the .nfo files of folders of one name are of different titles."""
        named = {}
        for c in copies:
            if doc := self._doc(c):
                named.setdefault((doc.title, doc.year), f"{doc.title}{f' ({doc.year})' if doc.year else ''} in {_place(c)}")
        return [f"Two different titles have folders of this name: {', and '.join(named.values())}. A yes is to both."] if len(named) > 1 else []

    def _copies(self, folder):
        """This folder and every other one of the title. Refused when it is no title's own."""
        kind = next((k for k in (self.roots().tv, self.roots().movies) if os.path.dirname(folder) in k), None)
        name = os.path.basename(folder)
        if not kind or name in ("", ".", ".."):
            raise Refused("only a title's own folder in a Movies or TV library folder can go to the Trash")
        return [folder] + [f"{r}/{name}" for r in kind if f"{r}/{name}" != folder and os.path.isdir(self._disk(f"{r}/{name}"))]

    def put_in(self, folder, confirm=None, by="you", why="", own=False):
        """Without a yes to exactly this: what is asked. With it: the moves begin. by: "you", or "week" for one that leaves
        by itself. why: in words, "" when the owner only said so. own: it came out of one of the owner's own folders for this, though
        it is in an automated one now."""
        plan, lists = self.question(folder)
        if confirm != plan["confirm"]:
            return plan
        ids, had = [self._next_id() for _ in lists], self._items
        new = [{"id": id, "with": ids[0], "title": plan["title"], "from": c, "folder": None, "state": "moving",
                "list": files, "move": None, "back": None, "at": self.clock(), "until": None, "why": "",
                "by": by, "reason": why, "own": own, **self._named(c)}
               for id, (c, files) in zip(ids, lists.items())]
        self._items = [i for i in had if not (i["from"] in lists and i["state"] == "not moved")] + new
        try:
            self._save()                                # written down first: a restart must not lose one that moves
        except Exception:
            self._items = had                           # the owner is told that it failed, so nothing may go
            raise
        for item in new:
            try:
                self._go(item)
            except Refused as e:
                if item is new[0]:
                    self._items = [i for i in self._items if i["id"] not in ids]
                    self._save()
                    raise
                item.update(state="not moved", why=str(e))
                self._save()
                self._told(item, item["why"])
            except Exception as e:                      # tick() asks again
                self._said(f"{item['from']}: {type(e).__name__}: {e}")
                continue
            self._said(f"{item['from']}: " + (item["why"] or f"on its way to the Trash, {len(item['list'])} files"))
        return {"state": "moving", "title": plan["title"]}

    def _go(self, item):
        """Asks the mover, which knows each stay by its name: asked twice, it is still one move."""
        by = "the owner" if item["by"] == "you" else "the week's list"
        item["move"] = self.mover.enqueue(item["from"], by, to="trash", name=_stay(item), files=item["list"])["id"]
        self._save()

    def waits(self, item):
        """The mover has not begun with this one, has put it off again, or won't take it. When it won't because the folder is in the Trash
        already, _follow finds out."""
        if item["state"] != "moving" or item["move"] is None:
            return item["state"] == "moving"
        state = (self.mover.view(item["move"]) or {}).get("state")
        return state == "queued" or state == "refused" and (
            self.at_home(item) or not os.path.lexists(self._disk(f"{trash_of(item['from'])}/{_stay(item)}")))

    def halves(self, item):
        """For a title of several folders of which some didn't go: what is in the Trash and until when, and what stayed. Else ""."""
        with self._lock:
            its = [i for i in self._items if yes_of(i) == yes_of(item)]
        left, stayed = [i for i in its if i["folder"]], [i for i in its if i["state"] == "not moved"]
        if not left or not stayed:
            return ""
        until = lambda i: f" until {self._day(i['until'])}" if i["state"] == "in" and i["until"] >= SANE else ""
        return "; ".join([f"what was in {_place(i['from'])} is " + ("on its way back" if i["state"] == "going back" else "in the Trash" + until(i)) for i in left]
                         + [f"what is in {_place(i['from'])} stayed: {without_paths(i['why'])}" for i in stayed])

    def at_home(self, item):
        """Whether its old folder is there, as far as the disk says so."""
        try:
            return self._lies(item["from"])
        except OSError:
            return False

    def _those(self, folder):
        """The yes that this folder of a title is on its way with: all of its items, as long as one of them is on its way."""
        moving = {yes_of(i) for i in self._items if i["state"] == "moving"}
        its = sorted((i for i in self._items if i["from"] == folder), key=lambda i: i["state"] != "moving")
        yes = next((yes_of(i) for i in its if yes_of(i) in moving), None)
        return [i for i in self._items if yes is not None and yes_of(i) == yes]

    def call_off(self, folder):
        """Takes back the yes that this folder of a title waits with: each folder of it stays where it is, and the Trash forgets that yes.
        False, and nothing is changed: one of them has begun already, or nothing waits."""
        with self.asking():
            those = self._those(folder)
            if not those or not self.mover.call_off({_stay(i): i["move"] for i in those if i["state"] != "not moved"}):
                return False
            self._items = [i for i in self._items if i not in those]
            self._save()
            self._said(f"{folder}: taken back before it began")
        return True

    def ask_again(self, folder):
        """The mover's question right before it begins with this folder, while it holds no lock: does the yes still hold? The week looks at its
        line once more, and takes the yes back itself when it doesn't. Then the mover finds the move refused. Why it has to wait, or ""."""
        with self._lock:
            those = self._those(folder)
            for item in those if not self.on else ():   # it had begun before the switch, and was put off again
                self._switched_off(item)
            folders = {i["from"] for i in those if self.on}
        if not folders:                                 # taken back this very moment, or just now
            return ""
        if not (week := self.week()):
            return "the week's list isn't there yet"
        week.ask_again(folders)                         # not under the lock: the week has its own first, and then asks for this one
        return ""

    def _switched_off(self, item):
        """The Trash is off: what waits for it stays where it is. What the mover has begun with goes on to its end, and so does each way back."""
        if self.waits(item) and self.mover.call_off({_stay(item): item["move"]}, OFF):
            why = item["move"] is not None and self.mover.view(item["move"])["error"] or OFF     # refused before that: its own reason
            item.update(state="not moved", why=why, at=self.clock())
            self._save()
            self._said(f"{item['from']}: it did not begin: {why}")
            self._told(item, why)

    def stop(self, folder, confirm=None):
        """The owner's own word for it, and as good as Put Back. folder: the title's own, as "from" has it."""
        there, those = [i for i in self._items if i["from"] == folder and i["state"] != "not moved"], self._those(folder)
        if not there:
            raise Refused(NOT_WAITING)
        if not self.call_off(folder):
            raise Refused(NO_STOP)
        for i in those:
            self._home(i["from"])
        return {"state": "called off", "title": there[-1]["title"]}

    # -- what is home again ----------------------------------------------------------------
    def came_home(self):
        """The folders of titles the owner had put back, until stays_now(). The week gives them the tag of a no: it knows titles, and the
        Trash knows folders alone."""
        return [h["folder"] for h in self.store.get(HOME_KEY) or []]

    def stays_now(self, folder):
        self.store.update(HOME_KEY, lambda had: [h for h in had or [] if h["folder"] != folder])

    def _home(self, folder):
        until = self.clock() + HOME_DAYS * DAY
        self.store.update(HOME_KEY, lambda had: [*(h for h in had or [] if h["folder"] != folder), {"folder": folder, "until": until}])

    def changed(self, folder):
        """Whether the title that this folder waits with isn't what the yes was to any more: another file, or one more folder of it. What
        can't be read now is no change: the mover looks once more before it begins."""
        with self._lock:
            those = self._those(folder)
            try:
                return bool(those) and (not set(self._copies(folder)) <= {i["from"] for i in those}
                                        or any(first_change(i["list"], self._list(i["from"])) for i in those if i["state"] == "moving"))
            except Refused:
                return True
            except OSError:
                return False

    def held_back(self, folder):
        """Why one of several folders of the yes that this one waits with won't go, or ""."""
        with self._lock:
            those = self._those(folder)
            jobs = [self.mover.view(i["move"]) or {} for i in those if i["state"] == "moving" and i["move"] is not None]
        why = [i["why"] for i in those if i["state"] == "not moved"] + [j["error"] for j in jobs if j.get("state") == "refused"]
        return f"one of its folders can't go: {without_paths(why[0])}" if why and len(those) > 1 else ""

    def put_back(self, folder, confirm=None):
        item = self._in_it(folder)
        item.update(back=self.mover.enqueue(folder, "the owner", to="back", journal=item["move"])["id"], state="going back",
                    why="")
        item.pop("early", None)
        self._save()
        self._said(f"{folder}: on its way back to {item['from']}")
        return {"state": "going back", "title": item["title"]}

    def delete_now(self, folder, confirm=None):
        item = self._in_it(folder)
        files = self._list(folder)
        plan = _question("now", item["title"], {folder: files})
        if confirm != plan["confirm"]:
            return plan
        item.update(list=files, state="deleting", why="")
        item.pop("early", None)
        self._save()
        self._said(f"{folder}: to be deleted now")
        return {"state": "deleting", "title": item["title"]}

    def _in_it(self, folder):
        item = next((i for i in self._items if folder and i["folder"] == folder), None)
        if not item:
            raise Refused("that is not in the Trash")
        if item["state"] == "going back":
            raise Refused("it is on its way back already")
        if self.removing == folder:
            raise Refused("it is being deleted now")
        if not self._mounted(folder):
            raise Refused(AWAY)
        if gone := self._is_gone(item):
            raise Refused(gone)
        return item

    # -- room for what is new --------------------------------------------------------------
    def make_room(self, folders, size, title):
        """For something new of so many bytes that has to go to one of these folders. Whether room is being made for it: it has to
        wait then, and to ask again until it fits. False when it fits already, or when all that waits here isn't enough: then
        nothing is deleted for it, from now on. No folders: it has its room, or isn't coming any more."""
        if not self.on:
            return False
        title = title.replace("/", "-")                 # what the owner reads has no paths in it: without_paths()
        with self._lock:
            had, free = {bin for bin, what in self._wanted if what == title}, {}
            for bin in had:
                del self._wanted[bin, title]
            for bin in {trash_of(f) for f in folders}:
                with suppress(OSError):
                    if self._mounted(bin):
                        free[bin] = self.free(self._disk(bin))
            if any(got >= size + self.floor for got in free.values()):
                return False
            for bin in sorted(free, key=lambda b: (b not in had, -free[b], b)):
                if self._early(bin, free[bin], size + self.floor, title):
                    self._wake.set()
                    return True
        return False

    def fits(self, folder, size):
        """Whether so many bytes fit on this folder's volume, whatever has to be free there. True when nobody knows."""
        with suppress(OSError):
            return self.free(self._disk(trash_of(folder))) >= size + SPARE
        return True

    def _early(self, bin, free, want, title):
        """Lets the oldest in this trash folder go, until as much is free as is wanted. title: what it is for; "": for the floor, which
        takes whatever may go."""
        here = [i for i in self._items if i["folder"] and trash_of(i["folder"]) == bin]
        short, going = want - free - sum(self._frees(i) for i in here if i["state"] == "deleting"), []
        for item in sorted((i for i in here if i["state"] == "in"), key=_oldest_first):
            if short <= 0:
                break
            if self._may_go_early(item) and self._whole(item) and (frees := self._frees(item)):
                going.append(item)
                short -= frees
        if short > 0 and title:
            return False
        self._wanted[bin, title] = (want, self.clock())
        for item in going:
            item.update(state="deleting", early=title)
            self._said(f"{item['folder']}: to be deleted early: {f'room for {title}' if title else 'too little is free there'}")
        self._save()
        return True

    def _owners(self, item):
        """Whether a folder of this title in the Trash came from one of the owner's own folders."""
        return any(i.get("own") or not _is_automated_folder(os.path.dirname(i["from"])) for i in self._of_its_title(item))

    def _of_its_title(self, item):
        """It, the other folders of its yes, and those of its name from another yes."""
        return [i for i in self._items if yes_of(i) == yes_of(item) or i["title"] == item["title"]]

    def _may_go_early(self, item):
        """It is none of the owner's own, and no folder of the same title is on its way or waits for the owner."""
        return not self._owners(item) and all(i["state"] in ("in", "deleting") for i in self._of_its_title(item))

    def _whole(self, item):
        return all(os.path.lexists(self._disk(f"{item['folder']}/{f['path']}")) for f in item["list"])

    def _frees(self, item):
        """The bytes that deleting what is there of it frees: none for a file that has a second name somewhere."""
        size = 0
        for f in item["list"]:
            with suppress(OSError):
                file = os.lstat(self._disk(f"{item['folder']}/{f['path']}"))
                size += file.st_size if file.st_nlink == 1 else 0
        return size

    def _in_the_way(self, item):
        """Whether one that is to be deleted early still has to be, and may. One that is half deleted has to."""
        if not self._whole(item):
            return True
        if not self._may_go_early(item):
            return False
        bin, now = trash_of(item["folder"]), self.clock()
        wants = [want for (b, _), (want, at) in self._wanted.items() if b == bin and 0 <= now - at <= FRESH_S]
        try:
            return bool(wants) and self.free(self._disk(bin)) < max(wants)
        except OSError:
            return False

    def _floors(self):
        """Each trash folder's volume keeps so much free, whoever writes to it."""
        said = self.store.get(SHORT_KEY) or []          # the trash folders whose owner knows that no more of it can go
        short = []
        for bin in sorted({trash_of(i["folder"]) for i in self._items if i["folder"]}) if self.floor else ():
            try:
                if not self._mounted(bin) or (free := self.free(self._disk(bin))) >= self.floor:
                    continue
            except OSError:
                short += [bin] * (bin in said)          # it isn't known, so nothing has changed
                continue
            self._early(bin, free, self.floor, "")
            if bin in said or not any(i["state"] == "deleting" for i in self._items if i["folder"] and trash_of(i["folder"]) == bin):
                short.append(bin)
                if bin not in said:
                    self.store.event("trash", "", f"{self._less(bin)}, and nothing that is still in its Trash can be deleted early")
        if short != said:
            self.store.put(SHORT_KEY, short)

    def _less(self, folder):
        return f"{folder.split('/')[2]} has less than {self.floor / 1000 ** 3:.0f} GB free"

    def _stays_after_all(self, item):
        """Nobody needs its room any more, so it has the rest of its thirty days."""
        del item["early"]
        item.update(state="in", why="")
        self._save()
        self._said(f"{item['folder']}: it stays in the Trash: the room isn't needed any more")

    def _gone_for_good(self, item):
        """What its owner reads once it is deleted."""
        if "early" not in item:
            return "deleted for good"
        return "deleted from the Trash early" + (f" to make room for {item['early']}" if item["early"] else
                                                 f", as {item['folder'].split('/')[2]} had less than {self.floor / 1000 ** 3:.0f} GB free")

    # -- the worker ------------------------------------------------------------------------
    def check(self):
        """Said once at the start, where a deploy shows it."""
        if self.view()["off"]:
            self.log("trash: nothing can go into it: a Plex library reads the folder it is in, or Plex does not answer")

    def run(self):
        look = self.check
        while True:
            for do in filter(None, (look, self.tick)):
                try:
                    do()
                except Exception as e:                  # the thread must outlive any one bad answer
                    self.log(f"trash: {type(e).__name__}: {e}")
            look = None
            self._wake.wait(EVERY_S)
            self._wake.clear()

    def tick(self):
        with self._lock:
            with later(self.store, LOOK_KEY, self.clock()) as date:
                self._put_off(date)
            if self.store.get(DEPARTED_KEY) is None:    # what was in it before there was this list
                self.store.put(DEPARTED_KEY, [])
                for item in [i for i in self._items if i["folder"]]:
                    self._departs(item)
            for item in list(self._items):
                with self._alone(item):
                    if item["state"] in ("moving", "going back"):
                        self._follow(item)
                    elif item["state"] == "not moved" and self.clock() - item["at"] > TOLD_S and not self.halves(item):
                        self._drop(item)
                    elif item["state"] in ("in", "stopped") and self._is_gone(item):
                        pass
                    elif item["state"] == "in" and date and self.clock() >= item["until"]:
                        item["state"] = "deleting"
                    elif item["state"] == "deleting" and "early" in item and not item.get("asked") and not self._in_the_way(item):
                        self._stays_after_all(item)
            self._floors()
            self._save()
            for h in self.store.get(HOME_KEY) or []:
                if self.clock() >= h["until"]:
                    self.stays_now(h["folder"])
            due = sorted((i for i in self._items if i["state"] == "deleting"), key=_oldest_first)      # one may be enough
        for item in due:
            with self._alone(item):
                self._delete(item)

    @contextmanager
    def _alone(self, item):
        """What goes wrong with this one keeps no other one."""
        try:
            yield
        except Exception as e:
            self._said(f"{item['from']}: {type(e).__name__}: {e}")

    def _put_off(self, date):
        """Every date here, as later() has it now."""
        for item in self._items if date else ():
            if item["until"]:
                item.update(until=date(item["until"], DAYS * DAY), at=self.clock() if item["until"] < SANE else item["at"])
        self._save()
        if date:
            self.store.update(HOME_KEY, lambda had: [{**h, "until": date(h["until"], HOME_DAYS * DAY)} for h in had or []])

    def _follow(self, item):
        """What became of its move. When the mover doesn't say that it is done, or doesn't know it any more, the disk does."""
        back = item["state"] == "going back"
        if not back and item["move"] is None:
            return self._go(item)
        job = self.mover.view(item["back"] if back else item["move"])
        if job and job["state"] in ("queued", "running"):
            item["why"] = job["note"] or ""
            return
        place, moved = item["folder"] or f"{trash_of(item['from'])}/{_stay(item)}", bool(job and job["state"] == "moved")
        why, home, there = (job or {}).get("error") or "nobody knows what became of its move", None, None
        if not moved:
            if not (self._mounted(place) if back else os.path.isdir(self._disk(os.path.dirname(item["from"])))):
                item["why"] = AWAY
                return
            home, there = self._lies(item["from"]), self._lies(place)
            moved = home and not there if back else there and not home
            if not job and home == there:
                why = "a folder of it is in the Trash, and one is where it was" if home else "it is neither where it was nor in the Trash"
        if back and moved:
            self._came_back(item)
        elif back:                                      # the owner wanted it back, so no timer takes it now
            self._is_back(item, False)
            self._stop(item, f"it could not be put back: {why}")
        elif moved:
            self._arrived(item, place)
            self._departs(item)
        elif job or home and not there:
            item.update(state="not moved", why=why, at=self.clock())
            self._said(f"{item['from']}: it did not go to the Trash: {why}")
            self._told(item, why)
        else:
            item["folder"] = place
            self._stop(item, why)

    def _came_back(self, item):
        self._is_back(item, True)
        self._said(f"{item['folder']}: back in {item['from']}")
        self._told(item, "put back")
        self._home(item["from"])
        self._drop(item)

    # -- the disk --------------------------------------------------------------------------
    def _lies(self, folder):
        """Whether it is on the disk. Raises when the disk gives no answer: that is no "no"."""
        try:
            os.lstat(self._disk(folder))
            return True
        except (FileNotFoundError, NotADirectoryError):
            return False

    def _mounted(self, folder):
        """Whether its volume is there: its trash folder, and a library folder too, as an empty trash folder can lie where no volume is."""
        bin = trash_of(folder)
        try:
            roots = [r for r in self._roots() if trash_of(r) == bin]
        except Exception:
            roots = []
        return os.path.isdir(self._disk(bin)) and (not roots or any(os.path.isdir(self._disk(r)) for r in roots))

    def _is_gone(self, item):
        """Why nothing is left to do with one that was in the Trash, or "": its folder isn't there, and its volume is. It is dropped
        then. Somebody took it out themselves, or a restart came while it was being deleted or before its way back was written down."""
        if not self._mounted(item["folder"]) or self._lies(item["folder"]):
            return ""
        if not item.get("asked") and self._lies(item["from"]):
            self._came_back(item)
            return "it is where it was again"
        why = self._gone_for_good(item) if item.get("asked") else GONE
        self._said(f"{item['folder']}: {why}")
        self._told(item, why)
        self._drop(item)
        return why

    def _arrived(self, item, folder):
        item.update(folder=folder, state="in", why="", at=self.clock(), until=self.clock() + DAYS * DAY)
        try:
            now = self._list(folder)
        except Refused as e:
            return self._stop(item, str(e))
        other = first_change(item["list"], now)
        if other:
            return self._stop(item, f"{other} is not as it was when it left for the Trash")
        item["list"] = now
        self._said(f"{folder}: in the Trash for {DAYS} days")
        self._told(item, f"in the Trash until {self._day(item['until'])}" if item["until"] >= SANE else f"in the Trash for {DAYS} days")

    # -- what has left ---------------------------------------------------------------------
    def _departs(self, item):
        """The title has left once its last folder is in the Trash. It is one entry, however many folders it had."""
        kind, roots = self._kind(item["from"])
        if any(files for r in roots for _, _, files in os.walk(self._disk(f"{r}/{item['title']}"))):
            return                                      # another folder of it is still there, or home again
        those = [i for i in self._items
                 if i["folder"] and i["title"] == item["title"] and os.path.dirname(i["from"]) in roots]
        ids = [i["id"] for i in those]
        name = item if "name" in item else self._named(item["folder"])
        entry = {"title": name["name"], "year": name["year"], "kind": kind, "at": item["at"], "by": item.get("by", "you"),
                 "why": item.get("reason", ""), "bytes": sum(_bytes(i["list"]) for i in those), "of": ids, "home": False}
        self.store.update(DEPARTED_KEY, lambda had: [
            *(e for e in had or [] if not set(ids) & set(e["of"])), entry][-DEPARTED:])

    def _is_back(self, item, home):
        """A title with something of it home again has not left, once nothing more of it is on its way home."""
        coming = {i["id"] for i in self._items if i["state"] == "going back" and i is not item}

        def after(had):
            for e in had or []:
                if item["id"] in e["of"]:
                    e["home"] = e["home"] or home
            return [e for e in had or [] if not e["home"] or coming & set(e["of"])]
        self.store.update(DEPARTED_KEY, after)

    def _delete(self, item):
        with self._lock:
            if item["state"] != "deleting":             # put back meanwhile
                return
            folder = item["folder"]
            if not self._mounted(folder):
                item["why"] = AWAY
                return self._save()
            if self._is_gone(item):
                return
            if "early" in item and not item.get("asked") and not self._in_the_way(item):    # the one before it was enough
                return self._stays_after_all(item)
            try:
                self.libraries()                        # streaming() says no when Plex can't be asked
                watching = self.streaming()
            except Exception as e:
                item["why"] = f"Plex does not say whether somebody is watching: {e}"
                return self._save()
            if watching:
                item["why"] = "it is deleted once nobody is watching on Plex"
                return self._save()
            self.removing = folder
            item["asked"] = True                        # after a restart: what is gone then, the remover deleted
            self._save()
        self._said(f"{folder}: deleting {len(item['list'])} files, {_bytes(item['list'])} bytes, for good")
        try:
            # Without what an earlier job for it had deleted before it broke off.
            got = self.remove(folder, [{**f, "path": f"{folder}/{f['path']}"} for f in item["list"]
                                       if os.path.lexists(self._disk(f"{folder}/{f['path']}"))])
        finally:
            self.removing = None
        with self._lock:
            why = "; ".join(got["why"])
            item["asked"] = False
            if got["state"] == "removed" or self._mounted(folder) and not self._lies(folder):
                self._said(f"{folder}: deleted for good")
                self._told(item, self._gone_for_good(item))
                self._drop(item)
            elif got["state"] == "waiting":
                item["why"] = why
                self._save()
            else:
                self._stop(item, why)

    def _stop(self, item, why):
        """Nothing happens to it by itself any more: the owner looks at it and decides."""
        item.update(state="stopped", why=why)
        self._save()
        self._said(f"{item['folder']}: stopped: {why}")
        self._told(item, why)
        attention_post(self.store, f"trash-{item['id']}", f"{item['title']} stays in the Trash", without_paths(why), self.clock)

    def _drop(self, item):
        self._items.remove(item)
        self._save()
        attention_clear(self.store, f"trash-{item['id']}")
        if item["folder"]:                              # its journal was for the way back
            self.mover.forget(item["move"])

    # -- the rest --------------------------------------------------------------------------
    def _roots(self):
        roots = self.roots()
        return [*roots.tv, *roots.movies]

    def _kind(self, folder):
        """("show" or "movie", the library folders for those) of a title's folder."""
        roots = self.roots()
        return ("show", roots.tv) if os.path.dirname(folder) in roots.tv else ("movie", roots.movies)

    def _disk(self, relay):
        return self.paths.to_disk(relay) or ""

    def _shown_in_plex(self, bins):
        """Why a title in one of these trash folders would be in Plex all the same, or ""."""
        try:
            read = [p.rstrip("/") for p in self.libraries()]
        except Exception as e:
            return f"Plex does not say which folders it reads: {e}"
        if any(overlap([self.paths.to_plex(b) or ""], read) for b in bins):
            return "a Plex library reads the folder the Trash is in, so what is in the Trash would still be shown"
        return ""

    def _list(self, folder):
        return exact_files(self._disk(folder))

    def _next_id(self):
        n = int(self.store.get(ID_KEY) or 1)
        self.store.put(ID_KEY, n + 1)
        return n

    def _save(self):
        self.store.put(ITEMS_KEY, self._items)

    def _said(self, what):
        """For the log: it has the paths."""
        self.log(f"trash: {what}")

    def _told(self, item, what):
        """For its owner: the title, and no path."""
        name = item["name"] if "name" in item else self._named(item["from"])["name"]        # one from before had none
        name += f", {_place(item['from'])}" if self.halves(item) else ""
        self.store.event("trash", "", f"{name}: {without_paths(what)}", folder=item["from"])

    def _named(self, folder):
        """What a title is called: as its .nfo has it, or else as its folder is named."""
        doc, name = self._doc(folder), os.path.basename(folder)
        year = re.search(r" \((\d{4})\)", name)
        if doc:
            return {"name": doc.title, "year": doc.year}
        return {"name": name[:year.start()], "year": int(year[1])} if year and year.start() else {"name": name, "year": None}

    def _doc(self, folder):
        """Its .nfo's document, when that names a title."""
        try:
            doc = self.read(folder)
        except Exception:                               # one odd .nfo must not keep a title here
            return None
        return doc if doc and doc.title else None

    def _day(self, at):
        """As the rules for what stays write one ("9 May 2027")."""
        day = datetime.fromtimestamp(at, self.zone)
        return f"{day.day} {day:%B} {day.year}"


def _oldest_first(item):
    return item["at"], item["id"]


def yes_of(item):
    """The folders of one yes have this in common. One from before had none."""
    return item.get("with", item["id"])


def _stay(item):
    """The folder's name in the Trash. Every stay has its own, so an old job of the remover never fits a later one, and two
    copies of a title on one volume both have a place."""
    end = f" #{item['id']}"
    return item["title"].encode()[:255 - len(end)].decode(errors="ignore") + end


def _place(folder):
    """Where a title's folder is, in words."""
    return f"{os.path.basename(os.path.dirname(folder))} on {folder.split('/')[2]}"


def without_paths(text):
    """Each path in it by its last name alone: one in quotes, one from the root of the disk, and one that a part of the text begins with."""
    text = re.sub(r"(?<!\S)/(?:[^/:;]+/)+", "", re.sub(r"'(/[^']*)'", r"\1", text))
    return re.sub(r"(^|[:;] )[^:;]*/", r"\1", text)


def _bytes(files):
    return sum(f["size"] for f in files)


def _question(do, title, lists):
    """What the owner is asked. confirm: what their yes sends back, so that it is a yes to these files and to nothing else. A title's own .nfo is
    written to as long as it is in the library, so a change of that is none. A delete is for good: it names each file, that one too."""
    now = do == "now"
    yes = [do, {c: [f for f in fs if now or f["path"] not in (NFO_MOVIE, NFO_SHOW)] for c, fs in lists.items()}]
    return {"state": "ask", "title": title, "days": DAYS, "bytes": sum(map(_bytes, lists.values())), "warnings": [],
            "folders": [{"folder": c, "files": len(fs), "bytes": _bytes(fs), **({"list": [{"path": f"{c}/{f['path']}", "size": f["size"]} for f in fs]} if now else {})}
                        for c, fs in lists.items()],
            "confirm": hashlib.sha256(json.dumps(yes, sort_keys=True).encode()).hexdigest()[:32]}


def _seen(item):
    """why: what is the matter with it now. by and reason: who let it go, and why. until: None as long as nobody knows the day."""
    return {**{k: item[k] for k in ("title", "from", "folder", "state", "at")}, "why": without_paths(item["why"]),
            "until": item["until"] if (item["until"] or 0) >= SANE else None,
            "by": item.get("by", "you"), "reason": item.get("reason", ""),
            "files": len(item["list"]), "bytes": _bytes(item["list"])}
