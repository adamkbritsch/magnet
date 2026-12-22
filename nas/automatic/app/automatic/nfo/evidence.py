"""What W4 learns about a link beyond its name (W1 Task 18): the states string a link records,
the evidenced values W4 passes back to match_detail, and the learned table (kv nfo.learned)."""
from .match import FLOOR_ATTRS, STATE_ATTRS, STATES, learned_key

LEARNED_KEY = "nfo.learned"         # {learned_key: {value: findings}}; match_detail reads it
EVIDENCE_SOURCES = ("metadata-name", "detail-page", "nfo-file", "mediainfo")


def parse_states(text):
    """{attr: state} from a link's states string: only floor attributes and known states."""
    out = {}
    for part in (text or "").split(","):
        attr, _, state = part.strip().partition(":")
        if attr in STATE_ATTRS and state in STATES:
            out[attr] = state
    return out


def format_states(states):
    return ", ".join(f"{a}:{states[a]}" for a in STATE_ATTRS if states.get(a) in STATES)


IDENTITY = ("year", "imdb", "tvdb")      # a release's own word on what it is (the hub's A35)


def parse_ids(s):
    out = {}
    for part in str(s or "").split(","):
        k, _, v = part.strip().partition(":")
        if k in IDENTITY and v.strip():
            out[k] = v.strip()
    return out


def format_ids(d):
    return ", ".join(f"{k}:{d[k]}" for k in IDENTITY if d.get(k))


def link_evidence(link):
    """{attr: value} for the link's evidenced attributes, as match_detail's evidence."""
    out = {a: getattr(link.quality, a, "") for a, s in parse_states(link.states).items()
           if s == "evidenced" and getattr(link.quality, a, "")}
    if getattr(link.quality, "scan", ""):
        out["scan"] = link.quality.scan          # recorded only (no state); interlacing leaves the class unknown
    out.update(parse_ids(getattr(link, "ids", "")))
    return out


def learned_rules(store):
    return store.get(LEARNED_KEY) or {}


def add_finding(table, group, source, attr, value):
    """One finding for the learned table: releases of this group from this source had value."""
    if not group or attr not in FLOOR_ATTRS or value in (None, ""):
        return
    seen = table.setdefault(learned_key(group, source, attr), {})
    seen[str(value)] = seen.get(str(value), 0) + 1
