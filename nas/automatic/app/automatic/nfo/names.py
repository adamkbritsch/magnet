"""What a release's name says that the parser keeps no field for (the hub's list, 2026-12-22): a bad
source, 3D, an upscale, its cut, its audio tracks, a dub, and whose title it is. Read for matching only,
from Release.tags (the words after the year or the episode key), so no file is ever named by it."""
import re
import unicodedata

from .constants import VIDEO_EXTS
from .release import CANONICAL, DAILY, EP_KEY, QUALITY_RE, SEASONS, is_visionary_master, parse_release


def _word(pattern):
    return re.compile(r'(?<![a-z0-9])(?:' + pattern + r')(?![a-z0-9])', re.I)


def sure(r):
    """The part of r's tags where a common word is a tag. An episode's title follows its key, so there only
    what comes after the first quality word counts ("S01E05.The.Long.Line.1080p")."""
    tags = getattr(r, "tags", "") or ""
    if r.season is None and not r.air_date and not r.pack:
        return tags
    q = QUALITY_RE.search(tags)
    return tags[q.start():] if q else ""


# ---- what never matches ------------------------------------------------------------------
_CINEMA = _word(r'(?:hd|hq)[\s._-]?cam(?:[\s._-]?rip)?|cam[\s._-]?rip|hd[\s._-]?t[sc]|telesync|telecine|'
                r'(?:dvd|bd|br|web|hd)[\s._-]?scr(?:eener)?|work[\s._-]?print|pre[\s._-]?dvd(?:[\s._-]?rip)?')
_CINEMA_SURE = _word(r'cam|scr|screener|r5|line|mic')
_BAD = _word(r'kor[\s._-]?subs?|hc[\s._-]?subs?|hard[\s._-]?(?:coded[\s._-]?)?subs?|hardcoded')
_BAD_SURE = _word(r'hc|sample')
_BARE_TS = _word(r't[sc]')
_DISC = re.compile(r'\.iso\s*$|(?<![a-z0-9])(?:bdmv|bd[\s._-]?(?:25|50|66|100)|dvd[\s._-]?[59]|dvd-?r|video_ts|'
                   r'full[\s._-]?(?:disc|blu-?ray|uhd))(?![a-z0-9])', re.I)
_WHOLE_DISC = _word(r'complete[\s._-]+(?:uhd[\s._-]+)?blu-?ray')
_NO_VIDEO = re.compile(r'\.(?:exe|msi|bat|cmd|lnk|zip|rar|7z)\s*$|(?<![a-z0-9])(?:7z|self[\s._-]?extract(?:ing|or)?)(?![a-z0-9])', re.I)
_ENCODE = _word(r'[xh][\s._]?26[45]|remux|(?:bd|br|web)[\s._-]?rip')


def cinema_copy(r):
    """Filmed or recorded in a cinema, a preview copy, or with line or microphone audio: any proper release is
    better. A bare TS or TC counts only when the name states no other source."""
    tags, said = getattr(r, "tags", "") or "", sure(r)
    return bool(_CINEMA.search(tags) or _CINEMA_SURE.search(said) or (r.source is None and _BARE_TS.search(said)))


def bad_source(r):
    """A cinema or preview copy, subtitles burned in, a sample, a disc image, or a program or archive under a
    release's name: never a match."""
    tags, said = getattr(r, "tags", "") or "", sure(r)
    return bool(cinema_copy(r) or _NO_VIDEO.search(tags) or _BAD.search(tags) or _BAD_SURE.search(said)
                or _DISC.search(tags) or (_WHOLE_DISC.search(tags) and not _ENCODE.search(tags)))


_3D = _word(r'3d|(?:h|f|half|full)[\s._-]?(?:sbs|ou|tab)')
_UPSCALED = _word(r'(?:ai[\s._-]?)?up-?scaled?|ai[\s._-]?enhanced')


def is_3d(r):
    return bool(_3D.search(sure(r)))


def upscaled(r):
    return "AI-Enhanced" in r.specials or bool(_UPSCALED.search(sure(r)))


# ---- cuts ----------------------------------------------------------------------------------
_CUT_WORDS = {"extended": "extended", "theatrical": "theatrical", "unrated": "unrated", "uncut": "uncut",
              "redux": "redux", "despecialized": "despecialized", "despecialised": "despecialized", "imax": "imax",
              "colorized": "colorized", "colourized": "colorized", "colorised": "colorized",
              "colourised": "colorized", "fanedit": "fanedit", "openmatte": "openmatte"}
_CUT_PHRASES = (("black and chrome", "blackandchrome"), ("fan edit", "fanedit"), ("open matte", "openmatte"),
                ("special edition", "special"), ("directors edition", "directors"), ("director edition", "directors"),
                ("superfan", "superfan"), ("colou?ri[sz]ed", "colorized"))
_LABEL_WORDS = {"anniversary": "anniversary", "criterion": "criterion", "remaster": "remastered",
                "remastered": "remastered"}
_ALIAS = {"director": "directors", "collector": "collectors", "producer": "producers"}
# A version of a whole show, safe to read in the words an episode's title may be in too.
_SHOW_VERSIONS = (("superfan (?:episodes?|edition|version|cut)", "superfan"), ("colou?ri[sz]ed", "colorized"))
_NO_NAME = {"the", "a", "an", "and", "of", "new", "first"}      # "The Cut": no cut's name
# The parser's edition-like specials, each a cut or a label. "Collectors Cut" is also what it calls a
# Collector's Edition, so without "cut" in the tags it is a label; so is a remaster, the same cut from a new scan.
SPECIAL_LABELS = {"Collectors Cut": "collectors", "Remastered": "remastered"}
SPECIAL_CUTS = {"IMAX": "imax", "Extended": "extended", "Final Cut": "final", "Directors Cut": "directors",
                 "Theatrical": "theatrical", "Unrated": "unrated", "OpenMatte": "openmatte"}
_NOT_A_CUT = {"aienhanced", "60fps", "rife", "hfr", "48fps", "50fps", "100fps", "120fps", "3d"}   # rules of their own


def _plain(text):
    t = re.sub("['\u2019]", "", (text or "").lower().replace("&", " and "))
    return " ".join(re.findall(r'[^\W_]+', t))


def _read_cuts(text):
    """(cuts, labels) in a text: "X Cut" by its X, whatever it is; the known words; and as labels any other
    "X Edition", an anniversary, Criterion, a remaster. "Extended Cut" and "Extended Edition" are Extended."""
    t = _plain(text)
    words = t.split()
    cuts = {_CUT_WORDS[w] for w in words if w in _CUT_WORDS}
    cuts |= {key for phrase, key in _CUT_PHRASES if re.search(rf'\b{phrase}\b', t)}
    labels = {_LABEL_WORDS[w] for w in words if w in _LABEL_WORDS}
    for before, w in zip(words, words[1:]):
        name = _ALIAS.get(before, before)
        if before in _NO_NAME or before in _CUT_WORDS or before in _LABEL_WORDS:
            continue
        if w == "cut":
            cuts.add(name)
        elif w == "edition" and name not in cuts:
            labels.add(name)
    return cuts, labels


def cuts_of(r):
    """(cuts, labels) a release states: its edition, the parser's edition-like specials, and its tags."""
    cuts, labels = _read_cuts(sure(r))
    tags = _plain(getattr(r, "tags", "") or "")
    cuts |= {key for phrase, key in _SHOW_VERSIONS if re.search(rf'\b{phrase}\b', tags)}
    if r.edition:
        own_cuts, own_labels = _read_cuts(r.edition)
        key = title_key(r.edition)
        if not own_cuts and not own_labels and key not in _NOT_A_CUT:
            own_cuts = {key}
        cuts, labels = cuts | own_cuts, labels | own_labels
    cuts |= {SPECIAL_CUTS[s] for s in r.specials if s in SPECIAL_CUTS}
    labels |= {SPECIAL_LABELS[s] for s in r.specials if s in SPECIAL_LABELS}
    if len(cuts) > 1:
        cuts.discard("uncut")                       # "Unrated Uncut": one cut, said twice
    return cuts, labels - cuts


# ---- audio and frame rate --------------------------------------------------------------------
_TRACK = re.compile(
    r'(?<![a-z0-9])(?:(?P<TrueHD>true-?hd)|(?P<DTSHDMA>dts[\s._-]?hd[\s._-]*ma(?:ster)?(?![a-z]))|'
    r'(?P<DTSHD>dts[\s._-]?hd)|(?P<DTSX>dts[\s._:-]?x(?![a-z]|[\s._]?26[45]))|(?P<DTS>dts(?![a-z]))|'
    r'(?P<DDP>ddpa?(?![a-z])|dd\+a?|e-?ac-?3)|(?P<AC3>ac-?3|dd(?=[\s._-]?[1-7][\s._][01](?!\d)))|(?P<FLAC>flac)|'
    r'(?P<AAC>aac)|(?P<Opus>opus)|(?P<PCM>l?pcm)|(?P<ALAC>alac))'
    r'(?:[\s._-]*(?:atmos|audio|hra))*(?:[\s._-]*(?P<ch>[1257][\s._][01])(?!\d))?', re.I)
_TRACK_NAMES = {"DTSHDMA": "DTS-HD MA", "DTSHD": "DTS-HD", "DTSX": "DTS-X"}


def tracks(r):
    """The audio tracks a name lists, [(codec, channels or None)], each with the channels said right after it."""
    out = {}
    for m in _TRACK.finditer(sure(r)):
        kind = next(k for k in m.groupdict() if k != "ch" and m.group(k))
        codec, ch = _TRACK_NAMES.get(kind, kind), re.sub(r'[\s_]', '.', m.group("ch") or "") or None
        if out.get(codec) is None:
            out[codec] = ch
    return list(out.items())


REGULAR_FPS = _word(r'(?:23[\s._]976|23[\s._]98|24|25|29[\s._]97|30)[\s._-]?fps')
_DUB = _word(r'dubbed|vostfr|vosta?|subfrench')
_DUB_TAG = re.compile(r'(?<![A-Za-z0-9])(?:DUBBED|VOSTFR|SUBFRENCH)(?![A-Za-z0-9])')


def dubbed(r):
    """The name says a dub or foreign subtitles: its audio may be another language's."""
    return bool(_DUB.search(sure(r)) or _DUB_TAG.search(getattr(r, "tags", "") or ""))


# ---- seasons -------------------------------------------------------------------------------
# "Season 2", "Seasons 1-3", "Seasons 1 and 2": spelled out, which parse_release reads as no season at all.
SEASON_WORDS = re.compile(r"(?<![a-z])seasons?[\s._-]{0,3}(\d{1,2})(?![\da-z])"
                          r"(?:[\s._]{0,3}(?:-|\u2013|&|and|to|thru|through)[\s._]{0,3}(\d{1,2})(?![\da-z]|\.\d\b))?", re.I)
_NEXT_SEASON = re.compile(r"[\s._,]{1,3}(\d{1,2})(?![\da-z]|\.\d\b)", re.I)
_EXTRAS = r"(?:extras?|bonus|featurettes?|specials|trailers?|interviews?|deleted scenes?|behind the scenes)\b"
_ONLY_EXTRAS = re.compile(r"(?<= )" + _EXTRAS)
_WITH_EXTRAS = re.compile(r"\b(?:and|with|plus|incl|includes|including)(?: \w+){0,2}? " + _EXTRAS)


def seasons_said(name):
    """(first, last) of the seasons a name spells out: "Season 2", "Seasons 1-3", "Season 1 2 3"; None when none."""
    m = SEASON_WORDS.search(name or "")
    if m is None:
        return None
    first, last, at = int(m[1]), int(m[2] or m[1]), m.end()
    while not m[2] and (more := _NEXT_SEASON.match(name, at)) and int(more[1]) == last + 1:
        last, at = last + 1, more.end()
    return first, last


def only_extras(r, name):
    """Is this TV name one season's extras, bonus disc or specials, not its episodes? "S01 + Extras" is both. A
    name of several seasons that lists extras holds the seasons; an episode's title may say anything."""
    if r.episodes or r.air_date or r.pack == "multi-season":
        return False
    if r.pack == "season-pack":
        text = r.tags
    else:
        m = SEASON_WORDS.search(name)
        if m and m.group(2):
            return False
        text = name[m.end():] if m else name
    words = _plain(text.replace("+", " and "))
    if text != name:
        words = " " + words                     # all of it follows the season; else its first word is the title's
    return bool(_ONLY_EXTRAS.search(words)) and not _WITH_EXTRAS.search(words)


def names_no_unit(r, name):
    """A TV release whose name says no season, episode or date: what it holds is unknown."""
    return r.season is None and not r.episodes and not r.air_date and not SEASON_WORDS.search(name or "")


# ---- titles --------------------------------------------------------------------------------
_LETTERS = str.maketrans({"\u00e6": "ae", "\u0153": "oe", "\u00f8": "o", "\u0142": "l", "\u0111": "d",
                          "\u00f0": "d", "\u00fe": "th"})
_SITE = re.compile(r'^[\s\[(]*(?:www[\s.]+[^\]]*?(?:\]|\s-+\s)|[\w-]+[\s.]+(?:com|org|net|info|to|cc|tv|me)\s*\])[\s-]*', re.I)


def without_site(title):
    """A title less the site a name opens with: "www.Site.org - ", "[ www.Site.com ] - ", "[Site.com] "."""
    t = title or ""
    return t[m.end():] if (m := _SITE.match(t)) and m.end() < len(t) else t


def title_key(title):
    """A title as compared: no case, accents or punctuation, "&" as "and", any script's letters kept."""
    t = unicodedata.normalize("NFKD", without_site(title).replace("&", " and ").casefold().translate(_LETTERS))
    return re.sub(r'[\W_]+', '', "".join(c for c in t if not unicodedata.combining(c)))


# ---- a file's own release ------------------------------------------------------------------
_SITE_TAG = re.compile(r'\s*\[(?:[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|info|to|cc|tv|me|re|io)|eztv|rartv|rarbg|ettv|tgx)\]\s*$', re.I)


def _less_tags(name):
    """A release's name less its video extension and what sites put round it: "[EZTVx.to]", "www.Site.org - "."""
    t = without_site(name or "").strip()
    while True:
        u = _SITE_TAG.sub("", t)
        u = next((u[:-len(e)] for e in VIDEO_EXTS if u.lower().endswith(e)), u)
        if u == t:
            return t
        t = u


def _folded(text):
    return re.sub(r'[\W_]+', '', text.casefold())


def _fixed(r):
    return {s for s in r.specials if s in ("REPACK", "PROPER")}


# What Visionary changes in a name, besides the words it adds at the end.
_REMADE = re.compile(r'(?<![a-z0-9])(?:((?:2160|1440|1080|720|576|540|480)p|4k)|[hx][\s._]?26[45]|hevc|avc|xvid)(?![a-z0-9])', re.I)


def _unmade(text):
    """A name with any resolution and any codec in their places."""
    return _REMADE.sub(lambda m: "resolution" if m[1] else "codec", text)


def own_release(name, file):
    """Is a past download's name the release this file came as? "name": the file still has that name, or is one
    episode of the season pack so named (the pack's name less the episode's key and title). "said": the file was
    renamed ("Title (Year) [tokens]-GRP"), and everything both names say agrees, the group and the resolution
    among them. Else "". A Visionary master's is what it was made from: "name" when only the resolution, the codec
    and the words at its end tell the two apart (the hub, 12-23)."""
    file = (file or "").rsplit("/", 1)[-1]
    ours, theirs = _less_tags(file), _less_tags(name)
    if _NO_VIDEO.search(theirs) or not (QUALITY_RE.search(ours) and QUALITY_RE.search(theirs)):
        return ""
    f, r = parse_release(file), parse_release(name or "")
    if master := is_visionary_master(file):
        from .step1 import VISIONARY_SUFFIX
        ours = _less_tags(VISIONARY_SUFFIX.sub("", ours))
        if not f.resolution or not r.resolution or int(r.resolution[:-1]) > int(f.resolution[:-1]):
            return ""                       # it never makes a file smaller
    renamed = bool(CANONICAL.match(ours))
    if master:
        if renamed:
            return ""
        ours, theirs = _unmade(ours), _unmade(theirs)
    if not renamed and _folded(ours) == _folded(theirs):
        return "name"
    if r.pack == "season-pack":
        key, term = EP_KEY.search(ours) or DAILY.search(ours), SEASONS.search(theirs)
        same = (key and term and r.resolution and f.season == r.season and re.search(r'-\s?[\w.]+$', theirs)
                and _folded(ours[:key.start()]) == _folded(theirs[:term.start()])
                and _folded(ours[key.end():]).endswith(_folded(theirs[term.end():])))
        return "name" if same else ""
    if not renamed or not f.group or not r.group or f.group.casefold() != r.group.casefold():
        return ""
    heard = {codec for codec, _ in tracks(r)}
    same = (title_key(f.title) == title_key(r.title) and f.year == r.year and f.resolution and f.resolution == r.resolution
            and all(not a or not b or a == b for a, b in ((f.source, r.source), (f.codec, r.codec)))
            and (not f.audio or not heard or f.audio in heard) and cuts_of(f)[0] == cuts_of(r)[0]
            and is_3d(f) == is_3d(r) and upscaled(f) == upscaled(r) and _fixed(f) == _fixed(r))
    return "said" if same else ""


_NUMBER = r'(?:\d+|[ivx]+|one|two|three|four|five|six|seven|eight|nine|ten)'
_PART = re.compile(rf'(?:part|pt|vol|volume|chapter|episode|book|act)\W*{_NUMBER}\b|{_NUMBER}$', re.I)


def _numbered(piece):
    return bool(_PART.match(piece.strip(" .")))


def title_words(title):
    """A title's words as title_key folds them."""
    return {title_key(w) for w in _plain(title).split()} - {""}


def other_name(folder, title):
    """A show's name on the NAS when Plex calls it something else: its folder's, up to a bracket, a year or a
    quality word. "" when either holds all the other's words, as "Example" and "Example: The Series" do."""
    text = re.split(r'[(\[]|(?<!\d)(?:19|20)\d{2}(?!\d)', folder or "")[0]
    q = QUALITY_RE.search(text)
    text = " ".join((text[:q.start()] if q else text).replace(".", " ").replace("_", " ").split()).strip(" -")
    a, b = title_words(text), title_words(re.sub(r'\s*\([^()]*\)\s*$', '', title or ""))
    return "" if not a or not b or a <= b or b <= a else text


def short_titles(title):
    """The shorter names a film also goes by: a title of pieces ("Saga - The Film") less its series prefix, or
    less its subtitle. Never without a numbered part, which is what tells two films apart, and never a number
    alone."""
    pieces = [p.strip() for p in re.split(r'\s+-+\s+|:\s+|\s+\u2013\s+', title or "") if p.strip()]
    out = []
    for n in range(1, len(pieces)):
        head, tail = pieces[:-n], pieces[n:]
        if not any(_numbered(p) for p in pieces[-n:]) and not _numbered(head[0]):
            out.append(" - ".join(head))
        if not any(_numbered(p) for p in tail):
            out.append(" - ".join(tail))
    return out


COUNTRIES = {"us": "us", "usa": "us", "uk": "uk", "gb": "uk", "au": "au", "aus": "au", "nz": "nz", "ca": "ca", "ie": "ie"}
_COUNTRY = re.compile(r'\s+(?:\(([A-Za-z]{2,3})\)|([A-Z]{2,3}))$')


def country_off(title):
    """(title, country): a show's title without the country it ends in ("Show (US)", "Show US"), and that
    country, else None. Without brackets it counts only in capitals."""
    t = (title or "").strip()
    m = _COUNTRY.search(t)
    code = COUNTRIES.get((m.group(1) or m.group(2)).lower()) if m else None
    return (t[:m.start()].strip(), code) if m and code and m.start() > 0 else (t, None)
