"""movie.nfo / tvshow.nfo: read, written, derived (made-up titles and hashes only)."""
import dataclasses
import os
import tempfile
import unittest

from automatic.nfo.doc import (Episode, Found, Keep, Link, MadeFrom, MovieDoc, NfoUnreadable, Quality, Search, Season,
                               ShowDoc, UniqueId, Version, derive, kept, read_doc, render)
from automatic.nfo.release import parse_release
from automatic.nfo.types import Check
from automatic.nfo.units import covers, episode_key, key_parts

H1 = "00000000000000000000000000000000000000a1"
H2 = "00000000000000000000000000000000000000a2"
Q1080 = Quality.from_release(parse_release("X (2001) [1080p BluRay x264 DTS 5.1]-GRP.mkv"))
Q720 = Quality.from_release(parse_release("X (2001) [720p BluRay x264 DTS 5.1]-GRP.mkv"))


def check(at, seeders=5, confirmed=1):
    return Check(at, seeders, 1, 100, 3, "scrape", confirmed)


def link(id="L1", covers="", quality=Q1080, status="alive", checks=(), **kw):
    base = dict(id=id, kind="movie", covers=covers, covers_from="name", rank=1, match="exact", status=status,
                odds=0.93, uri="magnet:?xt=urn:btih:" + H1 + "&dn=X&tr=udp%3A%2F%2Ft.example%3A1337",
                infohash=H1, name="X.2001.1080p.BluRay.x264.DTS.5.1-GRP", size=1000, quality=quality,
                found=Found("search", "site", "", "2026-12-01T10:00:00-07:00", "https://example.invalid/t/1"),
                checks=list(checks))
    base.update(kw)
    return Link(**base)


def version(**kw):
    base = dict(file="Quiet Bay (2015) [1080p BluRay x264 DTS 5.1]-GRP.mkv", size=1000,
                mtime="2026-03-02T21:14:00Z", quality=Q1080, release="Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP",
                edition="")
    base.update(kw)
    return Version(**base)


def movie_doc(versions=None, links=None, history=None, foreign=()):
    return MovieDoc(title="Quiet Bay", year=2015,
                    ids=[UniqueId("imdb", "tt0000001", "true"), UniqueId("tmdb", "100002", "")],
                    written="2026-12-21T15:40:00-07:00", versions=versions or [version()],
                    links=links if links is not None else [], history=history or [], foreign=list(foreign))


def ep(key, quality=Q1080, on_nas=True, missing="", covered_by="", **kw):
    base = dict(key=key, abs="", on_nas=on_nas, missing=missing,
                file=f"Season/Example Show - {key} [1080p BluRay x264 DTS 5.1]-GRP.mkv" if on_nas else "",
                title="Title", aired="2008-01-01", size=500 if on_nas else None,
                mtime="2026-03-02T21:14:00Z" if on_nas else "", quality=quality, release="",
                covered_by=covered_by)
    base.update(kw)
    return Episode(**base)


def show_doc(seasons, links, extras=()):
    return ShowDoc(title="Example Show", year=2008, ids=[UniqueId("tvdb", "100001", "true")],
                   written="2026-12-21T15:40:00-07:00", episode_list="sonarr", seasons=seasons,
                   extras=list(extras), links=links, history=[], foreign=[])


def write(doc):
    fd, path = tempfile.mkstemp(suffix=".nfo")
    with os.fdopen(fd, "wb") as f:
        f.write(render(doc))
    return path


class Units(unittest.TestCase):
    def test_units_grammar(self):
        self.assertEqual(episode_key(1, (2, 3), None), "S01E02-E03")
        self.assertEqual(episode_key(1, (100,), None), "S01E100")
        self.assertEqual(episode_key(None, (), "2024-01-05"), "2024-01-05")
        self.assertEqual(key_parts("S01E02-E04"), (1, (2, 3, 4), None))
        self.assertEqual(key_parts("2024-01-05"), (None, (), "2024-01-05"))
        self.assertTrue(covers("S01-S05", "S03E07"))
        self.assertFalse(covers("S01-S05", "S00E01"))
        self.assertTrue(covers("S02E03-E05", "S02E04"))
        self.assertFalse(covers("S02E03-E05", "S02E06"))
        self.assertTrue(covers("S02E03, S02E04", "S02E03-E04"))
        self.assertFalse(covers("S02E03", "S02E03-E04"))
        self.assertTrue(covers("2024-01-05", "2024-01-05"))
        self.assertTrue(covers("", ""))
        self.assertFalse(covers("", "S01E01"))


class Document(unittest.TestCase):
    def test_movie_doc_round_trips_through_xml(self):
        d = movie_doc(versions=[version(edition="IMAX", made_from=MadeFrom("Quiet.Bay.2015.1080p-GRP", "visionary"),
                                        search=Search("2026-12-20T10:00:00-07:00", "no-match",
                                                      "2026-12-27T10:00:00-07:00"))],
                      links=[link(checks=[check("2026-12-21T15:30:00-07:00", confirmed=2),
                                          check("2026-12-14T15:30:00-07:00")])],
                      history=[link(id="L2", status="abandoned", infohash=H2, reason="dead-a-month",
                                    since="2026-11-30T00:00:00-07:00", recheck_until="2027-05-30T00:00:00-07:00")])
        derive(d)
        back = read_doc(write(d))
        self.assertEqual(back, d)
        self.assertEqual(back.links[0].checks[0].confirmed, 2)

    def test_scan_survives_a_round_trip(self):
        d = movie_doc(versions=[version()])
        d.versions[0].quality = dataclasses.replace(d.versions[0].quality, fps="29.970", scan="interlaced")
        derive(d)
        raw = render(d)
        self.assertIn(b'fps="29.970" scan="interlaced"', raw, "scan sits right after fps")
        self.assertEqual(read_doc(write(d)).versions[0].quality.scan, "interlaced")

    def test_a_name_alone_never_writes_false_or_none(self):
        q = Quality.from_release(parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS-GRP.mkv"))
        d = movie_doc(versions=[version()])
        d.versions[0].quality = q
        derive(d)
        raw = render(d)
        for bad in (b'dv="false"', b'atmos="false"', b'hdr="none"'):
            self.assertNotIn(bad, raw)

    def test_to_release_keeps_unknown_apart_from_known_none(self):
        unknown = Quality().to_release()
        self.assertEqual((unknown.hdr, unknown.dv, unknown.atmos), ("", None, None))
        known = Quality(hdr="none", dv="false", atmos="false").to_release()
        self.assertEqual((known.hdr, known.dv, known.atmos), ("none", False, False))
        said = Quality(hdr="HDR10", dv="true", atmos="true").to_release()
        self.assertEqual((said.hdr, said.dv, said.atmos), ("HDR10", True, True))

    def test_quality_language_round_trips_and_is_absent_when_unset(self):
        d = movie_doc(links=[link()])
        self.assertNotIn(b"language=", render(d))
        d.links[0].quality = dataclasses.replace(d.links[0].quality, language="fr")       # Q1080 is shared
        self.assertEqual(read_doc(write(d)).links[0].quality.language, "fr")

    def test_quality_states_round_trip_and_are_absent_when_unset(self):
        d = movie_doc(links=[link()])
        self.assertNotIn(b"states=", render(d))
        d.links[0].quality = dataclasses.replace(d.links[0].quality, states="hdr:evidenced")
        self.assertEqual(read_doc(write(d)).links[0].quality.states, "hdr:evidenced")

    def test_link_states_round_trip(self):
        d = movie_doc(links=[link(states="resolution:stated, hdr:inferred, atmos:evidenced")])
        self.assertEqual(read_doc(write(d)).links[0].states, "resolution:stated, hdr:inferred, atmos:evidenced")

    def test_link_ids_round_trip_and_are_written_only_when_set(self):
        # The hub's A35: what a release's own .nfo or MediaInfo says it is (Torrents' Task 21).
        d = movie_doc(links=[link(ids="year:2016, imdb:tt0000001, tvdb:100001")])
        self.assertEqual(read_doc(write(d)).links[0].ids, "year:2016, imdb:tt0000001, tvdb:100001")
        self.assertNotIn(b" ids=", render(movie_doc(links=[link()])))

    def test_link_header_round_trips_and_is_written_only_when_set(self):
        # The hub's A39: a release's own video header, raw (Torrents' probe).
        d = movie_doc(links=[link(header="transfer:smpte2084, dv_profile:8, dv_compat:1, duration:7260")])
        self.assertEqual(read_doc(write(d)).links[0].header, "transfer:smpte2084, dv_profile:8, dv_compat:1, duration:7260")
        self.assertNotIn(b" header=", render(movie_doc(links=[link()])))

    def test_an_old_link_reads_without_states(self):
        d = movie_doc(links=[link(states="atmos:unknown")])
        raw = render(d).replace(b' states="atmos:unknown"', b"")
        path = write(d)
        with open(path, "wb") as f:
            f.write(raw)
        self.assertEqual(read_doc(path).links[0].states, "")

    def test_a_check_without_confirmed_reads_as_zero(self):
        d = movie_doc(links=[link(checks=[check("2026-12-21T15:30:00-07:00", confirmed=4)])])
        raw = render(d).replace(b' confirmed="4"', b"")
        path = write(d)
        with open(path, "wb") as f:
            f.write(raw)
        self.assertEqual(read_doc(path).links[0].checks[0].confirmed, 0)

    def test_show_doc_round_trips_through_xml(self):
        d = show_doc([Season(0, "Specials", [ep("S00E01")]),
                      Season(1, "Season 01", [ep("S01E01"), ep("S01E02-E03", abs="2")])],
                     [link(kind="season-pack", covers="S01", covers_from="file-list")],
                     extras=[ep("S01E90", title="Short")])
        derive(d)
        self.assertEqual(read_doc(write(d)), d)

    def test_the_new_show_attributes_are_written_only_when_set(self):
        plain = show_doc([Season(1, "Season 01", [ep("S01E01")])], [])
        for word in (b"cuts=", b"wanted=", b"listed="):
            self.assertNotIn(word, render(plain))
        doc = show_doc([Season(1, "Season 01", [ep("S01E00", listed="S00E03"),
                                                ep("S01E02", on_nas=False, missing="offloaded")])], [])
        doc.cuts, doc.wanted = "kept", "S01"
        back = read_doc(write(doc))
        self.assertEqual((back.cuts, back.wanted), ("kept", "S01"))
        self.assertEqual([(e.listed, e.missing) for e in back.seasons[0].episodes], [("S00E03", ""), ("", "offloaded")])
        self.assertEqual(render(back), render(doc))

    def test_a_film_version_says_when_it_is_off_the_nas(self):
        self.assertNotIn(b"on_nas=", render(movie_doc()))
        back = read_doc(write(movie_doc(versions=[version(), version(file="b.mkv", on_nas=False)])))
        self.assertEqual([v.on_nas for v in back.versions], [True, False])

    def test_writer_escapes_file_attr(self):
        d = movie_doc(versions=[version(file='A & B <x> "q" (2001) [1080p BluRay x264].mkv')])
        self.assertEqual(read_doc(write(d)).versions[0].file, 'A & B <x> "q" (2001) [1080p BluRay x264].mkv')

    def test_header_and_kodi_block_come_first(self):
        out = render(movie_doc())
        self.assertTrue(out.startswith(b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<movie>\n'
                                       b'  <title>Quiet Bay</title>\n  <year>2015</year>\n'))

    def test_foreign_elements_survive_a_rewrite(self):
        path = write(movie_doc())
        with open(path, "rb") as f:
            raw = f.read()
        raw = raw.replace(b"<year>", b"<plot>A <b>bold</b> plot &amp; more</plot>\n  <year>", 1)
        raw = raw.replace(b"</magnet>", b"<note who=\"owner\">keep me</note></magnet>", 1)
        with open(path, "wb") as f:
            f.write(raw)
        d = read_doc(path)
        again = read_doc(write(d))
        self.assertEqual(again.foreign, d.foreign)
        out = render(again)
        self.assertIn(b"<plot>A <b>bold</b> plot &amp; more</plot>", out)
        self.assertIn(b'<note who="owner">keep me</note>', out)

    def test_unreadable_file_raises_nfo_unreadable(self):
        path = write(movie_doc())
        for raw in (b"<movie><title>broken", b"<?xml version='1.0'?><episodedetails/>"):
            with open(path, "wb") as f:
                f.write(raw)
            with self.assertRaises(NfoUnreadable):
                read_doc(path)
        self.assertIsNone(read_doc(path + ".absent"))

    def test_a_kodi_only_nfo_reads_with_an_empty_magnet_block(self):
        path = write(movie_doc())
        with open(path, "wb") as f:
            f.write(b"<movie><title>Quiet Bay</title><year>2015</year><plot>p</plot></movie>")
        d = read_doc(path)
        self.assertEqual((d.title, d.year, d.versions, d.links, d.written), ("Quiet Bay", 2015, [], [], ""))
        self.assertEqual(len(d.foreign), 1)


class Keeps(unittest.TestCase):
    """Why a title must not be offloaded, and until when."""
    WATCHING = Keep("watching", "2027-04-20", "2027-08-20", "magnet")
    HARD = Keep("hard to get back", "2027-04-20", "", "magnet")

    def round_trip(self, doc):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.nfo")
            with open(p, "wb") as f:
                f.write(render(doc))
            return read_doc(p)

    def test_kept_is_one_question(self):
        show = ShowDoc(title="Example Show", keeps=[self.WATCHING])
        self.assertEqual(kept(show, "2027-08-20").reason, "watching")
        self.assertIsNone(kept(show, "2027-08-21"))
        self.assertIsNone(kept(ShowDoc(), "2027-08-20"))
        film = MovieDoc(title="Quiet Bay", keeps=[self.WATCHING, self.HARD])
        self.assertEqual(kept(film, "2031-01-01").reason, "hard to get back")

    def test_the_element_survives_writing_and_reading(self):
        for doc in (ShowDoc(title="Example Show", keeps=[self.WATCHING, self.HARD]), movie_doc()):
            text = render(doc).decode()
            self.assertEqual(self.round_trip(doc).keeps, doc.keeps)
            self.assertEqual(self.round_trip(doc).foreign, [])
            self.assertEqual("<keep" in text, bool(doc.keeps), "nothing is written for a title without one")
        self.assertIn('<keep reason="watching" start="2027-04-20" until="2027-08-20" by="magnet" />',
                      render(ShowDoc(keeps=[self.WATCHING])).decode())

    def test_an_older_services_copy_of_it_is_read_again(self):
        # An older service keeps an element it doesn't know word for word, after everything else in <magnet>.
        old = ShowDoc(title="Example Show", foreign=[("magnet", '<keep reason="watching" start="2027-04-20" until="2027-08-20" by="magnet" />')])
        self.assertEqual(self.round_trip(old).keeps, [self.WATCHING])


class Derive(unittest.TestCase):
    def test_covered_by_is_derived_and_ignores_a_stale_value(self):
        d = show_doc([Season(1, "Season 01", [ep("S01E02", covered_by="")]),
                      Season(2, "Season 02", [ep("S02E01", covered_by="L9")])],
                     [link(kind="season-pack", covers="S01")])
        derive(d)
        self.assertEqual([e.covered_by for s in d.seasons for e in s.episodes], ["L1", ""])

    def test_a_link_that_holds_a_file_of_exactly_this_size_covers_it_whatever_its_name(self):
        big = 300 * 1024 * 1024
        d = show_doc([Season(1, "Season 01", [ep("S01E01", size=big), ep("S01E02", size=big + 1)]), Season(2, "Season 02", [ep("S02E01", size=big)])],
                     [link(kind="season-pack", covers="S01", quality=Q720)])
        derive(d, files_of={H1: [["a.mkv", big], ["b.mkv", 5]]}.get)
        self.assertEqual([e.covered_by for s in d.seasons for e in s.episodes], ["L1", "", ""])
        derive(d, files_of={}.get)
        self.assertEqual([e.covered_by for s in d.seasons for e in s.episodes], ["", "", ""])

    def test_a_worse_pack_does_not_cover_a_better_file(self):
        d = show_doc([Season(1, "Season 01", [ep("S01E01")])],
                     [link(kind="season-pack", covers="S01", quality=Q720)])
        derive(d)
        self.assertEqual(d.seasons[0].episodes[0].covered_by, "")

    def test_abandoned_links_never_count(self):
        d = movie_doc(links=[link(status="abandoned")])
        derive(d)
        self.assertEqual((d.versions[0].covered_by, d.summary.links, d.summary.covered), ("", 0, 0))

    def test_movie_summary_and_trimmed_checks(self):
        checks = [check(f"2026-12-{day:02d}T10:00:00-07:00") for day in range(1, 11)]
        d = movie_doc(versions=[version(), version(file="Quiet Bay (2015) [720p].mkv", quality=Q720)],
                      links=[link(checks=checks), link(id="L2", quality=Q720)])
        derive(d)
        self.assertEqual([v.covered_by for v in d.versions], ["L1", "L1 L2"])
        self.assertEqual((d.summary.versions, d.summary.covered, d.summary.links, d.summary.checked,
                          d.summary.redownload), (2, 2, 2, "2026-12-10T10:00:00-07:00", None))
        self.assertEqual([c.at[8:10] for c in d.links[0].checks], ["10", "09", "08", "07", "06", "05", "04", "03"])

    def test_tv_summary_lists_uncovered_missing_and_weakest(self):
        d = show_doc([Season(0, "Specials", [ep("S00E01"), ep("S00E02")]),
                      Season(2, "Season 02", [ep("S02E01"), ep("S02E05", on_nas=False, quality=Quality())]),
                      Season(3, "Season 03", [ep("S03E01", on_nas=False, quality=Quality()),
                                              ep("S03E02", on_nas=False, missing="unconfirmed",
                                                 quality=Quality())])],
                     [link(kind="multi-season", covers="S02-S03"), link(id="L2", kind="episode", covers="S00E01")])
        derive(d)
        s = d.summary
        self.assertEqual((s.files, s.covered, s.missing, s.seasons, s.links), (3, 2, 2, 3, 2))
        self.assertEqual((s.uncovered, s.missing_keys, s.weakest), ("S00E02", "S02E05, S03E01", "Specials"))
        self.assertEqual([(x.files, x.covered, x.missing) for x in d.seasons], [(2, 1, 0), (1, 1, 1), (0, 0, 1)])

    def test_only_an_empty_missing_counts(self):
        doc = show_doc([Season(1, "Season 01", [ep("S01E01"), ep("S01E02", on_nas=False),
                                                ep("S01E03", on_nas=False, missing="unconfirmed"),
                                                ep("S01E04", on_nas=False, missing="offloaded")])], [])
        derive(doc)
        self.assertEqual((doc.summary.missing, doc.summary.missing_keys, doc.seasons[0].missing), (1, "S01E02", 1))

    def test_nothing_weak_when_everything_is_covered(self):
        d = show_doc([Season(1, "Season 01", [ep("S01E01")])], [link(kind="season-pack", covers="S01")])
        derive(d)
        self.assertEqual((d.summary.uncovered, d.summary.missing_keys, d.summary.weakest), ("", "", ""))


if __name__ == "__main__":
    unittest.main()
