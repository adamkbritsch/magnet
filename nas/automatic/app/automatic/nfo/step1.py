"""Step 1 of the collection pipeline, ported into the service: what a video file is, and what a
movie file should be called.

Today's four renamers run in order (rename_via_mediainfo, rename_movies, strip_groups,
promote_editions). Their rules live here once:
- Plex's streams give resolution, HDR, DV, codec and 10-bit, audio and channels;
- the name, after its year only, gives the source claim, the specials, Atmos and the group;
- a junk group is stripped, and the first edition-worthy special is promoted to {edition-X}.
The old pipeline reached a stable name over a few nightly runs (a promoted OpenMatte comes back
into the bracket on the next run); `describe` applies the rules until the name stops changing."""
import re
from dataclasses import dataclass, replace

from ..sorter import film_folder
from .names import cinema_copy
from .release import (BAD_GROUPS, HDRS, QUALITY_RE, Release, _scene, _strip_ext, format_movie_name, is_visionary_master,
                      leave_alone, parse_release, year_end, CANONICAL, STACK_RE)

# Plex codec names to name words. A Plex value not listed writes no token.
VIDEO_CODECS = {
    "hevc": "HEVC", "h265": "HEVC",
    "h264": "x264", "avc": "x264",
    "mpeg2video": "MPEG2", "mpeg2": "MPEG2",
    "av1": "AV1",
    "vp9": "VP9",
    "vc1": "VC1",
    "mpeg4": "MPEG4", "msmpeg4": "MPEG4", "msmpeg4v2": "MPEG4", "msmpeg4v3": "MPEG4",
    "xvid": "MPEG4", "divx": "MPEG4",
    "mpeg1video": "MPEG1",
    "wmv1": "WMV", "wmv2": "WMV", "wmv3": "WMV",
    "h263": "H263",
    "vp8": "VP8",
    "prores": "PRORES",
    "mjpeg": "MJPEG",
}
AUDIO_CODECS = {
    "truehd": "TrueHD",
    "dca-ma": "DTS-HD MA", "dts-hd": "DTS-HD MA",
    "dca": "DTS", "dts": "DTS",
    "eac3": "DDP",
    "ac3": "AC3",
    "aac": "AAC",
    "flac": "FLAC",
    "opus": "Opus",
    "vorbis": "VORBIS",
    "pcm": "PCM",
    "mp3": "MP3",
    "mp2": "MP2",
    "alac": "ALAC",
    "wmapro": "WMA", "wmav2": "WMA", "wmav1": "WMA",
}
CHANNELS = {8: "7.1", 6: "5.1", 2: "2.0", 1: "1.0"}
LAYOUTS = {**CHANNELS, 5: "5.0", 7: "6.1"}         # for the .nfo: a film with one of these two gets no word for it in its name

# Groups that are not real release groups: aggregators, uploader handles, parser garbage.
STRIP_GROUPS = {
    "yts", "yify", "rarbg", "etrg", "evo", "pirates", "galaxyrg", "psa",
    "unkn0wn", "mircrew", "mem", "publichd", "tbmovies",
    "accomplishedyak", "yolerejiju", "sn0b", "huzzah", "watcher", "telly",
    "swtyblzz", "swaxxon", "rumour", "petrified", "poiasd", "pacman",
    "oft", "nogroup", "machine", "f00d", "veto", "welp", "terminal",
    "kitsune", "ionicboy", "highcode", "hellsing989", "hdh",
    "trollhd", "tbz", "slot", "swtyblz", "sigma", "seedpool",
    "protem", "ravine", "rav1ne", "sbink", "ita",
    "nahomkv", "only", "flac", "imax", "anna", "silence", "aisha",
    "fps", "60fps", "rife", "hybrid", "edition",
}

# Edition-worthy specials, most specific first; only the first match is promoted.
EDITION_TAGS = [
    ("Open Matte", "OpenMatte"),
    ("OpenMatte", "OpenMatte"),
    ("Directors Cut", "Directors Cut"),
    ("Director's Cut", "Directors Cut"),
    ("Final Cut", "Final Cut"),
    ("Collectors Cut", "Collectors Cut"),
    ("Collector's Cut", "Collectors Cut"),
    ("Extended", "Extended"),
    ("IMAX", "IMAX"),
    ("Unrated", "Unrated"),
    ("Theatrical", "Theatrical"),
    ("Remastered", "Remastered"),
    ("60fps", "60 FPS"),
]
AI_SPECIALS = {"AI-Enhanced", "60fps", "RIFE"}
FOLDER = re.compile(r'^(?P<t>.+?) \((?P<y>(?:19|20)\d{2})\)$')
VISIONARY_SUFFIX = re.compile(r'\s+(?:hdr10[\s._-]+dv|sdr)[\s._-]+upscaled$', re.I)
MAX_PASSES = 4


@dataclass(frozen=True)
class Described:
    release: Release
    width: int | None
    source_from: str               # name | plex | sonarr | unknown
    release_name: str              # the original release name, "" when unknown
    made_from: tuple | None        # (source release, "visionary" | "ai"); the release is filled in later
    keep_name: str | None          # why the name must stay: visionary-master | stack | extra | cinema-copy | year-mismatch | tv | no-plex
    planned_name: str | None       # None when keep_name is set


def _norm(s):
    return re.sub(r'[^a-z0-9]+', '', (s or "").lower())


def sanitize(s):
    """The same as the sorter's film folders: '/' -> space, ':' -> ' -', illegal characters dropped."""
    return film_folder(s, None)


def strip_group(group):
    return None if group is None or group.lower() in STRIP_GROUPS else group


def tail_after_title(filename):
    """The text after 'Title (Year)' (or a scene name's year), without the edition and extension.
    Specials, the group and the source claim are read only from here."""
    s = re.sub(r'\s*\{edition-[^}]*\}', ' ', _strip_ext(filename))
    i = year_end(s)
    if i is not None:
        return s[i:]
    q = QUALITY_RE.search(s)
    return s[q.start():] if q else ""


def _tail_group(tail):
    """-GROUP at the very end of the tail, after a trailing [..], (..) or {..}; never a tag word."""
    work = re.sub(r'\[[^\]]+\]\s*$', '', tail).strip()
    work = re.sub(r'\([^)]*\)\s*$', '', work).strip()
    work = re.sub(r'\s*\{[^}]+\}\s*', ' ', work).strip()
    gm = re.search(r'-([A-Za-z][A-Za-z0-9]+)$', work)
    return gm.group(1) if gm and gm.group(1).lower() not in BAD_GROUPS else None


def _is_4k(plex):
    return (plex.video_resolution or "").lower() in ("4k", "2160")


def _resolution(plex):
    r = (plex.video_resolution or "").lower()
    if r in ("4k", "2160"):
        return "2160p"
    if r in ("1080", "720", "480"):
        return r + "p"
    if r == "sd":
        return "720p" if plex.width and plex.width >= 1280 else "480p"
    return None


def _codec(plex):
    """(codec word, is 10-bit). 10-bit counts for HEVC and x264 only."""
    tok = VIDEO_CODECS.get((plex.video_codec or "").lower())
    return tok, tok in ("HEVC", "x264") and "10" in (plex.video_profile or "").lower()


def dv_takes_proof_away(dovi, profile, compat):
    """Dolby Vision with no HDR10 base: Profile 5, or compat ID 0 with the profile unknown."""
    return bool(dovi) and (profile == 5 or (profile is None and compat == 0))


def stream_hdr(plex):
    """What Plex's streams prove of HDR (the hub's A34 as corrected 12-22, Plex pipeline's tagger):
    HDR10+, HDR10, HDR, or "none". HDR10+ has a field of its own; Plex's titles rarely say it. Every
    proof is the base layer's own: PQ or "HDR10" in Plex's title for HDR10, HLG or "HDR" for HDR,
    since a display without DV sees only that. The DV fields
    only take proof away: Profile 5 never proves (it has no HDR10 base), nor compat ID 0 with the
    profile unknown. So P7, P8.1 and P8.6 prove HDR10 only with PQ (or the title's word)."""
    title = f"{plex.display_title or ''} {plex.extended_display_title or ''}".lower()
    plus = getattr(plex, "hdr10plus", False) or "hdr10+" in title or "hdr10plus" in title
    trc = (plex.color_trc or "").lower()
    if dv_takes_proof_away(plex.dovi, getattr(plex, "dovi_profile", None), getattr(plex, "dovi_compat", None)):
        return "none"
    if plus:
        return "HDR10+"
    if "hdr10" in title or trc == "smpte2084":
        return "HDR10"
    if "hdr" in title or trc == "arib-std-b67":
        return "HDR"
    return "none"


_hdr = stream_hdr


def _stated_or_proven(stated, proven):
    """W1's hdr: the name's HDR word plus what the streams prove, the more specific of the two; a
    stated word is never lost on Plex's word."""
    if stated in HDRS and (proven not in HDRS or HDRS.index(stated) < HDRS.index(proven)):
        return stated
    return proven


def _claimed_source(fn, is_4k):
    fn = fn.lower()
    if "uhd bluray remux" in fn or "uhd.bluray.remux" in fn:
        claimed = "UHD BluRay REMUX"
    elif "bdremux" in fn or ("remux" in fn and ("uhd" in fn or "2160" in fn or is_4k)):
        claimed = "UHD BluRay REMUX"
    elif "remux" in fn and ("bluray" in fn or "blu-ray" in fn):
        claimed = "BluRay REMUX"
    elif "remux" in fn:
        claimed = "REMUX"
    elif "uhd bluray" in fn or "uhd.bluray" in fn:
        claimed = "UHD BluRay"
    elif re.search(r'web[\.\-_ ]?dl', fn):
        claimed = "WEB-DL"
    elif "webrip" in fn:
        claimed = "WEBRip"
    elif "bluray" in fn or "blu-ray" in fn or "bdrip" in fn:
        claimed = "BluRay"
    elif re.search(r'\bweb\b', fn):
        claimed = "WEB"
    elif "hdtv" in fn or "hdrip" in fn:
        claimed = "HDTV"
    elif re.search(r'dvd[\.\-_ ]?rip', fn):
        claimed = "DVDRip"
    else:
        return None
    return claimed[4:] if not is_4k and claimed.startswith("UHD ") else claimed


def _source(plex, tail):
    """(source, source_from): the name's claim, else the bitrate."""
    claimed = _claimed_source(tail, _is_4k(plex))
    if claimed:
        return claimed, "name"
    if plex.bitrate is None:
        return None, "unknown"
    mbps = plex.bitrate / 1000
    if _is_4k(plex):
        steps = ((60, "UHD BluRay REMUX"), (35, "UHD BluRay"), (18, "WEB-DL"))
    else:
        steps = ((30, "BluRay REMUX"), (12, "BluRay"), (5, "WEB-DL"))
    return next((s for floor, s in steps if mbps >= floor), "WEBRip"), "plex"


def _sonarr_source(quality):
    q = (quality or "").lower()
    uhd = "2160" in q
    if "remux" in q:
        return "UHD BluRay REMUX" if uhd else "BluRay REMUX"
    if "bluray" in q:
        return "UHD BluRay" if uhd else "BluRay"
    if "webdl" in q or "web-dl" in q:
        return "WEB-DL"
    if "webrip" in q:
        return "WEBRip"
    if "hdtv" in q:
        return "HDTV"
    if "dvd" in q:
        return "DVD"
    return None


def promote_edition(r, title_year):
    """The first edition-worthy special that is not a title word becomes the edition. A release
    that already has an edition is returned as it is."""
    if r.edition:
        return r
    specs = " ".join(r.specials)
    for raw, canonical in EDITION_TAGS:
        pattern = r'\b' + re.escape(raw) + r'\b'
        if re.search(pattern, specs, re.I) and not re.search(pattern, title_year, re.I):
            return replace(r, edition=canonical, specials=tuple(s for s in r.specials if s.lower() != raw.lower()))
    return r


def _with_plex(r, plex):
    """The technical fields from Plex's streams, where Plex knows them."""
    codec, tenbit = _codec(plex)
    hdr = _stated_or_proven(r.hdr, _hdr(plex))
    audio = AUDIO_CODECS.get((plex.audio_codec or "").lower())
    return replace(r, resolution=_resolution(plex) or r.resolution, hdr=hdr, dv=bool(plex.dovi) or bool(r.dv),
                   codec=codec or r.codec, bitdepth=10 if tenbit else (None if codec else r.bitdepth),
                   audio=audio or r.audio, channels=CHANNELS.get(plex.audio_channels) or r.channels)


def _plan_movie(file_name, folder_name, plex):
    """One pass of the four renamers: (release, source_from, keep_name)."""
    ext = file_name[len(_strip_ext(file_name)):]
    fm = FOLDER.match(folder_name or "")
    tail = tail_after_title(file_name)
    source, source_from = _source(plex, tail)
    em = re.search(r'\{edition-([^}]+)\}', file_name)
    edition = plex.edition or (em.group(1) if em else "")
    feats = _scene(tail, edition)
    keep = None
    folder_title = None
    if fm:
        if fm.group("y") != str(plex.year):
            keep = "year-mismatch"
        elif _norm(fm.group("t")) == _norm(plex.title):
            folder_title = fm.group("t").replace("/", "-").replace(":", " -")
    title = folder_title or sanitize(plex.title)
    m_can = re.match(r'^(?P<t>.+?) \((?:19|20)\d{2}\)', re.sub(r'\s*\{edition-[^}]*\}', ' ', file_name))
    if m_can and _norm(m_can.group("t")) != _norm(sanitize(title)):
        title = sanitize(m_can.group("t").strip())     # a fan cut's own title is deliberate
    base = Release(title=title, year=plex.year, edition=sanitize(edition) if edition else "", resolution=None,
                   source=source, hdr=feats.get("hdr", ""), dv=True if feats.get("dv") else None, codec=None,
                   bitdepth=None, audio=None, channels=None,
                   atmos=True if feats.get("atmos") else None, specials=tuple(feats["specials"]),
                   group=strip_group(_tail_group(tail)), season=None, episodes=(), air_date=None, pack=None)
    r = promote_edition(_with_plex(base, plex), f"{title} ({plex.year})")
    return r, ext, source_from, keep


def _made_from(r):
    if AI_SPECIALS & set(r.specials) or re.search(r'\b60 ?fps\b', r.edition or "", re.I):
        return ("", "ai")
    return None


def _master(file_name, plex):
    """A Visionary master: technical fields from its own streams; source, audio, channels, Atmos,
    specials and group from the source's bracket kept in its name (empty without one)."""
    stripped = VISIONARY_SUFFIX.sub("", _strip_ext(file_name))
    m = CANONICAL.match(stripped)
    if m and m.group("s"):
        r = parse_release(stripped + ".mkv")
        source_from = "name" if r.source else "unknown"
    else:
        r = Release(title=m.group("t") if m else None, year=int(m.group("y")) if m else None, edition="",
                    resolution=None, source=None, hdr="", dv=None, codec=None, bitdepth=None, audio=None,
                    channels=None, atmos=None, specials=(), group=None, season=None, episodes=(), air_date=None,
                    pack=None)
        source_from = "unknown"
    if plex:
        codec, tenbit = _codec(plex)
        r = replace(r, resolution=_resolution(plex) or r.resolution, hdr=_hdr(plex), dv=bool(plex.dovi),
                    codec=codec or r.codec, bitdepth=10 if tenbit else None)
    return r, source_from


def describe(file_name, folder_name, plex, kind, sonarr_quality=None, release_name=None):
    width = plex.width if plex else None
    rel_name = release_name or ""
    if kind == "show":
        # An episode master reads its source from the bracket kept before Visionary's suffix, as a
        # film master does; its own streams come from Plex.
        master = is_visionary_master(file_name)
        r = parse_release(VISIONARY_SUFFIX.sub("", _strip_ext(file_name)) + ".mkv" if master else file_name)
        source, source_from = r.source, "name" if r.source else ""
        if source and plex and not _is_4k(plex) and source.startswith("UHD "):
            source = source[4:]
        if not source and sonarr_quality:
            source = _sonarr_source(sonarr_quality)
            source_from = "sonarr" if source else ""
        r = replace(r, source=source)
        if plex:
            r = _with_plex(r, plex)
        if master:
            return Described(r, width, source_from or "unknown", rel_name, ("", "visionary"), "visionary-master", None)
        return Described(r, width, source_from or "unknown", rel_name, _made_from(r), "tv", None)
    if is_visionary_master(file_name):
        r, source_from = _master(file_name, plex)
        return Described(r, width, source_from, rel_name, ("", "visionary"), "visionary-master", None)
    fm = FOLDER.match(folder_name or "")
    if leave_alone(file_name, fm.group("t") if fm else None):
        r = parse_release(file_name)
        tail = tail_after_title(file_name)
        why = "stack" if STACK_RE.search(tail if year_end(_strip_ext(file_name)) is not None else file_name) else "extra"
        return Described(r, width, "name" if r.source else "unknown", rel_name, _made_from(r), why, None)
    if plex is None or not plex.year or not plex.ready:     # no streams yet: a plan would drop its words
        r = parse_release(file_name)
        return Described(r, width, "name" if r.source else "unknown", rel_name, _made_from(r), "no-plex", None)

    # A cinema recording: no name here has a word for one, and the new name would hide what it is.
    cinema = "cinema-copy" if any(cinema_copy(parse_release(n)) for n in (file_name, rel_name)) else None
    # source_from is the first pass's: a later pass reads back a source the first one wrote.
    name, first_from = file_name, None
    for _ in range(MAX_PASSES):
        r, ext, source_from, keep = _plan_movie(name, folder_name, plex)
        first_from = first_from or source_from
        keep = keep or cinema
        if keep:
            return Described(r, width, first_from, rel_name, _made_from(r), keep, None)
        planned = format_movie_name(r, ext)
        if planned == name:
            break
        name = planned
    return Described(r, width, first_from, rel_name, _made_from(r), None, planned)
