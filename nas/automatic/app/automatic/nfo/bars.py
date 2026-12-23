"""The keep bars and the last-legs reading (the arrivals design's "one place for the bar"): one place answers
"is this unit on its last legs?" from the .nfo's own link history, so the Offloaded list and the lever's
shortlist can never disagree. Pure over the doc model: no store, no network."""
from .constants import CHECKS_KEPT
from .match import alive

BARS = {"movie": 90, "season": 95, "episode": 97}
STRONG, FADING, ONE_LEFT, NONE = "link still strong", "link fading", "one link left", "no healthy link"


def bar(kind):
    """The keep score a movie, a season or an episode must hold to stay offloaded."""
    return BARS[kind]


def link_alive(link):
    """Alive by the plan's rule (match.alive): its status says so, or its newest check does — two
    seeders, or one seeder seen on a second tracker."""
    if not link.checks:
        return link.status == "alive"
    return alive(link.checks[0])


def fading(link):
    """The not-fading rule read backwards: over the checks kept, its seeders fell more than half,
    from at least two."""
    window = link.checks[:CHECKS_KEPT]
    if len(window) < 2:
        return False
    first, last = window[-1].seeders, window[0].seeders
    return first >= 2 and last * 2 < first


def word(links):
    """One plain-language health word for a set of links: the shortlist's whole interface to the AI."""
    survivors = [ln for ln in links if link_alive(ln)]
    if not survivors:
        return NONE
    if len(survivors) == 1:
        return ONE_LEFT
    return FADING if any(fading(ln) for ln in survivors) else STRONG


def last_legs(links, kind, score):
    """(on its last legs?, health word) for one unit's links: a link alive, and either its keep score
    under the bar, a survivor fading, or exactly one link left alive."""
    survivors = [ln for ln in links if link_alive(ln)]
    health = word(links)
    if health == NONE:
        return False, health
    decaying = health in (FADING, ONE_LEFT) or (score is not None and score < bar(kind))
    return decaying, health