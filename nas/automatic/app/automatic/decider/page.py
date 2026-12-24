"""The page the AI reads and the form it fills in, from the hub's texts in guides/ and forms/ (forms/PAGES.md has the rules).

What comes from outside becomes one harmless cell. Paths, files, people and volumes have no column here at all."""
import difflib
import hashlib
import json
import os
import re
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
CELL, OWN_LINE, OWN_LINES = 120, 500, 40
OLD_DAYS = 60
APOSTROPHES = dict.fromkeys(map(ord, "’‘ʼʻ´`′"))         # None: left out
GENRES = 3


def _read(name, folder=HERE):
    with open(os.path.join(folder, name), encoding="utf-8-sig") as f:      # some editors put a mark at the start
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
PAGES = _read("forms/PAGES.md")
KEPT_HEAD, KEPT_JOBS, KEPT_COLUMNS = re.search(r"^`# (.+)` \((.+), right after it\)[^`]*? titles: ([^.]+)\.", PAGES, re.M).groups()


def _names(text):
    names = re.sub(r"\([^)]*\)", "", text.replace("\n", " ")).split(".")[0]
    return [" ".join(name.split()) for name in names.split(",")]


def columns_in(text):
    """{a section: its columns}, for each that one of the hub's texts gives any."""
    found = {}
    for entry in re.findall(r"^- `# (.+(?:\n(?!- |\n).*)*)", text, re.M):
        head, colon, names = entry.partition("`: ")
        if colon:
            found[head] = _names(names)
    return found


def _all_heads(job):
    """The sections of a job's page, in their order."""
    block = re.search(rf"^## {job.capitalize()}\n(.*?)(?=^## )", PAGES, re.M | re.S)[1]
    return [KEPT_HEAD] * (job.capitalize() in KEPT_JOBS) + re.findall(r"^- `# ([^`]+)`", block, re.M)


def _the_form(job):
    return json.loads(_read(f"forms/{job}.json"))


def _lists_in(node):
    """The "@name" of every list a part of the form takes its ids from."""
    if isinstance(node, dict):
        node = list(node.values())
    return [name for one in node for name in _lists_in(one)] if isinstance(node, list) else [node[1:]] if isinstance(node, str) and node[:1] == "@" else []


def _all_lists(job):
    """{the form's name of a list: its heading}. A list that was renamed in one file only is found here, not at night."""
    out = {}
    for name in _lists_in(_the_form(job)):
        out[name], = [head for head in HEADS[job] if head.lower().replace(" ", "_").startswith(name)]
    return out


COLUMNS = {KEPT_HEAD: _names(KEPT_COLUMNS), **columns_in(PAGES)}
GUIDES = {job: re.findall(r"`(\w+)\.md`", names) for job, names in re.findall(r"^\| (\w+) \| (`.*`) \|$", PAGES, re.M)}
HEADS = {job: _all_heads(job) for job in GUIDES}
LISTS = {job: _all_lists(job) for job in GUIDES}
# A line of the form's words that names one of these goes when that list isn't on the page.
ONLY_AT_TIMES = re.findall(r'"([^"]+)"', re.search(r"which\s+this\s+page\s+doesn't\s+have\s+\(([^)]+)\)", PAGES)[1])
# The sentence of the second question, for what waits: A to D.
WAITS = {why: f"{words} " + " ".join(re.search(r'followed by "([^"]+)"', PAGES)[1].split())
         for why, words in re.findall(r'^  - ([A-D]): "(.+)"$', PAGES, re.M)}
# {a rule's code: what it gives way to}: A to D as in WAITS.
NEEDED = re.search(r'\bnote: "([^"]+)"', PAGES)[1]           # a title without which the others are too small
GIVES = {code: "".join(re.findall(r"\b[A-D]\b", ways))
         for code, ways in re.findall(r"^\| `(\w+)` \|.*\| ([^|]+) \|$", PAGES.split("| Code | It speaks ")[1], re.M)}
WORDS = json.loads(_read("forms/genres.json"))
TITLE = _the_form("rows")["properties"]["first"]["items"]["properties"]["title"]["maxLength"]     # a longer one couldn't be given back


def age(at, now):
    """How long ago, in the page's words: "today", "1 day", "5 weeks", "3 months", "4 years"; "never" without a time."""
    if at is None:
        return "never"
    days = max(0, int((now - at) // 86400))
    if not days:
        return "today"
    length, word = (1, "day") if days < 14 else (7, "week") if days < 91 else (365 / 12, "month") if days < 3 * 365 else (365, "year")
    n = int(days // length)
    return f"{n} {word}{'' if n == 1 else 's'}"


def columns(head):
    return COLUMNS[head]


def genres(names):
    """At most three, and only the words of forms/genres.json."""
    names = [str(name).casefold() for name in names] if isinstance(names, (list, tuple)) else []
    return [name for name in dict.fromkeys(names) if name in WORDS][:GENRES]


# ---- the request ----
def numbered(lists, rng):
    """Every list in a new order, each title with a new id: from 1 up, over all lists together."""
    ids = iter(rng.sample(range(1, sum(map(len, lists.values())) + 1), sum(map(len, lists.values()))))
    out = {name: [{**title, "id": next(ids)} for title in titles] for name, titles in lists.items()}
    for titles in out.values():
        rng.shuffle(titles)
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
    if series is None:
        return "?"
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


def _cell(column, row):
    value = row.get(column)
    if value is None:
        return "" if column == "note" else "?"
    if type(value) is int and column in ("size", "free for arrivals", "must leave"):
        return f"{value} GB"
    return one_line(value)


def table_of(cols, rows):
    return "\n".join([" | ".join(cols), *(" | ".join(_cell(c, row) for c in cols).rstrip() for row in rows)])


def table(head, rows):
    return table_of(columns(head), rows)


def _known(job, lists):
    if odd := set(lists) - set(LISTS[job]):
        raise ValueError(f"the {job} form has no list {sorted(odd)[0]}")


def _ids(node, lists):
    """What each part of the form that takes ids may hold on this page: "@name" stands for a list."""
    if not isinstance(node, dict):
        return []
    own = [[i for i in node["enum"] if not _lists_in([i]) or lists.get(i[1:])]] if _lists_in(node.get("enum")) else []
    return own + [found for one in node.values() for found in _ids(one, lists)]


def _levers(job, lists, only=None):
    """{a part of the form that takes ids: whether it is on this page}: not without its lists."""
    return {lever: all(_ids(node, lists)) and (only is None or lever in only)
            for lever, node in _the_form(job)["properties"].items() if _lists_in(node)}


def _form_words(job, lists, only):
    levers, out = _levers(job, lists, only), []
    absent = [head for name, head in LISTS[job].items() if head in ONLY_AT_TIMES and not lists.get(name)]
    for line in _read(f"forms/{job}.md").strip().split("\n"):
        if line.startswith("{"):
            line = json.dumps({k: v for k, v in json.loads(line).items() if levers.get(k, True)}, ensure_ascii=False)
        elif any(f"`{lever}`" in line for lever, here in levers.items() if not here) or any(f'"{head}"' in line for head in absent):
            continue
        out.append(line)
    return "\n".join(out)


def opening(today, viewer):
    """The first sections of every page."""
    said = {name: "\n".join(f"- {one_line(line, OWN_LINE)}" for line in lines) or none
            for name, lines, none in zip(("words", "counted"), viewer, ("The viewer hasn't told Magnet anything yet.", "Nothing yet."))}
    return [f"# Today\n\n{today}", re.sub(r"\{(words|counted)\}", lambda m: said[m[1]], _read("forms/viewer.md")).strip()]


def page(job, today, viewer, lists, parts=None, only=None):
    """today: today_line; viewer: (the owner's own lines, the counted ones); lists: {the form's name: numbered rows}; parts: {heading of any
    other section: text, rows, or several of those}. What is empty is left out. only: the parts of the form that take ids and stay."""
    _known(job, lists)
    parts = {**(parts or {}), **{LISTS[job][name]: rows for name, rows in lists.items()}}
    if odd := set(parts) - set(HEADS[job]):
        raise ValueError(f"the {job} page has no section {sorted(odd)[0]}")
    out = opening(today, viewer)
    for head in HEADS[job]:
        some = parts.get(head) or ""
        texts = [table(head, one) if isinstance(one, list) else one for one in (some if isinstance(some, tuple) else (some,)) if one]
        out += ["\n\n".join([f"# {head}", *texts])] if texts else []
    return "\n\n".join([*out, _form_words(job, lists, only)]) + "\n"


def rows_page(today, viewer, lately, tonight):
    return page("rows", today, viewer, {"tonight": tonight}, {"The last two weeks": lately})


def form_for(job, lists, only=None):
    """The form with this page's ids. A part whose lists aren't on the page is gone."""
    _known(job, lists)

    def fill(node):
        if isinstance(node, dict):
            return {k: fill(v) for k, v in node.items()}
        if isinstance(node, list):
            return [i for one in node for i in (sorted(row["id"] for row in lists.get(one[1:], ())) if _lists_in(one) else [fill(one)])]
        return node
    form = _the_form(job)
    for lever, here in _levers(job, lists, only).items():
        if not here:
            del form["properties"][lever]
            form["required"].remove(lever)
    return fill(form)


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
    return "\n\n".join(parts) + "\n", versions(files)


def versions(files):
    """{file: the first 12 of its SHA-256}. files: {file: its text}."""
    return {name: hashlib.sha256(text.encode()).hexdigest()[:12] for name, text in files.items()}


# ---- the owner's own lines ----
OWN = re.compile(r"^- (.+(?:\n[ \t]+\S.*)*)\n?", re.M)        # one of words.md, with the indented lines under it


def own_words(private_dir, day=None):
    """The owner's own lines: each "- " in words.md, the newest first and those without a date last. day: only what they had said by
    that past day; a line that doesn't begin with its date may be newer."""
    lines = [one_line(line, OWN_LINE) for line in OWN.findall(_private(private_dir, "words.md"))]
    dated = [(line[:10] if re.match(r"\d{4}-\d\d-\d\d\b", line) else "", line) for line in lines]
    return [line for on, line in sorted(dated, key=lambda one: one[0], reverse=True) if day is None or "" < on <= day.isoformat()]


def own_typed(line):
    """One of these lines as the owner typed it: without its date, and on one line."""
    return " ".join(part.strip() for part in re.sub(r"^\d{4}-\d\d-\d\d(:\s*|\s+)(?=\S)", "", line).splitlines()).strip()


def own_shown(words):
    """The owner's lines in the text of words.md, as they typed them."""
    return [line for line in map(own_typed, OWN.findall(words)) if line]


def own_changed(words, typed, today):
    """The text of words.md with the lines of typed in place of the ones it has. A line that is there already stays as and where it stands,
    with its date, wherever typed has it. Any other gets today's, and comes after the one before it in typed; but one that is much like a
    line that is gone from there was only edited, and takes its place. What is no line of the owner's stays where it is. ValueError for a
    new line that is longer than the AI's page would take, and for too many lines, unless they are fewer than before."""
    found = [m for m in OWN.finditer(words) if own_typed(m[1])]
    there, lines = {}, []               # {a line as typed: its places}, [(a line of typed, its place or None)]; the first place is 1
    for place, m in enumerate(found, 1):
        there.setdefault(own_typed(m[1]), []).append(place)
    for n, one in enumerate(map(str.strip, typed.splitlines()), 1):
        if one_line(one):
            lines.append((one, there[one].pop(0) if there.get(one) else None))
            if not lines[-1][1] and len(one_line(line := f"{today} {one}", len(line))) > OWN_LINE:
                raise ValueError(f"line {n} is too long: a line has {OWN_LINE - len(f'{today} ')} characters at most")
    gone = {one: places[0] for one, places in there.items() if places}
    if not gone and all(place for _, place in lines):
        return words
    if len(lines) > OWN_LINES and len(lines) >= len(found):
        raise ValueError(f"there are {len(lines)} lines, and {OWN_LINES} is the most")
    at, texts = 0, [[] for _ in range(len(found) + 1)]          # what stands at each place and right after it; 0 is above the first
    for n, (one, place) in enumerate(lines, 1):
        text = found[place - 1][0] if place else f"- {today} {one}\n"
        if not place:
            until = next((later for _, later in lines[n:] if later), len(texts))
            like = difflib.get_close_matches(one, [old for old, p in gone.items() if at < p < until], 1)
            place = gone.pop(like[0]) if like else at
        at = place
        texts[at].append(text)
    rest = [words[a:b] for a, b in zip([0, *(m.end() for m in found)], [*(m.start() for m in found), len(words)])]
    parts, out = [rest[0], *texts[0]], ""
    for new, after in zip(texts[1:], rest[1:]):
        parts += [*new, after]
    for part in parts:
        out += "\n" * (part != "" and out[-1:] not in ("", "\n")) + part
    return out
