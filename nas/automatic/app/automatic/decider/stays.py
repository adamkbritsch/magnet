"""Why a title stays. The one place for it: the lists on the page, the weekly list, "Ask about" and the last look before an offload
all ask why(). What isn't known is a reason too.

Some reasons are a plain no. The others are the rules of forms/PAGES.md, and each gives way to something more important: A, B, C or D
of its table. Their words are for the AI's page, where "you" is the AI and the owner is "the viewer"."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from .clock import when
from .page import GIVES, age, genres

DAY = 86400
MONTH, PLAYED, PARTWAY, UNSEEN, YEAR = 30, 90, 183, 183, 365               # days, the last one included
ARRIVED, SEASON, HOLIDAY, THREE_WEEKS = 27, 92, 42, 21
CHECKS, TWO_YEARS, COMFORT = 8, 2, 3
KEEPING, WATCHING, LONGER, PROTECTED, NO, MOVED = "keeping", "watching", "longer", "protected", "no", "moved"
OWNERS = "owners"                  # what why() is asked for the owner's own yes to this very title


@dataclass(frozen=True)
class Around:
    """What is known beside the title itself. The sets and dicts are by Plex's guid where nothing else is said."""
    at: float
    today: date                                     # the owner's
    playing: frozenset | set = frozenset()
    arrivals: dict = field(default_factory=dict)    # when Magnet brought it by itself
    back: dict = field(default_factory=dict)        # when the owner brought it back
    visionary: frozenset | set | None = frozenset()         # the folders it works on or has queued; None: its list was never read
    roles: dict = field(default_factory=dict)       # {collection: the role the owner gave it}
    seasons: dict = field(default_factory=dict)     # season_ahead() of each show that has one
    holidays: dict = field(default_factory=dict)    # {name: its next date}, the nearest first
    kinds: dict = field(default_factory=dict)       # {main genre: how many titles there are, the owner's own folders included}
    zone: object = timezone.utc                     # the owner's


@dataclass(frozen=True)
class Reason:
    code: str
    text: str
    asks: bool = False          # the owner may be asked about it: it is only their own word that keeps it

    @property
    def gives(self):
        """What it gives way to; "" for a plain no."""
        return GIVES.get(self.code, "")

    @property
    def told(self):
        """The same for the owner, who is "you" there."""
        if not self.gives:
            return self.text
        words = re.sub(r"\byou\b", "the AI", self.text)
        return words.replace("the viewer", "you").replace("hasn't", "haven't") if "the viewer" in words else words


def sundays(n):
    """In seconds: over by the nth Sunday from now, also when that night's work begins earlier than this one's ended, or the clocks change."""
    return n * 7 * DAY - 3 * 3600


def _ago(at, around):
    since = age(at, around.at)
    return since if since == "today" else since + " ago"


def _within(at, days, around):
    return at is not None and (around.at - at) // DAY <= days


def _held(t, around):
    return [(until, reason) for reason, until in t.tags if reason != KEEPING and (not until or until >= around.today.isoformat())]


def season_ahead(episodes, today):
    """(its number, its first day) of the season that is coming out, or else of the one that starts within three months; or None.
    episodes: those of nfo's lists, the ones to come included."""
    found = {}
    for e in episodes:
        if e.kind == "regular":
            try:
                found.setdefault(e.season, []).append(date.fromisoformat(e.aired[:10]))
            except ValueError:
                found.setdefault(e.season, []).append(None)             # it has no day yet
    out = []
    for number, days in found.items():
        known = [d for d in days if d]
        waits = SEASON if None in days and number == max(found) else 0
        if known and min(known) <= today + timedelta(days=SEASON) and max(known) >= today - timedelta(days=waits):
            out.append((min(known), number))
    return min(out)[::-1] if out else None


# ---- the plain no ----
def kept(t, around):
    if any(reason == KEEPING for reason, _ in t.tags):
        return Reason("kept", "you are keeping it", asks=True)
    if t.folder and not t.pool:
        return Reason("kept", "it is in your own folder", asks=True)


def not_known(t, around):
    if not t.folder:
        return Reason("not_known", "it lies in more than one folder")
    if t.pool and not t.units:
        return Reason("not_known", "its .nfo file can't be read")


def _till(until):
    return f" until {(day := date.fromisoformat(until)).day} {day:%B} {day.year}" if until else ""


def tag(t, around):
    held = [one for one in _held(t, around) if one[1] not in (LONGER, MOVED)]
    if held:
        until, reason = max(held, key=lambda one: one[0] or "9999")
        words = {WATCHING: "you are watching it, so it stays", NO: "you said that it stays"}.get(reason, "it stays")
        return Reason("tag", words + _till(until), asks=all(one == WATCHING for _, one in held))


def moved(t, around):
    """A plain no to every pick; only the owner's own yes gets past it."""
    held = [until for until, reason in _held(t, around) if reason == MOVED]
    if held:
        return Reason("moved", "you moved it here yourself, so it stays" + _till(held[0]))


def playing(t, around):
    if t.guid in around.playing:
        return Reason("playing", "somebody is watching it now")


def _made(t):
    return [u for u in t.units.values() if u.made]


def _downloaded(t):
    return [u for u in t.units.values() if not u.made]


def made_here(t, around):
    if _made(t):
        return Reason("made_here", "it was made here, so no other copy is like it")


def unchecked(t, around):
    if any(u.number is None or u.covered and not any(ln.checks for ln in u.links) for u in _downloaded(t)):
        return Reason("unchecked", "its links were not checked yet")


def no_link(t, around):
    if any(u.number is not None and not u.covered for u in _downloaded(t)):
        return Reason("no_link", "no working link")


def unverified(t, around):
    if any(u.links and all(ln.match == "source-unverified" for ln in u.links) for u in _downloaded(t)):
        return Reason("unverified", "its links are not verified")


def _fades(unit):
    long = [ln.checks[:CHECKS] for ln in unit.links if len(ln.checks) >= CHECKS]
    return sum(c[0].seeders for c in long) < sum(c[-1].seeders for c in long) / 2


def fading(t, around):
    if any(map(_fades, t.units.values())):
        return Reason("fading", "its links lost more than half of the people who share them")


def visionary(t, around):
    if around.visionary is None:
        return Reason("visionary", "whether Visionary needs it isn't known")
    if t.folder and t.folder in around.visionary:
        return Reason("visionary", "Visionary works on it, or has it in its queue")


def protected(t, around):
    name = next((c for c in t.collections if around.roles.get(c) == PROTECTED), None)
    if name:
        return Reason("protected", f'it is in "{name}", which you protect')


# ---- the rules that give way ----
def _owners(t, around):
    """When the owner put it here: added, or brought back."""
    return max((at for at in (None if t.guid in around.arrivals else t.added, around.back.get(t.guid)) if at is not None), default=None)


def month(t, around):
    if _within(at := _owners(t, around), MONTH, around):
        return Reason("month", f"the viewer added it {_ago(at, around)}")


def others_90(t, around):
    if _within(t.others_last, PLAYED, around):
        return Reason("others_90", "someone else in the house played it lately")


def comfort(t, around):
    if t.runs >= COMFORT and _within(t.own_last, YEAR, around):
        return Reason("comfort", f"a comfort title: {t.runs} times")


def new_season(t, around):
    if t.guid in around.seasons:
        number, first = around.seasons[t.guid]
        ahead = (first - around.today).days
        return Reason("new_season", f"season {number} " + (f"starts {when(ahead)}" if ahead >= 0 else "is still coming out"))


def holiday_of(t, around):
    """The name of the holiday it is for, or ""."""
    names = [n.casefold() for n in t.collections]
    return next((name for name in around.holidays if any(name.casefold() in n for n in names)), "")


def season_of_year(t, around):
    kind = holiday_of(t, around)
    if kind and (left := (around.holidays[kind] - around.today).days) <= HOLIDAY:
        return Reason("season_of_year", f"a{'n' if kind[0] in 'AEIOU' else ''} {kind} title, and {kind} is {when(left)}")
    years = {}
    for at in t.finished:
        then = datetime.fromtimestamp(at, around.zone)
        years.setdefault(then.month, set()).add(then.year)
    if any(len(years.get(month, ())) >= TWO_YEARS for month in (around.today.month, around.today.month % 12 + 1)):
        return Reason("season_of_year", "played every year at this time")


def last_of_kind(t, around):
    main = next(iter(genres(t.genres)), "")
    if t.last is not None and around.kinds.get(main) == 1:
        return Reason("last_of_kind", f"the last {main} here")


def own_183(t, around):
    at = _owners(t, around)
    if not t.times and _within(at, UNSEEN, around) and not _within(at, MONTH, around):
        return Reason("own_183", f"the viewer added it {_ago(at, around)} and hasn't seen it yet")


def partway(t, around):
    if _within(t.partway, PARTWAY, around):
        return Reason("partway", f"someone stopped in the middle of it {_ago(t.partway, around)}")


def own_arrival_28(t, around):
    if t.last is None and _within(at := around.arrivals.get(t.guid), ARRIVED, around):
        return Reason("own_arrival_28", f"you brought it in {_ago(at, around)}")


def kept_longer(t, around):
    held = [until for until, reason in _held(t, around) if reason == LONGER]
    if held:
        end = f", until {(day := date.fromisoformat(max(held))).day} {day:%B}" if all(held) else ""
        return Reason("kept_longer", "you kept it longer" + end)


def played_90(t, around):
    if _within(t.own_last, PLAYED, around):
        return Reason("played_90", f"the viewer played it {_ago(t.own_last, around)}")


def may_ask(title, around):
    """Why it stays, in the page's words, when the owner may be asked about it: only their own word keeps it, that for a while without
    a play, and it could really leave. Else "". What is only a rule gives way to their yes."""
    reasons = why(title, around, "A")
    if not reasons or not all(r.asks for r in reasons) or not title.units or any(u.number < u.bar for u in title.units.values()):
        return ""
    is_kept = any(r.code == "kept" for r in reasons)
    since = title.own_last or title.added
    return "" if (around.at - since) // DAY < (YEAR if is_kept else THREE_WEEKS) else "kept" if is_kept else "watching it"


RULES = (kept, not_known, tag, moved, playing, made_here, unchecked, no_link, unverified, fading, visionary, protected,
         month, others_90, comfort, new_season, season_of_year, last_of_kind, own_183, partway, own_arrival_28, kept_longer, played_90)


def why(title, around, waits=""):
    """Every Reason it stays; none: it may leave. waits: what the room is for, "A" to "D", once the titles without a reason weren't
    enough: the rules that give way to that are left out. OWNERS, for the owner's own yes to this title, is A without what they moved here."""
    rules = RULES
    if waits == OWNERS:
        rules, waits = [rule for rule in RULES if rule is not moved], "A"
    return [reason for rule in rules if (reason := rule(title, around)) and not (waits and waits in reason.gives)]
