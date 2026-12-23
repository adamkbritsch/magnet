"""A title Plex had forgotten is back in its folder. Plex lists it as something new, and gives it only the plays, which it
keeps by what a title is. The rest comes from the journal: `before`, PlexItems' records from when it left."""
from .plex_items import _parts, differences, lost_subtitles

TAGS = {"labels": "label", "collections": "collection"}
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
             and details[now[b["rk"]]].get("guid") != b["guid"]]
    return now, missing, other


def put_back(items, section, before, now):
    """Labels, collections, the date it was added and what somebody had written over, and a play or a resume point that did
    not come by itself."""
    after = {i["rk"]: i for i in items.items(sorted(set(now.values())))}
    for b in before:
        a = after.get(now[b["rk"]])
        if a is None:
            continue
        tags = {field: sorted({*b[t], *a[t]}) for t, field in TAGS.items() if not set(b[t]) <= set(a[t])}
        edits = {f: v for f, v in b.get("edits", {}).items() if a["edits"].get(f) != v}
        if b["added"] and a["added"] != b["added"]:     # else it comes up as a new arrival
            edits["addedAt"] = b["added"]
        if tags or edits:
            items.edit(section, b, a["rk"], tags, edits)
        if b["type"] in PLAYED and b["views"] and not a["views"]:
            items.plex.scrobble(a["rk"])
        if b["type"] in PLAYED and b["offset"] and not a["offset"] and a["views"] <= b["views"]:
            items.plex.progress(a["rk"], b["offset"])


def not_as_before(items, before, now, folder):
    """What is still not as it was, in sentences. Pictures puts the pictures back, and locks them."""
    after, out = {i["rk"]: i for i in items.items(sorted(set(now.values())))}, []
    for b in before:
        a = after.get(now[b["rk"]])
        if a is None:
            out.append(f"{b['title']} is gone")
            continue
        was = {**b, "views": b["views"] and 1 if b["type"] in PLAYED else 0,
               "locks": [x for x in b["locks"] if x in b.get("edits", {})],
               **{t: a[t] for t in TAGS if set(b[t]) <= set(a[t])}}         # more of them is no loss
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
