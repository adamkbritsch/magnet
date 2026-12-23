# Magnet's .nfo schema, version 1

Every movie and every show in the library gets one small XML file beside it: `movie.nfo` in the
movie's `Title (Year)/` folder, `tvshow.nfo` in the show's folder. It records what is on the NAS,
the magnet links that can bring each file back, and how healthy those links are. Kodi and Jellyfin
read the first block (title, year, ids); everything inside `<magnet>` is Magnet's.

The code is `app/automatic/nfo/doc.py` (read, write, derive) and `app/automatic/nfo/units.py`
(unit keys and the `covers` grammar).

## Common rules

- UTF-8 XML with `standalone="yes"`. Two-space indents.
- Times are ISO 8601 with an offset. Sizes are integer bytes. Infohashes are 40-hex lowercase.
- `covered_by` is space-separated link ids. Key lists (`uncovered`, `missing`) and `specials` are
  ", "-separated (specials have spaces: "Directors Cut").
- File names in `file=` are relative to the .nfo's folder.
- Absent optional values are empty attributes, never omitted elements, except the elements marked
  "optional" below.
- An empty attribute means **unknown**, never false or none. A writer puts `true`, `false` or `none`
  only when a source says so (Plex's streams, a token in the name, Sonarr). From a name alone, a
  missing token is unknown.
- A reader ignores elements it does not know. Magnet keeps them as they are when it rewrites the
  file, at the top level (hand-added Kodi fields such as `<plot>`) and inside `<magnet>`.
- A writer bumps `version` for a breaking change.
- `covered_by`, the season counts and the summary are **derived**: regenerated on every write from
  the links' `covers` and the match rule. A hand edit to them is overwritten; edit the link instead.

## movie.nfo

```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<movie>
  <title>Quiet Bay</title>
  <year>2015</year>
  <uniqueid type="imdb" default="true">tt0000001</uniqueid>
  <uniqueid type="tmdb">100002</uniqueid>
  <magnet version="1" written="2026-12-21T15:40:00-07:00">
    <summary redownload="" versions="1" covered="1" links="1" checked="2026-12-21T15:30:00-07:00" />
    <version file="Quiet Bay (2015) {edition-IMAX} [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GROUP.mkv"
             size="61203004000" mtime="2026-03-02T21:14:00Z" covered_by="L1" redownload="">
      <edition>IMAX</edition>
      <quality resolution="2160p" width="3840" source="UHD BluRay REMUX" source_from="name" hdr="HDR10" dv="true"
               codec="HEVC" bitdepth="10" fps="23.976" scan="progressive" audio="TrueHD" channels="7.1"
               atmos="true" group="GROUP"
               specials="" />
      <release>Quiet.Bay.2015.IMAX.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1.Atmos-GROUP</release>
      <made_from release="..." by="visionary" />                         <!-- optional -->
      <search last="2026-12-20T10:00:00-07:00" result="no-match" next="2026-12-27T10:00:00-07:00" />  <!-- optional -->
    </version>
    <links>
      <link id="L1" kind="movie" covers="" covers_from="name" rank="1" match="exact" status="alive" odds="0.93">
        <uri>magnet:?xt=urn:btih:0000000000000000000000000000000000000001&amp;dn=...&amp;tr=...</uri>
        <infohash>0000000000000000000000000000000000000001</infohash>
        <name>Quiet.Bay.2015.IMAX.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1.Atmos-GROUP</name>
        <size>61203004000</size>
        <quality ... />                     <!-- same attributes as above, parsed from <name> -->
        <found how="original-download" site="" via="sonarr" at="2026-03-02T21:14:00Z" page="" />
        <checks>                            <!-- newest first, at most 8 -->
          <check at="2026-12-21T15:30:00-07:00" seeders="41" leechers="3" completed="1820" trackers="3"
                 confirmed="2" method="scrape" />
        </checks>
      </link>
    </links>
    <history>
      <link id="L2" ... status="abandoned" reason="dead-a-month" since="2026-11-30T00:00:00-07:00"
            recheck_until="2027-05-30T00:00:00-07:00"> ... </link>
    </history>
  </magnet>
</movie>
```

- `source_from`: `name`, `plex`, `sonarr` or `unknown`.
- `fps`: the frame rate Plex reports, a plain number. `scan`: `progressive` or `interlaced`, from
  Plex's scan type. Both are empty until Plex has the file's streams.
- `hdr`: `HDR10+`, `HDR10`, `HDR`, or `none` when Plex's streams say SDR; empty when only a name
  is known and it has no HDR token. `dv` and `atmos` work the same way: `true` from a token or
  Plex, `false` only from Plex.
- link `match`: `exact`, `better`, `source-unverified`, or `stand-in` for a Visionary master's
  source: a release that could make the master again, judged by what the master's name says about
  its original (source, audio, channels, Atmos, edition), never by the master's own video. The
  version's `made_from` is not filled from it.
- `found how`: `original-download`, `known-record`, `search`, or `by-hand` for a link the owner gave.
- link `chosen`: what the owner wants this link used for first, `, `-separated: `movie`, `all` (the whole show), `S01` or
  `S01E02`; the narrowest one wins. A film's `version` has a `chosen` of its own, the infohash of the link for that copy.
  It stays on a link that dies and counts again when it lives. It decides which link is used, never what may be deleted:
  it raises `redownload`, so a delete asks for that number without the choices (`scoring.rate(..., choices=False)`).
- link `removed`: when the owner took the link off (local time, as in `since`). The link is then in `<history>` with
  `status="abandoned" reason="removed"`, is used for nothing, counts for nothing, and no search, import or arrival brings
  it back. Only the owner puts it back: it is `unchecked` again and counts once it was checked. When a file moves to
  another folder, a link removed in either of the two is removed there.
- `chosen` and `removed` are written only when they say something.
- `check method`: `scrape`, `qb` or `metadata`. `confirmed` is the number of answering trackers that
  reported at least one seeder; a `<check>` written before it existed reads as `confirmed="0"`.
- `status`: `alive`, `no-seeders` or `unchecked`; in `<history>`, `abandoned`, with `reason`
  `dead-a-month`, `wrong`, `displaced`, `superseded` or `removed`.
- The movie's `summary redownload` is the lowest of its versions' numbers.

## tvshow.nfo

The same `<links>` and `<history>`, plus seasons. The unit is the video **file**, not the episode.

```xml
<tvshow>
  <title>Example Show</title>
  <year>2008</year>
  <uniqueid type="tvdb" default="true">100001</uniqueid>
  <magnet version="1" written="2026-12-21T15:40:00-07:00" episode_list="sonarr">
    <summary redownload="" files="64" covered="63" missing="1" seasons="5" links="6" checked="2026-12-21T15:30:00-07:00">
      <uncovered>S00E02</uncovered>
      <missing>S02E05</missing>
      <weakest>Specials</weakest>
    </summary>
    <season number="1" folder="Season 01" files="7" covered="7" missing="0" redownload="">
      <episode key="S01E02-E03" abs="" on_nas="true" missing=""
               file="Season 01/Example Show - S01E02-E03 - Two Parter [1080p BluRay REMUX AVC DTS-HD MA 5.1]-GROUP.mkv"
               title="Two Parter" aired="2008-01-20" size="18401922048" mtime="2026-03-02T21:20:00Z" covered_by="L1 L3">
        <quality ... /><release>...</release>
      </episode>
    </season>
    <season number="2" folder="Season 02" ...>
      <episode key="S02E05" on_nas="false" missing="" file="" size="" mtime="" title="Title" aired="2009-02-01"
               covered_by="L3" ... />
    </season>
    <extras>                               <!-- short extras: linked when found, never counted -->
      <episode ... />
    </extras>
    <links>...</links>
    <history>...</history>
  </magnet>
</tvshow>
```

- Episode `key`: `S01E01`; three digits past 99 (`S01E100`); `S01E02-E03` for a multi-episode file;
  `YYYY-MM-DD` for a daily show. `abs` holds the absolute number when it is known (anime).
- Link `kind`: `complete-series`, `multi-season`, `season-pack` or `episode` (`movie` in a movie.nfo).
- Keys follow Plex's order for the show. `listed` (only when set) is the number Sonarr or TVmaze has for the
  episode where that differs: `key="S02E00" listed="S00E03"`; a file whose one key holds two of their episodes
  has both, `listed="S01E01, S01E02"`.
- `covers`: comma-separated `S01`, `S01-S05`, `S02E03`, `S02E03-E05`, `S00E01`, `YYYY-MM-DD`. A file is
  covered when the parts together hold every episode of its key. An empty `covers` is a movie version.
  `covers_from` is `name`, or `file-list` once a pack's own file list was read: it then covers what that holds, a
  season only with every episode listed for it here. A link of kind `multi-season` or `complete-series` stands for
  the whole show and has five places of its own, beside each season's.
- `covered_by` lists the links that both hold the file's episodes and match its quality, equal or
  better (`app/automatic/nfo/match.py`). A better pack covers lower-quality files too.
- A missing episode has `on_nas="false"` and empty `file`, `size` and `mtime`. One the episode list is
  unsure of is `missing="unconfirmed"` and is kept out of the counts until confirmed; fix it by hand
  if it is wrong, and Magnet keeps what you set. `missing="offloaded"` is off the NAS on purpose: never
  counted as missing, its links kept. Only an empty `missing` counts. One of a file that was here keeps that
  file's quality and release name; one that never was here has its season's most common quality. An offloaded film's `<version>` says
  `on_nas="false"`, which is written only then.
- A missing episode's `<quality>` is what it should come as: the most common in its season on the NAS, else in
  the show. An upscale counts as its source.
- What puts missing episodes in doubt (`unconfirmed`): a file the list doesn't have, or one whose name and Plex
  don't say which episode it is (the whole show; among the specials, only those), a merged cut (its season), a
  special version of a show with no `wanted`, and an episode Sonarr has a file for that isn't in the .nfo yet.
- `<magnet cuts="kept">` marks a show kept as merged cuts: none of its episodes is looked for. `<magnet
  wanted="S01">` (the `covers` grammar) says which episodes are meant to be here; others are not missing. Both
  are written only when set.
- `uncovered` lists the files on the NAS that no link covers. `missing` lists the confirmed missing
  episodes. `weakest` names the season with the smallest covered share (`Specials` for season 0), or is
  empty when nothing is uncovered.

## Magnet's .nfo vs a release's scene .nfo

Many releases ship their own `.nfo`: a text file from the release group, often ASCII art, with the
encoder's notes, named after the release (`Quiet.Bay.2015.1080p.BluRay.x264-GROUP.nfo`). Magnet never
reads, writes or renames those, and Plex ignores them. Magnet's file always has the fixed name
`movie.nfo` or `tvshow.nfo`, is XML, and describes the library item rather than one release. A
folder can hold both.
