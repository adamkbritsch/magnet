"""The search for a title the library has never had: there is no copy to compare with, so the rule itself says what a
good release is (L4 step 8). Made-up titles only."""
import unittest

from automatic.nfo import newtitle
from automatic.nfo.newtitle import Title, number, pick, targets, why_not
from automatic.nfo.search import by_name, search_jobs
from automatic.nfo.types import Candidate, Check

GB = 10 ** 9
HOUR = 3600
FILM = Title("movie", "A Film", 2019, seconds=2 * HOUR, imdb="tt0000001")
SHOW = Title("show", "Example Show", 2019, seconds=HOUR, seasons=((1, 10), (2, 10)), shared=False)


def cand(name, seeders=20, size=20 * GB, h=None):
    return Candidate(name, h or f"{abs(hash(name)):040x}"[:40], None, seeders, 0, size, None, "site")


def film(rest, **kw):
    return cand(f"A.Film.2019.{rest}", **kw)


def show(rest, **kw):
    return cand(f"Example.Show.{rest}", **{"size": 60 * GB, **kw})


def names(picked):
    return [c.name for c in picked]


class Case(unittest.TestCase):
    def refused(self, title, why, *cands, season=None):
        for c in cands:
            self.assertEqual(why_not(title, c, season), why, c.name)

    def fine(self, title, *cands, season=None):
        self.refused(title, "", *cands, season=season)

    def in_order(self, title, *cands, season=None):
        for given in (cands, cands[::-1]):
            self.assertEqual(names(newtitle.rank(title, given, season)), names(cands))


class WhatIsGood(Case):
    def test_web_dl_and_bluray_at_1080p_and_2160p(self):
        self.fine(FILM, film("2160p.WEB-DL.DV.HDR.H.265-GRP"), film("1080p.WEB-DL.H.264-GRP"), film("1080p.BluRay.x264-GRP"),
                  film("2160p.UHD.BluRay.REMUX.HDR.HEVC-GRP", size=55 * GB))

    def test_a_lower_resolution_or_source_is_refused(self):
        self.refused(FILM, "resolution", film("720p.WEB-DL.H.264-GRP"))
        self.refused(FILM, "source", film("1080p.WEBRip.x264-GRP"), film("1080p.HDTV.x264-GRP"))

    def test_a_name_that_leaves_out_resolution_or_source_is_refused(self):
        self.refused(FILM, "resolution", film("WEB-DL.H.264-GRP"))
        self.refused(FILM, "source", film("1080p.x264-GRP"))

    def test_everything_the_matcher_never_takes(self):
        self.refused(FILM, "bad source", film("1080p.HDCAM.x264-GRP"), film("1080p.BluRay.HC.x264-GRP"))
        self.refused(FILM, "3D", film("1080p.3D.BluRay.x264-GRP"))
        self.refused(FILM, "upscaled", film("2160p.WEB-DL.AI.Upscaled.H.265-GRP"))
        self.refused(FILM, "fps", film("2160p.WEB-DL.60fps.H.265-GRP"))
        self.refused(FILM, "edition", film("Fan.Edit.1080p.BluRay.x264-GRP"), film("Extended.1080p.BluRay.x264-GRP"))

    def test_an_imax_version_is_the_same_film(self):
        self.fine(FILM, film("IMAX.2160p.WEB-DL.DV.HDR.H.265-GRP"))
        self.refused(FILM, "edition", film("IMAX.Extended.2160p.WEB-DL.DV.HDR.H.265-GRP"))
        self.assertEqual(number(FILM, [(film("IMAX.2160p.WEB-DL.H.265-GRP"), checks(80), True)]), 99)

    def test_another_title_or_year_is_refused(self):
        self.refused(FILM, "title", cand("Another.Film.2019.1080p.WEB-DL.H.264-GRP"))
        self.refused(FILM, "year", cand("A.Film.2010.1080p.WEB-DL.H.264-GRP"))

    def test_a_title_that_may_be_another_one_is_refused(self):
        """Nothing here can settle it: there is no copy whose length or ids it could be held against."""
        self.refused(FILM, "identity", cand("A.Film.2020.1080p.WEB-DL.H.264-GRP"))
        shared = Title("show", "Example Show", 2019, seconds=HOUR, seasons=((1, 10),), shared=True)
        self.refused(shared, "identity", show("S01.1080p.WEB-DL.H.264-GRP"), season=1)
        self.fine(shared, cand("Example.Show.2019.S01.1080p.WEB-DL.H.264-GRP", size=30 * GB), season=1)

    def test_nobody_sharing_it_is_refused(self):
        self.refused(FILM, "seeders", film("1080p.WEB-DL.H.264-GRP", seeders=1))


class Audio(Case):
    KOREAN = Title("movie", "A Film", 2019, language="ko", seconds=2 * HOUR)

    def test_the_original_language_must_be_on_offer(self):
        self.refused(FILM, "language", film("ITA.1080p.WEB-DL.H.264-GRP"))
        self.fine(FILM, film("ITA.ENG.1080p.WEB-DL.H.264-GRP"), film("MULTi.1080p.WEB-DL.H.264-GRP"))
        self.refused(self.KOREAN, "language", film("ENG.1080p.WEB-DL.H.264-GRP"))
        self.fine(self.KOREAN, film("KOREAN.1080p.WEB-DL.H.264-GRP"), film("1080p.WEB-DL.H.264-GRP"))

    def test_a_dub_that_names_no_original_is_refused(self):
        self.refused(self.KOREAN, "language", film("DUBBED.1080p.WEB-DL.H.264-GRP"))
        self.refused(FILM, "language", film("DUBBED.1080p.WEB-DL.H.264-GRP"))


class Size(Case):
    def test_far_too_small_for_its_running_time(self):
        self.refused(FILM, "too small", film("1080p.WEB-DL.H.264-GRP", size=GB), film("2160p.WEB-DL.H.265-GRP", size=5 * GB))
        self.fine(FILM, film("1080p.WEB-DL.H.264-GRP", size=3 * GB), film("2160p.WEB-DL.H.265-GRP", size=10 * GB))

    def test_a_season_is_measured_over_its_episodes(self):
        self.refused(SHOW, "too small", show("S01.1080p.WEB-DL.H.264-GRP", size=5 * GB), season=1)
        self.fine(SHOW, show("S01.1080p.WEB-DL.H.264-GRP", size=12 * GB), season=1)
        self.refused(SHOW, "too small", show("S01-S02.1080p.WEB-DL.H.264-GRP", size=12 * GB), season=1)

    def test_no_film_over_60_gb_and_no_season_over_100(self):
        self.fine(FILM, film("2160p.UHD.BluRay.REMUX.HDR.HEVC-GRP", size=60 * GB))
        self.refused(FILM, "too big", film("2160p.UHD.BluRay.REMUX.HDR.HEVC-GRP", size=61 * GB))
        self.fine(SHOW, show("S01.2160p.WEB-DL.H.265-GRP", size=100 * GB),
                  show("S01-S02.2160p.WEB-DL.H.265-GRP", size=190 * GB), season=1)
        self.refused(SHOW, "too big", show("S01.2160p.WEB-DL.H.265-GRP", size=101 * GB), season=1)

    def test_an_unknown_size_or_running_time_refuses_nothing(self):
        self.fine(FILM, film("1080p.WEB-DL.H.264-GRP", size=None))
        self.fine(Title("movie", "A Film", 2019), film("1080p.WEB-DL.H.264-GRP", size=GB))


class Order(Case):
    def test_films_2160p_web_dl_then_remux_then_1080p(self):
        self.in_order(FILM, film("2160p.WEB-DL.DV.HDR.H.265-GRP", seeders=9), film("2160p.WEB-DL.HDR.H.265-GRP", seeders=50),
                      film("2160p.WEB-DL.H.265-GRP", seeders=90), film("2160p.UHD.BluRay.REMUX.DV.HDR.HEVC-GRP", size=55 * GB, seeders=200),
                      film("2160p.UHD.BluRay.x265.HDR-GRP", seeders=300), film("1080p.BluRay.x264-GRP", seeders=400),
                      film("1080p.WEB-DL.H.264-GRP", seeders=300))

    def test_shows_a_well_shared_2160p_web_dl_else_1080p(self):
        self.in_order(SHOW, show("S01.2160p.WEB-DL.H.265-GRP", seeders=5), show("S01.1080p.BluRay.x264-GRP", seeders=80),
                      show("S01.1080p.WEB-DL.H.264-GRP", seeders=40), show("S01.2160p.WEB-DL.DV.H.265-OTHER", seeders=4), season=1)

    def test_no_2160p_remux_for_a_show(self):
        self.refused(SHOW, "order", show("S01.2160p.UHD.BluRay.REMUX.HDR.HEVC-GRP", size=90 * GB), season=1)

    def test_few_sharing_goes_after_many_of_the_same_kind(self):
        self.in_order(FILM, film("2160p.WEB-DL.HDR.H.265-GRP", seeders=5), film("2160p.WEB-DL.DV.HDR.H.265-GRP", seeders=4))

    def test_what_the_name_leaves_open_goes_after_what_it_says(self):
        """A plain WEB may be a WEB-DL or a WEBRip."""
        self.in_order(FILM, film("2160p.WEB-DL.HDR.H.265-GRP", seeders=9), film("2160p.WEB.HDR.H265-GRP", seeders=90, size=9 * GB))

    def test_imax_goes_before_the_same_without(self):
        self.in_order(FILM, film("2160p.WEB-DL.DV.HDR.H.265-GRP", seeders=9), film("IMAX.2160p.WEB-DL.HDR.H.265-GRP", seeders=9),
                      film("2160p.WEB-DL.HDR.H.265-GRP", seeders=90))

    def test_english_subtitles_in_the_name_go_first_when_the_audio_is_not_english(self):
        """Within a line of the order: a small 1080p one that says so doesn't pass a 2160p WEB-DL, whose name never does."""
        for said in ("ESub", "ESubs", "Eng.Subs", "English.Subtitles", "MSubs", "Multi.Subs", "MultiSub"):
            self.in_order(Audio.KOREAN, film("KOREAN.2160p.WEB-DL.HDR.H.265-GRP"), film(f"KOREAN.1080p.WEB-DL.{said}.H.264-GRP", seeders=5),
                          film("KOREAN.1080p.WEB-DL.H.264-GRP", seeders=90))
        self.in_order(FILM, film("1080p.WEB-DL.H.264-GRP", seeders=90), film("1080p.WEB-DL.ESub.H.264-GRP", seeders=5))

    def test_a_season_of_its_own_goes_before_a_pack_with_more(self):
        self.in_order(SHOW, show("S01.1080p.WEB-DL.H.264-GRP", seeders=9), show("S01-S02.1080p.WEB-DL.H.264-GRP", seeders=90), season=1)


class Seasons(Case):
    def test_only_what_holds_the_whole_season(self):
        self.refused(SHOW, "season", show("S02.1080p.WEB-DL.H.264-GRP"), show("S01E01.1080p.WEB-DL.H.264-GRP", size=3 * GB),
                     show("1080p.WEB-DL.H.264-GRP"), season=1)
        self.fine(SHOW, show("S01-S02.1080p.WEB-DL.H.264-GRP"), season=2)

    def test_a_complete_series_holds_every_season(self):
        whole = show("COMPLETE.SERIES.1080p.WEB-DL.H.264-GRP")
        self.fine(SHOW, whole, season=1)
        self.fine(SHOW, whole, season=2)


class Picking(Case):
    def test_five_at_most_the_best_first_then_other_groups(self):
        many = [film(f"2160p.WEB-DL.DV.HDR.H.265-{g}", seeders=n, h=f"{n:040x}")
                for g, n in (("AAA", 90), ("AAA", 80), ("BBB", 70), ("AAA", 60), ("CCC", 50), ("AAA", 40))]
        self.assertEqual([c.seeders for c in pick(FILM, many)], [90, 70, 50, 80, 60])

    def test_nothing_on_the_list_of_fakes(self):
        c = film("1080p.WEB-DL.H.264-GRP")
        self.assertEqual(pick(FILM, [c], excluded={c.infohash}), [])


class Searching(Case):
    def queries(self, title):
        jobs = search_jobs(by_name(targets(title)), lambda: "id")
        return [(i["query"], i.get("imdb")) for j in jobs for i in j["items"]]

    def test_a_film_is_asked_for_in_both_resolutions(self):
        self.assertEqual(self.queries(FILM), [("A Film 2019 2160p", "tt0000001"), ("A Film 2019 1080p", "tt0000001")])

    def test_a_show_is_asked_for_season_by_season(self):
        self.assertEqual([q for q, _ in self.queries(SHOW)], ["Example Show S01", "Example Show S02"])

    def test_a_show_with_a_second_name_is_asked_for_by_both(self):
        both = Title("show", "Example Show", 2019, seasons=((1, 10),), also="Voorbeeld")
        self.assertEqual([q for q, _ in self.queries(both)], ["Example Show S01", "Voorbeeld S01"])


def checks(seeders, trackers=3):
    return [Check("2026-12-23T00:00:00+00:00", seeders, 0, 0, trackers, "scrape", trackers)]


class Number(Case):
    """How sure it is that the title could come back, 0 to 100, as for a title in the library."""

    def test_a_link_whose_files_nobody_read_counts_half(self):
        c = film("1080p.WEB-DL.H.264-GRP")
        self.assertEqual(number(FILM, [(c, checks(80), True)]), 99)
        self.assertEqual(number(FILM, [(c, checks(80), False)]), 50)

    def test_what_a_name_leaves_open_counts_half(self):
        c = cand("A.Film.2019.1080p.WEB-DL.H.264-GRP")
        korean = Title("movie", "A Film", 2019, language="ko", seconds=2 * HOUR)
        self.assertEqual(number(korean, [(c, checks(80), True)]), 50)

    def test_a_show_needs_a_link_for_every_season(self):
        one, two = show("S01.1080p.WEB-DL.H.264-AAA"), show("S02.1080p.WEB-DL.H.264-BBB")
        self.assertEqual(number(SHOW, [(one, checks(80), True)]), 0)
        self.assertEqual(number(SHOW, [(one, checks(80), True), (two, checks(80), True)]), 98)
        self.assertEqual(number(SHOW, [(show("S01-S02.1080p.WEB-DL.H.264-AAA"), checks(80), True)]), 99)

    def test_a_complete_series_counts_once_its_files_are_read(self):
        whole = show("COMPLETE.SERIES.1080p.WEB-DL.H.264-GRP")
        self.assertEqual(number(SHOW, [(whole, checks(80), False)]), 0)
        self.assertEqual(number(SHOW, [(whole, checks(80), True)]), 99)

    def test_its_checks_say_how_many_share_it_not_the_site(self):
        c = film("1080p.WEB-DL.H.264-GRP", seeders=1)
        self.assertEqual(number(FILM, [(c, checks(80), True)]), 99)
        self.assertLess(number(FILM, [(film("1080p.WEB-DL.H.264-GRP"), checks(0), True)]), 10)

    def test_what_the_rule_refuses_counts_nothing(self):
        self.assertEqual(number(FILM, [(film("720p.WEB-DL.H.264-GRP"), checks(80), True)]), 0)
        self.assertEqual(number(FILM, []), 0)


if __name__ == "__main__":
    unittest.main()
