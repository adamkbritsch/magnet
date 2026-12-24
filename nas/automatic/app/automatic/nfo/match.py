"""The equal-or-better rule (design 10.5, 10.7): may a candidate release stand in for the NAS
file, and in what order are the candidates that may."""
import re
from dataclasses import replace
from typing import NamedTuple

from .constants import ALIVE_MIN_SEEDERS, VIDEO_EXTS
from .names import (REGULAR_FPS, SEASON_WORDS, bad_source, cinema_copy, country_off, cuts_of, dubbed, is_3d, names_no_unit,
                    short_titles, title_key, title_words, tracks, upscaled, without_site)
from .release import SOURCE_RANK, parse_release

RESOLUTION_RANK = {"2160p": 5, "1080p": 4, "720p": 3, "576p": 2, "480p": 1}
LOSSLESS = {"TrueHD", "DTS-HD MA", "FLAC", "PCM", "ALAC"}
LOCAL_SPECIALS = ("AI-Enhanced", "60fps", "RIFE")     # what a master's own name says of its making, never of its source
KIND_ORDER = {"exact": 0, "better": 1, "source-unverified": 2, "stand-in": 3}
# The frame-rate class (master plan I2): high is 60fps or HFR (a name saying 48, 50, 60, 100 or
# 120 fps, or HFR); anything else is regular. The class must match; it is never "better".
HIGH_FPS = re.compile(r'(?i)(?<![a-z0-9])(?:hfr|(?:48|50|60|100|120)[\s._-]?fps)(?![a-z0-9])')
_FPS_KEYS = {"hfr", "48fps", "50fps", "60fps", "100fps", "120fps", "rife"}
MADE_HERE = {"AI-Enhanced", "RIFE"}       # a master (stand_in) with these was made here: its original is regular
# DV and an HDR10 base (master plan I2): a stated profile wins (7 or 8: an HDR10 base; 5: none);
# otherwise DV on a UHD disc has one, and DV from streaming has one only when the name says HDR.
DV_PROFILE = re.compile(r'(?i)(?<![a-z0-9])(?:dv|dovi|dolby[\s._-]?vision)(?:[\s._-]+hdr10\+?)?[\s._-]*'
                        r'(?:profile[\s._-]*|p)([578])(?![0-9])')
_UHD_DISC = {"UHD BluRay REMUX", "UHD BluRay"}


# The rules' version, saved with each search and with each link a search found. Raise it with every change to what
# matches: whatever older rules judged is then due again at once (search._items), not after its wait (the hub, 12-22).
RULES = 3


def _key(s):
    return re.sub(r'[^a-z0-9]', '', (s or "").lower())


def _hdr(v):
    """An HDR format, "" for none: known SDR ("none", from Plex) and unknown ("", a name with no HDR token) read
    alike here, and so do "HDR" and HDR10: a name says HDR for either."""
    return "" if v in (None, "", "none") else "HDR10" if v == "HDR" else v


def _high_fps(r, name=None):
    keys = {_key(s) for s in r.specials} | ({_key(r.edition)} if r.edition else set())
    return bool(keys & _FPS_KEYS) or bool(name and HIGH_FPS.search(name))


FLOOR_ATTRS = ("resolution", "source", "hdr", "dv", "audio", "channels", "atmos")
STATES = ("stated", "evidenced", "inferred", "unknown")
SAME_FILE_MIN = 256 * 1024 * 1024       # two files this big and of exactly one size are one file (the hub, 12-23)
WEB_DL_MBPS, WEB_DL_MBPS_4K = 5, 18     # a WEB this fast is a WEB-DL: step1._source's steps for our own files
BITRATE_FLOOR = 0.5     # a candidate under half the NAS file's size (same runtime: half its bitrate) is worse
RUNTIME_SPREAD = 1.5    # a set's summed runtime, at most this times its episodes' listed total (recaps, credits)
HEALTHY_SEEDERS = 5     # the hub's P2: within a tier, links with fewer seeders go after those with this many
# Must match as the floor does, with the same states (the hub's P1): the edition or cut, and the NAS
# file's audio language. Frame rate must match too, as a class (HIGH_FPS above).
MATCH_ATTRS = ("edition", "language", "fps", "identity")
HIGH_FPS_MIN = 47       # the hub's A33: a measured rate this high or more is the high class
INTERLACED = re.compile(r'(?i)(?<![a-z0-9])(?:1080|576|480)i(?![a-z0-9])')
# A season unit's per-minute floor (the hub, 12-22): "bitrate" is recorded unknown while a merged cut's floor
# can't be decided, so the set ranks lower and a delete waits. "coverage" is unknown while a TV release's name says
# no season or episode and its file list isn't read. Not Release fields: never read with getattr.
CUT_ATTRS = ("bitrate", "coverage")
STATE_ATTRS = FLOOR_ATTRS + MATCH_ATTRS + CUT_ATTRS
LEARN_MIN = 3           # agreeing findings before a learned rule infers; one disagreement retires it


def learned_key(group, source, attr):
    """The learned table's key: kv nfo.learned is {key: {value: findings}}."""
    return f"{(group or '').lower()}|{source or ''}|{attr}"


def unconfirmed(states):
    """The unknown floor and must-match attributes, in STATE_ATTRS order."""
    return [a for a in STATE_ATTRS if states.get(a) == "unknown"]


def alive(c):
    """The plan's Alive rule: ALIVE_MIN_SEEDERS seeders, or one seeder seen on a second tracker."""
    return c.seeders >= ALIVE_MIN_SEEDERS or (c.seeders >= 1 and getattr(c, "confirmed", 0) >= 2)


def _edition(nas, cand, states):
    """The edition or cut: a name stating another cut, known or not, is no match; one silent on the NAS file's
    is unknown (Theatrical is the film with no cut named). A label (an anniversary, Criterion, another "X
    Edition", a remaster) that only one side states is unknown: a disc's name, not another cut."""
    t = "theatrical"
    (have, mine), (said, theirs) = cuts_of(nas), cuts_of(cand)
    if nas.version:                         # its own version's words are no other cut (_version read them)
        own = tuple(version_words(nas.version))
        said, theirs = ({c for c in x if not c.startswith(own)} for x in (said, theirs))
    cut, named = have - {t}, said - {t}
    if named - cut or (t in said and cut):
        return False
    if cut - named or mine != theirs:
        states["edition"] = "unknown"
    elif cut or mine:
        states["edition"] = "stated"
    return True


def _language(nas, cand, states, evidence=None):
    """The NAS file's audio language (its default stream's, from Plex, or its name's) must be on
    offer. A name with no language word is the usual English release, unless it says a dub or foreign
    subtitles; MULTi likely holds it."""
    have = set() if "multi" in nas.languages else set(nas.languages)
    said = set(cand.languages)
    multi = "multi" in said
    said.discard("multi")
    heard = {x.strip().lower() for x in str((evidence or {}).get("language", "")).split(",") if x.strip()}
    if heard and not said and not multi:        # the name is silent: Task 21's audio languages settle it
        if not have:
            return True
        if have <= heard:
            states["language"] = "evidenced"
            return True
        return False
    if not said and not multi:
        if have - {"en"} or dubbed(cand):
            states["language"] = "unknown"
        return True
    if have:
        if have <= said:
            states["language"] = "stated"
            return True
        if multi:
            states["language"] = "inferred"
            return True
        return False
    if not multi and "en" not in said:
        states["language"] = "unknown"          # a dub, or the film's own language: unknown
    return True


_TV_TAIL = re.compile(r'(?i)[\s._-]*(?:complete(?:[\s._-]+series)?|seasons?[\s._-]*\d{1,2}'
                      r'(?:[\s._-]*(?:-|and|&|to)[\s._-]*\d{1,2})*|s\d{1,2}(?:[\s._-]*-[\s._-]*s?\d{1,2})?)$')
_GROUP_TAG = re.compile(r"^\[?[^\[\]()]{1,30}\][\s._-]*(?=\S)")
_TV_YEAR = re.compile(r'[\s._-]*\(?((?:19|20)\d{2})\)?$')


def name_numbers(titles, year):
    """The year-like numbers that end a show's own titles and are part of its name, not its year: "Harbour 2099" is
    from 2026. Nothing says so while its year is unknown, and a number in brackets is a year."""
    ends = [_TV_YEAR.search(country_off((t or "").strip())[0]) for t in titles] if year else []
    return frozenset(int(m.group(1)) for m in ends if m and m.start() > 0 and "(" not in m.group(0)
                     and abs(int(m.group(1)) - year) > 1)


def _bare(title, numbers=()):
    """(text, year): a show's title less the season words and the year it ends in, whatever follows a spelled-out
    season ("Title - Season 3 - Mp4"), and a group's tag before it ("[Group] Title", "Group] Title" once parsed).
    numbers: name_numbers of the show it is compared with, which are no year."""
    t, year = _GROUP_TAG.sub("", without_site(title).strip()), None
    if (m := SEASON_WORDS.search(t)) and t[:m.start()].strip(" ._-(["):
        t = t[:m.start()].rstrip(" ._-([")
    while True:
        m = _TV_TAIL.search(t)
        if m and m.start() > 0:
            t = t[:m.start()]
            continue
        m = _TV_YEAR.search(t)
        if m and m.start() > 0 and year is None and int(m.group(1)) not in numbers:
            year, t = int(m.group(1)), t[:m.start()]
            continue
        return t, year


def show_title(title, numbers=()):
    """(key, year): a show's title with a trailing year and season words ("Season 1", "Seasons 1
    and 2", S01, S01-S03, "Complete", "Complete Series") dropped, as a pack's name carries them (the
    hub's A35). Never the whole title: a show named for a year keeps it. numbers: as _bare has them."""
    t, year = _bare(title, numbers)
    return title_key(t), year


def _country(title, numbers=()):
    """(key, country): show_title's key without the country the title ends in, and that country or ""."""
    t, code = country_off(_bare(title, numbers)[0])
    return title_key(_bare(t, numbers)[0] if code else t), code or ""


def _spoken(s):
    return [w.replace("colour", "color") for w in re.findall(r"[a-z0-9]+", (s or "").lower())]


ANY_VERSION = {"episodes", "episode", "edition", "version", "cut", "series", "the"}   # words that single no version out


def version_words(version):
    """The words of a show's special version that a release of it must say: "Superfan Episodes" is ["superfan"]."""
    words = _spoken(version)
    return [w for w in words if w not in ANY_VERSION] or words


def _version(nas, cand, cand_name):
    """A show whose folder names a special version (plan check B5) takes only releases that say its words, in any
    ending (Color, Colorized). The release with those words off its title, or None when it does not say them."""
    need = version_words(nas.version)
    said = _spoken(cand_name or cand.title)
    if not all(any(s.startswith(w) for s in said) for w in need):
        return None
    title, need = (cand.title or "").split(), tuple(need)
    says = [any(w.startswith(need) for w in _spoken(t)) for t in title]
    plain = [says[i] or set(_spoken(t)) <= ANY_VERSION for i, t in enumerate(title)]
    at = next((i for i in range(1, len(title)) if says[i] and all(plain[i:])), len(title))
    return replace(cand, title=" ".join(title[:at]))


def _is_tv(r):
    return r.season is not None or bool(r.air_date) or bool(getattr(r, "episodes", ()))


def _own_ids(nas, evidence):
    """Do the release's own .nfo or mediainfo ids name this title? True, False (another one), or None (silent)."""
    own = dict(i.split(":", 1) for i in getattr(nas, "show_ids", ()) if ":" in i)
    said = {k: str((evidence or {}).get(k) or "").strip().lower() for k in ("imdb", "tvdb")}
    common = [k for k, v in said.items() if v and own.get(k)]
    return all(said[k] == own[k].strip().lower() for k in common) if common else None


def _own_year(evidence):
    """The year the release's own .nfo or mediainfo states, or None."""
    try:
        return int(str((evidence or {}).get("year", "")).strip())
    except ValueError:
        return None


def _both_names(nas, cand):
    """For a show with two names (Release.also): does the title hold every word of both?"""
    return bool(nas.also) and title_words(nas.title) | title_words(nas.also) <= title_words(cand.title)


def _same_show(nas, cand, evidence, states):
    """The hub's A35. Same title once the years and season words are off; both years known: they
    agree, else refused. A year missing on one side matches by title unless TVDB knows another show
    by it (or nobody has looked yet): identity unknown, kept and ranked lower, never confirmed,
    until a year in the release's own .nfo or mediainfo agrees with the show's. So too a country only one
    side states ("Show.US" for a show whose country nobody says); two countries are two shows. And so too a
    title that holds more words than both the show's names, its folder's and Plex's; either alone is its title."""
    numbers = name_numbers((nas.title, nas.also), nas.year)
    nk, ny = show_title(nas.title, numbers)
    ck, cy = show_title(cand.title, numbers)
    ny, cy = nas.year or ny, cand.year or cy
    foreign = False
    if nas.also and ck == show_title(nas.also, numbers)[0]:
        nk = ck
    if nk != ck:
        (nk, mine), (ck, theirs) = _country(nas.title, numbers), _country(cand.title, numbers)
        mine = nas.country or mine
        if nk != ck and _both_names(nas, cand):
            foreign = True
        elif nk != ck or (mine and theirs and mine != theirs):
            return False
        else:
            foreign = not (mine and theirs)
    if ny and cy and ny != cy:
        return False
    named = _own_ids(nas, evidence)
    if named is False:
        return False                    # its own .nfo or mediainfo names another show
    if ny and cy or (getattr(nas, "shared_title", False) is False and not foreign):
        return True
    if named:
        states["identity"] = "evidenced"
        return True
    said = _own_year(evidence)
    if said is not None and ny:
        if said != ny:
            return False
        states["identity"] = "evidenced"
        return True
    states["identity"] = "unknown"
    return True


SAME_RUNTIME_S = 120    # two files this close in length are one film's (the hub, 12-22)


def _same_film(nas, cand, evidence, nas_runtime, cand_runtime, states):
    """What rules a film out by its name ("title", "year"), else None. The full title with the year one off or
    missing, or a shorter title (short_titles) with the same year, is identity unknown: kept, ranked last, and
    gating nothing until an IMDb id, the year in its own files or a runtime within SAME_RUNTIME_S settles it.
    Two gaps at once are refused, as is an id or a year that names another film."""
    full = title_key(nas.title) == title_key(cand.title)
    if not full and title_key(cand.title) not in {title_key(t) for t in short_titles(nas.title)}:
        return "title"
    known = nas.year is not None and cand.year is not None
    if known and abs(nas.year - cand.year) > (1 if full else 0):
        return "year"
    if not known and not full or nas.year is not None and cand.year is None and not _film(cand):
        return "year"
    named = _own_ids(nas, evidence)
    if named is False:
        return "title"
    if full and (nas.year is None or cand.year == nas.year):
        return None
    said = _own_year(evidence)
    if said is not None and nas.year is not None and abs(said - nas.year) > 1:
        return "year"
    close = bool(nas_runtime and cand_runtime) and abs(nas_runtime - cand_runtime) <= SAME_RUNTIME_S
    settled = named or close or (full and said is not None and said == nas.year)
    states["identity"] = "evidenced" if settled else "unknown"
    return None


def _header_hdr(evidence):
    """What a release's own video header proves of HDR (the hub's A39), by step 1's one rule
    (A34); None when it says nothing. With no transfer read, only a DV record that takes proof away
    (Profile 5) decides: an unread transfer is unknown, never "none"."""
    ev = evidence or {}
    trc, prof = str(ev.get("transfer") or "").strip(), str(ev.get("dv_profile") or "").strip()
    from types import SimpleNamespace
    from .step1 import dv_takes_proof_away, stream_hdr
    num = lambda v: int(v) if str(v or "").strip().isdigit() else None
    if not trc and not dv_takes_proof_away(prof.isdigit(), num(prof), num(ev.get("dv_compat"))):
        return None
    return stream_hdr(SimpleNamespace(display_title="", extended_display_title="", color_trc=trc,
                                      dovi=prof.isdigit(), dovi_profile=num(prof), dovi_compat=num(ev.get("dv_compat"))))


def _fps_high(v):
    try:
        return float(str(v).strip()) >= HIGH_FPS_MIN
    except (TypeError, ValueError):
        return None


def _frame_rate(nas, cand, cand_name, evidence, states, stand_in):
    """The frame-rate class must match (the hub's A33, A38). The NAS file's class is its measured
    rate when known, else its name's; a file made here (RIFE, AI-Enhanced) is its original's regular
    one. The candidate's is its name's fps word, else evidence. Interlacing on either side leaves
    the class unknown, as does a high original against a name with no fps word: ranked lower,
    never refused. Only a master (stand_in) was made here: a 60fps file the owner downloaded, RIFE or not, matches its
    own class."""
    ev = evidence or {}
    if (nas.scan == "interlaced" or INTERLACED.search(cand_name or "")
            or str(ev.get("scan", "")).strip().lower() in ("interlaced", "mbaff")):
        states["fps"] = "unknown"
        return True
    if stand_in and set(nas.specials) & MADE_HERE:
        have = False
    else:
        measured = _fps_high(nas.fps)
        have = measured if measured is not None else _high_fps(nas)
    if _high_fps(cand, cand_name):
        said, how = True, "stated"
    elif REGULAR_FPS.search(cand_name or ""):
        said, how = False, "stated"
    else:
        said, how = _fps_high(ev.get("fps")), "evidenced"
    if said is None:
        if have:
            states["fps"] = "unknown"
        return True
    if said != have:
        return False
    if have or how == "evidenced":
        states["fps"] = how
    return True


def _film(r):
    return r.season is None and not r.air_date and not r.episodes and not r.pack


def _stand_in_worse(nas, cand, nas_size, cand_size, nas_runtime, cand_runtime, source_size):
    """The hub's P3. A master's own size says nothing; with its source release's size known, a
    candidate of the same film compares against that. A film cut merged from episodes compares
    with the episode set by bitrate: cand_runtime is the episodes' runtimes summed."""
    if not cand_size:
        return False
    if _film(nas) and not _film(cand):
        return (bool(nas_size and nas_runtime and cand_runtime)
                and cand_size / cand_runtime < BITRATE_FLOOR * nas_size / nas_runtime)
    return bool(source_size) and _same_cover(nas, cand) and cand_size < BITRATE_FLOOR * source_size


def _from_quality(attr, v):
    """A .nfo quality value (or an evidence or learned one) in Release terms; None for unknown."""
    v = "" if v is None else str(v).strip()
    if not v:
        return None
    if attr == "atmos":
        return v.lower() in ("true", "yes", "1")
    if attr == "dv":
        return v.lower() not in ("none", "false", "no", "0")
    return v


def _learned(learned, cand, attr):
    seen = (learned or {}).get(learned_key(cand.group, cand.source, attr)) or {}
    if len(seen) == 1:
        (value, n), = seen.items()
        if n >= LEARN_MIN:
            return _from_quality(attr, value)
    return None


def _values(cand, cand_name, evidence, learned):
    """{attr: (value, state)} for the floor attributes, in Release terms (hdr "none" is known SDR).
    Order: the name (stated), then evidence (evidenced), then the spec rules and the learned
    table (inferred), else (None, "unknown")."""
    ev = {a: _from_quality(a, v) for a, v in (evidence or {}).items()}
    own = {"resolution": cand.resolution, "source": cand.source, "hdr": cand.hdr or None,
           "dv": True if cand.dv else (False if cand.dv is False else None), "audio": cand.audio,
           "channels": cand.channels, "atmos": True if cand.atmos else (False if cand.atmos is False else None)}
    profile = DV_PROFILE.search(cand_name or "")
    if profile and profile.group(1) == "5":
        own["hdr"] = None                       # a stated Profile 5 wins over an HDR word: no HDR10 base
    out = {}
    for a in FLOOR_ATTRS:
        if own[a] is not None:
            out[a] = (own[a], "stated")
        elif ev.get(a) is not None:
            out[a] = (ev[a], "evidenced")
        else:
            out[a] = (None, "unknown")
    if out["hdr"][1] == "unknown":
        dv = out["dv"][0]
        uhd = cand.source in _UHD_DISC or (cand.resolution == "2160p" and cand.source in ("BluRay", "BluRay REMUX", "REMUX"))
        if profile:
            out["hdr"] = ("none" if profile.group(1) == "5" else "HDR10", "inferred")
        elif dv and uhd:
            out["hdr"] = ("HDR10", "inferred")
    for a in FLOOR_ATTRS:
        if out[a][1] == "unknown":
            v = _learned(learned, cand, a)
            if v is not None:
                out[a] = (v, "inferred")
    return out


def our_file(size, files) -> bool:
    """Does a torrent's file list ([[name, size], ...]) hold a file of exactly our file's size? Then it is our file."""
    return bool(size) and size >= SAME_FILE_MIN and any(s == size for _, s in files or ())


def _mbps(nas, cand, size, runtime, files):
    """A candidate's rate in Mbit/s, None while unknown: its size over its own runtime; else over our file's, for the
    same film or episode; else that of its episodes' files over ours, for the episodes we have."""
    if runtime or _same_cover(nas, cand):
        seconds = runtime or (nas.lengths[0][1] if len(nas.lengths) == 1 else None)
    else:
        ours = dict(nas.lengths)
        held = [(s, ours[key]) for key, s in _episode_files(files) if key in ours and isinstance(s, int)]
        size, seconds = sum(s for s, _ in held), sum(t for _, t in held)
    return size * 8 / seconds / 1e6 if size and seconds else None


def _plain_web(nas, cand, resolution, mbps):
    """(value, state) of the source a plain "WEB" has, where a WEB-DL is needed or our own file says WEB too (the hub,
    12-23). The scene writes WEB for untouched, others for anything, so it is unknown. Our file's own group saying it
    of the same resolution means the same thing by it, and one as fast as our own WEB-DLs are is taken for one."""
    if (nas.source == "WEB" and nas.group and nas.group.lower() == (cand.group or "").lower()
            and resolution and resolution == nas.resolution):
        return "WEB", "stated"
    if resolution and mbps and mbps >= (WEB_DL_MBPS_4K if resolution == "2160p" else WEB_DL_MBPS):
        return nas.source, "inferred"
    return None, "unknown"


def _source_ok(nas, cand):
    """(passes, equal). A NAS WEB needs WEB-DL or better, or what _plain_web found to be the same."""
    need = SOURCE_RANK["WEB-DL"] if nas == "WEB" else SOURCE_RANK.get(nas, 0)
    have = SOURCE_RANK.get(cand, 0)
    return have >= need or nas == cand, nas == cand or (nas != "WEB" and have == need)


def _same_cover(nas, cand):
    """Two films, or the same season and episodes: only then do their sizes compare."""
    film = (lambda r: r.season is None and not r.air_date and not r.episodes and not r.pack)
    if film(nas) and film(cand):
        return True
    return (nas.season is not None and nas.season == cand.season and tuple(nas.episodes) == tuple(cand.episodes)
            and not cand.pack and bool(nas.episodes))


class SeasonFloor(NamedTuple):
    """A season unit's side of the per-minute floor (the hub, 12-22): its size (a merged cut's, or its own
    episode files' summed, masters left out), the listed total of the episodes that size holds in seconds
    (W6's lists; None when any is unlisted), whether the season is one merged cut, and, for a per-episode
    season, its own files as ((key, size), ...)."""
    size: int | None
    runtime: int | None
    cut: bool
    files: tuple = ()


def _season_floor(nas, cand, season, cand_size, cand_runtime, cand_files, states) -> bool:
    """False when the candidate is under the floor per minute: its size over its own summed runtime under
    BITRATE_FLOOR of the season's size over the episodes' listed total, never a cut's own runtime (the hub,
    12-22); a probed runtime that clears it is evidence. Against a merged cut, a set of the cut's season alone
    holds the same episodes: with no probe, the listed total may stand in for its runtime to refuse it (under
    BITRATE_FLOOR of the cut's size), never to clear it, as its own may run to RUNTIME_SPREAD times the total.
    It passes on size alone at BITRATE_FLOOR x RUNTIME_SPREAD of the cut's (the hub's ruling). Against a
    per-episode season, a set without both runtimes passes file by file at that share of each NAS file
    (_files_clear). A floor still undecided is recorded unknown: the set ranks lower and a delete waits."""
    size, listed = season.size, season.runtime
    whole = season.cut and cand.pack == "season-pack" and cand.season == nas.season
    if size and cand_size and listed and cand_runtime:
        if cand_size / cand_runtime < BITRATE_FLOOR * size / listed:
            return False
        states["bitrate"] = "evidenced"
        return True
    if whole and size and cand_size and listed and cand_size < BITRATE_FLOOR * size:
        return False
    if season.cut:
        clear = whole and size and cand_size and cand_size >= RUNTIME_SPREAD * BITRATE_FLOOR * size
    else:
        clear = _files_clear(season.files, cand_files)
    if not clear:
        states["bitrate"] = "unknown"
    return True


_SAMPLE = re.compile(r"(^|[\\/._ -])sample([\\/._ -]|$)", re.I)


def _episode_files(files):
    """(key, size) of each file a torrent lists that names its episodes; its samples and text are none."""
    for name, size in files or ():
        name = str(name or "")
        if not name.lower().endswith(VIDEO_EXTS) or _SAMPLE.search(name):
            continue
        r = parse_release(name.rsplit("/", 1)[-1])
        if r.season is not None and r.episodes:
            yield f"S{r.season:02d}E{r.episodes[0]:02d}" + (f"-E{r.episodes[-1]:02d}" if len(r.episodes) > 1 else ""), size


def _files_clear(mine, files) -> bool:
    """A set against a per-episode season, file by file (the hub, 12-22): each of its episode files holding an
    episode the NAS has on a file of its own is at least BITRATE_FLOOR x RUNTIME_SPREAD of that file's size,
    and at least one does. Its other files are coverage, checked apart; its samples and text are no episodes."""
    have, seen = dict(mine), 0
    for key, size in _episode_files(files):
        if key not in have:
            continue
        if not (isinstance(size, int) and have[key] and size >= RUNTIME_SPREAD * BITRATE_FLOOR * have[key]):
            return False
        seen += 1
    return seen > 0


def _best_track(nas, cand, vals):
    """A name that lists two tracks or more offers the best for the NAS file: one that is as good as its own, the
    same one first; else the most lossless, then the most channels. Each track has the channels said after it."""
    listed = tracks(cand) if vals["audio"][1] == "stated" else []
    if len(listed) < 2:
        return

    def order(t):
        codec, ch = t
        good = ((nas.audio not in LOSSLESS or codec in LOSSLESS)
                and (nas.channels is None or ch is None or float(ch) >= float(nas.channels)))
        return good, codec == nas.audio and ch == nas.channels, codec in LOSSLESS, float(ch or 0)
    codec, ch = max(listed, key=order)
    vals["audio"] = (codec, "stated")
    vals["channels"] = (ch, "stated") if ch else (None, "unknown")


def _audio(nas, vals, states):
    """False when a known candidate value is worse: lossless needs lossless, channels equal or
    more, Atmos when the NAS has it. An unknown one is recorded and never refuses."""
    if nas.audio is not None:
        v, states["audio"] = vals["audio"]
        if v is not None and nas.audio in LOSSLESS and v not in LOSSLESS:
            return False
    if nas.channels is not None:
        v, states["channels"] = vals["channels"]
        try:
            if v is not None and float(v) < float(nas.channels):
                return False
        except ValueError:
            pass
    if nas.atmos:
        v, states["atmos"] = vals["atmos"]
        if v is False:
            return False
    return True


def _refused(states, why):
    """No match, naming the first thing that ruled it out in states["refused"]: for the search job's log line
    only. It is no attribute, so nothing that decides (unconfirmed, tier) reads it."""
    states["refused"] = why
    return None, states


def match_detail(nas, cand, *, stand_in=False, cand_name=None, evidence=None, learned=None, nas_size=None,
                 cand_size=None, nas_runtime=None, cand_runtime=None, source_size=None, season=None,
                 cand_files=None):
    """(kind, states): the kind as match gives it ('exact', 'better', 'source-unverified',
    'stand-in' or None) and {attr: stated | evidenced | inferred | unknown} for each floor
    attribute the NAS file has (the owner's ruling, 2026-12-22: an unknown is never worse).

    A stated, evidenced or inferred value that is worse is no match. An unknown one never
    refuses and never makes a match unequal: unconfirmed(states) lists it, and rank puts the
    link below confirmed ones until evidence fills it. evidence is {attr: value} from the link
    (.nfo quality terms); learned is the table in kv nfo.learned.

    stand_in (design 10.6): nas is a Visionary master's name parse, and the question is whether
    cand could make it again. The master's own video fields (resolution, codec, hdr, dv,
    bitdepth, fps, scan) say nothing about its source and constrain nothing. What its name says
    about the original must be met or bettered: source, audio, channels, Atmos, and the edition
    with its edition-like specials, less the ones made here (LOCAL_SPECIALS; REPACK and PROPER
    never count). A master with no bracket takes any release of the film and edition. A stand-in
    is a regular-frame-rate release unless the master's name says its original was 60fps (60fps
    without RIFE or AI-Enhanced, which mark Visionary's own).

    Sizes: a candidate under BITRATE_FLOOR of the NAS file's size is worse, when both are known
    and cover the same thing (_same_cover), never for a stand-in. season (a SeasonFloor, a season unit's)
    adds the per-minute floor: _season_floor, with cand_files the candidate's file list ([name, size]). A list that
    holds the NAS file itself (our_file) settles everything: 'exact', with nothing left to state.

    cand_name, the candidate's full name, is where a frame-rate word or a DV profile the parse
    keeps no field for is read (rank passes it)."""
    if not stand_in and our_file(nas_size, cand_files):
        return "exact", {}
    states = {}
    cand_size = cand_size or sum(s for _, s in cand_files or () if isinstance(s, int)) or None     # a record has none
    if cand_runtime is None and str((evidence or {}).get("runtime") or "").strip().isdigit():
        cand_runtime = int(str(evidence["runtime"]).strip())     # the release's own, summed (P3)
    if nas.version:
        cand = _version(nas, cand, cand_name)
        if cand is None:
            return _refused(states, "version")
    if _is_tv(nas):
        if not _same_show(nas, cand, evidence, states):
            return _refused(states, "title")
    else:
        why = _same_film(nas, cand, evidence, nas_runtime, cand_runtime, states)
        if why:
            return _refused(states, why)
    if bad_source(cand):
        return _refused(states, "bad source")
    if is_3d(nas) != is_3d(cand):
        return _refused(states, "3D")
    if upscaled(cand) and (stand_in or not upscaled(nas)):
        return _refused(states, "upscaled")
    if not _edition(nas, cand, states):
        return _refused(states, "edition")
    if not _language(nas, cand, states, evidence):
        return _refused(states, "language")
    if not _frame_rate(nas, cand, cand_name, evidence, states, stand_in):
        return _refused(states, "fps")
    if _is_tv(nas) and cand_name and names_no_unit(cand, cand_name):
        states["coverage"] = "unknown"
    vals = _values(cand, cand_name, evidence, learned)
    if vals["hdr"][1] == "unknown":
        got = _header_hdr(evidence)             # a header can't show HDR10+: no verdict against one
        if got is not None and not (got == "HDR10" and nas.hdr == "HDR10+"):
            vals["hdr"] = (got, "evidenced")
    _best_track(nas, cand, vals)
    if cand.source == "WEB" and nas.source in ("WEB", "WEB-DL") and not cinema_copy(nas):
        vals["source"] = _plain_web(nas, cand, vals["resolution"][0], _mbps(nas, cand, cand_size, cand_runtime, cand_files))
    if stand_in:
        if nas.source is not None:
            v, states["source"] = vals["source"]
            if v is not None and not _source_ok(nas.source, v)[0]:
                return _refused(states, "source")
        if not _audio(nas, vals, states):
            return _refused(states, "audio")
        if _stand_in_worse(nas, cand, nas_size, cand_size, nas_runtime, cand_runtime, source_size):
            return _refused(states, "size")
        return "stand-in", states

    poor = cinema_copy(nas)                             # its source, audio and size are no floor (the hub, 12-22)
    equal = not poor
    if nas.resolution is not None:
        v, states["resolution"] = vals["resolution"]
        if v is not None:
            if RESOLUTION_RANK.get(v, 0) < RESOLUTION_RANK[nas.resolution]:
                return _refused(states, "resolution")
            equal &= v == nas.resolution
    if nas.source is not None:
        v, states["source"] = vals["source"]
        if v is not None:
            ok, same = _source_ok(nas.source, v)
            if not ok and not poor:
                return _refused(states, "source")
            equal &= same
    elif poor:
        states["source"] = vals["source"][1]
    dv = vals["dv"][0]
    if nas.dv:
        states["dv"] = vals["dv"][1]
        if dv is False:
            return _refused(states, "dv")
    elif dv:
        equal = False                                   # DV the NAS file lacks: better
    have, offered = _hdr(nas.hdr), _hdr(vals["hdr"][0])
    if have:
        states["hdr"] = vals["hdr"][1]
        if vals["hdr"][0] is not None:
            proved = _hdr(str((evidence or {}).get("hdr") or "").strip())
            if have == "HDR10+" and offered == "HDR10" and proved == "HDR10+":
                states["hdr"] = "evidenced"
            elif have == "HDR10+" and offered == "HDR10" and not proved:
                states["hdr"] = "unknown"       # a name rarely says the plus: only evidence refuses (the hub, 12-22)
            elif not offered or have == "HDR10+" != offered:
                return _refused(states, "hdr")
            else:
                equal &= have == offered
    elif offered:
        equal = False
    if not poor and not _audio(nas, vals, states):
        return _refused(states, "audio")
    audio, channels, atmos = vals["audio"][0], vals["channels"][0], vals["atmos"][0]
    equal &= nas.audio is None or audio is None or nas.audio == audio
    equal &= nas.channels is None or channels is None or channels == nas.channels
    equal &= bool(nas.atmos) == bool(atmos) or (bool(nas.atmos) and atmos is None)

    if (not poor and nas_size and cand_size and _same_cover(nas, cand) and cand_size < BITRATE_FLOOR * nas_size):
        return _refused(states, "size")
    if season is not None and not _season_floor(nas, cand, season, cand_size, cand_runtime, cand_files, states):
        return _refused(states, "bitrate")
    if nas.source is None and not poor:
        return "source-unverified", states
    return ("exact" if equal else "better"), states


def match(nas, cand, nas_size, cand_size, stand_in=False, cand_name=None, season=None):
    """match_detail's kind: 'exact', 'better', 'source-unverified', 'stand-in', or None."""
    return match_detail(nas, cand, stand_in=stand_in, cand_name=cand_name, nas_size=nas_size,
                        cand_size=cand_size, season=season)[0]


def tier(states):
    """0: every floor attribute stated or evidenced; 1: some inferred; 2: some unknown (unconfirmed)."""
    if unconfirmed(states):
        return 2
    return 1 if "inferred" in states.values() else 0


def _same_size(cand, nas_size):
    return nas_size is not None and cand.size is not None and abs(cand.size - nas_size) <= cand.size_tol


def rank(nas, nas_size, cands, stand_in=False, learned=None, evidence_of=None, floor=True, nas_runtime=None,
         runtime_of=None, source_size=None, season=None):
    """The candidates that match, best first: same size as the NAS file, then the tier (stated
    or evidenced, inferred, unconfirmed), then a better one after the tier's others (the hub, 12-22:
    a backup, never the first choice while an exact one lives), then same group, then exact before
    source-unverified, then seeders. Duplicates by infohash keep the most seeders. evidence_of(cand)
    gives a candidate's evidence ({attr: value}, or None).

    stand_in: a master's sources (see match_detail), best first: the tier, the master's group,
    then the highest SOURCE_RANK, then the highest resolution, then seeders. The master's size
    says nothing.

    The hub's P2: only live candidates (alive) are ranked, unless floor is False (the weakest of a
    version's links, whose liveness its checks decide); within a tier, those under HEALTHY_SEEDERS
    go after the rest. runtime_of(cand), nas_runtime and source_size feed match_detail's stand-in
    sizes; season, its season floor."""
    best = {}
    for c in cands:
        if floor and not alive(c):
            continue
        r = parse_release(c.name)
        kind, states = match_detail(nas, r, stand_in=stand_in, cand_name=c.name, learned=learned,
                                    evidence=evidence_of(c) if evidence_of else None,
                                    nas_size=nas_size, cand_size=c.size, nas_runtime=nas_runtime,
                                    cand_runtime=runtime_of(c) if runtime_of else None, source_size=source_size,
                                    season=season)
        if kind is None:
            continue
        held = best.get(c.infohash)
        if held is None or c.seeders > held[0].seeders:
            best[c.infohash] = (c, r, kind, tier(states))
    group = (nas.group or "").lower()

    def same_group(r):
        return bool(group) and (r.group or "").lower() == group

    def order(x):
        c, r, kind, t = x
        if stand_in:
            return (t, c.seeders < HEALTHY_SEEDERS, not same_group(r), -SOURCE_RANK.get(r.source, 0),
                    -RESOLUTION_RANK.get(r.resolution, 0), -c.seeders)
        return (not _same_size(c, nas_size), t, kind == "better", c.seeders < HEALTHY_SEEDERS, not same_group(r),
                KIND_ORDER[kind], -c.seeders)
    return [c for c, _, _, _ in sorted(best.values(), key=order)]
