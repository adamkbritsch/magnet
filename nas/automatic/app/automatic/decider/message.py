"""The AI's own message about the two rows: what stands out in the counting, the page it writes from, and what of its answer is taken.

Magnet finds the occasion, and the AI is asked only when there is one (forms/MESSAGES.md has the rules)."""
import calendar
import json
import re
from datetime import date, datetime, timedelta

from .check import fits
from .clock import US_DAYS
from .page import WORDS, _read, columns_in, genres, one_line, opening, plain, table_of, versions
from .taste import EPISODES, WEEK, was_finished

EXPECTED, WISHED, BACK = 3, 5, 2        # titles a kind stands out with: that they would have played, that stood in front, that they finished
SHOWN, NAMED = 10, 5                    # titles of the table for each of films and shows; titles a kind needs for the record's line
NEVER, UP = "never played", timedelta(hours=4)      # the row of a night goes up at 04:00

# ---- what the hub's files say ----
MESSAGES = _read("forms/MESSAGES.md")
COLUMNS = columns_in(MESSAGES)
NO = {plain(word) for word in re.search(r"turns it down \(([^)]+)\)", MESSAGES)[1].split(",")}


def _as_template(line):
    for number, name in ((r"\d+(?= titles)", "{n}"), (r"(?<=they played )\d+", "{others}"), (r"(?<=they finished )\d+", "{done}"), (r" on \d+ [A-Z]\w+", "{day}")):
        line = re.sub(number, name, line)
    return line


LEFT, ASKED_FOR, TURNED_DOWN = map(_as_template, re.findall(r'^  - "\w+: (.+)"$', MESSAGES, re.M))


# ---- what stood in front ----
def standing(stood, plays, titles, known, clock):
    """One row for each title of rows.STOOD, with its nights and what the viewer did with it from the first one on. plays: the viewer's;
    titles: {guid: its row}; known: {IMDb id: its genres, the main one first}."""
    by = {}
    for p in plays:
        t = titles.get(p["guid"]) or {}
        for name in {t.get("imdb"), (plain(t.get("title") or ""), t.get("year"))} - {"", None}:
            by.setdefault((t.get("kind"), name), []).append(p)
    out = {}
    for night in sorted(stood):
        for row, some in stood[night].items():
            kind = "movie" if row == "films" else "show"
            for i, imdb, title, year in some:
                if title:
                    one = out.setdefault((kind, imdb or (plain(title), year)), {"first": night, "nights": 0})
                    one.update(id=i, imdb=imdb, title=title, year=year, kind=kind, genres=known.get(imdb, ()), nights=one["nights"] + 1)
    for one in out.values():
        up = (datetime.fromisoformat(one.pop("first")) + UP).replace(tzinfo=clock.zone).timestamp()
        those = by.get((one["kind"], one["imdb"])) or by.get((one["kind"], (plain(one["title"]), one["year"])), [])
        one["happened"] = _happened(one["kind"], [p for p in those if p["at"] >= up], clock.clock())
    return list(out.values())


def _happened(kind, plays, now):
    """In the page's words. How many episodes a show has isn't in the play log, so none is called finished."""
    if not plays:
        return NEVER
    if kind == "movie" and any(map(was_finished, plays)):
        return "finished"
    more_than_a_try = kind == "show" and len({p["episode_guid"] or p["rating_key"] for p in plays}) > EPISODES
    return "watching" if more_than_a_try or max(p["last"] or p["at"] for p in plays) > now - 2 * WEEK else "stopped"


def kinds(rows):
    """{main genre: (played, titles)}, the most titles first."""
    found = {}
    for row in rows:
        if row["genres"]:
            played, n = found.get(row["genres"][0], (0, 0))
            found[row["genres"][0]] = played + (row["happened"] != NEVER), n + 1
    return dict(sorted(found.items(), key=lambda one: -one[1][1]))


def record(rows):
    """The lines of "Your record"."""
    finished, left = (sum(row["happened"] == what for row in rows) for what in ("finished", NEVER))
    by = ", ".join(f"{g} {played} of {n}" for g, (played, n) in kinds(rows).items() if n >= NAMED)
    return [f"In front in the last 8 weeks: {len(rows)} title{'' if len(rows) == 1 else 's'}. "
            f"Finished {finished}, started {len(rows) - finished - left}, never played {left}.",
            *([f"By main genre, played of put in front: {by}."] if by else [])]


# ---- what stands out ----
def named(genre, text):
    """Whether the text has this genre as a word, or its plural."""
    text = f" {plain(text)} "
    return any(f" {word} " in text for word in (genre, genre + "s", re.sub("y$", "ies", genre)))


def answer_line(day, title, answer):
    """The viewer's answer as one of their own lines."""
    return f'{day}: asked "{title}", they chose "{answer}"'


def answers(store, zone, day=None):
    """The owner's answers as lines of their own, the newest first. day: only what they had said by then."""
    found = [(datetime.fromtimestamp(m["done"], zone).date(), m) for m in store.decider_messages() if m["answer"]]
    return [answer_line(on.isoformat(), m["title"], m["answer"]) for on, m in sorted(found, key=lambda one: one[1]["done"], reverse=True) if day is None or on <= day]


def merged(own, answers):
    """Both in one list, the newest first; the owner's own lines keep their order. Each answer begins with its day."""
    out, left = [], list(answers)
    for line in own:
        while left and re.match(r"\d{4}-\d\d-\d\d\b", line) and left[0][:10] > line[:10]:
            out.append(left.pop(0))
        out.append(line)
    return out + left


def _said_on(line):
    try:
        day = date.fromisoformat(line[:10])
    except ValueError:
        return ""
    return f" on {day.day} {calendar.month_name[day.month]}"


def stands_out(some, words, had, done):
    """[(genre, its line)], the most titles first: what doesn't fit together. some: kinds(); words: the viewer's own lines, the newest
    first; had: the titles of the last half year's messages; done: {main genre: what they finished in the last two weeks}."""
    played, shown = (sum(one[i] for one in some.values()) for i in (0, 1))
    had = [*had, *(line for line in words if re.match(r'\S+: asked "', line))]
    out = []
    for genre in sorted(WORDS, key=lambda g: -some.get(g, (0, 0))[1]):
        if any(named(genre, title) for title in had):
            continue
        said, (theirs, n), finished = next((line for line in words if named(genre, line)), ""), some.get(genre, (0, 0)), done.get(genre, 0)
        if said and NO & set(plain(said).split()):
            line = TURNED_DOWN if finished >= BACK else ""
        elif said:
            line = ASKED_FOR if n >= WISHED and not theirs else ""
        else:
            line = LEFT if not theirs and n * played >= EXPECTED * (shown - n) > 0 else ""
        if line:
            out.append((genre, f"{genre}: " + line.format(n=n, others=played, done=finished, day=_said_on(said))))
    return out


# ---- the page ----
def system_text():
    """(the text, {file: its version}): its guide alone."""
    files = {name: _read(name) for name in ("guides/message.md", "forms/message.md", "forms/message.json", "forms/MESSAGES.md", "forms/viewer.md")}
    return files["guides/message.md"].strip() + "\n", versions(files)


def key(row):
    """What makes a title the same one in two lists."""
    return row["kind"], plain(row["title"]), row["year"]


def with_ids(lists, rng):
    """The same lists in a new order. A title that is in two of them, by its "key", has one id."""
    keys = list(dict.fromkeys(row["key"] for rows in lists for row in rows))
    ids = dict(zip(keys, rng.sample(range(1, len(keys) + 1), len(keys))))
    out = [[{**row, "id": ids[row["key"]]} for row in rows] for rows in lists]
    for rows in out:
        rng.shuffle(rows)
    return out


def front_rows(rows, out):
    """The rows of "What you put in front": of the kinds that stand out, the ten films and the ten shows with the most nights."""
    about = {genre for genre, _ in out}
    those = sorted((row for row in rows if row["genres"] and row["genres"][0] in about), key=lambda row: -row["nights"])
    return [{"key": key(row), "title": one_line(row["title"]), "kind": word, "genres": ", ".join(genres(row["genres"])), "nights in front": row["nights"],
             "what happened": row["happened"]} for kind, word in (("movie", "film"), ("show", "show")) for row in [r for r in those if r["kind"] == kind][:SHOWN]]


def message_page(today, viewer, out, front, said, lately, before):
    """said: record()'s lines; before: the rows of "Your last messages". What is empty is left out."""
    parts = [("What stands out", "\n".join(f"- {line}" for _, line in out)), ("What you put in front", front), ("Your record", "\n".join(said)),
             ("The last two weeks", lately), ("Your last messages", before)]
    return "\n\n".join([*opening(today, viewer), *(f"# {head}\n\n{part if isinstance(part, str) else table_of(COLUMNS[head], part)}" for head, part in parts if part),
                        _read("forms/message.md").strip()]) + "\n"


def form(ids):
    shape = json.loads(_read("forms/message.json"))
    shape["properties"]["titles"]["items"]["enum"] = sorted(set(ids))
    return shape


# ---- the answer ----
NUMBERS = {word: str(n) for n, word in enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2)}
DIGITS = re.compile(r"\d+(?:[.,]\d+)*")
OUTSIDE = re.compile(r"https?:|www\.|[@\\]|//|(?:^|\s)/\w|\w/\w+/|[^\W\d_]\.[^\W\d_]", re.I)       # a link, an address, a path, a file's name
END = r"[.!?…][\"'”’)]?"
ALWAYS = {"i", "magnet", "tv", "ok", "new", "year"} | {plain(name) for day in calendar.day_name for name in (day, day + "s")} | {plain(name) for name in calendar.month_name[1:]}


def _holidays(days):
    return {word for entry in f"{US_DAYS}|{days}".split("|") for word in plain(entry.partition("=")[0]).split()}


def _strange(texts, parts, page, days):
    """What the page doesn't have, in words: a number, or a name in a paragraph."""
    words = {*plain(page).split(), *plain(re.sub("['’]", " ", page)).split()}
    numbers, names = set(DIGITS.findall(page)), words | ALWAYS | _holidays(days)
    for text in texts:
        if any(n not in numbers for n in DIGITS.findall(text)) or any(w in NUMBERS and w not in words and NUMBERS[w] not in numbers for w in plain(text).split()):
            return "a number the page doesn't have"
    for sentence in (s for part in parts for s in re.split(r"(?<=[.!?:…])[\"'”’)]*\s+", part)):
        for word in re.findall(r"[^\W\d_][\w'’-]*", sentence)[1:]:
            if word[0].isupper() and plain(word) not in names and not set(plain(re.split("['’]", word)[0]).split()) <= names:
                return "a name the page doesn't have"
    return ""


def message_check(page, titles, about, before, days=""):
    """The check an Asker takes, for one page. titles: {id: title}; about: the genres that stand out; before: the last messages' titles;
    days: today_line's."""
    shape = form(titles)
    sizes = shape["properties"]

    def line(text):
        return one_line(text, len(text) + 3) if isinstance(text, str) else ""

    def taken(answer):
        """(the message as it is shown, "") or (None, why not)."""
        if answer["send"] not in sizes["send"]["enum"]:
            return None, "a value the form doesn't have"
        if answer["send"] == "nothing":
            return {"send": "nothing"}, ""
        title, parts, answers = line(answer["title"]), [p for p in map(line, answer["text"]) if p], [line(a) for a in answer["answers"]]
        if not 0 < len(title) <= sizes["title"]["maxLength"]:
            return None, "no title, or a long one"
        if not 0 < len(parts) <= sizes["text"]["maxItems"] or any(len(p) > sizes["text"]["items"]["maxLength"] for p in parts):
            return None, "no text, or too much of it"
        whole = [re.match(rf"[^\n]*{END}(?=\s|$)", p) for p in parts]
        parts = [found[0] for found in whole if found]
        if not parts:
            return None, "no full sentence"
        if any(re.match(r"[^\w]*[a-z]", p) for p in parts):
            return None, "a paragraph that begins in the middle"
        if len(answers) != 2 or len({*map(plain, answers), ""}) != 3 or any(len(a) > sizes["answers"]["items"]["maxLength"] for a in answers):
            return None, "not two different answers"
        texts = [title, *parts, *answers]
        if any(map(OUTSIDE.search, texts)):
            return None, "a link, an address or a path"
        if why := _strange(texts, parts, page, days):
            return None, why
        if plain(title) in map(plain, before):
            return None, "asked before"
        subjects = [genre for genre in about if any(named(genre, text) for text in (title, *parts))]
        if len(subjects) != 1:
            return None, "two subjects" if subjects else "about something that doesn't stand out"
        said = f" {plain(' '.join(parts))} "
        ids = [i for i in answer["titles"] if type(i) is int and i in titles and f" {plain(titles[i])} " in said]
        return {"send": answer["send"], "title": title, "text": parts, "titles": list(dict.fromkeys(ids))[:sizes["titles"]["maxItems"]], "answers": answers}, ""

    def check(text):
        answer, why = fits(text, shape)
        if answer is not None:
            answer, why = taken(answer)
        return answer, [why] if why else []
    return check
