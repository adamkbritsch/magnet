"""The week's yes, on its way into the Trash: what stands in OnlyPlans' place while the Trash is on.

The Trash takes every folder of a title, so a plan has the files of all of them, and a yes holds only while exactly those are there. It
then goes through the Trash's own question and its own yes, so every check of the Trash and of the library move stays. Without the owner's
yes no title goes that has more than one folder, or something the owner should know first. One with a folder of their own goes only when their yes
names it."""
import os
from collections import Counter

from ..library_move import Refused
from ..sorter import _is_automated_folder
from ..trash import NO_STOP, UNREAD, without_paths, yes_of

STATES = {"moving": "running", "not moved": "refused"}      # the Trash's -> what the week knows; any other: it has left
CHANGED = "its files are other ones now"
AWAY = "a volume is not there now, and a folder of this title could be on it"


class IntoTheTrash:
    def __init__(self, trash):
        self.trash = trash

    def rows(self):
        """One for each folder that was sent. The folders of one yes have one state: waiting while the mover has begun with none of them,
        on its way while one of them is, and refused when one didn't go."""
        yeses = {}
        for i in self.trash.items():
            yeses.setdefault(yes_of(i), []).append(i)
        out = []
        for items in yeses.values():
            sent = [i for i in items if i["state"] != "not moved"]
            states = ["waiting"] if sent and all(map(self.trash.waits, sent)) else [STATES.get(i["state"], "offloaded") for i in items]
            state = next((s for s in ("waiting", "running", "refused") if s in states), "offloaded")
            why = ([half] if (half := self.trash.halves(items[0])) else [without_paths(i["why"]) for i in items]) if state == "refused" else []
            out += [{"folder": i["from"], "title": i["title"], "state": state, "why": why, "at": i["at"]} for i in items]
        return out

    def holds(self, listed):
        """{volume: bytes} that still fill it and leave by themselves. listed: the folders of what the week counts as leaving. It counts by
        what Plex has: a title in one folder, that is still in it. One that waits for the owner leaves nobody knows when."""
        items, out = self.trash.items(), {}
        folders = Counter(map(yes_of, items))
        for i in items:
            theirs = i["state"] == "moving" and i["from"] in listed and folders[yes_of(i)] == 1 and self.trash.at_home(i)
            if i["state"] in ("moving", "in", "deleting") and not theirs:
                volume = "/".join(i["from"].split("/")[:3])
                out[volume] = out.get(volume, 0) + sum(f["size"] for f in i["list"])
        return out

    def came_home(self):
        return self.trash.came_home()

    def stays_now(self, folder):
        self.trash.stays_now(folder)

    def ask(self, body):
        """{"folder"} -> its plan. With "confirm" and the plan's "files", and "by", "why", "title" and "own" -> it is "waiting". Either can
        be "refused", with why, and then nothing moves. "own": it was in a folder of the owner's own until this yes. For one that is waiting: with "stop" it is "cancelled", or a ValueError once it has
        begun, and with "again" it is "refused" when the yes was to something else, or when one of its folders won't go."""
        folder, yes = body["folder"], body.get("confirm") is True
        got = {"folder": folder, "title": os.path.basename(folder), "state": "refused", "why": [], "files": []}
        if body.get("stop"):
            if not self.trash.call_off(folder):
                raise ValueError(NO_STOP)
            return {**got, "state": "cancelled"}
        if body.get("again"):
            why = CHANGED if self.trash.changed(folder) else self.trash.held_back(folder)
            return {**got, "why": [why]} if why else {**got, "state": "waiting"}
        with self.trash.asking():
            try:
                plan, lists = self.trash.question(folder)
            except (Refused, OSError) as e:
                return {**got, "why": [_words(e)]}
            files = [{"path": f"{c}/{f['path']}", "size": f["size"], "mtime": f["mtime"] // 10 ** 9} for c, fs in lists.items() for f in fs
                     if not f["path"].endswith(".nfo")]
            if why := self._away() or ("" if files else "there is nothing in it") or (self._no(body, plan, lists, files) if yes else ""):
                return {**got, "why": [why], "files": files}
            if not yes:
                return {**got, "state": "plan", "why": plan["warnings"], "files": files}
            try:
                sent = self.trash.put_in(folder, plan["confirm"], by=body.get("by", "week"), why=body.get("why", ""),
                                         own=body.get("own") is True)
            except (Refused, OSError) as e:
                return {**got, "why": [_words(e)], "files": files}
        # Asked again instead of sent: something changed since the look above.
        return {**got, "files": files, **({"state": "waiting"} if sent["state"] == "moving" else {"why": [CHANGED]})}

    def _no(self, body, plan, lists, files):
        """Why this yes is none to what is there now, or ""."""
        by_owner = body.get("by") == "you"
        if not same_files(body.get("files") or [], files):
            return CHANGED
        if not all(_is_automated_folder(os.path.dirname(c)) for c in lists) and not (by_owner and body.get("title") == plan["title"]):
            return "it is in your own folder, so it leaves only by your own Move to Trash"
        if not by_owner and len(lists) > 1:
            return "it lies in more than one folder, so it needs your yes"
        return f"it needs your yes: {plan['warnings'][0]}" if not by_owner and plan["warnings"] else ""

    def _away(self):
        """A volume without any of its library folders isn't mounted."""
        volumes, roots = {}, self.trash.roots()
        for r in [*roots.tv, *roots.movies]:
            volumes.setdefault("/".join(r.split("/")[:3]), []).append(r)
        there = [any(os.path.isdir(self.trash.paths.to_disk(r) or "") for r in rs) for rs in volumes.values()]
        return "" if all(there) else AWAY


def same_files(one, other):
    """By path and size, and by the second of the last change where both lists have it: a line from before has none, and an app may leave it
    out."""
    if not all(isinstance(f, dict) for f in one) or len(one) != len(other):
        return False
    return all((a.get("path"), a.get("size"), a.get("mtime", b.get("mtime"))) == (b["path"], b["size"], b.get("mtime", a.get("mtime")))
               for a, b in zip(one, other))


def _words(e):
    return without_paths(str(e)) if isinstance(e, Refused) else UNREAD
