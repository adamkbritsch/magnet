"""What Plex knows about one file: its item, ids and streams.

Plex calls use the client's own timeout (the nfo thread builds its client with timeout=10).
Errors from Plex propagate: the writer treats them like "not ready yet" and tries again later. Work that can
wait goes through PatientPlex instead."""
import http.client
import time
import urllib.error
from dataclasses import dataclass

from ..plex_items import NONE, UNKNOWN

PAGE = 50
MAX_PAGES = 4
INDEX_PAGE = 500              # the full walk's page size
INDEX_TTL_S = 3600            # how long a section's full index is reused
LIST_TYPE = {"movie": 1, "show": 4}
RETRY_WAITS_S = (5, 15, 45)   # PatientPlex: before each new try of a failed call
CALLS_PER_S = 4               # and its pace


class PlexDown(OSError):
    """Plex did not answer, tried again and again."""


class PatientPlex:
    """The Plex client for long work nobody waits for: slow, and patient with a Plex that is restarting."""

    def __init__(self, plex, sleep=time.sleep, clock=time.monotonic):
        self.plex, self.sleep, self.clock = plex, sleep, clock
        self._next = float("-inf")

    def _call(self, fn, *args, gone=None, refused=True):
        """gone: the answer for what Plex does not have. refused: Plex's no is an answer too, raised as it came."""
        for wait in (*RETRY_WAITS_S, None):
            early = self._next - self.clock()
            if early > 0:
                self.sleep(early)
            self._next = self.clock() + 1 / CALLS_PER_S
            try:
                return fn(*args)
            except (OSError, ValueError, http.client.HTTPException) as e:
                code = e.code if isinstance(e, urllib.error.HTTPError) else None
                if code == 404:
                    return gone
                if refused and code in range(400, 500) and code not in (408, 429):
                    raise
                if wait is None:
                    raise PlexDown(f"Plex is not answering: {e}") from e
                self.sleep(wait)

    def get(self, path):
        return self._call(self.plex.get, path, gone={}, refused=False)

    def put(self, path):
        self._call(self.plex.put, path)

    def fetch(self, path):
        return self._call(self.plex.fetch, path)

    def post(self, path, data):
        self._call(self.plex.post, path, data)

    def refresh(self, section, path):
        self._call(self.plex.refresh, section, path, refused=False)


@dataclass(frozen=True)
class PlexFilm:
    rating_key: str
    guid: str
    title: str
    year: int | None
    edition: str
    matched: bool                 # Plex knows which film it is


def base_guid(guid):
    """A film's guid without its edition: every edition of a film has the same one."""
    return guid.split("/edition/", 1)[0]


def _text(v):
    """A Plex value as text: 23.976 stays "23.976", None is ""."""
    return "" if v is None else str(v)


@dataclass(frozen=True)
class PlexStreams:
    rating_key: str
    title: str
    year: int | None
    edition: str
    guids: tuple
    width: int | None
    video_resolution: str
    video_codec: str
    video_profile: str
    bitrate: int | None
    audio_codec: str
    audio_channels: int | None
    dovi: bool
    display_title: str            # the video stream's
    color_trc: str
    ready: bool                   # the Part carries streams: Plex has analysed the file
    extended_display_title: str = ""   # the video stream's; today's HDR10+ detection reads it too
    frame_rate: str = ""               # the video stream's frameRate as Plex gives it, "" while unknown
    scan_type: str = ""                # the video stream's scanType: progressive | interlaced | ""
    dovi_profile: int | None = None    # the video stream's DOVIProfile (5, 7, 8), None while unknown
    dovi_compat: int | None = None     # its DOVIBLCompatID (0 none, 1 HDR10, 2 SDR, 4 HLG, 6 Blu-ray), None while unknown
    audio_language: str = ""           # the default audio stream's language (ISO 639-1 where known), "" unknown
    folders: tuple = ()                # where Plex keeps the item (relay paths where they map): a film's
                                       # part folders, an episode's show locations; two or more = a split item
    show_title: str = ""               # an episode's show, as Plex matched it: its title, year and ids
    show_year: int | None = None
    show_guids: tuple = ()
    audio_languages: tuple = ()        # every audio track's language, once each: "en", "en:commentary", "und"
    subtitles: tuple = ()              # every subtitle track's: "en", "en:forced", "en:external"; ("none",) when it has none
    runtime: int | None = None         # the file's length in whole seconds, None while unknown
    hdr10plus: bool = False            # the video stream's HDR10PlusPresent; Plex's titles rarely say it
    audio_atmos: bool = False          # Plex says that the track of audio_codec and audio_channels has Dolby Atmos; False: it doesn't say


_ISO2 = {"eng": "en", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de", "ita": "it", "spa": "es", "por": "pt",
         "rus": "ru", "jpn": "ja", "kor": "ko", "zho": "zh", "chi": "zh", "hin": "hi", "pol": "pl", "nld": "nl",
         "dut": "nl", "swe": "sv", "dan": "da", "nor": "no", "fin": "fi", "tur": "tr", "ara": "ar", "ces": "cs",
         "cze": "cs", "hun": "hu", "tam": "ta", "tel": "te"}


def _whole(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _seconds(*lengths):
    """The first length that says one (Plex gives milliseconds), in whole seconds."""
    return next((round(ms / 1000) for ms in map(_whole, lengths) if ms and ms >= 1000), None)


def _language(stream):
    """A stream's language, two letters where known, "" when it says none."""
    tag = str(stream.get("languageTag") or "").split("-")[0].lower()
    code = str(stream.get("languageCode") or "").lower()
    return tag or _ISO2.get(code, code)


def _audio_language(streams):
    """The selected audio stream's language, else the first audio stream's."""
    audio = [s for s in streams if s.get("streamType") == 2]
    return _language(next((s for s in audio if s.get("selected")), audio[0] if audio else {}))


def _audio_atmos(media, streams):
    """Whether the track the file's codec and channels are of has Dolby Atmos. A track's title is its maker's own words."""
    return any(s.get("streamType") == 2 and (s.get("codec"), s.get("channels")) == (media.get("audioCodec"), media.get("audioChannels"))
               and "atmos" in f"{s.get('profile')} {s.get('displayTitle')}".lower() for s in streams)


def _languages(streams, kind):
    """Every language of the audio (2) or subtitle (3) streams, once each, in track order. A commentary and a
    forced track are marked, for neither stands in for the full one; so is a subtitle that is a file beside the
    video (external), for no release of the video brings it back."""
    out = []
    for s in streams:
        if s.get("streamType") != kind:
            continue
        title = str(s.get("title") or "").lower()
        marks = [m for m, yes in (("commentary", "commentary" in title),
                                  ("forced", kind == 3 and (s.get("forced") or "forced" in title)),
                                  ("external", kind == 3 and s.get("key"))) if yes]
        out.append(":".join([_language(s) or "und", *marks]))
    return tuple(dict.fromkeys(out)) or ("none",)


def _parts(meta):
    for m in meta.get("Media") or []:
        if m.get("proxyType"):        # an optimized version is a Media of its own
            continue
        for p in m.get("Part") or []:
            yield m, p


def _film(meta):
    guid = meta.get("guid") or ""
    return PlexFilm(str(meta.get("ratingKey")), guid, meta.get("title") or "", meta.get("year"),
                    meta.get("editionTitle") or "", bool(guid) and not guid.startswith(UNKNOWN))


class PlexLibrary:
    def __init__(self, plex, paths, clock=time.time):
        self.plex = plex
        self.paths = paths
        self.clock = clock
        self._sections = (float("-inf"), [])
        self._index = {}              # (section, kind) -> (built at, {Plex part file: ratingKey})
        self._episodes = {}           # section -> {Plex part file: ((season, number, title, aired), ...)}, with its index
        self._films = {}              # section -> {Plex part file: PlexFilm}, from the same walk
        self._shows = {}              # show ratingKey -> (read at, its metadata)

    def _all_sections(self):
        """[(key, type, [its folders], agent)], cached an hour."""
        when, sections = self._sections
        if self.clock() - when > 3600 or not sections:
            data = self.plex.get("/library/sections") or {}
            sections = [(d.get("key"), d.get("type"), [loc.get("path", "").rstrip("/") for loc in d.get("Location") or []],
                         d.get("agent"))
                        for d in data.get("Directory") or []]
            self._sections = (self.clock(), sections)
        return sections

    def section_for(self, plex_path):
        """The section whose folders hold this Plex path."""
        if not plex_path:
            return None
        return next((k for k, _, locs, _ in self._all_sections()
                     if any(p and (plex_path == p or plex_path.startswith(p + "/")) for p in locs)), None)

    def movie_locations(self):
        """The folders of every Movies library, as relay paths; one the relay does not serve is left out, and so is a
        library of other videos, which Plex calls a movie library too."""
        found = [self.paths.from_plex(p) for _, kind, locs, agent in self._all_sections()
                 if kind == "movie" and agent not in NONE for p in locs if p]
        return [f for f in found if f]

    def refresh(self, relay_path):
        """Ask Plex to scan only this path."""
        plex_path = self.paths.to_plex(relay_path)
        section = self.section_for(plex_path)
        if section:
            self.plex.refresh(section, plex_path)

    def find(self, relay_file, kind):
        """The Plex item and streams for this file, or None when Plex does not list it. The full index, when a
        fresh one has it; else the newest MAX_PAGES pages of its section (new arrivals), then the section's full
        index (a backfill of old files)."""
        plex_path = self.paths.to_plex(relay_file)
        rating_key = self._indexed(plex_path, kind)
        if rating_key:
            try:
                found = self._streams(rating_key, plex_path)
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                found = None
            if found:
                return found                        # else it is another item since: looked for below
        section = self.section_for(plex_path)
        if not section:
            return None
        for page in range(MAX_PAGES):
            data = self.plex.get(f"/library/sections/{section}/all?type={LIST_TYPE[kind]}&sort=addedAt:desc"
                                 f"&X-Plex-Container-Start={page * PAGE}&X-Plex-Container-Size={PAGE}") or {}
            items = data.get("Metadata") or []
            for meta in items:
                if any(p.get("file") == plex_path for _, p in _parts(meta)):
                    return self._streams(meta.get("ratingKey"), plex_path)
            if len(items) < PAGE:
                return None
        rating_key = self._full_index(section, kind).get(plex_path)
        return self._streams(rating_key, plex_path) if rating_key else None

    def _indexed(self, plex_path, kind):
        """The file's item in a full index read within the hour, without asking Plex."""
        return next((index[plex_path] for (_, k), (when, index) in list(self._index.items())
                     if k == kind and self.clock() - when <= INDEX_TTL_S and plex_path in index), None)

    def at_hand(self, relay_file, kind):
        """True when find() costs Plex one request, not up to five. Asks Plex nothing."""
        return bool(self._indexed(self.paths.to_plex(relay_file), kind))

    def known_absent(self, relay_file, kind):
        """True when the section's full index (at most an hour old) has no Part for this file:
        Plex does not list it at all, as against not having scanned it yet."""
        plex_path = self.paths.to_plex(relay_file)
        section = self.section_for(plex_path)
        return bool(section) and plex_path not in self._full_index(section, kind)

    def listed(self, relay_file, kind):
        """True when the section's full index (at most an hour old) has a Part for this file. A file
        outside every section is neither listed nor known absent."""
        plex_path = self.paths.to_plex(relay_file)
        section = self.section_for(plex_path)
        return bool(section) and plex_path in self._full_index(section, kind)

    def episodes(self, relay_folder):
        """What Plex calls each episode file under this show's folder: {relay file: ((season, number, title, aired),
        ...)}, several for a file of several episodes. From the full index (at most an hour old)."""
        folder = (self.paths.to_plex(relay_folder) or "").rstrip("/") + "/"
        section = self.section_for(folder[:-1])
        if not section:
            return {}
        self._full_index(section, "show")
        return {self.paths.from_plex(f): said for f, said in self._episodes[section].items() if f.startswith(folder)}

    def _full_index(self, section, kind):
        when, index = self._index.get((section, kind), (float("-inf"), None))
        if index is not None and self.clock() - when <= INDEX_TTL_S:
            return index
        index, episodes, films, start = {}, {}, {}, 0
        while True:
            data = self.plex.get(f"/library/sections/{section}/all?type={LIST_TYPE[kind]}"
                                 f"&X-Plex-Container-Start={start}&X-Plex-Container-Size={INDEX_PAGE}") or {}
            items = data.get("Metadata") or []
            for meta in items:
                film = _film(meta) if kind == "movie" else None
                for _, p in _parts(meta):
                    if p.get("file"):
                        index[p["file"]] = meta.get("ratingKey")
                        if kind == "show":
                            episodes[p["file"]] = episodes.get(p["file"], ()) + (
                                (meta.get("parentIndex"), meta.get("index"), meta.get("title") or "",
                                 meta.get("originallyAvailableAt") or ""),)
                        if film:
                            films[p["file"]] = film
            if len(items) < INDEX_PAGE:
                break
            start += INDEX_PAGE
        if kind == "show":
            self._episodes[section] = episodes
        self._index[(section, kind)] = (self.clock(), index)
        if kind == "movie":
            self._films[section] = films
        return index

    def films(self, section, fresh=False):
        """{Plex part file: PlexFilm} of a Movies section, at most an hour old, or read now."""
        if fresh:
            self._index.pop((section, "movie"), None)
        self._full_index(section, "movie")
        return self._films[section]

    def film_for(self, relay_file, fresh=False):
        plex_path = self.paths.to_plex(relay_file)
        section = self.section_for(plex_path)
        return self.films(section, fresh).get(plex_path) if section else None

    def film_key_for(self, relay_file):
        """What two files of one film share in Plex, or None for a file Plex has not matched to a film."""
        film = self.film_for(relay_file)
        return base_guid(film.guid) if film and film.matched else None

    def _relay_dir(self, plex_dir):
        return self.paths.from_plex(plex_dir.rstrip("/")) or plex_dir.rstrip("/")

    def _show(self, meta):
        """An episode's show, as Plex has it now (read at most once an hour), {} for a film."""
        key = str(meta.get("grandparentRatingKey") or "")
        if not key:
            return {}
        when, show = self._shows.get(key, (float("-inf"), None))
        if show is None or self.clock() - when > INDEX_TTL_S:
            found = (self.plex.get(f"/library/metadata/{key}") or {}).get("Metadata") or []
            show = found[0] if found else {}
            self._shows[key] = (self.clock(), show)
        return show

    def _folders(self, meta, show):
        """A film's folders are where its parts sit; an episode's, its show's locations."""
        if meta.get("grandparentRatingKey"):
            dirs = [loc.get("path", "") for loc in show.get("Location") or []]
        else:
            dirs = [p["file"].rsplit("/", 1)[0] for _, p in _parts(meta) if p.get("file") and "/" in p["file"]]
        return tuple(sorted({self._relay_dir(d) for d in dirs if d}))

    def _streams(self, rating_key, plex_path):
        found = (self.plex.get(f"/library/metadata/{rating_key}") or {}).get("Metadata") or []
        meta = found[0] if found else {}
        for media, part in _parts(meta):
            if part.get("file") != plex_path:
                continue
            streams = part.get("Stream") or []
            video = next((s for s in streams if s.get("streamType") == 1), {})
            show = self._show(meta)
            return PlexStreams(
                rating_key=str(meta.get("ratingKey", rating_key)), title=meta.get("title", ""),
                year=meta.get("year"), edition=meta.get("editionTitle", "") or "",
                guids=tuple(g.get("id", "") for g in meta.get("Guid") or []), width=media.get("width"),
                video_resolution=str(media.get("videoResolution", "") or ""),
                video_codec=media.get("videoCodec", "") or "", video_profile=media.get("videoProfile", "") or "",
                bitrate=media.get("bitrate"), audio_codec=media.get("audioCodec", "") or "",
                audio_channels=media.get("audioChannels"), dovi=bool(video.get("DOVIPresent")),
                display_title=video.get("displayTitle", "") or "", color_trc=video.get("colorTrc", "") or "",
                ready=bool(streams), extended_display_title=video.get("extendedDisplayTitle", "") or "",
                frame_rate=_text(video.get("frameRate")), scan_type=_text(video.get("scanType")),
                dovi_profile=_whole(video.get("DOVIProfile")), dovi_compat=_whole(video.get("DOVIBLCompatID")),
                audio_language=_audio_language(streams), folders=self._folders(meta, show),
                show_title=show.get("title") or "", show_year=show.get("year"),
                show_guids=tuple(g.get("id", "") for g in show.get("Guid") or []),
                audio_languages=_languages(streams, 2) if streams else (),
                subtitles=_languages(streams, 3) if streams else (),
                runtime=_seconds(part.get("duration"), media.get("duration")),
                hdr10plus=str(video.get("HDR10PlusPresent")).lower() in ("true", "1"),
                audio_atmos=_audio_atmos(media, streams))
        return None
