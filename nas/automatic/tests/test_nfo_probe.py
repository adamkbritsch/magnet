"""W4 Task 21 step 4 (the hub's A39): what the start of a release's own video file says, read from its
Matroska header. The real fixtures are the headers (up to the first Cluster) of tiny test-pattern files
made with ffmpeg and mkvmerge; the rest are built here, for what those tools can't make."""
import os
import struct
import unittest

from automatic.nfo.probe import evidence, read_header

DATA = os.path.join(os.path.dirname(__file__), "data", "probe")


def fixture(name):
    with open(os.path.join(DATA, name), "rb") as f:
        return f.read()


def el(id_hex, payload):
    """One EBML element, its size written in 8 bytes."""
    return bytes.fromhex(id_hex) + b"\x01" + len(payload).to_bytes(7, "big") + payload


def uint(id_hex, v):
    return el(id_hex, v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big"))


def text(id_hex, s):
    return el(id_hex, s.encode())


def dovi(profile, compat, level=6, rpu=1, enh=0, base=1):
    """A Dolby Vision configuration record (dvcC / dvvC)."""
    bits = (profile << 9) | (level << 3) | (rpu << 2) | (enh << 1) | base
    return bytes([1, 0]) + bits.to_bytes(2, "big") + bytes([compat << 4]) + bytes(19)


def video(width=3840, duration_ns=41708333, interlaced=None, dv=None, kind="dvcC", transfer=None):
    v = uint("B0", width) + uint("BA", width * 9 // 16)
    if interlaced is not None:
        v += uint("9A", interlaced)
    if transfer is not None:
        v += el("55B0", uint("55BA", transfer))
    body = uint("D7", 1) + uint("83", 1) + text("86", "V_MPEGH/ISO/HEVC") + uint("23E383", duration_ns) + el("E0", v)
    if dv is not None:
        body += el("41E4", uint("41E7", int.from_bytes(kind.encode(), "big")) + el("41ED", dovi(*dv)))
    return el("AE", body)


def audio(n, codec, channels, language=None, bcp47=None, default=None):
    body = uint("D7", n) + uint("83", 2) + text("86", codec) + el("E1", uint("9F", channels))
    if language is not None:
        body += text("22B59C", language)
    if bcp47 is not None:
        body += text("22B59D", bcp47)
    if default is not None:
        body += uint("88", default)
    return el("AE", body)


def nal(kind, body=b"\x00" * 8):
    """One HEVC NAL unit as Matroska stores it: a 4-byte length, then its 2-byte header."""
    data = bytes([kind << 1, 1]) + body
    return len(data).to_bytes(4, "big") + data


def matroska(*tracks, duration_ms=2335000.0, frame=(1,)):
    """A file's header and, unless frame is None, its first video frame: NAL types (1 a slice, 62 a
    Dolby Vision RPU) in a SimpleBlock of track 1."""
    info = el("1549A966", uint("2AD7B1", 1000000) + el("4489", struct.pack(">d", duration_ms)))
    cluster = uint("E7", 0)
    if frame is not None:
        cluster += el("A3", b"\x81\x00\x00\x80" + b"".join(nal(k) for k in frame))
    segment = info + el("1654AE6B", b"".join(tracks)) + el("1F43B675", cluster)
    return el("1A45DFA3", text("4282", "matroska")) + bytes.fromhex("18538067") + b"\x01" + b"\xff" * 7 + segment


def attrs(data):
    return evidence(read_header(data))


class RealHeaderTest(unittest.TestCase):
    def test_an_ffmpeg_file_gives_rate_scan_audio_languages_and_pq_from_the_hevc_sps(self):
        got = attrs(fixture("ffmpeg-pq-sps.mkv"))        # no Colour element: the SPS's VUI says PQ
        self.assertEqual({a: got.get(a) for a in ("fps", "scan", "transfer", "audio", "channels", "language",
                                                  "dv_profile")},
                         {"fps": "23.976", "scan": "progressive", "transfer": "smpte2084", "audio": "DDP",
                          "channels": "5.1", "language": "en,es", "dv_profile": "none"})

    def test_hlg_from_the_sps_and_an_und_language_says_nothing_of_it(self):
        got = attrs(fixture("ffmpeg-hlg-sps.mkv"))
        self.assertEqual((got["fps"], got["transfer"], got["audio"], got["channels"]),
                         ("24.000", "arib-std-b67", "AAC", "2.0"))
        self.assertNotIn("language", got)
        self.assertNotIn("duration", got)                # 0.2 s: no whole second to say

    def test_mkvmerge_gives_bcp47_languages_and_scan_from_the_hevc_profile(self):
        got = attrs(fixture("mkvmerge-pq-sps.mkv"))      # no FlagInterlaced, no legacy Language for English
        self.assertEqual({a: got.get(a) for a in ("fps", "scan", "transfer", "language")},
                         {"fps": "23.976", "scan": "progressive", "transfer": "smpte2084", "language": "en,es"})

    def test_h264_scan_and_transfer_come_from_its_sps(self):
        mbaff, paff, pq = (attrs(fixture(f"mkvmerge-avc-{n}.mkv")) for n in ("mbaff", "paff", "pq"))
        self.assertEqual((mbaff["scan"], mbaff["fps"], mbaff["dv_profile"]), ("mbaff", "29.970", "none"))
        self.assertNotIn("transfer", mbaff)              # x264 wrote no colour description
        self.assertNotIn("scan", paff)                   # field-capable: only each picture says field or frame
        self.assertEqual((pq["scan"], pq["transfer"]), ("progressive", "smpte2084"))

    def test_a_colour_element_wins_over_the_sps(self):
        self.assertEqual(attrs(fixture("mkvmerge-colour-pq.mkv"))["transfer"], "smpte2084")   # its SPS says HLG


class BuiltHeaderTest(unittest.TestCase):
    def test_dolby_vision_profile_and_compat_id_are_reported_raw(self):
        for dv, kind, want in (((8, 1), "dvcC", ("8", "1")), ((7, 6), "dvcC", ("7", "6")),
                               ((5, 0), "dvcC", ("5", "0")), ((8, 0), "dvvC", ("8", "0"))):
            with self.subTest(dv=dv):
                got = attrs(matroska(video(dv=dv, kind=kind)))
                self.assertEqual((got["dv_profile"], got["dv_compat"]), want)
                self.assertNotIn("hdr", got)             # W1's stream_hdr decides, from the raw values

    def test_dolby_vision_in_the_stream_without_a_record_sends_no_profile_and_no_transfer(self):
        # an old mux: the frames carry RPUs but no record says the profile, which could be 5 (no HDR10 base)
        got = attrs(matroska(video(transfer=16), frame=(1, 62)))
        self.assertNotIn("dv_profile", got)
        self.assertNotIn("transfer", got)
        self.assertEqual(got["fps"], "23.976")

    def test_no_dv_is_said_only_once_the_first_frame_shows_no_rpu(self):
        self.assertEqual(attrs(matroska(video()))["dv_profile"], "none")
        self.assertNotIn("dv_profile", attrs(matroska(video(), frame=None)))

    def test_no_transfer_anywhere_says_nothing_of_it(self):
        self.assertNotIn("transfer", attrs(matroska(video())))
        self.assertEqual(attrs(matroska(video(transfer=2)))["dv_profile"], "none")      # 2: unspecified
        self.assertNotIn("transfer", attrs(matroska(video(transfer=2))))

    def test_resolution_runtime_and_frame_rate_come_from_the_header(self):
        got = attrs(matroska(video(width=3840, duration_ns=41666667)))
        self.assertEqual((got["resolution"], got["duration"], got["fps"]), ("2160p", "2335", "24.000"))

    def test_the_default_audio_track_leads_and_a_missing_language_is_matroskas_english(self):
        got = attrs(matroska(video(), audio(2, "A_AC3", 2, language="fre", default=0), audio(3, "A_TRUEHD", 8)))
        self.assertEqual((got["audio"], got["channels"], got["language"]), ("TrueHD", "7.1", "en,fr"))

    def test_dts_names_no_audio_since_its_codec_id_hides_the_profile(self):
        got = attrs(matroska(video(), audio(2, "A_DTS", 6, language="eng")))
        self.assertEqual((got.get("audio"), got["channels"], got["language"]), (None, "5.1", "en"))

    def test_the_interlaced_flag_is_read(self):
        self.assertEqual(attrs(matroska(video(interlaced=1)))["scan"], "interlaced")
        self.assertEqual(attrs(matroska(video(interlaced=2)))["scan"], "progressive")
        self.assertNotIn("scan", attrs(matroska(video(interlaced=0))))

    def test_a_header_cut_off_inside_its_tracks_says_nothing(self):
        whole = matroska(video(dv=(8, 1)), audio(2, "A_EAC3", 6, language="eng"))
        cut = whole[:whole.index(bytes.fromhex("41E4")) + 4]
        self.assertEqual(attrs(cut), {})

    def test_what_isnt_matroska_or_is_broken_says_nothing_and_never_raises(self):
        for data in (b"", b"\x00\x00\x00\x18ftypmp42" + bytes(64), b"\x1a\x45\xdf\xa3\xff", bytes(4096),
                     matroska(video())[:-40] + b"\xff" * 40, os.urandom(2048)):
            with self.subTest(data=data[:12]):
                self.assertIsInstance(attrs(data), dict)
        self.assertEqual(attrs(b"\x00\x00\x00\x18ftypmp42" + bytes(64)), {})


if __name__ == "__main__":
    unittest.main()
