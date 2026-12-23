"""How much a title would be missed, 0 to 100, from its Facts alone. It puts titles in an order; whether one may leave at all is
stays.py's."""
import math
from dataclasses import dataclass

MONTH = 365.25 / 12 * 86400
WEIGHTS = {"plays": 40, "wanted": 10, "given up": -15, "people": 5, "collections": 15, "a show's life": 10, "the best copy": 5, "stars": 5,
           "brought back": 10}
ROLES = {"protected": 1.0, "leaning": 1.0, "friendly": -0.5}       # any other role is neutral
UNTOUCHED, EARLY = 6, 0.2                                           # months; the share that counts as tried


@dataclass(frozen=True)
class Score:
    points: int
    reasons: tuple              # the three that weigh most


def plays_part(ages, first=1, of=1):
    """ages: how many months ago each finished play was. Each counts half as much after a year. The first time counts half: coming back
    says more. A show: its first `first` plays were first times, and it has `of` episodes."""
    ages = sorted(ages)
    weights = [0.5 ** (age / 12) for age in ages]
    news = len(ages) - first
    return 1 - math.exp(-sum(w if n < news else w / 2 for n, w in enumerate(weights)) / of)


def _parts(t, now, roles, back):
    """{part: (-1 to 1, its words or "")}"""
    months = lambda at: (now - at) / MONTH
    seen, all_of_it = t.episodes or (1, 1)
    many = len(t.finished)
    out = {"plays": (plays_part([months(at) for at in t.finished], max(1, min(seen, many)), max(1, all_of_it)),
                     f"played {many} time{'s' if many > 1 else ''}")}
    here = months(t.added)
    out["wanted"] = (0 if t.last is not None else 1.0 if here < 6 else 0.5 if here <= 24 else 0.1, "never played")
    tried = t.reached if t.kind == "movie" else seen / all_of_it if t.episodes and seen and all_of_it else None
    out["given up"] = (float(tried is not None and tried < EARLY and t.last is not None and months(t.last) >= UNTOUCHED), "stopped early")
    people = t.others + bool(t.times)
    out["people"] = (0 if people < 2 else 0.5 if people == 2 else 1.0, f"{people} people played it")
    says = max(((ROLES[roles[c]], c) for c in t.collections if roles.get(c) in ROLES), default=(0, ""))
    out["collections"] = (says[0], f'in "{says[1]}"')
    if t.kind == "show":
        over = t.episodes and seen >= all_of_it > 0 and t.last is not None and months(t.last) >= 12
        out["a show's life"] = (1.0, "watched again") if t.again else (-0.5, "seen to its end") if over else (0, "")
    out["the best copy"] = (float(bool(t.units) and all(u.best for u in t.units.values())), "the best copy there is")
    out["stars"] = (0.3, "") if t.stars is None or 2 < t.stars < 4 else (1.0 if t.stars >= 4 else -0.5, f"{t.stars:g} stars")
    out["brought back"] = (0.5 ** (months(back[t.guid]) / 24) if t.guid in back else 0, "brought back before")
    return out


def score(title, now, roles=None, back=None):
    """roles: {collection: the role the owner gave it}. back: {guid: when the owner brought it back}."""
    parts = {name: (WEIGHTS[name] * part, words) for name, (part, words) in _parts(title, now, roles or {}, back or {}).items()}
    most = sum(w for name, w in WEIGHTS.items() if w > 0 and name in parts)
    points = min(100, max(0, round(100 * sum(p for p, _ in parts.values()) / most)))
    return Score(points, tuple(words for p, words in sorted(parts.values(), key=lambda one: -abs(one[0])) if p and words)[:3])


def offload_value(gb, points):
    """What its room is worth: squared, so that how much it would be missed outweighs its size."""
    return gb * (1 - points / 100) ** 2
