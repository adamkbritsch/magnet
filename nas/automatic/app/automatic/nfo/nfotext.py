"""W4 Task 21: what a release's own text (its .nfo, or a mediainfo .txt) says about the floor
attributes, in .nfo quality terms (doc.Quality's values), for W1's evidence rows.

Only what the text says is kept: a word it lacks is never read as "no" (no Atmos word is not
"atmos false", no HDR line is not SDR). The audio is the first track's: a commentary or a dub
further down says nothing about the main one. Two layouts are read: a MediaInfo dump (sections
"Video", "Audio #1", ... of "key : value" lines) and a group's summary lines ("VIDEO....: ...")."""
import os
import re

TEXT_MAX = 1024 * 1024          # a .nfo or mediainfo .txt over this is not the small text file it should be
_SECTION = re.compile(r"(general|video|audio|text|menu|chapters?)(?:\s*#\s*(\d+))?", re.I)
_KV = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 ()/#+_-]*?)\s*(?:\.{2,}\s*:?|:)\s*(.*\S)\s*$")
_WXH = re.compile(r"\b(\d{3,4})\s*[x×]\s*(\d{3,4})\b")
_RES = re.compile(r"\b(2160|1080|720)p\b", re.I)
_CHANNELS = re.compile(r"(?<![\d.])([7521])\.([10])(?![\d.])")
_N_CHANNELS = re.compile(r"\b(\d)\s*channels?\b", re.I)
_BY_COUNT = {"8": "7.1", "6": "5.1", "2": "2.0", "1": "1.0"}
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
    if "dolby vision" in low or "dvhe." in low or "dovi" in low:
        out["dv"] = "true"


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


def read_text(text) -> dict:
    """{attr: value} for what the text states: resolution, hdr, dv and atmos ("true" only: the
    .nfo's flags), audio, channels."""
    top, sections = _parse(text)
    out = {}
    video, audio = _first(sections, "video"), _first(sections, "audio")
    if video is not None:
        width = video.get("width", "")
        digits = re.sub(r"\D", "", width.split("pixel")[0]) if width else ""
        _video(out, " / ".join(video.values()), int(digits) if digits else None)
    else:
        lines = [v for k, v in top.items() if k.startswith("video") or "hdr" in k or k.startswith("resolution")]
        if lines:
            _video(out, " / ".join(lines), None)
    if audio is not None:
        _audio(out, " / ".join(v for k, v in audio.items() if k != "channel(s)"), audio.get("channel(s)"))
    else:
        line = next((v for k, v in top.items() if k.startswith("audio")), None)
        if line:
            _audio(out, line, None)
    return out
