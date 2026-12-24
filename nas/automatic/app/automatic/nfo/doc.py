"""movie.nfo and tvshow.nfo (schema I1, version 1): read, written and derived.

Kodi's part (title, year, uniqueid) comes first; everything inside <magnet> is Magnet's.
Elements Magnet does not own, at the top or inside <magnet>, are kept verbatim in `foreign`.
ElementTree does all escaping. `derive` regenerates what is computed from the rest:
every covered_by, the season and summary counts, and the trimmed checks."""
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime

from .constants import CHECKS_KEPT, SCHEMA_VERSION
from .match import match, our_file
from .release import Release, parse_release
from .types import Check
from .units import covers

HEADER = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
QUALITY_ATTRS = ("resolution", "width", "source", "source_from", "hdr", "dv", "codec", "bitdepth", "fps", "scan",
                 "audio", "channels", "atmos", "group", "specials")
SET_ATTRS = ("language", "audio_languages", "subtitles", "runtime", "states")     # written only when set
CHECK_ATTRS = ("at", "seeders", "leechers", "completed", "trackers", "confirmed", "method")


class NfoUnreadable(Exception):
    """The file is there but is not XML, or not a movie or tvshow .nfo."""


def _flag(v):
    """A Release flag as an attribute: True "true", False "false" (only Plex says so), None ""."""
    return "" if v is None else ("true" if v else "false")


def _known(s):
    """An attribute back to a Release flag: "" stays unknown (None)."""
    return True if s == "true" else (False if s == "false" else None)


@dataclass
class Quality:
    """The <quality> attributes, as written. "" means unknown, never false or none."""
    resolution: str = ""
    width: str = ""
    source: str = ""
    source_from: str = ""
    hdr: str = ""
    dv: str = ""
    codec: str = ""
    bitdepth: str = ""
    fps: str = ""                   # Plex's frame rate, a plain number ("23.976")
    scan: str = ""                  # progressive | interlaced (Plex's scanType)
    audio: str = ""
    channels: str = ""
    atmos: str = ""
    group: str = ""
    specials: str = ""              # ", "-separated
    language: str = ""              # a version: its default audio stream's (Plex); a link: its tracks' (evidence), default first; written only when set
    audio_languages: str = ""       # a version's or episode's: every audio track's (Plex), "en, en:commentary"
    subtitles: str = ""             # and every subtitle track's, "en:forced, fr"; "none" when it has none
    runtime: str = ""               # and its length in whole seconds (Plex)
    states: str = ""                # ", "-separated attr:state (evidenced: Plex's streams proved it); written only when set

    @classmethod
    def from_release(cls, r, source_from="name", width="", fps=""):
        """From a name: a token that is there is known; one that is missing is unknown (""). A
        Release only carries none/False where Plex's streams said so, and that passes through."""
        return cls(resolution=r.resolution or "", width=width, source=r.source or "",
                   source_from=source_from if r.source else "unknown",
                   hdr=r.hdr or "", dv=_flag(r.dv), codec=r.codec or "",
                   bitdepth=str(r.bitdepth) if r.bitdepth else "", fps=fps, audio=r.audio or "",
                   channels=r.channels or "", atmos=_flag(r.atmos), group=r.group or "",
                   specials=", ".join(r.specials))

    def to_release(self, title=None, year=None, edition=""):
        return Release(title=title, year=year, edition=edition, resolution=self.resolution or None,
                       source=self.source if self.source not in ("", "unknown") else None,
                       hdr=self.hdr, dv=_known(self.dv),
                       codec=self.codec or None, bitdepth=int(self.bitdepth) if self.bitdepth.isdigit() else None,
                       audio=self.audio or None, channels=self.channels or None, atmos=_known(self.atmos),
                       specials=tuple(s for s in self.specials.split(", ") if s), group=self.group or None,
                       season=None, episodes=(), air_date=None, pack=None)


@dataclass
class UniqueId:
    type: str
    value: str
    default: str = ""


@dataclass
class MadeFrom:
    release: str = ""
    by: str = ""                    # visionary | ai


@dataclass
class Search:
    last: str = ""
    result: str = ""                # matched | no-match
    next: str = ""
    rules: int | None = None        # match.RULES when it was judged; None: before there was one


@dataclass
class Found:
    how: str = ""                   # original-download | known-record | search
    site: str = ""
    via: str = ""
    at: str = ""
    page: str = ""


@dataclass
class Version:
    file: str = ""
    size: int | None = None
    mtime: str = ""
    quality: Quality = field(default_factory=Quality)
    release: str = ""
    made_from: MadeFrom | None = None
    search: Search | None = None
    covered_by: str = ""            # derived
    redownload: int | None = None   # derived (score hook)
    edition: str = ""               # same text as {edition-X}; "" when none
    on_nas: bool = True             # false: offloaded, its links kept; written only then
    chosen: str = ""                # the infohash of the link the owner chose for this copy; written only when set


@dataclass
class Episode:
    key: str = ""
    abs: str = ""
    on_nas: bool = True
    missing: str = ""               # with on_nas false: "" (missing) | unconfirmed | offloaded (off the NAS on purpose)
    file: str = ""
    title: str = ""
    aired: str = ""
    size: int | None = None
    mtime: str = ""
    quality: Quality = field(default_factory=Quality)
    release: str = ""
    made_from: MadeFrom | None = None
    search: Search | None = None
    covered_by: str = ""            # derived
    listed: str = ""                # the number Sonarr (or TVmaze) has for it, where that isn't the key; written only when set


@dataclass
class Season:
    number: int = 0
    folder: str = ""
    episodes: list = field(default_factory=list)
    redownload: int | None = None   # derived (score hook)
    files: int | None = None        # derived
    covered: int | None = None      # derived
    missing: int | None = None      # derived


@dataclass
class Link:
    id: str = ""
    kind: str = ""                  # movie | complete-series | multi-season | season-pack | episode
    covers: str = ""
    covers_from: str = ""           # name | file-list
    rank: int | None = None
    match: str = ""                 # exact | better | source-unverified | stand-in (a Visionary
                                    # master's source, design 10.6; the version's made_from is not
                                    # filled from it)
    status: str = ""                # alive | no-seeders | unchecked | abandoned
    odds: float | None = None
    uri: str = ""
    infohash: str = ""
    name: str = ""
    size: int | None = None
    quality: Quality = field(default_factory=Quality)
    found: Found = field(default_factory=Found)
    checks: list = field(default_factory=list)      # Check, newest first
    reason: str = ""                # history only: dead-a-month | wrong | displaced | superseded
    since: str = ""
    recheck_until: str = ""
    states: str = ""                # ", "-separated attr:state for the floor attributes (W1 Task 18)
    ids: str = ""                   # what the release's own .nfo or MediaInfo says it is: year, imdb, tvdb (A35)
    header: str = ""                # its own video header, raw: transfer, dv_profile, dv_compat, duration, runtime (A39)
    rules: int | None = None        # match.RULES when a search last judged it
    chosen: str = ""                # what the owner chose it for: movie, all, S01, S01E02 (", "-separated)
    place: int = 0                  # its place (1 is first) in the order the owner gave the list it is in (units.list_of); 0: Magnet's order
    removed: str = ""               # when the owner took it off; then in the history, and only they put it back


@dataclass
class Summary:
    """Derived. Movies use versions/covered/links/checked; shows the rest."""
    redownload: int | None = None
    versions: int | None = None
    files: int | None = None
    covered: int | None = None
    missing: int | None = None
    seasons: int | None = None
    links: int | None = None
    checked: str = ""
    uncovered: str = ""             # ", "-separated keys
    missing_keys: str = ""          # ", "-separated keys
    weakest: str = ""               # a season folder name, or "Specials"


@dataclass(frozen=True)
class Keep:
    """Why a title must stay on the NAS, and until when. One per reason."""
    reason: str = ""                # watching | moved | ...
    start: str = ""                 # 2027-04-20, the owner's date
    until: str = ""                 # the last day it holds; "" has no end
    by: str = ""                    # who says so: magnet | viewer | ...


@dataclass
class MovieDoc:
    title: str = ""
    year: int | None = None
    ids: list = field(default_factory=list)
    written: str = ""
    versions: list = field(default_factory=list)
    links: list = field(default_factory=list)
    history: list = field(default_factory=list)
    foreign: list = field(default_factory=list)     # ("top" | "magnet", element XML)
    keeps: list = field(default_factory=list)
    summary: Summary = field(default_factory=Summary)
    marked: bool = field(default=False, compare=False, repr=False)   # read with Magnet's <magnet> element


@dataclass
class ShowDoc:
    title: str = ""
    year: int | None = None
    ids: list = field(default_factory=list)
    written: str = ""
    episode_list: str = ""          # sonarr | tvmaze | none
    edition: str = ""               # a special version of the whole show ("Superfan Episodes"); written only when set
    cuts: str = ""                  # "kept": the owner keeps it as merged cuts, so nothing in it is missing; only when set
    wanted: str = ""                # which episodes are meant to be here (covers grammar), "" = all; only when set
    seasons: list = field(default_factory=list)
    extras: list = field(default_factory=list)
    links: list = field(default_factory=list)
    history: list = field(default_factory=list)
    foreign: list = field(default_factory=list)
    keeps: list = field(default_factory=list)
    summary: Summary = field(default_factory=Summary)
    marked: bool = field(default=False, compare=False, repr=False)   # read with Magnet's <magnet> element


# ---- writing -----------------------------------------------------------------------------
def _s(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _el(parent, tag, attrs=(), text=None):
    e = ET.SubElement(parent, tag)
    for k, v in attrs:
        e.set(k, _s(v))
    if text is not None:
        e.text = text
    return e


def _quality(parent, q):
    _el(parent, "quality", [(a, getattr(q, a)) for a in QUALITY_ATTRS]
        + [(a, getattr(q, a)) for a in SET_ATTRS if getattr(q, a)])


def _keeps(parent, keeps):
    for k in keeps:
        _el(parent, "keep", [("reason", k.reason), ("start", k.start), ("until", k.until), ("by", k.by)])


def _optional(parent, made_from, search):
    if made_from is not None:
        _el(parent, "made_from", [("release", made_from.release), ("by", made_from.by)])
    if search is not None:
        _el(parent, "search", [("last", search.last), ("result", search.result), ("next", search.next)]
            + ([("rules", search.rules)] if search.rules is not None else []))


def _link(parent, ln, in_history):
    attrs = [("id", ln.id), ("kind", ln.kind), ("covers", ln.covers), ("covers_from", ln.covers_from),
             ("rank", ln.rank), ("match", ln.match), ("status", ln.status),
             ("odds", None if ln.odds is None else f"{ln.odds:.2f}")]
    if in_history or ln.reason or ln.since or ln.recheck_until:
        attrs += [("reason", ln.reason), ("since", ln.since), ("recheck_until", ln.recheck_until)]
    if ln.states:
        attrs.append(("states", ln.states))
    if ln.ids:
        attrs.append(("ids", ln.ids))
    if ln.header:
        attrs.append(("header", ln.header))
    if ln.rules is not None:
        attrs.append(("rules", ln.rules))
    attrs += [(a, getattr(ln, a)) for a in ("chosen", "place", "removed") if getattr(ln, a)]
    e = _el(parent, "link", attrs)
    _el(e, "uri", text=ln.uri)
    _el(e, "infohash", text=ln.infohash)
    _el(e, "name", text=ln.name)
    _el(e, "size", text=_s(ln.size))
    _quality(e, ln.quality)
    f = ln.found
    _el(e, "found", [("how", f.how), ("site", f.site), ("via", f.via), ("at", f.at), ("page", f.page)])
    checks = _el(e, "checks")
    for c in ln.checks:
        _el(checks, "check", [(a, getattr(c, a)) for a in CHECK_ATTRS])


def _episode(parent, ep):
    e = _el(parent, "episode", [("key", ep.key), ("abs", ep.abs), ("on_nas", ep.on_nas), ("missing", ep.missing),
                                ("file", ep.file), ("title", ep.title), ("aired", ep.aired), ("size", ep.size),
                                ("mtime", ep.mtime), ("covered_by", ep.covered_by)]
            + ([("listed", ep.listed)] if ep.listed else []))
    _quality(e, ep.quality)
    _el(e, "release", text=ep.release)
    _optional(e, ep.made_from, ep.search)


def _indent(elem, level, skip):
    """Two-space indents; the inside of a foreign element is left as it was."""
    if id(elem) in skip or not len(elem):
        return
    pad = "\n" + "  " * (level + 1)
    elem.text = pad
    for child in elem:
        child.tail = pad
        _indent(child, level + 1, skip)
    child.tail = "\n" + "  " * level


def render(doc):
    is_show = isinstance(doc, ShowDoc)
    root = ET.Element("tvshow" if is_show else "movie")
    skip = set()

    def foreign(parent, where):
        for w, xml in doc.foreign:
            if w == where:
                e = ET.fromstring(xml)
                parent.append(e)
                skip.add(id(e))

    _el(root, "title", text=doc.title)
    _el(root, "year", text=_s(doc.year))
    for u in doc.ids:
        _el(root, "uniqueid", [("type", u.type)] + ([("default", u.default)] if u.default else []), text=u.value)
    foreign(root, "top")
    mattrs = [("version", SCHEMA_VERSION), ("written", doc.written)]
    if is_show:
        mattrs.append(("episode_list", doc.episode_list))
        mattrs += [(a, getattr(doc, a)) for a in ("edition", "cuts", "wanted") if getattr(doc, a)]
    mag = _el(root, "magnet", mattrs)
    s = doc.summary
    if is_show:
        se = _el(mag, "summary", [("redownload", s.redownload), ("files", s.files), ("covered", s.covered),
                                  ("missing", s.missing), ("seasons", s.seasons), ("links", s.links),
                                  ("checked", s.checked)])
        _el(se, "uncovered", text=s.uncovered)
        _el(se, "missing", text=s.missing_keys)
        _el(se, "weakest", text=s.weakest)
        _keeps(mag, doc.keeps)
        for season in doc.seasons:
            sn = _el(mag, "season", [("number", season.number), ("folder", season.folder), ("files", season.files),
                                     ("covered", season.covered), ("missing", season.missing),
                                     ("redownload", season.redownload)])
            for ep in season.episodes:
                _episode(sn, ep)
        extras = _el(mag, "extras")
        for ep in doc.extras:
            _episode(extras, ep)
    else:
        _el(mag, "summary", [("redownload", s.redownload), ("versions", s.versions), ("covered", s.covered),
                             ("links", s.links), ("checked", s.checked)])
        _keeps(mag, doc.keeps)
        for v in doc.versions:
            ve = _el(mag, "version", [("file", v.file), ("size", v.size), ("mtime", v.mtime),
                                      ("covered_by", v.covered_by), ("redownload", v.redownload)]
                     + ([] if v.on_nas else [("on_nas", False)]) + ([("chosen", v.chosen)] if v.chosen else []))
            _el(ve, "edition", text=v.edition)
            _quality(ve, v.quality)
            _el(ve, "release", text=v.release)
            _optional(ve, v.made_from, v.search)
    links = _el(mag, "links")
    for ln in doc.links:
        _link(links, ln, False)
    history = _el(mag, "history")
    for ln in doc.history:
        _link(history, ln, True)
    foreign(mag, "magnet")
    _indent(root, 0, skip)
    return HEADER + ET.tostring(root, encoding="unicode").encode("utf-8") + b"\n"


def link_xml(ln, in_history=False) -> str:
    """One whole link as its .nfo has it, for the database's copy."""
    parent = ET.Element("links")
    _link(parent, ln, in_history)
    return ET.tostring(parent[0], encoding="unicode")


# ---- reading -----------------------------------------------------------------------------
def link_from_xml(text):
    return _read_link(ET.fromstring(text))


def _int(v):
    v = (v or "").strip()
    return int(v) if v.lstrip("-").isdigit() else None


def _float(v):
    try:
        return float(v) if v else None
    except ValueError:
        return None


def _text(e, tag):
    c = e.find(tag)
    return (c.text or "").strip() if c is not None else ""


def _read_quality(e):
    q = e.find("quality")
    return Quality(**{a: q.get(a, "") for a in QUALITY_ATTRS + SET_ATTRS}) if q is not None else Quality()


def _read_optional(e):
    m, s = e.find("made_from"), e.find("search")
    return (MadeFrom(m.get("release", ""), m.get("by", "")) if m is not None else None,
            Search(s.get("last", ""), s.get("result", ""), s.get("next", ""), _int(s.get("rules"))) if s is not None else None)


def _read_link(e):
    f = e.find("found")
    checks = [Check(at=c.get("at", ""), seeders=_int(c.get("seeders")) or 0, leechers=_int(c.get("leechers")) or 0,
                    completed=_int(c.get("completed")) or 0, trackers=_int(c.get("trackers")) or 0,
                    method=c.get("method", ""), confirmed=_int(c.get("confirmed")) or 0)
              for c in e.iterfind("checks/check")]
    return Link(id=e.get("id", ""), kind=e.get("kind", ""), covers=e.get("covers", ""),
                covers_from=e.get("covers_from", ""), rank=_int(e.get("rank")), match=e.get("match", ""),
                status=e.get("status", ""), odds=_float(e.get("odds")), uri=_text(e, "uri"),
                infohash=_text(e, "infohash"), name=_text(e, "name"), size=_int(_text(e, "size")),
                quality=_read_quality(e),
                found=Found(*(f.get(a, "") for a in ("how", "site", "via", "at", "page"))) if f is not None
                else Found(),
                checks=checks, reason=e.get("reason", ""), since=e.get("since", ""),
                recheck_until=e.get("recheck_until", ""), states=e.get("states", ""), ids=e.get("ids", ""),
                header=e.get("header", ""), rules=_int(e.get("rules")), chosen=e.get("chosen", ""),
                place=_int(e.get("place")) or 0, removed=e.get("removed", ""))


def _read_episode(e):
    made_from, search = _read_optional(e)
    return Episode(key=e.get("key", ""), abs=e.get("abs", ""), on_nas=e.get("on_nas") != "false",
                   missing=e.get("missing", ""), file=e.get("file", ""), title=e.get("title", ""),
                   aired=e.get("aired", ""), size=_int(e.get("size")), mtime=e.get("mtime", ""),
                   quality=_read_quality(e), release=_text(e, "release"), made_from=made_from, search=search,
                   covered_by=e.get("covered_by", ""), listed=e.get("listed", ""))


def _keep(e):
    e.tail = None
    return ET.tostring(e, encoding="unicode")


def read_doc(path):
    """The .nfo at `path`; None when there is none. Raises NfoUnreadable for anything else."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise NfoUnreadable(f"{path}: {e}") from None
    if root.tag not in ("movie", "tvshow"):
        raise NfoUnreadable(f"{path}: root <{root.tag}> is not movie or tvshow")
    is_show = root.tag == "tvshow"
    doc = ShowDoc() if is_show else MovieDoc()
    for e in root:
        if e.tag == "title":
            doc.title = (e.text or "").strip()
        elif e.tag == "year":
            doc.year = _int(e.text)
        elif e.tag == "uniqueid":
            doc.ids.append(UniqueId(e.get("type", ""), (e.text or "").strip(), e.get("default", "")))
        elif e.tag == "magnet":
            doc.marked = True
            _read_magnet(doc, e, is_show)
        elif isinstance(e.tag, str):
            doc.foreign.append(("top", _keep(e)))
    return doc


def _read_magnet(doc, mag, is_show):
    doc.written = mag.get("written", "")
    if is_show:
        doc.episode_list, doc.edition = mag.get("episode_list", ""), mag.get("edition", "")
        doc.cuts, doc.wanted = mag.get("cuts", ""), mag.get("wanted", "")
    for e in mag:
        if e.tag == "summary":
            doc.summary = Summary(redownload=_int(e.get("redownload")), versions=_int(e.get("versions")),
                                  files=_int(e.get("files")), covered=_int(e.get("covered")),
                                  missing=_int(e.get("missing")), seasons=_int(e.get("seasons")),
                                  links=_int(e.get("links")), checked=e.get("checked", ""),
                                  uncovered=_text(e, "uncovered"), missing_keys=_text(e, "missing"),
                                  weakest=_text(e, "weakest"))
        elif e.tag == "version" and not is_show:
            made_from, search = _read_optional(e)
            doc.versions.append(Version(file=e.get("file", ""), size=_int(e.get("size")), mtime=e.get("mtime", ""),
                                        quality=_read_quality(e), release=_text(e, "release"),
                                        made_from=made_from, search=search, covered_by=e.get("covered_by", ""),
                                        redownload=_int(e.get("redownload")), edition=_text(e, "edition"),
                                        on_nas=e.get("on_nas") != "false", chosen=e.get("chosen", "")))
        elif e.tag == "season" and is_show:
            doc.seasons.append(Season(number=_int(e.get("number")) or 0, folder=e.get("folder", ""),
                                      episodes=[_read_episode(x) for x in e.iterfind("episode")],
                                      redownload=_int(e.get("redownload")), files=_int(e.get("files")),
                                      covered=_int(e.get("covered")), missing=_int(e.get("missing"))))
        elif e.tag == "extras" and is_show:
            doc.extras = [_read_episode(x) for x in e.iterfind("episode")]
        elif e.tag == "keep":
            doc.keeps.append(Keep(e.get("reason", ""), e.get("start", ""), e.get("until", ""), e.get("by", "")))
        elif e.tag == "links":
            doc.links = [_read_link(x) for x in e.iterfind("link")]
        elif e.tag == "history":
            doc.history = [_read_link(x) for x in e.iterfind("link")]
        elif isinstance(e.tag, str):
            doc.foreign.append(("magnet", _keep(e)))


def kept(doc, today):
    """The one question an offload asks: the first reason to keep this title that holds on this day ("2027-04-20"), or None."""
    return next((k for k in doc.keeps if not k.until or k.until >= today), None)


# ---- deriving ----------------------------------------------------------------------------
def _when(iso):
    try:
        return datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return float("-inf")


def _master_source(doc, entry, key):
    """What the name of a master with an unknown source says of it, or None when the file is no such master."""
    from .search import _master_release, _unknown_master
    if not _unknown_master(entry):
        return None
    return _master_release(entry.file, "show") if key else _master_release(entry.file, "movie", doc)


def derive(doc, match_fn=match, files_of=None):
    """Regenerate covered_by, the counts and the trimmed checks from the rest of the doc.
    redownload stays empty: scoring.rate fills it. files_of(infohash) gives a link's file list, or None: a link
    that holds an entry's very file (match.our_file) covers it, whatever either name says."""
    live = [ln for ln in doc.links if ln.status != "abandoned"]
    for ln in doc.links + doc.history:
        ln.checks = sorted(ln.checks, key=lambda c: _when(c.at), reverse=True)[:CHECKS_KEPT]
    newest = max((c for ln in live for c in ln.checks), key=lambda c: _when(c.at), default=None)
    link_releases = [(ln, ln.quality.to_release(edition=parse_release(ln.name).edition if ln.name else ""))
                     for ln in live]
    lists = {ln.id: files_of(ln.infohash) for ln in live} if files_of else {}

    def covered_by(key, entry, edition=""):
        made_from, size = entry.made_from, entry.size
        # A master (Visionary, AI-made) matches its SOURCE release, not itself.
        if made_from and made_from.release:
            source = parse_release(made_from.release)
            mine = Quality.from_release(source).to_release(edition=source.edition or "")
        else:
            mine = entry.quality.to_release(edition=edition)
        # A stand-in is judged as the search judged it: against what the master's name says of its source.
        original = _master_source(doc, entry, key) if any(ln.match == "stand-in" for ln in live) else None

        def fits(ln, theirs):
            if ln.match == "stand-in":
                return original is not None and match_fn(original, parse_release(ln.name), None, ln.size, True) is not None
            return match_fn(mine, theirs, size, ln.size) is not None
        return " ".join(ln.id for ln, theirs in link_releases
                        if covers(ln.covers, key) and (our_file(size, lists.get(ln.id)) or fits(ln, theirs)))

    checked = newest.at if newest else ""
    if isinstance(doc, MovieDoc):
        for v in doc.versions:
            v.covered_by = covered_by("", v, v.edition)
            v.redownload = None
        doc.summary = Summary(versions=len(doc.versions), covered=sum(1 for v in doc.versions if v.covered_by),
                              links=len(live), checked=checked)
        return

    uncovered, missing_keys, weakest = [], [], None
    for season in doc.seasons:
        files = held_files = missing = held = 0
        for ep in season.episodes:
            ep.covered_by = covered_by(ep.key, ep)
            if ep.on_nas:
                files += 1
                held_files += bool(ep.covered_by)
                if not ep.covered_by:
                    uncovered.append(ep.key)
            elif not ep.missing:
                missing += 1
                missing_keys.append(ep.key)
                held += bool(ep.covered_by)
        season.files, season.covered, season.missing, season.redownload = files, held_files, missing, None
        counted = files + missing
        if counted and held_files + held < counted:
            share = (held_files + held) / counted
            if weakest is None or share < weakest[0]:
                weakest = (share, "Specials" if season.number == 0 else season.folder)
    for ep in doc.extras:
        ep.covered_by = covered_by(ep.key, ep)
    doc.summary = Summary(files=sum(s.files for s in doc.seasons), covered=sum(s.covered for s in doc.seasons),
                          missing=sum(s.missing for s in doc.seasons), seasons=len(doc.seasons), links=len(live),
                          checked=checked, uncovered=", ".join(uncovered), missing_keys=", ".join(missing_keys),
                          weakest=weakest[1] if weakest else "")
