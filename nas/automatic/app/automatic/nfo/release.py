"""One release-name parser for the library's canonical names ("Title (Year) {edition-X}
[tokens]-GROUP.ext") and for scene names ("Title.Year.1080p.BluRay.x264-GRP"), TV keys and
packs included. The scene rules are a port of the library renamers' shared name parsing,
so a name means here what it meant to them."""
import re
from dataclasses import dataclass, field

from .constants import VIDEO_EXTS


@dataclass(frozen=True)
class Release:
    title: str | None
    year: int | None
    edition: str                  # "" when none
    resolution: str | None        # 2160p | 1080p | 720p | 576p | 480p
    source: str | None            # a SOURCES name
    hdr: str                      # HDR10+ | HDR10 | HDR | none (known SDR, from Plex) | "" (unknown)
    dv: bool | None               # True: DV in the name or Plex's streams; False: Plex says none; None: unknown
    codec: str | None
    bitdepth: int | None
    audio: str | None
    channels: str | None
    atmos: bool | None            # True only when said; None when unknown (a name can't say "no Atmos")
    specials: tuple
    group: str | None
    season: int | None
    episodes: tuple
    air_date: str | None
    pack: str | None              # None | season-pack | multi-season | complete-series
    languages: tuple = ()         # audio languages the name's tags state (ISO 639-1, sorted), "multi" for MULTi/DUAL
    fps: str = ""                 # measured (the .nfo's, from Plex), never from a name; "" unknown
    scan: str = ""                # measured: progressive | interlaced | ""
    shared_title: bool | None = False   # a NAS show's: TVDB knows another show by its title; None not looked up
    show_ids: tuple = ()                # a NAS title's own ids ("imdb:tt...", "tvdb:..."), from its .nfo
    version: str = ""                   # a NAS show's special version ("Superfan Episodes"), from its .nfo; "" the usual one
    also: str = ""                      # a NAS show's folder's name when Plex calls the show something else
    country: str = ""                   # a NAS show's, when only Sonarr's or Plex's title says it ("us")
    lengths: tuple = ()                 # a NAS copy's files: ((key, "" for a film; seconds), ...), from Plex
    tags: str = field(default="", compare=False, repr=False)    # the words after the year or key, less the group


# Vocabulary of canonical bracket tokens, as the renamers write them.
RESOLUTIONS = ("2160p", "1080p", "720p", "576p", "480p")
SOURCES = ("UHD BluRay REMUX", "BluRay REMUX", "REMUX", "UHD BluRay", "BluRay", "WEB-DL", "WEBRip", "WEB",
           "HDTV", "DVDRip", "DVD")
HDRS = ("HDR10+", "HDR10", "HDR")
CODECS = ("HEVC", "x264", "x265", "MPEG2", "AV1", "VP9", "VC1", "MPEG4", "MPEG1", "WMV", "H263", "VP8",
          "PRORES", "MJPEG")
AUDIO = ("TrueHD", "DTS-HD MA", "DTS-HD", "DTS-X", "DTS", "DDP", "AC3", "AAC", "FLAC", "Opus", "VORBIS",
         "PCM", "MP3", "MP2", "ALAC", "WMA")
CHANNELS = ("7.1", "5.1", "5.0", "2.0", "1.0")
SPECIALS_ORDER = ("AI-Enhanced", "60fps", "RIFE", "OpenMatte", "Remastered", "REPACK", "PROPER", "IMAX",
                  "Extended", "Final Cut", "Directors Cut", "Collectors Cut", "Theatrical", "Unrated")
# Best first. A NAS WEB needs WEB-DL or better; a candidate's WEB ranks as a WEBRip until match._plain_web says more.
SOURCE_RANK = {"UHD BluRay REMUX": 90, "BluRay REMUX": 80, "REMUX": 80, "UHD BluRay": 70, "BluRay": 60,
               "WEB-DL": 50, "WEBRip": 40, "WEB": 40, "HDTV": 30, "DVD": 20, "DVDRip": 10}

# Extensions taken off before parsing. Anything else after a dot is part of the name
# ("Show.S02.1080p.BluRay.x264-GRP" has none).
EXTS = VIDEO_EXTS + (".ts", ".m2ts", ".mpg", ".mpeg", ".webm", ".flv", ".srt", ".ass", ".sub", ".idx", ".nfo")

SPACED_CHANNELS = re.compile(r'(?<![a-z0-9])(?:ddp|dd\+|dd|e?ac-?3|aac|dts(?:-hd)?(?:[\s._-]?(?:ma|hra))?|truehd|'
                             r'flac|opus|l?pcm|mp3)[\s._-]?([1257])[\s_]([01])(?!\d)', re.I)

CANONICAL = re.compile(r'^(?P<t>.+) \((?P<y>(?:19|20)\d{2})\)(?:\s*\{edition-(?P<e>[^}]*)\})?'
                       r'(?:\s*\[(?P<s>[^\]]*)\])?(?:-(?P<g>[A-Za-z][A-Za-z0-9]+))?$')


def _phrases():
    out = [(p, "resolution") for p in RESOLUTIONS] + [(p, "source") for p in SOURCES]
    out += [(p, "hdr") for p in HDRS] + [("DV", "dv"), ("10bit", "bitdepth"), ("Atmos", "atmos")]
    out += [(p, "codec") for p in CODECS] + [(p, "audio") for p in AUDIO] + [(p, "channels") for p in CHANNELS]
    out += [(p, "special") for p in SPECIALS_ORDER]
    # Longest first, so "UHD BluRay REMUX" wins over "UHD BluRay" and "DTS-HD MA" over "DTS-HD".
    return sorted(((tuple(p.lower().split()), p, k) for p, k in out), key=lambda x: -len(x[0]))


PHRASES = _phrases()


# ---- the renamers' shared name parsing, ported -------------------------------------------
MINOR_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "if", "in", "of", "on", "or", "the", "to",
               "vs", "via", "with"}
QUALITY_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:2160p|1080p|720p|576p|480p|4k|uhd|bluray|blu-ray|bdrip|brrip|bdremux|remux|'
    r'web-?dl|webrip|web|hdtv|hdrip|dvdrip|hdr10|hdr|x26[45]|h\.?26[45]|hevc|xvid|divx)(?![A-Za-z0-9])', re.I)
OLD_CANON_RE = re.compile(r'^(?P<t>.+?) \((?P<y>(?:19|20)\d{2})\)(?:\s*\[[^\]]*\])?(?:-[A-Za-z][A-Za-z0-9]+)?\s*$')
STACK_RE = re.compile(r'(?:^|[\s._-])(?:cd|dvd|part|pt|disc|disk)[\s._-]?\d{1,2}(?=$|[\s._\-\[\]()])', re.I)
EXTRA_RE = re.compile(r'(?:^|[\s._-])(?:trailer|teaser|featurette|behind[\s._-]?the[\s._-]?scenes|'
                      r'deleted[\s._-]?scenes?|interview|sample|extras?|bonus)(?:$|[\s._-])', re.I)
BAD_GROUPS = {"fps", "60fps", "rife", "only", "rarbg", "ftw",
              "hdr10", "hdr10plus", "hdr", "dv", "dovi", "imax",
              "atmos", "remux", "bluray", "webdl", "web", "webrip",
              "hevc", "x264", "x265", "h265", "h264", "truehd",
              "ddp", "ac3", "aac", "flac", "dts", "dtshd",
              "extended", "unrated", "theatrical",
              "dl", "ray", "hd", "ma", "rip", "enhanced", "upscaled", "vision"}


def smart_title_case(s):
    out, force_cap = [], True
    for w in s.split():
        if force_cap or w.lower() not in MINOR_WORDS:
            out.append(w[0].upper() + w[1:] if w[0].isalpha() else w)
        else:
            out.append(w.lower())
        force_cap = w in ("-", ":", "\u2013")
    return " ".join(out)


def find_year(b):
    """The release year of a name without extension or edition: '(2019)', '[2019]', '(2019 - x',
    else the LAST bare year before the first quality word that follows a year."""
    ym = re.search(r'\((19\d{2}|20\d{2})\)', b)
    if not ym:
        ym = re.search(r'\[(19\d{2}|20\d{2})\]', b)
    if not ym:
        ym = re.search(r'\((19\d{2}|20\d{2})[\s\-]', b)
    if not ym:
        y0 = re.search(r'[\.\s\-_](19\d{2}|20\d{2})(?=[\.\s\-_]|$)', b)
        q = QUALITY_RE.search(b, y0.end()) if y0 else None
        yms = list(re.finditer(r'[\.\s\-_](19\d{2}|20\d{2})(?=[\.\s\-_]|$)', b[:q.start()] if q else b))
        ym = yms[-1] if yms else None
    if not ym:
        ym = re.search(r'[\.\s\-_](19\d{2}|20\d{2})(?=[\.\s\-_])', b)
    if not ym:
        ym = re.search(r'[\.\s\-_](19\d{2}|20\d{2})$', b)
    return ym


def year_end(s):
    m = OLD_CANON_RE.match(s)
    if m:
        return m.end('y') + 1
    ym = find_year(s)
    return ym.end() if ym else None


def strip_title_prefix(base, title):
    words = re.findall(r'[a-z0-9]+', (title or "").lower())
    if not words:
        return base
    m = re.match(r'^[\W_]*' + r'[\W_]*'.join(map(re.escape, words)) + r'(?![A-Za-z0-9])', base, re.I)
    return base[m.end():] if m else base


def leave_alone(entry, folder_title):
    """A multi-part stack ('- cd1' after the year) or an extra dropped in the movie's folder
    ('Trailer.mkv'): never named as the movie."""
    base = _strip_ext(entry)
    s = re.sub(r'\s*\{edition-[^}]*\}', ' ', base)
    i = year_end(s)
    if STACK_RE.search(s[i:] if i is not None else s):
        return True
    if folder_title is None or re.search(r'(?:19|20)\d{2}', base):
        return False
    return bool(EXTRA_RE.search(strip_title_prefix(base, folder_title)))


def is_visionary_master(name):
    """A Visionary master ('... HDR10 DV upscaled', '... SDR upscaled'): its name is its own."""
    return bool(re.search(r'hdr10[\s._-]+dv[\s._-]+upscaled|sdr[\s._-]+upscaled', name, re.I))


# ---- parsing -----------------------------------------------------------------------------
def _strip_ext(name):
    low = name.lower()
    for e in EXTS:
        if low.endswith(e):
            return name[:-len(e)]
    return name


def _bracket(tokens):
    """Canonical bracket text into fields; phrases matched longest first."""
    f = {"specials": []}
    words = tokens.split()
    low = [w.lower() for w in words]
    i = 0
    while i < len(words):
        for ph, canon, kind in PHRASES:
            if tuple(low[i:i + len(ph)]) == ph:
                if kind == "special":
                    f["specials"].append(canon)
                elif kind in ("dv", "atmos"):
                    f[kind] = True
                elif kind == "bitdepth":
                    f["bitdepth"] = 10
                elif kind == "hdr":
                    # The most specific HDR word wins, whatever the order (HDRS: most specific first).
                    if "hdr" not in f or HDRS.index(canon) < HDRS.index(f["hdr"]):
                        f["hdr"] = canon
                else:
                    f.setdefault(kind, canon)
                i += len(ph)
                break
        else:
            i += 1          # a word the vocabulary does not know
    if "hdr" not in f and "sdr" in low:
        f["hdr"] = "none"   # a name that says SDR is known SDR (Torrents, 12-22); an HDR word wins
    return f


def _scene(tail, edition):
    """Features of a scene name, read only from `tail` (the text after the year or key)."""
    nl = tail.lower()
    f = {"specials": []}
    if "2160p" in nl or re.search(r'\b4k\b', nl):
        f["resolution"] = "2160p"
    elif "1080p" in nl:
        f["resolution"] = "1080p"
    elif "720p" in nl:
        f["resolution"] = "720p"
    elif "576p" in nl:
        f["resolution"] = "576p"
    elif "480p" in nl:
        f["resolution"] = "480p"
    elif "uhd" in nl:
        f["resolution"] = "2160p"

    if "bdremux" in nl:
        f["source"] = "UHD BluRay REMUX" if ("uhd" in nl or "2160" in nl) else "BluRay REMUX"
    elif "remux" in nl and ("uhd" in nl or "2160" in nl):
        f["source"] = "UHD BluRay REMUX"
    elif "remux" in nl and ("bluray" in nl or "blu-ray" in nl):
        f["source"] = "BluRay REMUX"
    elif "remux" in nl:
        f["source"] = "REMUX"
    elif "uhd" in nl and ("bluray" in nl or "blu-ray" in nl):
        f["source"] = "UHD BluRay"
    elif "bluray" in nl or "blu-ray" in nl or "bdrip" in nl:
        f["source"] = "BluRay"
    elif re.search(r'web[\.\-_]?dl', nl):
        f["source"] = "WEB-DL"
    elif "webrip" in nl:
        f["source"] = "WEBRip"
    elif re.search(r'\bweb\b', nl):
        f["source"] = "WEB"
    elif "hdtv" in nl or "hdrip" in nl:
        f["source"] = "HDTV"
    elif re.search(r'dvd[\.\-_ ]?rip', nl):
        f["source"] = "DVDRip"

    if "hdr10plus" in nl or "hdr10+" in nl:
        f["hdr"] = "HDR10+"
    elif "hdr10" in nl:
        f["hdr"] = "HDR10"
    elif re.search(r'\bhdr\b', nl):
        f["hdr"] = "HDR"
    elif re.search(r'(?<![a-z0-9])sdr(?![a-z0-9])', nl):
        f["hdr"] = "none"   # a name that says SDR is known SDR (Torrents, 12-22)
    if (re.search(r'(?:^|[\s\.\-_\[])dv(?:[\s\.\-_\]]|$)', nl) or "dolby.vision" in nl
            or "dolby vision" in nl or "dovi" in nl):
        f["dv"] = True

    codecs = [("HEVC", lambda: "hevc" in nl or "x265" in nl or re.search(r'h[\.\s]?265', nl)),
              ("x264", lambda: "x264" in nl or re.search(r'h[\.\s]?264', nl) or "avc" in nl),
              ("AV1", lambda: re.search(r'\bav1\b', nl)), ("VP9", lambda: re.search(r'\bvp9\b', nl)),
              ("VC1", lambda: re.search(r'\bvc-?1\b', nl)), ("MPEG2", lambda: re.search(r'\bmpeg-?2', nl)),
              ("MPEG4", lambda: re.search(r'\bmpeg-?4\b|\bxvid\b|\bdivx\b|\bmsmpeg4', nl)),
              ("MPEG1", lambda: re.search(r'\bmpeg-?1\b', nl)), ("WMV", lambda: re.search(r'\bwmv\d?\b', nl)),
              ("H263", lambda: re.search(r'\bh\.?263\b', nl)), ("VP8", lambda: re.search(r'\bvp8\b', nl)),
              ("PRORES", lambda: re.search(r'\bprores\b', nl)), ("MJPEG", lambda: re.search(r'\bmjpe?g\b', nl))]
    for name, hit in codecs:
        if hit():
            f["codec"] = name
            break
    if "10bit" in nl:
        f["bitdepth"] = 10

    audio = []
    if "truehd" in nl:
        audio.append("TrueHD")
    if re.search(r'dts[\s._-]?hd[\s._-]*ma(?:ster)?(?![a-z])', nl):     # "DTS-HDMA5.1" and "DTSHD.MA" too
        audio.append("DTS-HD MA")
    elif "dts-hd" in nl or "dtshd" in nl:
        audio.append("DTS-HD")
    elif re.search(r'dts[\s._:-]?x(?![a-z]|[\s._]?26[45])', nl):        # "DTS.x264" is no DTS:X
        audio.append("DTS-X")
    elif re.search(r'(?<![a-z0-9])dts(?![a-z])', nl):
        audio.append("DTS")
    if "ddp" in nl or "eac3" in nl or "dd+" in nl or re.search(r'(?<![a-z0-9])e-ac-?3(?![a-z0-9])', nl):
        audio.append("DDP")
    elif (re.search(r'(?<![a-z0-9])ac-?3(?![a-z0-9])', nl)
          or re.search(r'(?<![a-z0-9])dd[\s._-]?[1-7][.\s_][01](?!\d)', nl)):
        audio.append("AC3")
    # Scene names glue the channels on ('AAC2.0', 'LPCM5.1'): a word may run into digits.
    for word, name in (("flac", "FLAC"), ("aac", "AAC"), ("opus", "Opus"), ("vorbis", "VORBIS"),
                       ("l?pcm", "PCM"), ("mp3", "MP3"), ("mp2", "MP2"), ("alac", "ALAC"),
                       (r"wma(?:pro|v\d)?", "WMA")):
        if re.search(r'(?<![a-z0-9])' + word + r'(?![a-z])', nl):
            audio.append(name)
    if audio:
        f["audio"] = audio[0]

    cm = re.search(r'(?<!\d)([57])\.1(?!\d)', tail)
    if cm:
        f["channels"] = cm.group(1) + ".1"
    elif re.search(r'(?<!\d)5\.0(?!\d)', tail):
        f["channels"] = "5.0"
    elif re.search(r'(?<!\d)2\.0(?!\d)', tail):
        f["channels"] = "2.0"
    elif re.search(r'(?<!\d)1\.0(?!\d)', tail):
        f["channels"] = "1.0"
    else:
        # Some sites write the dot as a space ('DDP5 1', 'DTS-HD MA 7 1'): read only right after
        # an audio word, so 'S05 1080p' is never a channel count.
        sm = SPACED_CHANNELS.search(tail)
        if sm and sm.group(1) + "." + sm.group(2) in CHANNELS:
            f["channels"] = sm.group(1) + "." + sm.group(2)
    if "atmos" in nl or re.search(r'(?<![a-z0-9])(?:ddpa|dd\+a)(?=[\d\s._-]|$)', nl):   # DDPA, DD+A: DDP Atmos
        f["atmos"] = True

    edn = (edition or "").lower()
    sp = f["specials"]
    if (("ai-enhanced" in nl or "ai.enhanced" in nl or "ai-upscaled" in nl or "ai.upscaled" in nl
         or "ai upscale" in nl) and not re.search(r'\bai\b', edn)):
        sp.append("AI-Enhanced")
    if "60fps" in nl and not re.search(r'\b60 ?fps\b', edn):
        sp.append("60fps")
    if "rife" in nl and "rife" not in edn:
        sp.append("RIFE")
    if re.search(r'open[ ._-]?matte', nl):
        sp.append("OpenMatte")
    if re.search(r'\bremaster(?:ed)?\b', nl) and "remaster" not in edn:
        sp.append("Remastered")
    if "repack" in nl:
        sp.append("REPACK")
    if "proper" in nl:
        sp.append("PROPER")
    if re.search(r'\bimax\b', nl) and "imax" not in edn:
        sp.append("IMAX")
    if "extended" in nl and "extended" not in edn:
        sp.append("Extended")
    if ("final.cut" in nl or "final cut" in nl) and "final cut" not in edn:
        sp.append("Final Cut")
    if "director" in nl and "cut" in nl and "director" not in edn:
        sp.append("Directors Cut")
    if "collectors" in nl and "collector" not in edn:
        sp.append("Collectors Cut")
    if "theatrical" in nl and "theatrical" not in edn:
        sp.append("Theatrical")
    if "unrated" in nl and "unrated" not in edn:
        sp.append("Unrated")
    f["languages"] = _languages(tail)
    return f


def _scene_group(tail, f, leading_group):
    """The group: only from the end of the tail, never from inside the title or a token word."""
    spec_words = {w.lower() for k in ("resolution", "source", "hdr", "codec", "audio", "channels")
                  if f.get(k) for w in f[k].split()} | {w.lower() for s in f["specials"] for w in s.split()}
    work = re.sub(r'\[[^\]]+\]\s*$', '', tail).strip()
    work = re.sub(r'\([^)]*\)\s*$', '', work).strip()
    gm = re.search(r'-([A-Za-z][A-Za-z0-9]+)$', work)
    if gm and gm.group(1).lower() not in BAD_GROUPS:
        return gm.group(1)
    bm = re.search(r'\[([A-Za-z][A-Za-z0-9]+)\]\s*$', tail)
    if bm and bm.group(1).lower() not in BAD_GROUPS and bm.group(1).lower() not in spec_words:
        return bm.group(1)
    if leading_group and leading_group.lower() not in BAD_GROUPS:
        return leading_group
    return None


EP_KEY = re.compile(r'(?<![A-Za-z0-9])S(\d{1,2})[ ._]?E(\d{2,3})((?:-?E\d{2,3})*)(?![0-9])', re.I)
# "1x03", "1x03x04", "1x03-04" (Torrents, 12-22): only when no SxxEyy key is there; never "5.1x264" or "1920x1080".
XEP_KEY = re.compile(r'(?<![A-Za-z0-9])(?<!\d\.)(\d{1,2})x(\d{2,3})((?:[x-]\d{2,3})*)(?![0-9A-Za-z])', re.I)
SEASONS = re.compile(r'(?<![A-Za-z0-9])S(\d{1,2})(?:-S?(\d{1,2}))?(?![A-Za-z0-9])', re.I)
DAILY = re.compile(r'(?<!\d)((?:19|20)\d{2})[.\-](\d{2})[.\-](\d{2})(?!\d)')
COMPLETE = re.compile(r'(?<![A-Za-z0-9])complete(?:[\s._-]+series)?(?![A-Za-z0-9])', re.I)


# Audio-language words in a scene name's tags. A short code counts only in capitals (ITA, iTA);
# a Title-case word is a title's ("The.French.Mistake"), never a tag.
LANGUAGE_WORDS = {
    "multi": "multi", "dual": "multi", "english": "en", "french": "fr", "truefrench": "fr", "vff": "fr", "vfq": "fr",
    "vf2": "fr", "vfi": "fr", "german": "de", "italian": "it", "spanish": "es", "castellano": "es", "latino": "es",
    "portuguese": "pt", "russian": "ru", "japanese": "ja", "korean": "ko", "chinese": "zh", "mandarin": "zh",
    "cantonese": "zh", "hindi": "hi", "tamil": "ta", "telugu": "te", "polish": "pl", "dutch": "nl", "swedish": "sv",
    "danish": "da", "norwegian": "no", "finnish": "fi", "turkish": "tr", "arabic": "ar", "czech": "cs",
    "hungarian": "hu"}
LANGUAGE_CODES = {"eng": "en", "ger": "de", "deu": "de", "ita": "it", "esp": "es", "spa": "es", "por": "pt",
                  "rus": "ru", "jpn": "ja", "jap": "ja", "kor": "ko", "chi": "zh", "swe": "sv", "tur": "tr", "hun": "hu"}


def _languages(tail):
    """The audio languages a scene name's tags state, without its group (sorted codes)."""
    words = [w for w in re.split(r'[\s._\-\[\]()+,]+', re.sub(r'(?:-[A-Za-z0-9]+|\[[^\]]+\])\s*$', '', tail)) if w]
    out = set()
    for i, w in enumerate(words):
        low = w.lower()
        if low == "dual" and i + 1 < len(words) and words[i + 1].lower() == "audio":
            out.add("multi")
        elif w[:1].isupper() and w[1:].islower() and len(w) > 1:
            continue                                # Title case: a word of a title
        elif low in LANGUAGE_WORDS:
            out.add(LANGUAGE_WORDS[low])
        elif low in LANGUAGE_CODES and w[1:].isupper():
            out.add(LANGUAGE_CODES[low])
    return tuple(sorted(out))


def _tv_title(s):
    return re.sub(r'\s+', ' ', s.replace('.', ' ').replace('_', ' ')).strip(" -") or None


_NO_GROUP_TAG = {"ts", "tc", "cam", "sbs", "ou"}       # "HD-TS", "H-SBS" at a name's end: a tag, not a group


def _tags(tail, edition, group):
    """The words a name's tags are in, for the match rule: its edition and its tail, less its group."""
    if group and group.lower() not in _NO_GROUP_TAG:
        tail = re.sub(r'(?:-' + group + r'|\[' + group + r'\])(?=(?:\s*\[[^\]]*\]|\s*\([^)]*\))?\s*$)', '', tail)
    return f"{edition} {tail}".strip()


def _release(title, year, edition, f, group, season=None, episodes=(), air_date=None, pack=None, tail=""):
    return Release(title=title, year=year, edition=edition or "", resolution=f.get("resolution"),
                   source=f.get("source"), hdr=f.get("hdr", ""), dv=True if f.get("dv") else None, codec=f.get("codec"),
                   bitdepth=f.get("bitdepth"), audio=f.get("audio"), channels=f.get("channels"),
                   atmos=True if f.get("atmos") else None, specials=tuple(f.get("specials") or ()), group=group,
                   season=season, episodes=tuple(episodes), air_date=air_date, pack=pack,
                   languages=tuple(f.get("languages") or ()), tags=_tags(tail, edition or "", group))


def format_movie_name(r, ext):
    """'Title (Year) {edition-X} [tokens]-GROUP.ext' in today's token order. The title is
    written as given (step 1 sanitizes it first)."""
    tokens = [r.resolution, r.source, None if r.hdr in ("", "none") else r.hdr, "DV" if r.dv else None]
    if r.codec:
        tokens.append(r.codec + (" 10bit" if r.bitdepth == 10 and r.codec in ("HEVC", "x264") else ""))
    tokens += [r.audio, r.channels, "Atmos" if r.atmos else None]
    seen = set()
    tokens += [s for s in r.specials if not (s in seen or seen.add(s))]
    out = f"{r.title} ({r.year})"
    if r.edition:
        out += " {edition-" + r.edition + "}"
    words = [t for t in tokens if t]
    if words:
        out += " [" + " ".join(words) + "]"
    if r.group:
        out += "-" + r.group
    return out + ext


def parse_release(name):
    base = _strip_ext(name.strip())
    m = CANONICAL.match(base)
    if m and not (EP_KEY.search(m.group("t")) or XEP_KEY.search(m.group("t"))):
        f = _bracket(m.group("s") or "")
        return _release(m.group("t").strip(), int(m.group("y")), (m.group("e") or "").strip(), f, m.group("g"),
                        tail=m.group("s") or "")

    edition = ""
    em = re.search(r'\{edition-([^}]+)\}', base)
    if em:
        edition = em.group(1).strip()
        base = (base[:em.start()] + base[em.end():]).strip()
    leading = None
    pm = re.match(r'^(?=[a-z0-9]*[a-z])([a-z0-9]+)-(?=[A-Z0-9])', base)
    if pm:
        leading = pm.group(1)
        base = base[pm.end():]

    # TV: an episode key, a date, a season or seasons, or "Complete".
    k = EP_KEY.search(base)
    if k:
        eps = (int(k.group(2)),) + tuple(int(x) for x in re.findall(r'E(\d{2,3})', k.group(3) or "", re.I))
    else:
        k = XEP_KEY.search(base)
        eps = k and (int(k.group(2)),) + tuple(int(x) for x in re.findall(r'[x-](\d{2,3})', k.group(3) or "", re.I))
    if k:
        tail = base[k.end():]
        f = _scene(tail, edition)
        return _release(_tv_title(base[:k.start()]), None, edition, f, _scene_group(tail, f, leading),
                        season=int(k.group(1)), episodes=eps, tail=tail)
    d = DAILY.search(base)
    if d:
        tail = base[d.end():]
        f = _scene(tail, edition)
        return _release(_tv_title(base[:d.start()]), None, edition, f, _scene_group(tail, f, leading),
                        air_date=f"{d.group(1)}-{d.group(2)}-{d.group(3)}", tail=tail)
    s = SEASONS.search(base)
    if s:
        tail = base[s.end():]
        f = _scene(tail, edition)
        return _release(_tv_title(base[:s.start()]), None, edition, f, _scene_group(tail, f, leading),
                        season=int(s.group(1)), pack="multi-season" if s.group(2) else "season-pack", tail=tail)
    c = COMPLETE.search(base)
    if c:
        tail = base[c.end():]
        f = _scene(tail, edition)
        return _release(_tv_title(base[:c.start()]), None, edition, f, _scene_group(tail, f, leading),
                        pack="complete-series", tail=tail)

    # A movie: the year, else the first quality word, ends the title.
    ym = find_year(base)
    if ym:
        title = smart_title_case(re.sub(r'\s+', ' ', base[:ym.start()].replace('.', ' ').replace('_', ' ')).strip())
        tail, year = base[ym.end():], int(ym.group(1))
    else:
        q = QUALITY_RE.search(base)
        cut = q.start() if q else len(base)
        title = smart_title_case(re.sub(r'\s+', ' ', base[:cut].replace('.', ' ').replace('_', ' ')).strip(" -"))
        tail, year = base[cut:], None
    title = title.strip(" -([") or None
    f = _scene(tail, edition)
    return _release(title, year, edition, f, _scene_group(tail, f, leading), tail=tail)
