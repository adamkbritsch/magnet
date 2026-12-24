"""A title Plex had forgotten is back in its folder. Plex lists it as something new, and gives it only the plays, which it
keeps by what a title is. The rest comes from the journal: `before`, PlexItems' records from when it left."""
import urllib.error

from .plex_items import UNKNOWN, _parts, differences, lost_subtitles, same_guid

TAGS = {"labels": "label", "collections": "collection"}
REKEYED = "an item is no longer in Plex under the key it had a moment ago"      # or gone: the next look knows
PLAYED = ("movie", "episode")       # a show's or a season's plays are the sum of these


def _here(item, folder):
    """An item's files in this folder. One title can have more in another."""
    return [p for p in item["parts"] if p["there"] and p["file"].startswith(folder + "/")]


def found_again(items, section, kind, before, folder):
    """(now, missing, other): {its key then: its key now}, how many files Plex does not list yet, and the records that it
    takes for something else by now."""
    index, now, missing, shows = items.walk(section, kind), {}, 0, set()
    files = {b["rk"]: [p["file"] for p in _here(b, folder)] for b in before}
    found = {rk: {i for f in fs for i in index.get(f, ())} for rk, fs in files.items()}
    details = items.details(sorted({rk for got in found.values() for rk, _ in got}))
    for b in before:
        missing += sum(f not in index for f in files[b["rk"]])
        rks = sorted(rk for rk, _ in found[b["rk"]])
        shows |= {show for _, show in found[b["rk"]] if show}
        # Two episodes in one file: each is known by its number.
        same = [rk for rk in rks if len(rks) == 1 or (details[rk].get("parentIndex"), details[rk].get("index"))
                == (b["parent"], b["index"])] if b["type"] == "episode" else rks
        if same:
            now[b["rk"]] = same[0]
    tops = [b for b in before if b["type"] == "show"]
    if len(shows) == len(tops) == 1:
        show = shows.pop()
        details.update(items.details([show]))
        now[tops[0]["rk"]] = show
        seasons = {m.get("index"): str(m["ratingKey"]) for m in items.seasons(show)}
        now.update({b["rk"]: seasons[b["index"]] for b in before if b["type"] == "season" and b["index"] in seasons})
    other = [b for b in before if b["rk"] in now and b["guid"] and now[b["rk"]] in details
             and not same_guid(b["guid"], details[now[b["rk"]]].get("guid") or "")]
    return now, missing, other


def match_again(items, other, now):
    """Tells Plex what these films and shows are. Returns whether it took one of them. To one it never knew nothing can be
    matched, and a no from it must not cost a title the rest."""
    took = False
    for b in other:
        if b["type"] in ("show", "movie") and not b["guid"].startswith(UNKNOWN):
            try:
                items.match(now[b["rk"]], b["guid"], b["title"])
                took = True
            except urllib.error.HTTPError:
                pass                                    # it is still in `other`, and so told
    return took


def forgotten(before, now):
    """The records of what is a new item now. What stayed in Plex, for its files in another folder, lost nothing: what is
    different about it now is the owner's."""
    return [b for b in before if now.get(b["rk"], b["rk"]) != b["rk"]]


def no_place(before, now, folder):
    """The records with files here that have no item now: a show that is two now, an episode with another number."""
    here = [b for b in before if _here(b, folder)]
    seasons = {b["parent"] for b in here}
    return [b for b in before if b["rk"] not in now and (
        b in here or b["type"] == "show" and here or b["type"] == "season" and b["index"] in seasons)]


def put_back(items, section, before, now):
    """Labels, collections, the date it was added and what somebody had written over, and a play or a resume point that did
    not come by itself. A field that was locked with nothing in it stays as Plex fills it, unlocked, and is told. What
    Plex fails at is raised once all the others have theirs, for another try."""
    before, failed = forgotten(before, now), None
    after = {i["rk"]: i for i in items.items(sorted({now[b["rk"]] for b in before}))}
    for b in before:
        a = after.get(now[b["rk"]])
        if a is None:
            failed = OSError(REKEYED)
            continue
        tags = {field: sorted({*b[t], *a[t]}) for t, field in TAGS.items()
                if not set(b[t]) <= set(a[t]) or field in b["locks"] and field not in a["locks"]}
        edits = {f: v for f, v in b.get("edits", {}).items() if a["edits"].get(f) != v}
        if b["added"] and (a["added"] != b["added"]     # else it comes up as a new arrival
                           or "addedAt" in b["locks"] and "addedAt" not in a["locks"]):
            edits["addedAt"] = b["added"]
        if tags or edits:
            items.edit(section, b, a["rk"], tags, edits)
        failed = _give_fields(items, section, b, a) or failed
        if b["type"] in PLAYED and b["views"] and not a["views"]:
            items.plex.scrobble(a["rk"])
        if b["type"] in PLAYED and b["offset"] and not a["offset"] and a["views"] <= b["views"]:
            items.plex.progress(a["rk"], b["offset"])
    if failed:
        raise failed


def _give_fields(items, section, b, a):
    """The fields that were locked, each by itself: a no from Plex costs the others nothing, and not_as_before tells it.
    Returns what Plex failed at, or None."""
    owned = {f: names for f, names in b.get("tags", {}).items() if f in b["locks"]}
    for again in (True, False):                     # twice: Plex may have found more just before the first lock
        wrong = [f for f, names in owned.items() if a["tags"].get(f) != names or f not in a["locks"]]
        failed = None
        for field in wrong:
            try:
                items.give_tags(section, b, a["rk"], field, owned[field], a["tags"].get(field, []))
            except urllib.error.HTTPError as e:
                failed = e if e.code == 404 or e.code >= 500 else failed       # 404: it has another key by now
        if wrong and again:
            a = next(iter(items.items([a["rk"]])), None)
            if a is None:
                return OSError(REKEYED)
    return failed


def not_as_before(items, before, now, folder):
    """What is still not as it was, in sentences. Pictures puts the pictures back, and locks them."""
    after, out = {i["rk"]: i for i in items.items(sorted(set(now.values())))}, []
    new = {b["rk"] for b in forgotten(before, now)}
    for b in before:
        a = after.get(now[b["rk"]])
        if a is None:
            out.append(f"{b['title']} is gone")
            continue
        if b["rk"] in new:
            was = {**b, "views": b["views"] and 1 if b["type"] in PLAYED else 0,
                   **{t: a[t] for t in TAGS if set(b[t]) <= set(a[t])}}     # more of them is no loss
            out += [f"{b['title']}: {d}" for d in differences(was, a)]
            if b["added"] and a["added"] != b["added"]:
                out.append(f"{b['title']}: the date it was added changed")
        parts = {p["file"]: p for p in a["parts"]}
        for p in _here(b, folder):
            q = parts.get(p["file"])
            if q is None or not q["there"]:
                out.append(f"{b['title']}: a file of it cannot be opened")
            elif lost_subtitles(p["subs"], q["subs"]):
                out.append(f"{b['title']}: a subtitle was lost")
    return out


def into_playlists(items, playlists, before, now, folder):
    """Each entry that left a playlist with the title is in it again, right after the nearest one before it that is still
    there. The rest of it stays as it is, and one that the owner deleted stays deleted. playlists: [{"id", "title", "items"}] from
    when the title left. Returns what is not as it was, in sentences. Done again, it finds what it had put in."""
    gone = {b["rk"] for b in before if _here(b, folder) and now.get(b["rk"]) != b["rk"]}
    there = {key for key, _ in items.playlists()} if playlists else ()
    return [f"the playlist {p['title']} is not as it was" for p in playlists
            if p["id"] in there and not _filled(items, p, gone, now)]


def _filled(items, playlist, gone, now):
    """Whether everything of the title is in this playlist again, in its place."""
    key, known, after, put = playlist["id"], {entry for entry, _ in playlist["items"]}, None, []
    have = items.entries(key)

    def added(rk):
        return next((e for e, item in have if item == rk and e not in known), None)
    for entry, was in playlist["items"]:
        if any(e == entry for e, _ in have):
            after = entry
        elif was in gone:
            rk, new = now.get(was), None
            try:
                if rk and not added(rk):
                    items.add_entry(key, rk)
                    have = items.entries(key)
                new = rk and added(rk)
                if new:
                    items.move_entry(key, new, after)
            except urllib.error.HTTPError:
                pass                                    # where it is in the end says it
            put.append((new, after))
            if new:
                known.add(new)
                after = new
    order = [None, *(e for e, _ in items.entries(key))]
    return all(new in order and order.index(new) == order.index(after) + 1 for new, after in put)
