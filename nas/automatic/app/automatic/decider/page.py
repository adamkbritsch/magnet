"""The page the AI reads and the form it fills in, from the hub's texts in guides/ and forms/ (forms/PAGES.md has the rules).

What comes from outside becomes one harmless cell. Paths, files, people and volumes have no column here at all."""
import hashlib
import json
import os
import re
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
CELL, OWN_LINE = 140, 500
OLD_DAYS = 60
APOSTROPHES = dict.fromkeys(map(ord, "’‘ʼʻ´`′"))         # None: left out
GENRES = 3
# Plex's genre names that aren't the form's own words. A name that is in neither is left out.
OTHER_WORDS = {"sci-fi & fantasy": ("science fiction", "fantasy"), "sci-fi": ("science fiction",), "action & adventure": ("action", "adventure"),
               "war & politics": ("war",), "musical": ("music",), "children": ("family",), "kids": ("family",), "anime": ("animation",),
               "suspense": ("thriller",)}


def _read(name, folder=HERE):
    with open(os.path.join(folder, name), encoding="utf-8") as f:
        return f.read()


def _number(value):
    return type(value) in (int, float) and abs(value) < 1e15        # json reads NaN and Infinity too


def cut(text, most):
    """At the end of a word."""
    if len(text) <= most:
        return text
    head = text[:most - 3]
    return (head.rsplit(" ", 1)[0] if " " in head else head).rstrip(" ,;:.") + "..."


def one_line(text, most=CELL):
    text = "".join(" " if unicodedata.category(c)[0] == "C" or c.isspace() else c for c in str(text))
    return cut(re.sub(" +", " ", text.replace("|", "/")).strip(), most)


def plain(title):
    """A title for comparing: without case, accents and punctuation. An AI rarely copies the very apostrophe."""
    text = unicodedata.normalize("NFKD", str(title).translate(APOSTROPHES)).casefold()
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c)).replace("'", "")))


# ---- what the hub's files say ----
def _all_columns():
    found = {}
    for entry in re.findall(r"^- `# (.+(?:\n(?!- |\n).*)*)", _read("forms/PAGES.md"), re.M):
        head, colon, names = entry.partition("`: ")
        if colon:
            names = re.sub(r"\([^)]*\)", "", names.replace("\n", " ")).split(".")[0]
            found[head] = [" ".join(name.split()) for name in names.split(",")]
    return found


COLUMNS = _all_columns()
GUIDES = {job: re.findall(r"`(\w+)\.md`", names) for job, names in re.findall(r"^\| (\w+) \| (`.*`) \|$", _read("forms/PAGES.md"), re.M)}
WORDS = json.loads(_read("forms/look.json"))["properties"]["searches"]["items"]["properties"]["genre"]["enum"]
TITLE = json.loads(_read("forms/rows.json"))["properties"]["first"]["items"]["properties"]["title"]["maxLength"]     # a longer one couldn't be given back


def columns(head):
    return COLUMNS[head]


def genres(names):
    """At most three, in the form's words."""
    out = []
    for name in names if isinstance(names, (list, tuple)) else ():
        name = str(name).casefold()
        out += [w for w in OTHER_WORDS.get(name, (name,)) if w in WORDS and w != "none" and w not in out]
    return out[:GENRES]


# ---- the request ----
def numbered(titles, rng):
    """The titles in a new order, each with a new id from 1 up."""
    ids = rng.sample(range(1, len(titles) + 1), len(titles))
    out = [{**title, "id": i} for title, i in zip(titles, ids)]
    rng.shuffle(out)
    return out


def _came(at, now):
    if not _number(at):
        return "?"
    days = max(0, int((now - at) // 86400))
    return "older" if days > OLD_DAYS else "today" if days == 0 else "1 day" if days == 1 else f"{days} days"


def _length(title):
    seasons, minutes = title.get("seasons"), title.get("minutes")
    parts = [f"{seasons:.0f} season{'' if seasons == 1 else 's'}"] if _number(seasons) else []
    return ", ".join(parts + ([f"{minutes:.0f} min"] if _number(minutes) else [])) or "?"


def _played(title):
    plays, episodes = title.get("plays"), title.get("episodes")
    if isinstance(episodes, list) and len(episodes) == 2 and all(map(_number, episodes)):
        times = round(plays / episodes[1]) if _number(plays) and episodes[1] and episodes[0] >= episodes[1] else 0
        return f"{episodes[0]} of {episodes[1]}" + (f", {times}x" if times > 1 else "")
    return "?" if episodes is not None or not _number(plays) else f"{plays}x" if plays else "0"


def _series(series):
    if not isinstance(series, dict) or not _number(series.get("part")) or not _number(series.get("of")):
        return "-"
    text, before = f"{series['part']} of {series['of']}", series.get("before_seen")
    return f"{text}, part {series['part'] - 1} {'seen' if before else 'not seen'}" if series["part"] > 1 and isinstance(before, bool) else text


def rows_cells(title, now, fronts):
    """One candidate of the script's file. fronts: on how many of the last 7 nights it stood in front."""
    score = title.get("score")
    return {"title": one_line(title.get("title", "?"), TITLE), "year": str(title["year"]) if _number(title.get("year")) else "?",
            "genres": ", ".join(genres(title.get("genres"))) or "?", "length": _length(title), "came": _came(title.get("came"), now),
            "score": f"{score:.1f}" if _number(score) else "?", "played": _played(title), "series": _series(title.get("series")),
            "up front": f"{fronts} of 7", "note": one_line(title.get("note") or "")}


def table(head, rows):
    cols = columns(head)
    return "\n".join([f"# {head}", "", " | ".join(cols), *(" | ".join(str(row[c]) for c in cols).rstrip() for row in rows)])


def rows_page(today, viewer, lately, tonight):
    """today: today_line; viewer: (the owner's own lines, the counted ones); lately, tonight: rows of cells."""
    parts = {name: "\n".join(f"- {one_line(line, OWN_LINE)}" for line in lines) or "Nothing yet." for name, lines in zip(("words", "counted"), viewer)}
    who = re.sub(r"\{(words|counted)\}", lambda m: parts[m[1]], _read("forms/viewer.md")).strip()
    return "\n\n".join([f"# Today\n\n{today}", who, *([table("The last two weeks", lately)] if lately else []), table("Tonight's list", tonight),
                        _read("forms/rows.md").strip()]) + "\n"


def form_for(job, tonight):
    ids = sorted(row["id"] for row in tonight)

    def fill(node):
        if isinstance(node, dict):
            return {k: fill(v) for k, v in node.items()}
        return ids if node == ["@tonight"] else node
    return fill(json.loads(_read(f"forms/{job}.json")))


# ---- the part that is the same every night ----
def _private(folder, name):
    try:
        return _read(name, folder)
    except OSError:
        return ""


def system_text(job, private_dir):
    """(the text, {file: the first 12 of its SHA-256}). Only a changed file changes it."""
    names = [f"guides/{guide}.md" for guide in ("role", *GUIDES[job], "calendar", "reasons")]
    files = {name: _read(name) for name in names}
    parts = [files[name].strip() for name in names]
    examples = _private(private_dir, "examples.md")
    split = re.split(r"(?m)^## (\w+)\n", examples)
    if own := dict(zip(split[1::2], split[2::2])).get(job, "").strip():
        parts.append(f"# Examples\n\n{own}")
        files["examples.md"] = examples
    files |= {name: _read(name) for name in (f"forms/{job}.json", f"forms/{job}.md", "forms/viewer.md")}
    return "\n\n".join(parts) + "\n", {name: hashlib.sha256(text.encode()).hexdigest()[:12] for name, text in files.items()}


def own_words(private_dir, day=None):
    """The owner's own lines: each "- " in words.md, with the indented lines under it. day: only what they had said by that past day;
    a line that doesn't begin with its date may be newer."""
    lines = [one_line(line, OWN_LINE) for line in re.findall(r"^- (.+(?:\n[ \t]+\S.*)*)", _private(private_dir, "words.md"), re.M)]
    return [line for line in lines if day is None or re.match(r"\d{4}-\d\d-\d\d\b", line) and line[:10] <= day.isoformat()]
