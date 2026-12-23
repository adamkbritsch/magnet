"""Why a title stays. The one place for it: the lists on the page, the weekly list, "Ask about" and the last look before an offload
all ask why(). What isn't known is a reason too."""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

DAY = 86400
PLAYED, ADDED, ARRIVED, BROUGHT_BACK, PARTWAY = 90, 90, 28, 180, 183       # days, the last one included
CHECKS, TWO_YEARS = 8, 2
KEEPING, PROTECTED = "keeping", "protected"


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
    airing: frozenset | set = frozenset()           # shows with a season that is coming out
    coming: tuple = ()                              # the names of the holidays ahead
    zone: object = timezone.utc                     # the owner's


@dataclass(frozen=True)
class Reason:
    code: str
    text: str
    asks: bool = False          # the owner may be asked about it: it is only their own word that keeps it


def _ago(at, around):
    days = max(0, int((around.at - at) // DAY))
    return "today" if days == 0 else "1 day ago" if days == 1 else f"{days} days ago"


def _within(at, days, around):
    return at is not None and (around.at - at) // DAY <= days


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


def tag(t, around):
    held = [(until, reason) for reason, until in t.tags if reason != KEEPING and (not until or until >= around.today.isoformat())]
    if held:
        until, reason = max(held, key=lambda one: one[0] or "9999")
        why_so = "you are watching it, so it stays" if reason == "watching" else "it stays longer"
        end = f" until {(day := date.fromisoformat(until)).day} {day:%B} {day.year}" if until else ""
        return Reason("tag", why_so + end, asks=True)


def playing(t, around):
    if t.guid in around.playing:
        return Reason("playing", "somebody is watching it now")


def partway(t, around):
    if _within(t.partway, PARTWAY, around):
        return Reason("partway", f"somebody stopped in the middle of it, {_ago(t.partway, around)}")


def played(t, around):
    if _within(t.last, PLAYED, around):
        return Reason("played_90", f"it was played {_ago(t.last, around)}")


def added(t, around):
    came = around.arrivals.get(t.guid)
    if came is not None:
        return Reason("own_arrival_28", f"Magnet brought it {_ago(came, around)}") if _within(came, ARRIVED, around) else None
    if _within(t.added, ADDED, around):
        return Reason("added_90", f"it came {_ago(t.added, around)}")


def brought_back(t, around):
    if _within(around.back.get(t.guid), BROUGHT_BACK, around):
        return Reason("brought_back_180", f"you brought it back {_ago(around.back[t.guid], around)}")


def _made(t):
    return [u for u in t.units.values() if u.made]


def _downloaded(t):
    return [u for u in t.units.values() if not u.made]


def made_here(t, around):
    if _made(t):
        return Reason("made_here", "it was made here, and no download brings it back")


def unchecked(t, around):
    if any(u.number is None or u.covered and not any(ln.checks for ln in u.links) for u in _downloaded(t)):
        return Reason("unchecked", "its links were not checked yet")


def no_link(t, around):
    if any(u.number is not None and not u.covered for u in _downloaded(t)):
        return Reason("no_link", "no link brings back all of it")


def unverified(t, around):
    if any(u.links and all(ln.match == "source-unverified" for ln in u.links) for u in _downloaded(t)):
        return Reason("unverified", "it isn't known whether its links are as good as what is here")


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


def airing(t, around):
    if t.guid in around.airing:
        return Reason("airing", "its newest season is still coming out")


def season_of_year(t, around):
    names = [n.casefold() for n in (*t.collections, *t.genres)]
    day = next((d for d in around.coming if any(d.casefold() in n for n in names)), None) or ("the holidays" if around.coming and "holiday" in names else None)
    if day:
        return Reason("season_of_year", f"it is for {day}")
    years = {}
    for at in t.finished:
        when = datetime.fromtimestamp(at, around.zone)
        years.setdefault(when.month, set()).add(when.year)
    if any(len(years.get(month, ())) >= TWO_YEARS for month in (around.today.month, around.today.month % 12 + 1)):
        return Reason("season_of_year", "it was played at this time of the year in more than one year")


RULES = (kept, not_known, tag, playing, partway, played, added, brought_back, made_here, unchecked, no_link, unverified, fading, visionary,
         protected, airing, season_of_year)


def why(title, around):
    """Every Reason it stays; none: it may leave when its room is needed."""
    return [reason for rule in RULES if (reason := rule(title, around))]
