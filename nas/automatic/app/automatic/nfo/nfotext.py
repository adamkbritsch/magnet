"""W4 Task 21: what a release's own text (its .nfo, or a mediainfo .txt) says about the floor
attributes, in .nfo quality terms (doc.Quality's values), for W1's evidence rows.

Only what the text says is kept: a word it lacks is never read as "no" (no Atmos word is not
"atmos false", no HDR line is not SDR). The audio is the first track's: a commentary or a dub
further down says nothing about the main one. Two layouts are read: a MediaInfo dump (sections
"Video", "Audio #1", ... of "key : value" lines) and a group's summary lines ("VIDEO....: ...")."""
import os
import re

from .release import LANGUAGE_CODES, LANGUAGE_WORDS

GATE_ATTRS = ("fps", "language")   # a delete gate needs these stated or evidenced too (the hub's A37, A38)
TEXT_MAX = 1024 * 1024          # a .nfo or mediainfo .txt over this is not the small text file it should be
_SECTION = re.compile(r"(general|video|audio|text|menu|chapters?)(?:\s*#\s*(\d+))?", re.I)
_KV = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 ()/#+_-]*?)\s*(?:\.{2,}\s*:?|:)\s*(.*\S)\s*$")
_WXH = re.compile(r"\b(\d{3,4})\s*[x×]\s*(\d{3,4})\b")
_RES = re.compile(r"\b(2160|1080|720)p\b", re.I)
_CHANNELS = re.compile(r"(?<![\d.])([7521])\.([10])(?![\d.])")
_N_CHANNELS = re.compile(r"\b(\d)\s*(?:channels?|ch)\b", re.I)
_BY_COUNT = {"8": "7.1", "6": "5.1", "2": "2.0", "1": "1.0"}
_DV_PROFILE = re.compile(r"dvhe\.0?([578])\b|profile\s*([578])\b", re.I)    # W1's profiles: 5 (no HDR10 base), 7, 8
_FPS = re.compile(r"\s*(\d+(?:\.\d+)?)")
_FPS_WORD = re.compile(r"(?<![\d.])(\d{2,3}(?:\.\d{1,3})?)\s*fps\b", re.I)
_YEAR_ONLY = re.compile(r"\s*((?:19|20)\d{2})\s*$")
_YEAR_IN = re.compile(r"\(((?:19|20)\d{2})\)")
_TITLE_KEYS = ("title", "movie name", "name", "show", "series")
_IMDB = re.compile(r"(?<![a-z0-9])(tt\d{7,8})(?!\d)", re.I)
_IMDB_URL = re.compile(r"imdb\.com/title/(tt\d{7,8})(?!\d)", re.I)
_TVDB_URL = re.compile(r"thetvdb\.com/\S*?(?:[?&]id=|/series/)(\d+)(?!\d)", re.I)
_TVDB_ID = re.compile(r"\s*(\d{3,9})\s*$")
_SCAN = {"progressive": "progressive", "interlaced": "interlaced", "paff": "interlaced", "mbaff": "mbaff"}
_TWO_LETTER = {c for c in LANGUAGE_WORDS.values() if c != "multi"}
_SHOWN_SIZE = re.compile(r"\s*(\d+(?:\.(\d+))?)\s*(B|bytes?|KiB|MiB|GiB|TiB|KB|MB|GB|TB)\s*$", re.I)
_BINARY = {"kib": 1 << 10, "mib": 1 << 20, "gib": 1 << 30, "tib": 1 << 40}
_EITHER = {"kb": 1, "mb": 2, "gb": 3, "tb": 4}       # MediaInfo means binary; some tools decimal: either fits
# First match wins: the longer or more specific name before the one it contains.
_AUDIO = (("TrueHD", ("truehd", "mlp fba")), ("DTS-X", ("dts:x", "dts-x", "xll x")),
          ("DTS-HD MA", ("dts-hd master", "dts-hd ma", "xll")), ("DTS-HD", ("dts-hd",)), ("DTS", ("dts",)),
          ("DDP", ("e-ac-3", "eac3", "dd+", "ddp", "dolby digital plus")), ("AC3", ("ac-3", "ac3", "dolby digital")),
          ("AAC", ("aac",)), ("FLAC", ("flac",)), ("PCM", ("pcm",)), ("Opus", ("opus",)))


def text_file(files):
    """(index, name) of the torrent's own text, a .nfo or a mediainfo .txt of at most TEXT_MAX
    bytes, the first in the list; None when it has none. A name that could reach outside the
    torrent's folder (absolute, or with a ".." part) is never one. files: [[name, size], ...]."""
    for i, (name, size) in enumerate(files or []):
        name = str(name)
        if name.startswith("/") or ".." in name.replace("\\", "/").split("/"):
            continue
        base = os.path.basename(name).lower()
        if (base.endswith(".nfo") or (base.endswith(".txt") and "mediainfo" in base)) and 0 < (size or 0) <= TEXT_MAX:
            return i, name
    return None


def _parse(text):
    """(top-level {key: value}, [(section, {key: value})]) with keys lower-cased."""
    top, sections, cur = {}, [], None
    for line in str(text or "").splitlines():
        s = line.strip()
        m = _SECTION.fullmatch(s)
        if m:
            cur = {}
            sections.append((m.group(1).lower(), cur))
            continue
        kv = _KV.match(line)
        if kv:
            key, value = kv.group(1).strip().lower(), kv.group(2).strip()
            (cur if cur is not None else top).setdefault(key, value)
        elif not s and cur:
            cur = None              # a blank line ends a section that has lines; one right after its title doesn't
    return top, sections


def _first(sections, kind):
    return next((d for k, d in sections if k == kind), None)


def _resolution(video_text, width):
    w = width
    if w is None:
        m = _WXH.search(video_text)
        w = int(m.group(1)) if m else None
    if w is not None:
        return "2160p" if w >= 3200 else "1080p" if w >= 1800 else "720p" if w >= 1200 else ""
    m = _RES.search(video_text)
    return (m.group(1) + "p") if m else ""


def _video(out, video_text, width):
    low = video_text.lower()
    res = _resolution(video_text, width)
    if res:
        out["resolution"] = res
    if "hdr10+" in low or "st 2094" in low:
        out["hdr"] = "HDR10+"
    elif "hdr10" in low or "st 2086" in low or "st 2084" in low or re.search(r"\bpq\b", low):
        out["hdr"] = "HDR10"
    elif "hlg" in low or re.search(r"\bhdr\b", low):
        out["hdr"] = "HDR"
    if "dolby vision" in low or "dvhe." in low or "dovi" in low or re.search(r"\bdv\b", low):
        out["dv"] = "true"
        m = _DV_PROFILE.search(video_text)
        if m:
            out["dv_profile"] = m.group(1) or m.group(2)


def _audio(out, audio_text, count):
    low = audio_text.lower()
    for name, words in _AUDIO:
        if any(w in low for w in words):
            out["audio"] = name
            break
    m = _N_CHANNELS.search(count or "")
    ch = _BY_COUNT.get(m.group(1)) if m else None
    if ch is None:
        m = _CHANNELS.search(audio_text)
        ch = f"{m.group(1)}.{m.group(2)}" if m else None
    if ch is None and count is None:
        m = _N_CHANNELS.search(audio_text)
        ch = _BY_COUNT.get(m.group(1)) if m else None
    if ch:
        out["channels"] = ch
    if "atmos" in low or re.search(r"\bjoc\b", low):
        out["atmos"] = "true"


def _code(word, names_only=False):
    """An ISO 639-1 code for a language word ("English"), or a code ("eng", "en"): None for MULTi or none."""
    low = str(word or "").lower()
    code = LANGUAGE_WORDS.get(low)
    if code is None and not names_only:
        code = LANGUAGE_CODES.get(low) or (low if low in _TWO_LETTER else None)
    return code if code != "multi" else None


def _languages(codes):
    """Automatic's form: the codes in track order, each once, joined by "," ("fr,en")."""
    return ",".join(dict.fromkeys(c for c in codes if c))


def read_text(text) -> dict:
    """{attr: value} for what the text states: resolution, hdr, dv and atmos ("true" only: the
    .nfo's flags), audio and channels (the first audio track's), fps (a plain number, as the
    .nfo's fps), scan (progressive, interlaced or mbaff), dv_profile (5, 7 or 8, as W1's matcher
    names them), language (every audio track's ISO 639-1 code, the default track's first, joined
    by ","), and the show's year, imdb and tvdb ids (A35). The names and forms are Automatic's.
    What the text doesn't say is left out: never read as "no" or as English."""
    top, sections = _parse(text)
    out = {}
    video, audio = _first(sections, "video"), _first(sections, "audio")
    if video is not None:
        width = video.get("width", "")
        digits = re.sub(r"\D", "", width.split("pixel")[0]) if width else ""
        _video(out, " / ".join(video.values()), int(digits) if digits else None)
        m = _FPS.match(video.get("frame rate", ""))
        if m:
            out["fps"] = m.group(1)
        scan = _SCAN.get(video.get("scan type", "").split(" ")[0].lower())
        if scan:
            out["scan"] = scan                  # MBAFF kept apart: A38 leaves its frame-rate class unknown
    else:
        lines = [v for k, v in top.items() if k.startswith("video") or "hdr" in k or k.startswith("resolution")]
        if lines:
            _video(out, " / ".join(lines), None)
        m = _FPS.match(top.get("frame rate", "") or top.get("fps", "")) or _FPS_WORD.search(" / ".join(lines))
        if m:
            out["fps"] = m.group(1)
    if audio is not None:
        _audio(out, " / ".join(v for k, v in audio.items() if k != "channel(s)"), audio.get("channel(s)"))
        tracks = [d for k, d in sections if k == "audio"]
        tracks.sort(key=lambda d: not d.get("default", "").lower().startswith("yes"))   # the default's first
        langs = [_code((re.match(r"\s*([A-Za-z]+)", d.get("language", "")) or [None, None])[1]) for d in tracks]
    else:
        tracks = [v for k, v in top.items() if k.startswith("audio")]
        if tracks:
            _audio(out, tracks[0], None)
        langs = [_code(w, names_only=True) for v in tracks for w in re.findall(r"[A-Za-z]+", v)]
    if _languages(langs):
        out["language"] = _languages(langs)
    _identity(out, str(text or ""), top, sections)
    return out


def _identity(out, text, top, sections):
    """Automatic's A35: the show's year (an explicit year line, or "(2016)" in a title line; never a
    date) and its IMDb / TVDB ids (their links, or lines labelled with them)."""
    keys = {**(_first(sections, "general") or {}), **top}
    m = _YEAR_ONLY.match(keys.get("year", "") or keys.get("release year", ""))
    for k in _TITLE_KEYS if m is None else ():
        m = _YEAR_IN.search(keys.get(k, ""))
        if m:
            break
    if m:
        out["year"] = m.group(1)
    labelled = lambda word: " / ".join(v for k, v in keys.items() if word in k)
    m = _IMDB_URL.search(text) or _IMDB.search(labelled("imdb"))
    if m:
        out["imdb"] = m.group(1).lower()
    m = _TVDB_URL.search(text) or _TVDB_ID.match(labelled("tvdb"))
    if m:
        out["tvdb"] = m.group(1)


def mediainfo_dumps(text) -> list:
    """The MediaInfo dumps in a text, each [{"name", "size", "attrs"}]: a dump starts at a "General"
    line and says which file it describes (its "Complete name", as a bare file name, and its "File
    size" as shown). A title, a description, a summary or sections naming no file are no dump."""
    chunks, cur, gap = [], None, False
    for line in str(text or "").splitlines():
        s = line.strip()
        if s.lower() == "general":
            cur, gap = [line], False
            chunks.append(cur)
        elif cur is not None:
            if gap and s and not _SECTION.fullmatch(s):
                cur = None              # the dump is over: what follows is the page's (or a copied .nfo's) own text
                continue
            gap = gap or not s
            if s and _SECTION.fullmatch(s):
                gap = False
            cur.append(line)
    out = []
    for chunk in chunks:
        body = "\n".join(chunk)
        general = _first(_parse(body)[1], "general") or {}
        name = re.split(r"[\\/]", general.get("complete name", "").strip())[-1]
        size = general.get("file size", "").strip()
        if name or size:
            out.append({"name": name, "size": size, "attrs": read_text(body)})
    return out


_EXACT = re.compile(r"\s*(\d{1,3}(?:[ ,]\d{3})+|\d+)\s*(?:B|bytes?)?\s*$", re.I)


def _exact_bytes(shown):
    """A size shown as a byte count ("46387994624", "46 387 994 624", "2 000 Bytes"), else None."""
    m = _EXACT.match(str(shown or ""))
    return int(re.sub(r"[ ,]", "", m.group(1))) if m else None


def _size_fits(shown, size):
    """Does a file of `size` bytes print as `shown` ("46 387 994 624", "43.2 GiB")?"""
    if not isinstance(size, int) or size <= 0:
        return False
    exact = _exact_bytes(shown)
    if exact is not None:
        return exact == size
    m = _SHOWN_SIZE.match(shown)
    if not m:
        return False
    value, decimals, unit = float(m.group(1)), len(m.group(2) or ""), m.group(3).lower()
    tol = 0.5 * 10 ** -decimals + 1e-9
    if unit in ("b", "byte", "bytes"):
        return abs(size - value) <= tol
    bases = [_BINARY[unit]] if unit in _BINARY else [1024 ** _EITHER[unit], 1000 ** _EITHER[unit]]
    return any(abs(size / b - value) <= tol for b in bases)


def _ties(dump, by_name, sizes):
    """The hub's A33: a dump naming one of the torrent's files counts only when its shown size fits
    that file (rounding to the shown precision is fine); a dump naming no file of the torrent counts
    only by a size in exact bytes. A rounded size alone ties nothing: an unrelated dump can round
    to the same number, and the gate ends in a permanent delete."""
    shown = dump.get("size") or ""
    name = (dump.get("name") or "").lower()
    if name in by_name:
        return bool(shown) and any(_size_fits(shown, s) for s in by_name[name])
    exact = _exact_bytes(shown)
    return exact is not None and exact in sizes


def matched_attrs(dumps, files) -> dict:
    """What the dumps tied to one of the torrent's own files agree on (_ties); where tied dumps
    differ, or one says nothing, the attribute is left out. No tied dump: {}."""
    by_name = {}
    for n, size in files or []:
        by_name.setdefault(os.path.basename(str(n)).lower(), []).append(size)
    sizes = {size for _, size in files or [] if isinstance(size, int)}
    hits = [d for d in dumps or [] if _ties(d, by_name, sizes)]
    if not hits:
        return {}
    first = hits[0].get("attrs") or {}
    return {a: v for a, v in first.items() if all((d.get("attrs") or {}).get(a) == v for d in hits[1:])}
