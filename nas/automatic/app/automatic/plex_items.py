"""What a move of library files needs from Plex: every item of them as it is, and what differs later; and the
hold on Plex's "empty trash automatically after every scan", shared with other tools that move files."""
import datetime
import json
import os
import urllib.error
import urllib.parse
from collections import Counter

PAGE = 500                  # one page of a section walk
BATCH = 50                  # items per details call
TYPES = {"movie": 1, "show": 2, "season": 3, "episode": 4}
IMAGES = {"posters": "poster", "arts": "art", "clearLogos": "clearLogo", "squareArts": "squareArt",
          "themes": "theme", "banners": "banner"}           # list -> how one is chosen
LOCKS = {"posters": "thumb", "arts": "art"}                 # what a season and an episode have, and a refresh changes
FIELDS = {**IMAGES, "posters": "thumb"}                     # list -> the item's field: what it shows, what is locked
EDITS = ("title", "titleSort", "originalTitle", "summary", "tagline", "studio", "contentRating",
         "originallyAvailableAt")                           # what somebody can write over, which then locks it
TAGS = ("genre", "director", "writer", "producer", "country")   # and what it can have several of, locked the same way
NONE = ("tv.plex.agents.none", "com.plexapp.agents.none")   # the agent of a library of other videos, now and before
UNKNOWN = ("local://", *(f"{a}://" for a in NONE))          # then mostly its own key: the guid of what Plex does not know
SCANNING = ("library.update.section", "library.update.item.metadata")
SUBTITLES = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".smi")


class PlexItems:
    def __init__(self, plex):
        self.plex = plex

    def _list(self, path):
        return (self.plex.get(path) or {}).get("Metadata") or []

    def section(self, plex_path):
        """The library section whose folders hold this path, or None."""
        for d in (self.plex.get("/library/sections") or {}).get("Directory") or []:
            for loc in d.get("Location") or []:
                root = (loc.get("path") or "").rstrip("/")
                if root and plex_path.startswith(root + "/"):
                    return d.get("key")
        return None

    def folders(self):
        """Every folder a library reads."""
        got = self.plex.get("/library/sections")
        if not got:
            raise OSError("Plex did not list its libraries")
        return [loc["path"] for d in got.get("Directory") or [] for loc in d.get("Location") or [] if loc.get("path")]

    def scanning(self):
        """Whether Plex is scanning or refreshing something now. Its other work (thumbnails, loudness) can go
        on for hours and changes no item, so it does not count."""
        acts = (self.plex.get("/activities") or {}).get("Activity") or []
        return any(a.get("type") in SCANNING for a in acts)

    def walk(self, section, kind):
        """{file: {(item, its show)}} for every file of a section, read fresh. Two episodes in one file are two
        items of it."""
        out, start = {}, 0
        while True:
            page = self._list(f"/library/sections/{section}/all?type={TYPES[kind]}&X-Plex-Container-Start={start}"
                              f"&X-Plex-Container-Size={PAGE}")
            for m in page:
                for p in _parts(m):
                    if p.get("file"):
                        out.setdefault(p["file"], set()).add((str(m.get("ratingKey")),
                                                              str(m.get("grandparentRatingKey") or "")))
            if len(page) < PAGE:
                return out
            start += PAGE

    def trashed(self, section, kind):
        """The items Plex lists as gone from the disk."""
        return {str(m.get("ratingKey")) for m in self._list(f"/library/sections/{section}/all?type={TYPES[kind]}"
                                                            "&trash=1")}

    def details(self, rks, extras=False):
        """{item: its details}, each file looked for on the disk. Plex leaves out one that is gone, and answers 404 when it
        has none of those it is asked for."""
        out, rks = {}, list(rks)
        for i in range(0, len(rks), BATCH):
            try:
                found = self._list(f"/library/metadata/{','.join(rks[i:i + BATCH])}?checkFiles=1"
                                   + ("&includeExtras=1" if extras else ""))
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                found = []
            out.update({str(m.get("ratingKey")): m for m in found})
        return out

    def family(self, show):
        """A show's own key, its seasons' and its episodes'."""
        return [show] + [str(m["ratingKey"]) for path in ("children", "allLeaves")
                         for m in self._list(f"/library/metadata/{show}/{path}")]

    def seasons(self, show):
        return self._list(f"/library/metadata/{show}/children")

    def look_again(self, rk):
        """Has Plex check one video's folder for sidecar subtitles: a scan alone does not attach them."""
        self._list(f"/library/metadata/{rk}?checkFiles=1")

    # -- one folder's items ----------------------------------------------------------------
    def _images(self, rk, kind, m):
        """{list: the picture it shows}, "" for none. Plex can show one it does not offer any more: then none on its list is
        the chosen one, and what it shows is named by its address, which changes whenever Plex writes the item."""
        own, shown = f"/library/metadata/{rk}/", {}
        for path in (*(m.get(f) for f in ("thumb", "art", "theme", "banner")), *(i.get("url") for i in m.get("Image") or [])):
            if path and path.startswith(own):       # a season without a background shows its show's
                shown[path[len(own):].split("/")[0]] = path
        lists = IMAGES if kind in ("movie", "show") else LOCKS
        return {n: next((str(x.get("ratingKey")) for x in self._list(own + n) if x.get("selected")), shown.get(FIELDS[n], ""))
                for n in lists}

    def items(self, rks):
        """[each item's record], in the order given; an item Plex does not have is left out."""
        found = self.details(rks)
        return [self._item(found[rk]) for rk in rks if rk in found]

    def _item(self, m):
        rk, kind = str(m.get("ratingKey")), m.get("type")
        return {"rk": rk, "type": kind, "title": m.get("title") or "", "guid": m.get("guid") or "",
                "index": m.get("index"), "parent": m.get("parentIndex"), "edition": m.get("editionTitle") or "",
                "added": m.get("addedAt"), "labels": _tags(m, "Label"), "collections": _tags(m, "Collection"),
                "locks": sorted(f.get("name") for f in m.get("Field") or [] if f.get("locked")),
                "edits": {f["name"]: m[f["name"]] for f in m.get("Field") or []
                          if f.get("locked") and f.get("name") in EDITS and m.get(f["name"])},
                "tags": {f: [t.get("tag") or "" for t in m[f.capitalize()]] for f in TAGS if m.get(f.capitalize())},
                "views": m.get("viewCount") or 0, "offset": m.get("viewOffset") or 0,
                "images": self._images(rk, kind, m),
                "parts": [{"file": p.get("file") or "", "there": bool(p.get("exists") and p.get("accessible")),
                           "subs": sorted([s.get("languageCode") or "", s.get("codec") or "", bool(s.get("key"))]
                                          for s in p.get("Stream") or [] if s.get("streamType") == 3)}
                          for p in _parts(m)]}

    def extras(self, rks, folder):
        """The local extras under a folder: [{rk, rel, title, views, offset}]. They hang off films, shows, seasons
        and episodes alike; a moved one gets a new key and guid, so rel and title are what name it."""
        out = []
        for m in self.details(rks, extras=True).values():
            for x in (m.get("Extras") or {}).get("Metadata") or []:
                f = next((p.get("file") for p in _parts(x) if p.get("file")), "")
                if f.startswith(folder + "/"):
                    out.append({"rk": str(x.get("ratingKey")), "of": str(m.get("ratingKey")),
                                "rel": f[len(folder) + 1:], "title": x.get("title") or "",
                                "views": x.get("viewCount") or 0, "offset": x.get("viewOffset") or 0})
        return out

    def others_views(self, rk):
        """{account name: plays} of an item by everyone but the owner."""
        rows = self._list(f"/status/sessions/history/all?metadataItemID={rk}")
        n = Counter(r.get("accountID") for r in rows if r.get("accountID") not in (None, 1))
        if not n:
            return {}
        names = {a.get("id"): a.get("name") for a in (self.plex.get("/accounts") or {}).get("Account") or []}
        return {names.get(a) or f"account {a}": c for a, c in n.items()}

    # -- changes ---------------------------------------------------------------------------
    def lock_images(self, section, items):
        """Locks each item's chosen poster and art, so a refresh cannot replace them. An image it lacks stays
        unlocked, for Plex to fill in one day."""
        groups = {}
        for i in items:
            names = tuple(LOCKS[n] for n in LOCKS if i["images"].get(n))
            if names:
                groups.setdefault((i["type"], names), []).append(i["rk"])
        for (kind, names), rks in groups.items():
            for n in range(0, len(rks), BATCH):
                self.plex.put(f"/library/sections/{section}/all?type={TYPES[kind]}&id={','.join(rks[n:n + BATCH])}&"
                              + "&".join(f"{name}.locked=1" for name in names))

    def lock(self, section, kind, rk, image):
        self.plex.put(f"/library/sections/{section}/all?type={TYPES[kind]}&id={rk}&{FIELDS[image]}.locked=1")

    def picture(self, rk, image):
        """The bytes of the picture an item shows, or None when Plex has none to show."""
        try:
            return self.plex.fetch(f"/library/metadata/{rk}/{FIELDS[image]}")
        except urllib.error.HTTPError:
            return None

    def upload(self, rk, image, data):
        """Gives an item a picture of its own, which Plex then shows."""
        self.plex.post(f"/library/metadata/{rk}/{image}", data)

    def edit(self, section, item, rk, tags, fields):
        """Gives an item these tags ({"label": [...]}: all it shall have, for Plex may add them or replace what is there) and
        these values of its own ({"title": ...}), locked."""
        q = {f"{t}[{n}].tag.tag": name for t, names in tags.items() for n, name in enumerate(names)}
        q.update({f"{f}.value": value for f, value in fields.items()})
        q.update({f"{name}.locked": 1 for name in (*tags, *fields)})
        self.plex.put(f"/library/sections/{section}/all?type={TYPES[item['type']]}&id={rk}&"
                      + urllib.parse.urlencode(q, quote_via=urllib.parse.quote))

    def give_tags(self, section, item, rk, field, names, now):
        """Exactly these tags in one field, locked, where Plex has `now`: it adds what it is given to what is there."""
        q = {f"{field}[{n}].tag.tag": name for n, name in enumerate(names)}
        if gone := [t for t in now if t not in names]:      # a comma stands between two names, so none in a name itself
            q[f"{field}[].tag.tag-"] = ",".join(urllib.parse.quote(t, safe="") for t in gone)
        self.plex.put(f"/library/sections/{section}/all?type={TYPES[item['type']]}&id={rk}&"
                      + urllib.parse.urlencode({**q, f"{field}.locked": 1}, quote_via=urllib.parse.quote))

    def match(self, rk, guid, title):
        """Tells Plex what a film or show is."""
        self.plex.put(f"/library/metadata/{rk}/match?" + urllib.parse.urlencode({"guid": guid, "name": title},
                                                                                quote_via=urllib.parse.quote))

    def playlists(self):
        """The owner's ordinary video playlists: [(key, title)]. A smart one fills itself."""
        return [(str(m["ratingKey"]), m.get("title") or "") for m in self._list("/playlists?playlistType=video")
                if not m.get("smart")]

    def entries(self, playlist):
        """[[an entry's own number, its item]], in order."""
        return [[m["playlistItemID"], str(m.get("ratingKey"))] for m in self._list(f"/playlists/{playlist}/items")]

    def add_entry(self, playlist, rk):
        """At the end of the playlist."""
        server = self.plex.get("/identity")["machineIdentifier"]
        uri = f"server://{server}/com.plexapp.plugins.library/library/metadata/{rk}"
        self.plex.put(f"/playlists/{playlist}/items?uri={urllib.parse.quote(uri, safe='')}")

    def move_entry(self, playlist, entry, after):
        """Right after another entry; None for the top."""
        self.plex.put(f"/playlists/{playlist}/items/{entry}/move" + (f"?after={after}" if after else ""))

    def refresh_item(self, rk):
        self.plex.put(f"/library/metadata/{rk}/refresh")

    def choose(self, rk, image, ref):
        """Chooses an image again. False when Plex no longer offers it, or for a theme, which it lets nobody choose."""
        if image == "themes" or ref not in {str(x.get("ratingKey")) for x in self._list(f"/library/metadata/{rk}/{image}")}:
            return False
        self.plex.put(f"/library/metadata/{rk}/{IMAGES[image]}?url={urllib.parse.quote(ref, safe='')}")
        return True


def _parts(meta):
    for m in meta.get("Media") or []:
        if not m.get("proxyType"):          # an optimized version is a Media of its own
            yield from m.get("Part") or []


def _tags(meta, name):
    return sorted(t.get("tag") or "" for t in meta.get(name) or [])


def same_guid(a, b):
    """Two that Plex does not know differ in their guids only by their keys."""
    return a == b or a.startswith(UNKNOWN) and b.startswith(UNKNOWN)


def differences(before, after):
    """What an item lost or changed, in words. More of something (a lock, a subtitle, a play) is no loss. The
    pictures it was recorded with, and their locks, are no matter of this: Pictures puts them back."""
    out = [] if same_guid(before["guid"], after["guid"]) else ["its guid changed"]
    out += [f"its {f} changed" for f in ("title", "index", "parent", "edition") if before[f] != after[f]]
    out += [f"its {f} changed" for f in ("labels", "collections") if before[f] != after[f]]
    out += [f"its {f} changed" for f, names in before.get("tags", {}).items()       # what isn't locked is Plex's own
            if f in before["locks"] and f in after["locks"] and set(names) != set(after["tags"].get(f, []))]
    lost = set(before["locks"]) - {FIELDS[n] for n in before["images"]} - set(after["locks"])
    out += [f"its {f} is no longer locked" for f in TAGS if f in lost]
    if lost - set(TAGS):
        out.append("a locked field came unlocked")
    if after["views"] < before["views"]:
        out.append("its watched mark was lost")
    elif before["offset"] and not after["offset"] and after["views"] == before["views"]:
        out.append("its resume point was lost")
    return out


def compare_moved(items, section, kind, before, where, beside, looked, editions=None):
    """(now, wrong) for items whose files got another place or name since they were read as `before`: now is {its key
    then: its key now}, None while files are missing or mixed up; wrong is [(the item's record, what is not as it was,
    in a sentence)], with None for the record where it is about them all. where(file): its place now. beside(record):
    whether subtitles lie beside it, which Plex must be told to look for, once (`looked` remembers). editions:
    {file: the edition its new name gives it}: such a file leaves its item for one of that edition. A picture that
    changed is no matter of this: Pictures puts it back."""
    index, editions = items.walk(section, kind), editions or {}
    now, missing, wrong, ours, left = {}, 0, [], {b["rk"] for b in before}, []
    for b in before:
        now[b["rk"]] = b["rk"]
        there = [p for p in b["parts"] if p["there"]]
        leave = [p for p in there if editions.get(p["file"], b["edition"]) != b["edition"]]
        for p in there:
            rks = {rk for rk, _ in index.get(where(p["file"]), ())}
            if not rks:
                missing += 1
            elif p in leave and len(leave) < len(there):
                left.append((b, p, rks))
            elif b["type"] == "movie" and len(rks) == 1:
                now[b["rk"]] = min(rks)             # Plex can recreate a film; what it is must still match
            elif b["rk"] not in rks or rks - ours:
                wrong.append((b, f"{b['title']} became a second item"))
    if missing:
        return None, wrong + [(None, f"{missing} of its files are not listed")]
    if len(set(now.values())) < len(now):
        wrong.append((None, "two of its items became one"))
    wrong += [(b, f"{b['title']}: a version did not become an edition of its own") for b, p, rks in left
              if len(rks) > 1 or rks & set(now.values())]
    if wrong:
        return None, wrong
    for b in before:
        if b["rk"] not in looked and beside(b):
            items.look_again(now[b["rk"]])
            looked.add(b["rk"])
    after = {i["rk"]: i for i in items.items(list(now.values()))}
    for b in before:
        a = after.get(now[b["rk"]])
        if a is None:
            wrong.append((b, f"{b['title']} is gone"))
            continue
        there = [p for p in b["parts"] if p["there"] and not any(p is q for _, q, _ in left)]
        same = {editions.get(p["file"], b["edition"]) for p in there}
        was = {**b, "edition": same.pop()} if len(same) == 1 else b
        wrong += [(b, f"{b['title']}: {d}") for d in differences(was, a)]
        parts = {p["file"]: p for p in a["parts"]}
        for p in there:
            wrong += [(b, f"{b['title']}: {d}") for d in _part_lost(p, parts.get(where(p["file"])))]
    for b, p, rks in left:
        a = next(iter(items.items(sorted(rks))), None)
        if a is None or (a["guid"], a["edition"]) != (b["guid"], editions[p["file"]]):
            wrong.append((b, f"{b['title']}: its {editions[p['file']]} edition became something else"))
        else:
            wrong += [(b, f"{b['title']}: {d}") for d in
                      _part_lost(p, next((q for q in a["parts"] if q["file"] == where(p["file"])), None))]
    return now, wrong


def _part_lost(before, after):
    if after is None or not after["there"]:
        return ["a file of it cannot be opened"]
    return ["a subtitle was lost"] if lost_subtitles(before["subs"], after["subs"]) else []


def lost_subtitles(before, after):
    count = lambda subs: Counter(tuple(s) for s in subs)
    return bool(count(before) - count(after))


class AutoEmptyHold:
    """While a move is on, Plex must not empty its trash after a scan: the items would go before the scan of
    the new folder finds them again. One file per holder in a shared folder; it goes back on only when no
    hold is left."""

    def __init__(self, plex, folder, holder, clock):
        self.plex, self.folder, self.holder, self.clock = plex, folder, holder, clock
        self.path = os.path.join(folder, holder + ".hold")

    def _others(self):
        return [n for n in open_holds(self.folder) if n != self.holder]

    def _restores(self, holder):
        """Whether this open hold puts it back on. One that can't be read does; one that has just gone has done what it had to."""
        try:
            with open(os.path.join(self.folder, holder + ".hold")) as f:
                hold = json.load(f)
        except FileNotFoundError:
            return False
        except ValueError:
            hold = None
        return bool(hold.get("restore", True)) if isinstance(hold, dict) else True

    def _on(self):
        for s in (self.plex.get("/:/prefs") or {}).get("Setting") or []:
            if s.get("id") == "autoEmptyTrash":
                return str(s.get("value")).lower() in ("1", "true")
        raise OSError("Plex did not say whether it empties its trash automatically")

    def _set(self, on):
        self.plex.put(f"/:/prefs?autoEmptyTrash={int(on)}")
        if self._on() != on:
            raise OSError(f"Plex did not turn emptying its trash automatically {'on' if on else 'off'}")

    def take(self, reason):
        if not os.path.exists(self.path):
            os.makedirs(self.folder, exist_ok=True)
            # Off, and no hold that is open puts it back on: the owner's own choice, and it is left off afterwards. The holds first:
            # one that goes in between has it on again by the time Plex is asked.
            hold = {"holder": self.holder, "reason": reason, "restore": any(map(self._restores, self._others())) or self._on(),
                    "since": datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc)
                    .isoformat(timespec="seconds")}
            with open(self.path + ".tmp", "w") as f:
                json.dump(hold, f)
            os.replace(self.path + ".tmp", self.path)
        self._set(False)

    def release(self):
        if not os.path.exists(self.path):
            return
        restore = self._restores(self.holder)
        # On first, then the file: a stop in between leaves a hold to release again, never auto-empty
        # off with nothing to say why.
        if restore and not self._others():
            self._set(True)
            if self._others():              # another tool took a hold in that moment
                self._set(False)
        os.remove(self.path)


def open_holds(folder):
    return sorted(n[:-5] for n in os.listdir(folder) if n.endswith(".hold")) if os.path.isdir(folder) else []
