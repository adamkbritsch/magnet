"""W4 Task 21 step 4 (the hub's A39): what the start of a release's own video file says of it, read on the
NAS from the first bytes the seedbox copied. The NAS container has no ffprobe, so this reads Matroska and
the H.264 / HEVC parameter sets with the standard library alone.

Values are raw where W1 decides from them: the transfer (ffmpeg's color_trc names), the Dolby Vision
profile and compat ID. Its stream_hdr is the one HDR rule, so this sends no HDR verdict (the hub, A39).
Nothing is sent for what the header leaves open."""
import struct

from .nfotext import _BY_COUNT, _resolution
from .release import LANGUAGE_CODES

HEAD_BYTES = 4 * 1024 * 1024        # what the seedbox copies: the relay's fetch limit

_EBML, _DOCTYPE = 0x1A45DFA3, 0x4282
_SEGMENT, _INFO, _TRACKS, _CLUSTER = 0x18538067, 0x1549A966, 0x1654AE6B, 0x1F43B675
_SCALE, _DURATION = 0x2AD7B1, 0x4489
_ENTRY, _NUMBER, _TYPE, _CODEC, _PRIVATE, _FRAME_NS = 0xAE, 0xD7, 0x83, 0x86, 0x63A2, 0x23E383
_DEFAULT, _LANGUAGE, _BCP47 = 0x88, 0x22B59C, 0x22B59D
_VIDEO, _WIDTH, _INTERLACED, _COLOUR, _TRANSFER = 0xE0, 0xB0, 0x9A, 0x55B0, 0x55BA
_AUDIO, _CHANNELS = 0xE1, 0x9F
_MAPPING, _ADD_TYPE, _ADD_DATA = 0x41E4, 0x41E7, 0x41ED
_SIMPLE_BLOCK, _BLOCK_GROUP, _BLOCK = 0xA3, 0xA0, 0xA1
_CLUSTER_CHILDREN = {0xE7, 0xA7, 0xAB, 0x5854, _SIMPLE_BLOCK, _BLOCK_GROUP, 0xAF, 0xEC, 0xBF}
_DV_RECORDS = {int.from_bytes(k, "big") for k in (b"dvcC", b"dvvC", b"dvwC")}
_HEVC, _AVC = "V_MPEGH/ISO/HEVC", "V_MPEG4/ISO/AVC"

# ITU-T H.273 transfer characteristics, by ffmpeg's names (Plex's color_trc); 2 is "unspecified".
_TRANSFERS = {1: "bt709", 4: "bt470m", 5: "bt470bg", 6: "smpte170m", 7: "smpte240m", 8: "linear", 9: "log100",
              10: "log316", 11: "iec61966-2-4", 12: "bt1361e", 13: "iec61966-2-1", 14: "bt2020-10",
              15: "bt2020-12", 16: "smpte2084", 17: "smpte428", 18: "arib-std-b67"}
_SCAN_FLAG = {1: "interlaced", 2: "progressive"}          # Matroska FlagInterlaced; 0 is undetermined
# First match wins. DTS is left out: A_DTS is the same for DTS, DTS-HD and DTS-HD MA.
_AUDIO_CODECS = (("A_TRUEHD", "TrueHD"), ("A_EAC3", "DDP"), ("A_AC3", "AC3"), ("A_AAC", "AAC"),
                 ("A_FLAC", "FLAC"), ("A_OPUS", "Opus"), ("A_VORBIS", "VORBIS"), ("A_PCM", "PCM"),
                 ("A_MPEG/L3", "MP3"), ("A_MPEG/L2", "MP2"))
# ISO 639-2 (bibliographic and terminology codes, as Matroska's Language holds them) to ISO 639-1.
_ISO639_2 = dict(LANGUAGE_CODES, **{
    "fre": "fr", "fra": "fr", "zho": "zh", "hin": "hi", "tam": "ta", "tel": "te", "pol": "pl", "dut": "nl",
    "nld": "nl", "dan": "da", "nor": "no", "nob": "no", "nno": "no", "fin": "fi", "ara": "ar", "cze": "cs",
    "ces": "cs", "gre": "el", "ell": "el", "heb": "he", "tha": "th", "vie": "vi", "ind": "id", "may": "ms",
    "msa": "ms", "ukr": "uk", "rum": "ro", "ron": "ro", "bul": "bg", "hrv": "hr", "srp": "sr", "slo": "sk",
    "slk": "sk", "slv": "sl", "ice": "is", "isl": "is", "per": "fa", "fas": "fa", "cat": "ca", "baq": "eu",
    "eus": "eu", "glg": "gl", "est": "et", "lav": "lv", "lit": "lt", "tgl": "tl", "mal": "ml", "kan": "kn",
    "ben": "bn", "mar": "mr", "urd": "ur", "pan": "pa", "guj": "gu"})
_TWO_LETTER_ALIASES = {"nb": "no", "nn": "no"}
_NO_LANGUAGE = {"", "und", "mul", "zxx", "mis"}


class _Cut(Exception):
    """The data ends inside what is being read."""


def _vint(data, pos, marker):
    """An EBML variable-length integer at pos: (value, next pos). marker: an element ID, kept whole; else a
    size, None when it is the all-ones "unknown"."""
    if pos >= len(data):
        raise _Cut
    n = 9 - data[pos].bit_length()
    if n > (4 if marker else 8):
        raise ValueError("not an EBML integer")
    if pos + n > len(data):
        raise _Cut
    v = int.from_bytes(data[pos:pos + n], "big")
    if marker:
        return v, pos + n
    v &= (1 << (7 * n)) - 1
    return (None if v == (1 << (7 * n)) - 1 else v), pos + n


def _head(data, pos):
    """(id, payload start, payload end or None) of the element at pos."""
    eid, p = _vint(data, pos, True)
    size, p = _vint(data, p, False)
    return eid, p, None if size is None else p + size


def _within(data, start, end):
    """The children of a whole element: (id, start, end)."""
    pos = start
    while pos < end:
        eid, p, stop = _head(data, pos)
        if stop is None or stop > end:
            raise ValueError("a child runs past its parent")
        yield eid, p, stop
        pos = stop


def _uint(data, p, stop):
    return int.from_bytes(data[p:stop], "big")


def _text(data, p, stop):
    return bytes(data[p:stop]).split(b"\0")[0].decode("utf-8", "replace").strip()


def _float(data, p, stop):
    if stop - p == 4:
        return struct.unpack(">f", data[p:stop])[0]
    if stop - p == 8:
        return struct.unpack(">d", data[p:stop])[0]
    raise ValueError("a float is 4 or 8 bytes")


def _track(data, start, end):
    t = {"number": None, "type": None, "codec": "", "private": b"", "frame_ns": None, "default": True,
         "language": "eng", "bcp47": None, "width": None, "interlaced": 0, "transfer": None, "dv": None,
         "channels": None}
    for eid, p, stop in _within(data, start, end):
        if eid in (_NUMBER, _TYPE, _FRAME_NS):
            t[{_NUMBER: "number", _TYPE: "type", _FRAME_NS: "frame_ns"}[eid]] = _uint(data, p, stop)
        elif eid == _CODEC:
            t["codec"] = _text(data, p, stop)
        elif eid == _PRIVATE:
            t["private"] = bytes(data[p:stop])
        elif eid == _DEFAULT:
            t["default"] = bool(_uint(data, p, stop))
        elif eid in (_LANGUAGE, _BCP47):
            t["language" if eid == _LANGUAGE else "bcp47"] = _text(data, p, stop)
        elif eid == _VIDEO:
            for e, a, b in _within(data, p, stop):
                if e == _WIDTH:
                    t["width"] = _uint(data, a, b)
                elif e == _INTERLACED:
                    t["interlaced"] = _uint(data, a, b)
                elif e == _COLOUR:
                    t["transfer"] = next((_uint(data, x, y) for c, x, y in _within(data, a, b) if c == _TRANSFER),
                                         None)
        elif eid == _AUDIO:
            t["channels"] = next((_uint(data, a, b) for e, a, b in _within(data, p, stop) if e == _CHANNELS), None)
        elif eid == _MAPPING:
            kind, record = None, b""
            for e, a, b in _within(data, p, stop):
                if e == _ADD_TYPE:
                    kind = _uint(data, a, b)
                elif e == _ADD_DATA:
                    record = bytes(data[a:b])
            if kind in _DV_RECORDS and len(record) >= 5:
                t["dv"] = (record[2] >> 1, record[4] >> 4)       # dv_profile, dv_bl_signal_compatibility_id
    return t


def read_header(data) -> dict | None:
    """The start of a Matroska file: {"duration": seconds or None, "tracks": [...], "frame": None or
    {"rpu": True / False / None}}, "frame" being what the first video frame showed of Dolby Vision RPUs.
    None when it isn't Matroska or ends before its Tracks do."""
    try:
        return _read(bytes(data))
    except (_Cut, ValueError, IndexError, struct.error):
        return None


def _read(data):
    eid, p, stop = _head(data, 0)
    if eid != _EBML or stop is None or stop > len(data):
        return None
    if next((_text(data, a, b) for e, a, b in _within(data, p, stop) if e == _DOCTYPE), "") not in ("matroska", "webm"):
        return None
    eid, p, seg_end = _head(data, stop)
    if eid != _SEGMENT:
        return None
    seg_end = len(data) if seg_end is None else min(seg_end, len(data))
    scale, duration, tracks, frame = 1000000, None, None, None
    pos = p
    while pos < seg_end:
        try:
            eid, p, stop = _head(data, pos)
        except _Cut:
            break
        if eid == _CLUSTER:
            video = next((t for t in tracks or () if t["type"] == 1), None)
            if video is not None:
                frame = _first_frame(data, p, stop, video)
            break
        if stop is None:
            raise ValueError("only a Segment or a Cluster has an unknown size")
        if stop > len(data):
            break                       # cut inside: what came before stands
        if eid == _INFO:
            for e, a, b in _within(data, p, stop):
                if e == _SCALE:
                    scale = _uint(data, a, b) or scale
                elif e == _DURATION:
                    duration = _float(data, a, b)
        elif eid == _TRACKS:
            tracks = [_track(data, a, b) for e, a, b in _within(data, p, stop) if e == _ENTRY]
        pos = stop
    if tracks is None:
        return None
    for t in tracks:
        t["codec_facts"] = _codec_facts(t) if t["type"] == 1 else {}
    seconds = duration * scale / 1e9 if duration and duration > 0 else None
    return {"duration": seconds, "tracks": tracks, "frame": frame}


def _first_frame(data, start, stop, video):
    """What the first block of the video track in this Cluster shows: {"rpu": bool}, {"rpu": None} when it
    can't be read (laced, or not HEVC's length-prefixed NAL units), None when it isn't all there."""
    end = len(data) if stop is None else min(stop, len(data))
    pos = start
    try:
        while pos < end:
            eid, p, b = _head(data, pos)
            if b is None or b > len(data):
                return None
            if eid == _SIMPLE_BLOCK:
                got = _block(data, p, b, video)
            elif eid == _BLOCK_GROUP:
                got = next((_block(data, x, y, video) for e, x, y in _within(data, p, b) if e == _BLOCK), None)
            elif eid not in _CLUSTER_CHILDREN:
                return None             # a Cluster of unknown size ended with no video frame in it
            else:
                got = None
            if got is not None:
                return got
            pos = b
    except (_Cut, ValueError, IndexError):
        return None
    return None


def _block(data, start, stop, video):
    number, p = _vint(data, start, False)
    if number != video["number"]:
        return None
    flags, p = data[p + 2], p + 3
    if flags & 0x06:
        return {"rpu": None}           # laced frames: no video muxer does this
    return {"rpu": _rpu(data[p:stop], video)}


def _rpu(frame, video):
    """Does an HEVC frame carry Dolby Vision NAL units (62 the RPU, 63 the enhancement layer)?"""
    if not video["codec"].startswith(_HEVC):
        return None
    private = video["private"]
    size = (private[21] & 3) + 1 if len(private) >= 23 else 4
    i = 0
    while i < len(frame):
        if i + size > len(frame):
            return None
        n = int.from_bytes(frame[i:i + size], "big")
        i += size
        if n < 2 or i + n > len(frame):
            return None
        if (frame[i] >> 1) & 0x3F in (62, 63):
            return True
        i += n
    return False


class _Bits:
    def __init__(self, nal):
        self.b, self.i = nal.replace(b"\x00\x00\x03", b"\x00\x00"), 0     # the RBSP: emulation bytes out

    def u(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | ((self.b[self.i >> 3] >> (7 - (self.i & 7))) & 1)
            self.i += 1
        return v

    def ue(self):
        zeros = 0
        while not self.u(1):
            zeros += 1
            if zeros > 31:
                raise ValueError("not Exp-Golomb")
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self):
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


def _codec_facts(track):
    """{"scan", "transfer", "field_seq"} as far as the codec's own configuration says them: HEVC's hvcC
    (its source flags, and its SPS's VUI) or H.264's avcC (its SPS). A broken one keeps what came first."""
    out, private = {}, track["private"]
    try:
        if track["codec"].startswith(_HEVC) and len(private) >= 23:
            progressive, interlaced = private[6] >> 7, (private[6] >> 6) & 1
            if progressive != interlaced:
                out["scan"] = "progressive" if progressive else "interlaced"
            sps = _hevc_unit(private, 33)
            if sps is not None:
                _hevc_sps(_Bits(sps[2:]), out)
        elif track["codec"].startswith(_AVC) and len(private) >= 8 and private[5] & 0x1F:
            _avc_sps(_Bits(_units(private, 6, 1)[0][0][1:]), out)
    except (ValueError, IndexError):
        pass
    return out


def _units(blob, i, n):
    """n NAL units from blob[i:], each after its 2-byte length: (units, next i)."""
    units = []
    for _ in range(n):
        size = int.from_bytes(blob[i:i + 2], "big")
        units.append(blob[i + 2:i + 2 + size])
        i += 2 + size
        if len(units[-1]) < size or size < 2:
            raise ValueError("a cut or empty NAL unit")
    return units, i


def _hevc_unit(private, kind):
    """The first NAL unit of a kind in an hvcC record's arrays."""
    i = 23
    for _ in range(private[22]):
        nal_type, n = private[i] & 0x3F, int.from_bytes(private[i + 1:i + 3], "big")
        units, i = _units(private, i + 3, n)
        if nal_type == kind:
            return units[0] if units else None
    return None


def _hevc_sps(r, out):
    r.u(4)
    sub = r.u(3)
    r.u(1)
    r.u(96)                                 # the general profile, tier and level
    present = [(r.u(1), r.u(1)) for _ in range(sub)]
    if sub:
        r.u(2 * (8 - sub))
    for profile, level in present:
        r.u(88 if profile else 0)
        r.u(8 if level else 0)
    r.ue()
    if r.ue() == 3:
        r.u(1)
    r.ue(), r.ue()
    if r.u(1):                              # conformance window
        r.ue(), r.ue(), r.ue(), r.ue()
    r.ue(), r.ue()
    poc_bits = r.ue() + 4
    for _ in range(0 if r.u(1) else sub, sub + 1):
        r.ue(), r.ue(), r.ue()
    for _ in range(6):
        r.ue()
    if r.u(1) and r.u(1):                   # scaling lists enabled, and sent here
        for size_id in range(4):
            for _ in range(0, 6, 3 if size_id == 3 else 1):
                if not r.u(1):
                    r.ue()
                    continue
                if size_id > 1:
                    r.se()
                for _ in range(min(64, 1 << (4 + (size_id << 1)))):
                    r.se()
    r.u(1), r.u(1)                          # amp, sample adaptive offset
    if r.u(1):                              # pcm
        r.u(8), r.ue(), r.ue(), r.u(1)
    sets = r.ue()
    if sets > 64:
        raise ValueError("too many reference picture sets")
    counts = []
    for i in range(sets):
        if i and r.u(1):                    # predicted from the set before it
            r.u(1), r.ue()
            n = 0
            for _ in range(counts[-1] + 1):
                if r.u(1) or r.u(1):        # used by the current picture, else use_delta_flag
                    n += 1
            counts.append(n)
        else:
            n = r.ue() + r.ue()
            if n > 32:
                raise ValueError("too many pictures in a set")
            for _ in range(n):
                r.ue(), r.u(1)
            counts.append(n)
    if r.u(1):                              # long-term reference pictures
        for _ in range(r.ue()):
            r.u(poc_bits), r.u(1)
    r.u(1), r.u(1)
    if r.u(1):
        _vui(r, out, hevc=True)


def _avc_sps(r, out):
    profile = r.u(8)
    r.u(16)
    r.ue()
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma = r.ue()
        if chroma == 3:
            r.u(1)
        r.ue(), r.ue(), r.u(1)
        if r.u(1):                          # scaling matrices
            for i in range(12 if chroma == 3 else 8):
                if r.u(1):
                    last = nxt = 8
                    for _ in range(16 if i < 6 else 64):
                        if nxt:
                            nxt = (last + r.se() + 256) % 256
                        last = nxt or last
    r.ue()
    poc = r.ue()
    if poc == 0:
        r.ue()
    elif poc == 1:
        r.u(1), r.se(), r.se()
        cycle = r.ue()
        if cycle > 255:
            raise ValueError("too long a picture order cycle")
        for _ in range(cycle):
            r.se()
    r.ue(), r.u(1), r.ue(), r.ue()
    if r.u(1):                              # frame_mbs_only: every picture a frame
        out.setdefault("scan", "progressive")
    elif r.u(1):                            # MBAFF; without it (PAFF or frames) each picture says
        out.setdefault("scan", "mbaff")
    r.u(1)
    if r.u(1):                              # cropping
        r.ue(), r.ue(), r.ue(), r.ue()
    if r.u(1):
        _vui(r, out, hevc=False)


def _vui(r, out, hevc):
    if r.u(1) and r.u(8) == 255:            # aspect ratio: 255 is an explicit one
        r.u(32)
    if r.u(1):                              # overscan
        r.u(1)
    if r.u(1):                              # video signal type
        r.u(4)
        if r.u(1):
            r.u(8)
            out["transfer"] = r.u(8)
            r.u(8)
    if hevc:
        if r.u(1):                          # chroma sample locations
            r.ue(), r.ue()
        r.u(1)
        if r.u(1):                          # field_seq: pictures are fields
            out["field_seq"] = True


def _language(track):
    """Its ISO 639-1 code (a 639-2 one where there is none); None for "und" and the like. LanguageBCP47
    overrides Language, whose default in Matroska is English."""
    tag = (track["bcp47"] or track["language"] or "").strip().lower().split("-")[0]
    if tag in _NO_LANGUAGE or not tag.isalpha():
        return None
    if len(tag) == 2:
        return _TWO_LETTER_ALIASES.get(tag, tag)
    return _ISO639_2.get(tag, tag) if len(tag) == 3 else None


def evidence(header) -> dict:
    """The attributes a read header evidences, in the forms W1 takes (source "stream-header"): fps, scan,
    resolution, transfer, dv_profile (and dv_compat), audio, channels, language, duration (whole seconds of
    this file). dv_profile is "none" once the header has no Dolby Vision record and, for HEVC, the first
    frame carries no RPU; DV in the stream with no record says no profile, and its transfer is left out,
    since Profile 5's base is no HDR10 whatever the VUI says."""
    if not header:
        return {}
    out = {}
    video = next((t for t in header["tracks"] if t["type"] == 1), None)
    if video is not None:
        facts = video["codec_facts"]
        if video["frame_ns"]:
            out["fps"] = f"{1e9 / video['frame_ns']:.3f}"
        resolution = _resolution("", video["width"]) if video["width"] else ""
        if resolution:
            out["resolution"] = resolution
        scan = _SCAN_FLAG.get(video["interlaced"]) or ("interlaced" if facts.get("field_seq") else facts.get("scan"))
        if scan:
            out["scan"] = scan
        transfer = _TRANSFERS.get(video["transfer"]) or _TRANSFERS.get(facts.get("transfer"))
        rpu = (header["frame"] or {}).get("rpu")
        if video["dv"] is not None:
            out["dv_profile"], out["dv_compat"] = str(video["dv"][0]), str(video["dv"][1])
        elif rpu:
            transfer = None
        elif rpu is False or not video["codec"].startswith(_HEVC):
            out["dv_profile"] = "none"
        if transfer:
            out["transfer"] = transfer
    audio = sorted((t for t in header["tracks"] if t["type"] == 2), key=lambda t: not t["default"])
    if audio:
        main = audio[0]
        name = next((n for prefix, n in _AUDIO_CODECS if main["codec"].startswith(prefix)), None)
        if name:
            out["audio"] = name
        channels = _BY_COUNT.get(str(main["channels"]))
        if channels:
            out["channels"] = channels
        codes = [c for c in (_language(t) for t in audio) if c]
        if codes:
            out["language"] = ",".join(dict.fromkeys(codes))
    if round(header["duration"] or 0) > 0:
        out["duration"] = str(round(header["duration"]))
    return out
