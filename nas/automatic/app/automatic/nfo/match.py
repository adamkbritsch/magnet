"""The equal-or-better rule (design 10.5, 10.7): may a candidate release stand in for the NAS
file, and in what order are the candidates that may."""
import re

from .release import SOURCE_RANK, parse_release

RESOLUTION_RANK = {"2160p": 5, "1080p": 4, "720p": 3, "576p": 2, "480p": 1}
EDITION_LIKE = {"IMAX", "Extended", "Final Cut", "Directors Cut", "Collectors Cut", "Theatrical", "Unrated",
                "OpenMatte", "Remastered"}
LOSSLESS = {"TrueHD", "DTS-HD MA", "FLAC", "PCM", "ALAC"}
LOCAL_SPECIALS = ("AI-Enhanced", "60fps", "RIFE")     # made here, by Visionary; never in a release
KIND_ORDER = {"exact": 0, "better": 1, "source-unverified": 2, "stand-in": 3}
# The frame-rate class (master plan I2): high is 60fps or HFR (a name saying 48, 50, 60, 100 or
# 120 fps, or HFR); anything else is regular. The class must match; it is never "better".
HIGH_FPS = re.compile(r'(?i)(?<![a-z0-9])(?:hfr|(?:48|50|60|100|120)[\s._-]?fps)(?![a-z0-9])')
_FPS_KEYS = {"hfr", "48fps", "50fps", "60fps", "100fps", "120fps"}
MADE_HERE = {"AI-Enhanced", "RIFE"}       # a 60fps file with these was made here: its original is regular
# DV and an HDR10 base (master plan I2): a stated profile wins (7 or 8: an HDR10 base; 5: none);
# otherwise DV on a UHD disc has one, and DV from streaming has one only when the name says HDR.
DV_PROFILE = re.compile(r'(?i)(?<![a-z0-9])(?:dv|dovi|dolby[\s._-]?vision)(?:[\s._-]+hdr10\+?)?[\s._-]*'
                        r'(?:profile[\s._-]*|p)([578])(?![0-9])')
_UHD_DISC = {"UHD BluRay REMUX", "UHD BluRay"}
_LOCAL_KEYS = {re.sub(r'[^a-z0-9]', '', s.lower()) for s in LOCAL_SPECIALS}   # "60 FPS" as an edition too


def _key(s):
    return re.sub(r'[^a-z0-9]', '', (s or "").lower())


def _editions(r):
    out = {_key(s) for s in r.specials if s in EDITION_LIKE}
    if r.edition:
        out.add(_key(r.edition))
    return out


def _hdr(r):
    """The HDR format, "" for none: known SDR ("none", from Plex) and unknown ("", a name with no
    HDR token) read alike here."""
    return r.hdr if r.hdr not in ("", "none") else ""


def _offered_hdr(r, name=None):
    """The HDR a candidate release offers, from its parse and its name (see DV_PROFILE)."""
    profile = DV_PROFILE.search(name or "")
    if profile:
        return "" if profile.group(1) == "5" else (_hdr(r) or "HDR10")
    if _hdr(r):
        return _hdr(r)
    uhd = r.source in _UHD_DISC or (r.resolution == "2160p" and r.source in ("BluRay", "BluRay REMUX", "REMUX"))
    return "HDR10" if r.dv and uhd else ""


def _high_fps(r, name=None):
    keys = {_key(s) for s in r.specials} | ({_key(r.edition)} if r.edition else set())
    return bool(keys & _FPS_KEYS) or bool(name and HIGH_FPS.search(name))


def _source_ok(nas, cand):
    """(passes, equal). A NAS WEB needs WEB-DL or better; a candidate's WEB counts as WEBRip."""
    if nas is None:
        return True, True
    if cand is None:
        return False, False
    need = SOURCE_RANK["WEB-DL"] if nas == "WEB" else SOURCE_RANK.get(nas, 0)
    have = SOURCE_RANK.get(cand, 0)
    return have >= need, nas == cand or (nas != "WEB" and have == need)


def _audio_ok(nas, cand):
    """Lossless needs lossless, channels equal or more, Atmos when the NAS has it."""
    if nas.audio is not None and (cand.audio is None or (nas.audio in LOSSLESS and cand.audio not in LOSSLESS)):
        return False
    if nas.channels is not None and (cand.channels is None or float(cand.channels) < float(nas.channels)):
        return False
    return not (nas.atmos and not cand.atmos)


def match(nas, cand, nas_size, cand_size, stand_in=False, cand_name=None):
    """'exact', 'better', 'source-unverified', 'stand-in', or None. Sizes are not part of the
    rule; rank orders by them.

    stand_in (design 10.6): nas is a Visionary master's name parse, and the question is whether
    cand could make it again. The master's own video fields (resolution, codec, hdr, dv,
    bitdepth, fps, scan) say nothing about its source and constrain nothing. What its name says
    about the original must be met or bettered: source, audio, channels, Atmos, and the edition
    with its edition-like specials, less the ones made here (LOCAL_SPECIALS; REPACK and PROPER
    never count). A master with no bracket takes any release of the film and edition. A stand-in
    is a regular-frame-rate release unless the master's name says its original was 60fps (60fps
    without RIFE or AI-Enhanced, which mark Visionary's own).

    cand_name, the candidate's full name, is where a frame-rate word or a DV profile the parse
    keeps no field for is read (rank passes it)."""
    if _key(nas.title) != _key(cand.title):
        return None
    if nas.year is not None and cand.year is not None and nas.year != cand.year:
        return None
    if nas.year is not None and cand.year is None and nas.season is None and not nas.air_date:
        return None
    drop = (_LOCAL_KEYS if stand_in else set()) | _FPS_KEYS       # frame rate is its class, below
    if _editions(nas) - drop != _editions(cand) - drop:
        return None
    high = _high_fps(nas) and not set(nas.specials) & MADE_HERE
    if _high_fps(cand, cand_name) != high:
        return None
    if stand_in:
        return "stand-in" if _source_ok(nas.source, cand.source)[0] and _audio_ok(nas, cand) else None

    equal = True
    if nas.resolution is not None:
        if cand.resolution is None or RESOLUTION_RANK[cand.resolution] < RESOLUTION_RANK[nas.resolution]:
            return None
        equal &= cand.resolution == nas.resolution
    ok, same = _source_ok(nas.source, cand.source)
    if not ok:
        return None
    equal &= same
    if nas.dv and not cand.dv:
        return None
    offered = _offered_hdr(cand, cand_name)
    if nas.hdr == "HDR10+" and offered != "HDR10+":
        return None
    if _hdr(nas) and not offered:
        return None
    equal &= bool(nas.dv) == bool(cand.dv) and _hdr(nas) == offered
    if not _audio_ok(nas, cand):
        return None
    equal &= nas.audio is None or nas.audio == cand.audio
    equal &= bool(nas.atmos) == bool(cand.atmos)
    equal &= nas.channels is None or cand.channels == nas.channels

    if nas.source is None:
        return "source-unverified"
    return "exact" if equal else "better"


def _same_size(cand, nas_size):
    return nas_size is not None and cand.size is not None and abs(cand.size - nas_size) <= cand.size_tol


def rank(nas, nas_size, cands, stand_in=False):
    """The candidates that match, best first: same size as the NAS file, then same group, then
    exact before better before source-unverified, then seeders. Better ones are dropped when an
    exact one exists; duplicates by infohash keep the most seeders.

    stand_in: a master's sources (see match), best first: the master's group, then the highest
    SOURCE_RANK, then the highest resolution, then seeders. The master's size says nothing."""
    best = {}
    for c in cands:
        r = parse_release(c.name)
        kind = match(nas, r, nas_size, c.size, stand_in, cand_name=c.name)
        if kind is None:
            continue
        held = best.get(c.infohash)
        if held is None or c.seeders > held[0].seeders:
            best[c.infohash] = (c, r, kind)
    kept = list(best.values())
    if any(k == "exact" for _, _, k in kept):
        kept = [x for x in kept if x[2] != "better"]
    group = (nas.group or "").lower()

    def same_group(r):
        return bool(group) and (r.group or "").lower() == group

    def order(x):
        c, r, kind = x
        if stand_in:
            return (not same_group(r), -SOURCE_RANK.get(r.source, 0), -RESOLUTION_RANK.get(r.resolution, 0),
                    -c.seeders)
        return (not _same_size(c, nas_size), not same_group(r), KIND_ORDER[kind], -c.seeders)
    return [c for c, _, _ in sorted(kept, key=order)]
