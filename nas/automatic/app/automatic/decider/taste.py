"""What the page says about the viewer, counted from the play log.

mine() is the gate: a play of somebody else, or from a library the owner didn't name, goes no further."""
from collections import Counter
from statistics import median

from ..plays import as_of
from .page import genres, one_line

WEEK = 7 * 86400
FINISHED = 0.85             # credits run up to a tenth of a film
STARTED_S = 5 * 60          # less than this was a look, not a start
AGAIN_S = 12 * 3600         # the end of a film seen twice in one evening is one time
LEAST_TITLES, LEAST_IN_GENRE, GENRES_NAMED, RECENT_NAMED = 5, 3, 8, 40
EPISODES = 3                # more of them than this is more than a try


def mine(store, owner, sections, since, at):
    """The owner's plays in these libraries, as the log had them at that moment."""
    return [p for p in counts(store.plays(since), sections, at) if p["account_id"] == owner]


def counts(plays, sections, at):
    """Everybody's that were more than a look."""
    return [p for p in (as_of(p, at) for p in plays if p["at"] <= at)
            if p["section"] in sections and p["kind"] in ("movie", "episode") and p["guid"] and (was_finished(p) or p["watched_s"] >= STARTED_S)]


def was_finished(play):
    return bool(play["duration_s"] and play["reached_s"] and play["reached_s"] / play["duration_s"] >= FINISHED)


def _by_title(plays, kind, titles):
    out = {}
    for p in plays:
        if p["kind"] == kind and (titles.get(p["guid"]) or {}).get("title"):
            out.setdefault(p["guid"], []).append(p)
    return out


def _count(n, word):
    return f"{n:.0f} {word}{'' if round(n) == 1 else 's'}"


def _episodes(plays):
    return {p["episode_guid"] or p["rating_key"] for p in plays}


def last_two_weeks(plays, titles, now):
    """[(title's row, season or None, finished)] of the last two weeks, the newest first."""
    out = []
    for kind in ("movie", "episode"):
        for guid, those in _by_title([p for p in plays if p["at"] > now - 2 * WEEK], kind, titles).items():
            last = max(those, key=lambda p: p["at"])
            out.append((last["at"], titles[guid], last["season"], kind == "movie" and any(map(was_finished, those))))
    return [row[1:] for row in sorted(out, key=lambda row: -row[0])[:RECENT_NAMED]]


def lately(plays, titles, now):
    """The rows of "The last two weeks"."""
    return [lately_row(t, finished) for t, _, finished in last_two_weeks(plays, titles, now)]


def lately_row(t, finished):
    return {"title": one_line(t["title"]), "year": str(t["year"] or "?"), "genres": ", ".join(genres(t["genres"])) or "?",
            "what they did": "finished" if finished else "watching"}


def _tried(all_titles, good, titles):
    """{genre: (how many went well, how many were started)}, the most started first. good: those of all_titles that went well."""
    started, went_well = (Counter(g for guid in some for g in genres(titles[guid]["genres"])) for some in (all_titles, good))
    return {g: (went_well[g], n) for g, n in started.most_common()}


def _went_well(films, shows):
    """(the films they finished, the shows they saw more of than a try)."""
    return ({g: those for g, those in films.items() if any(map(was_finished, those))},
            [g for g, those in shows.items() if len(_episodes(those)) > EPISODES])


def by_genre(plays, titles):
    """{"films": {genre: (finished, started)}, "shows": {genre: (followed, started)}} of a year of mine()."""
    films, shows = _by_title(plays, "movie", titles), _by_title(plays, "episode", titles)
    finished, followed = _went_well(films, shows)
    return {"films": _tried(films, finished, titles), "shows": _tried(shows, followed, titles)}


def never(words, tried):
    """Nothing in any of these genres ever went well, as far as they were tried at all. tried: one of by_genre()."""
    known = [tried[w] for w in words if w in tried]
    return bool(known) and all(started >= LEAST_IN_GENRE and not good for good, started in known)


def _genre_line(start, all_titles, good, titles):
    named = [(g, *n) for g, n in list(_tried(all_titles, good, titles).items())[:GENRES_NAMED] if n[1] >= LEAST_IN_GENRE]
    named.sort(key=lambda one: (-one[1], one[2]))
    return f"{start}: {', '.join(f'{g} {good} of {started}' for g, good, started in named)}." if named else ""


def _week_line(films, shows, now):
    done = {}
    for p in [p for those in (*films.values(), *shows.values()) for p in those]:
        seen = done.setdefault(int((now - p["at"]) // WEEK), {"movie": set(), "episode": set()})
        if was_finished(p):
            seen[p["kind"]].add(p["episode_guid"] or p["guid"])
    counts = lambda kind, weeks: [len(done[w][kind]) for w in weeks]
    recent, normal = [w for w in done if w < 2], [w for w in done if w >= 2]
    if not normal:
        return ""
    both = lambda f, e: f"{_count(f, 'film')} and {_count(e, 'episode')}"
    return (f"In a normal week: {both(median(counts('movie', normal)), median(counts('episode', normal)))}. "
            f"In the last two weeks: {both(sum(counts('movie', recent)), sum(counts('episode', recent)))}.")


def _decade_line(guids, titles):
    decades = Counter(titles[g]["year"] // 10 * 10 for g in guids if titles[g]["year"])
    total = sum(decades.values())
    if total < LEAST_TITLES:
        return ""
    named = [(d, round(100 * n / total)) for d, n in decades.most_common(3)]
    others = 100 - sum(share for _, share in named) if len(decades) > 3 else 0
    return f"Decades: {', '.join([f'{d}s {share}%' for d, share in named] + ([f'others {others}%'] if others > 0 else []))}."


def _length_line(films, finished, titles):
    long = {g: titles[g]["minutes"] for g in films if titles[g]["minutes"]}
    parts = []
    for words, fits in (("under 2 hours", lambda m: m < 120), ("over 2 hours 30", lambda m: m > 150)):
        those = [g for g, m in long.items() if fits(m)]
        if those:
            parts.append(f"{sum(g in finished for g in those)} of {len(those)}{'' if parts else ' films'} {words}")
    return f"Length: finishes {', '.join(parts)}." if parts and len(long) >= LEAST_TITLES else ""


def _pace_line(shows, now):
    if len(shows) < LEAST_TITLES:
        return ""
    weeks = {}
    for guid, those in shows.items():
        for p in those:
            weeks.setdefault((guid, int((now - p["at"]) // WEEK)), []).append(p)
    pace = median(len(_episodes(those)) for those in weeks.values())
    second = sum(any((p["season"] or 0) >= 2 for p in those) for those in shows.values())
    return f"Pace with a show: usually {_count(pace, 'episode')} a week, and {second} of {len(shows)} shows reach a second season."


def _again_line(finished, titles):
    again = []
    for guid, those in finished.items():
        ends = sorted(p["at"] for p in those if was_finished(p))
        if any(b - a > AGAIN_S for a, b in zip(ends, ends[1:])):
            again.append(guid)
    if len(finished) < LEAST_TITLES or not again:
        return ""
    liked = [g for g, _ in Counter(g for guid in again for g in genres(titles[guid]["genres"])).most_common(2)]
    return f"Plays again: 1 film in {round(len(finished) / len(again))}{', mostly ' + ' and '.join(liked) if liked else ''}."


def counted(plays, titles, now):
    """The lines under "What Magnet counted", from a year of mine(). A line with too little behind it is left out."""
    films, shows = _by_title(plays, "movie", titles), _by_title(plays, "episode", titles)
    if len(films) + len(shows) < LEAST_TITLES:
        return []
    finished, followed = _went_well(films, shows)
    recent = [f"season {season} of {one_line(t['title'])}" if season is not None else
              f"{one_line(t['title'])} ({', '.join([*genres(t['genres'])[:1], str(t['year'] or '?')])})" for t, season, _ in last_two_weeks(plays, titles, now)]
    lines = [_week_line(films, shows, now),
             _genre_line("Films by genre, finished of started", films, finished, titles) if len(films) >= LEAST_TITLES else "",
             _genre_line(f"Shows by genre, more than {EPISODES} episodes of started", shows, followed, titles) if len(shows) >= LEAST_TITLES else "",
             _decade_line([*finished, *followed], titles), _length_line(films, finished, titles), _pace_line(shows, now),
             _again_line(finished, titles), f"Two weeks ago to now: {', '.join(recent)}." if recent else ""]
    return [line for line in lines if line]
