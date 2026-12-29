"""A show's real episodes: from Sonarr or TVmaze, in Plex's order, and applied to its tvshow.nfo
(made-up titles only)."""
import datetime
import json
import os
import unittest
from dataclasses import replace

from automatic.nfo.doc import Episode, MadeFrom, Quality, Season, ShowDoc, UniqueId, derive
from automatic.nfo.episodes import (EpisodeList, Held, Listed, ListUnavailable, TVMaze, align, apply_list, from_sonarr,
                                    from_tvmaze, named_title, same_show)
from automatic.nfo.release import parse_release

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "tvmaze")
NOW = 1_800_000_000.0
SERIES = {"id": 7, "title": "Example Show", "tvdbId": 100001, "runtime": 44, "path": "/tv/Example Show"}


class StubSonarr:
    """`episode` and `episodefile` of one series. eps: (season, number, runtime) and more fields."""

    def __init__(self, eps, files=()):
        self.eps, self.files, self.calls = eps, list(files), []

    def get(self, path, **params):
        self.calls.append((path, params))
        if path == "episodefile":
            return self.files
        return [{"seasonNumber": s, "episodeNumber": n, "runtime": r, "title": f"T{s}x{n}",
                 "airDate": f"2009-0{s + 1}-{n:02d}", **(more[0] if more else {})} for s, n, r, *more in self.eps]


def _saved(name):
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


class Web:
    """TVmaze's three endpoints from the saved JSON; `answers` overrides a path's (status, body)."""

    def __init__(self, answers=None):
        self.answers, self.urls = answers or {}, []

    def __call__(self, url):
        path = url.replace("https://api.tvmaze.com", "")
        self.urls.append(path)
        for start, got in self.answers.items():
            if path.startswith(start):
                return got
        if path.startswith("/lookup/shows"):
            return 200, _saved("lookup.json")
        if path == "/shows/9001/episodes?specials=1":
            return 200, _saved("episodes.json")
        return 404, b"{}"


def tvmaze(web, clock=None, sleep=lambda s: None):
    return TVMaze(get=web, clock=clock or (lambda: NOW), sleep=sleep)


class Sources(unittest.TestCase):
    def kinds(self, lst):
        return [(e.key, e.kind, e.confirmed) for e in lst.episodes]

    def test_sonarr_list_keys_regulars_and_types_specials_by_runtime(self):
        lst = from_sonarr(StubSonarr([(1, 1, 44), (1, 2, 44), (0, 1, 40), (0, 2, 5), (0, 3, None), (0, 4, 0)]),
                          SERIES, NOW)
        self.assertEqual((lst.source, lst.usual_runtime), ("sonarr", 44))
        self.assertEqual(self.kinds(lst), [("S01E01", "regular", True), ("S01E02", "regular", True),
                                           ("S00E01", "special", True), ("S00E02", "extra", True),
                                           ("S00E03", "special", False), ("S00E04", "special", False)])

    def test_specials_are_unconfirmed_when_the_shows_runtime_is_unknown(self):
        lst = from_sonarr(StubSonarr([(0, 1, 40)]), {**SERIES, "runtime": 0}, NOW)
        self.assertEqual(self.kinds(lst), [("S00E01", "special", False)])

    def test_sonarr_list_carries_its_file_and_runtime(self):
        path = "/tv/Example Show/Season 01/Example Show - S01E01.mkv"
        lst = from_sonarr(StubSonarr([(1, 1, 47, {"episodeFileId": 3, "absoluteEpisodeNumber": 1}),
                                      (1, 2, 0, {"episodeFileId": 0, "airDate": None})],
                                     files=[{"id": 3, "path": path}]), SERIES, NOW)
        one, two = lst.episodes
        self.assertEqual((one.file, one.runtime, one.abs, one.title, one.aired),
                         (path, 47, 1, "T1x1", "2009-02-01"))
        self.assertEqual((two.file, two.runtime, two.abs, two.aired), ("", None, None, ""))

    def test_tvmaze_list_from_saved_json(self):
        lst = from_tvmaze(tvmaze(Web()), {"tvdb": "100001"}, NOW)
        self.assertEqual((lst.source, lst.usual_runtime), ("tvmaze", 44))
        got = self.kinds(lst)
        self.assertEqual(len(got), 8, "the special with no air date can't be keyed")
        for want in (("S02E03", "regular", True), ("2009-12-24", "special", False), ("2010-03-01", "extra", False)):
            self.assertIn(want, got)
        special = next(e for e in lst.episodes if e.key == "2009-12-24")
        self.assertEqual((special.season, special.number), (0, None))

    def test_tvmaze_falls_back_to_the_imdb_id(self):
        web = Web({"/lookup/shows?thetvdb": (404, b"")})
        self.assertEqual(from_tvmaze(tvmaze(web), {"tvdb": "100001", "imdb": "tt0000002"}, NOW).source, "tvmaze")
        self.assertEqual(web.urls[:2], ["/lookup/shows?thetvdb=100001", "/lookup/shows?imdb=tt0000002"])

    def test_tvmaze_paces_calls(self):
        t, slept = [NOW], []

        def sleep(s):
            slept.append(round(s, 3))
            t[0] += s
        api = tvmaze(Web(), clock=lambda: t[0], sleep=sleep)
        api.show("100001", "")
        t[0] += 0.25
        api.episodes(9001)
        self.assertEqual(slept, [0.75], "at most one call a second")

    def test_tvmaze_raises_when_it_cannot_answer(self):
        def down(url):
            raise TimeoutError("timed out")
        for get in (Web({"/lookup": (429, b"")}), Web({"/lookup": (503, b"")}), Web({"/lookup": (200, b"<html>")}), down):
            with self.assertRaises(ListUnavailable):
                from_tvmaze(tvmaze(get), {"tvdb": "100001"}, NOW)

    def ended(self, status, *aired):
        """What Sonarr's list and TVmaze's say of a show with this status and these air dates."""
        sonarr = from_sonarr(StubSonarr([(1, n, 44, {"airDate": d}) for n, d in enumerate(aired, 1)]),
                             {**SERIES, **({"status": status} if status else {})}, NOW)
        show = {**json.loads(_saved("lookup.json")), **({"status": status.title()} if status else {})}
        eps = [{"name": "", "season": 1, "number": n, "type": "regular", "airdate": d or "", "runtime": 44}
               for n, d in enumerate(aired, 1)]
        web = Web({"/lookup": (200, json.dumps(show).encode()), "/shows/9001/episodes": (200, json.dumps(eps).encode())})
        return sonarr.ended, from_tvmaze(tvmaze(web), {"tvdb": "100001"}, NOW).ended

    def test_a_list_says_whether_its_show_has_ended(self):
        self.assertEqual(self.ended("ended", "2011-01-03", None), (True, True), "an episode with no date brings nothing")
        for status in ("continuing", "upcoming", "running", "to be determined", "deleted", ""):
            self.assertEqual(self.ended(status, "2011-01-03"), (False, False), status)

    def test_an_ended_show_with_a_new_date_is_running_until_that_day_is_over_everywhere(self):
        day = lambda ago: datetime.datetime.fromtimestamp(NOW - ago * 86400, datetime.timezone.utc).strftime("%Y-%m-%d")
        self.assertEqual([self.ended("ended", "2011-01-03", day(ago)) for ago in (-20, 0, 1, 2)],
                         [(False, False), (False, False), (False, False), (True, True)])

    def test_a_daily_show_is_keyed_by_air_date(self):
        eps = [{"name": "Monday", "season": 2020, "number": None, "type": "regular", "airdate": "2020-01-06", "runtime": 30}]
        web = Web({"/shows/9001/episodes": (200, json.dumps(eps).encode())})
        lst = from_tvmaze(tvmaze(web), {"tvdb": "100001"}, NOW)
        self.assertEqual(self.kinds(lst), [("2020-01-06", "regular", True)])

    def test_unknown_show_gives_no_list(self):
        web = Web({"/lookup": (404, b"")})
        self.assertIsNone(from_tvmaze(tvmaze(web), {"tvdb": "1", "imdb": "tt1"}, NOW))
        self.assertIsNone(from_tvmaze(tvmaze(web), {}, NOW))


def row(key, title="", aired="", kind="regular", confirmed=True, runtime=44, file="", number=0, season=None):
    """One listed episode; its season and number come from its key."""
    if key[0] == "S":
        season, number = int(key[1:3]), int(key[4:])
    return Listed(key, season or 0, number or None, None, title, aired, runtime, kind, confirmed, file=file)


def listing(*rows, source="sonarr"):
    return EpisodeList(source, "2026-12-22T00:00:00+00:00", 44, tuple(rows))


def on_nas(key, title="", aired="", file="", named=""):
    """One episode a file holds, with Plex's title and date for it; named: the title in its own name."""
    file = file or f"Example Show - {key}{' - ' * bool(named)}{named} [1080p].mkv"
    if key[0] != "S":
        return Held(None, None, key, title, aired, file)
    return Held(int(key[1:3]), int(key[4:]), "", title, aired, file)


class SameShow(unittest.TestCase):
    def same(self, series, title="Example Show", year=2009, **ids):
        return same_show(series, ShowDoc(title=title, year=year, ids=[UniqueId(t, v) for t, v in ids.items()]))

    def test_an_id_both_have_decides(self):
        series = {"title": "Example Show", "year": 2009, "tvdbId": 99, "imdbId": "tt9900001", "tmdbId": 0}
        self.assertTrue(self.same(series, title="Another Name", year=1990, tvdb="99"))
        self.assertTrue(self.same(series, tvdb="100", imdb="tt9900001"), "one that agrees is enough")
        self.assertFalse(self.same(series, tvdb="100"), "the same name and year, but another show")
        self.assertFalse(self.same(series, tvdb="100", imdb="tt9900002"))

    def test_with_no_id_to_compare_title_and_year_must_both_agree(self):
        series = {"title": "The Example Show (2009)", "year": 2009, "tvdbId": 99}
        self.assertTrue(self.same(series, imdb="tt9900001"), "Sonarr has no IMDb id for it")
        self.assertTrue(self.same(series, year=2010), "a year one off is the same show")
        self.assertFalse(self.same(series, year=2004), "the same name, another year")
        self.assertFalse(self.same(series, title="Example Show Two"))
        self.assertFalse(self.same(series, year=None))
        self.assertFalse(self.same({"title": "", "year": 2009}, title=""))
        self.assertTrue(self.same({"title": "42", "year": 2009}, title="42"), "a show can be named by a number")


class Align(unittest.TestCase):
    def keys(self, lst):
        return [(e.key, e.listed, e.confirmed) for e in lst.episodes]

    def test_the_same_number_with_another_spelling_of_the_title_is_the_same_episode(self):
        got = align(listing(row("S01E01", "Café & Co.", "2010-01-04"), row("S01E02", "Homeward", "2010-01-11"),
                            row("S01E03", "The Long Road", "2010-01-18")),
                    [on_nas("S01E01", "The Cafe and Co", "2011-05-01"), on_nas("S01E02", "Going Home", "2010-01-12")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", True), ("S01E03", "", True)])

    def test_a_special_plex_files_under_its_season_is_found_by_title_and_date(self):
        got = align(listing(row("S00E03", "The Winter Special", "2010-12-26", "special"), row("S02E01", "Fresh Start", "2010-09-06")),
                    [on_nas("S02E00", "The Winter Special", "2010-12-25"), on_nas("S02E01", "Fresh Start", "2010-09-06")])
        self.assertEqual(self.keys(got), [("S02E00", "S00E03", True), ("S02E01", "", True)])

    def test_a_title_alone_does_not_move_an_episode(self):
        got = align(listing(row("S01E01", "Homecoming", "2010-01-04"), row("S03E01", "Arrival", "2012-01-04")),
                    [on_nas("S03E05", "Homecoming", "2012-02-01")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S03E01", "", True)], "a year apart: another episode")

    def test_a_title_in_the_files_own_name_comes_before_plexs(self):
        got = align(listing(row("2016-08-19", "Sports Day", "2016-08-19", "special"), row("S02E01", "Walkout", "2016-09-22"),
                            row("S02E02", "First Shift", "2016-09-29"), row("S02E03", "Pins & Needles", "2016-10-06")),
                    [on_nas("S02E01", "Sports Day", "2016-08-19", named="Walkout"),        # Plex counts the special as the first
                     on_nas("S02E02", "Walkout", "2016-09-22", named="First Shift")])
        self.assertEqual(self.keys(got), [("2016-08-19", "", True), ("S02E01", "", True), ("S02E02", "", True), ("S02E03", "", True)])

    def test_a_title_in_the_files_own_name_comes_before_its_number_and_sonarrs_record(self):
        f = "Season 05/Example Show - S05E02 - The Idle Day [1080p].mkv"
        rows = (row("S05E02", "The Repeat", "2016-09-05", file=f), row("S05E04", "The Idle Day", "2016-09-15"))
        for plex in (("The Repeat", "2016-09-05"), ("", "")):
            got = align(listing(*rows), [on_nas("S05E02", *plex, file=f)])
            self.assertEqual(self.keys(got), [("2016-09-05", "S05E02", False), ("S05E02", "S05E04", True)])

    def test_sonarrs_record_does_not_take_what_another_files_name_settled(self):
        other = "Season 05/Example Show - S05E04 [1080p].mkv"
        got = align(listing(row("S05E02", "The Repeat", "2016-09-05"), row("S05E04", "The Idle Day", "2016-09-15", file=other)),
                    [on_nas("S05E02", "The Repeat", "2016-09-05", named="The Idle Day"), on_nas("S05E04", file=other)])
        self.assertEqual(self.keys(got), [("2016-09-05", "S05E02", False), ("S05E02", "S05E04", True)])

    def test_sonarrs_record_still_places_the_second_episode_of_a_file_named_after_its_first(self):
        f = "Season 01/Example Show - S01E01 - Alpha.mkv"
        got = align(listing(row("S01E01", "Alpha", "2010-01-04", file=f), row("S01E02", "Bravo", "2010-01-04", file=f)),
                    [on_nas("S01E01", "Alpha", "2010-01-04", file=f)])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E01", "S01E02", True)])

    def test_a_file_of_two_episodes_is_not_named_after_one(self):
        f = "Season 01/Example Show - S01E01-E02 - Bravo.mkv"
        got = align(listing(row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Bravo", "2010-01-04")),
                    [on_nas("S01E01", file=f), on_nas("S01E02", file=f)])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", True)])

    def test_a_named_title_that_fits_no_row_or_two_settles_nothing(self):
        rows = (row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Alpha", "2010-01-11"), row("S01E03", "Charlie", "2010-01-18"))
        got = align(listing(*rows), [on_nas("S01E02", "Alpha", "2010-01-11", named="Alpha"), on_nas("S01E03", "Charlie", "2010-01-18", named="Delta")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", True), ("S01E03", "", True)])

    def test_a_title_of_many_digits_is_a_title(self):
        rows = (row("S01E14", "10110111", "1988-02-01"), row("S01E15", "Long Night", "1988-02-08"))
        got = align(listing(*rows), [on_nas("S01E15", "Long Night", "1988-02-08", named="10110111")])
        self.assertEqual(self.keys(got), [("S01E15", "S01E14", True), ("1988-02-08", "S01E15", False)])

    def test_a_year_right_after_the_title_in_a_name_is_not_part_of_it(self):
        rows = (row("S00E01", "The Short One", "2007-11-27", "special"), row("S00E02", "Harbour Day", "2007-11-27", "special"))
        got = align(listing(*rows), [on_nas("S00E01", "The Short One", "2007-11-27", file="Specials/Example.Show.S00E01.Harbour.Day.2007.1080p.WEB-DL.mkv")])
        self.assertEqual(self.keys(got), [("2007-11-27", "S00E01", False), ("S00E01", "S00E02", True)])

    def test_a_title_that_ends_with_a_year_or_is_one_keeps_it(self):
        rows = (row("S01E01", "Harbour", "2010-01-04"), row("S01E02", "Harbour 1999", "2010-01-11"), row("S01E03", "1893", "2010-01-18"),
                row("S01E04", "Bravo", "2010-01-25"))
        got = align(listing(*rows), [on_nas("S01E01", named="Harbour 1999"), on_nas("S01E04", named="1893")])
        self.assertEqual([(e.title, e.key) for e in got.episodes if e.listed and e.confirmed], [("Harbour 1999", "S01E01")])
        self.assertEqual({e.title: e.key for e in got.episodes}["1893"], "S01E03", "four digits alone are no title")

    def test_two_files_named_after_one_episode_place_only_the_first(self):
        rows = (row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Bravo", "2010-01-11"))
        got = align(listing(*rows), [on_nas("S01E01", named="Alpha"), on_nas("S01E02", named="Alpha")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", True)])

    def test_the_title_in_a_files_name(self):
        for name, title in (("Example Show - S01E23 - Paper Thin [1080p BluRay x265]-GRP", "Paper Thin"),
                            ("Example.Show.S03E09.To.Paint.a.Fence.2160p.ATVP.WEB-DL.DDP5.1", "To Paint a Fence"),
                            ("Example Show (2005) - S07E12 - The Lanterns (1080p BluRay)", "The Lanterns"),
                            ("Example_Show_S01E04_Kestrel", "Kestrel"), ("Example Show 2x05 Harbour Day", "Harbour Day"),
                            ("27 Letters On the Door", "Letters On the Door"), ("Example Show S02 E01 Arrival", "Arrival"),
                            ("Example Show - S01E05-E06 - Alpha and Bravo", "Alpha and Bravo"),
                            ("Example Show - S02E12 - Stand Off (2) [720p]", "Stand Off (2)"),
                            ("Example Show S06E04 Harbour Day Part 2 HDTV", "Harbour Day Part 2"),
                            ("Example Show (2005) - S07E22 - Cloud Kings HDR10 DV upscaled", "Cloud Kings"),
                            ("Example Show - S01E15 - 10110111 [1080p]", "10110111"),
                            ("Example Show - S01E02 - Harbour Day{edition-First Order} [1080p]", "Harbour Day"),
                            ("Example Show - S01E02 [1080p]", ""), ("Example Show S01E02 1080p WEB-DL", ""), ("Example Show", ""),
                            ("Example Show - 2011-01-03 - Monday", "Monday")):
            with self.subTest(name):
                self.assertEqual(named_title(f"Season 01/{name}.mkv"), title)

    def test_two_swapped_episodes_are_both_present(self):
        got = align(listing(row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Bravo", "2010-01-04")),
                    [on_nas("S01E01", "Bravo", "2010-01-04"), on_nas("S01E02", "Alpha", "2010-01-04")])
        self.assertEqual(self.keys(got), [("S01E02", "S01E01", True), ("S01E01", "S01E02", True)])

    def test_a_file_that_is_another_episode_leaves_the_listed_one_unconfirmed(self):
        got = align(listing(row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Bravo", "2010-01-11"),
                            row("S01E03", "Charlie", "")),
                    [on_nas("S01E01", "Alpha", "2010-01-04"), on_nas("S01E02", "Unaired Pilot", "2009-06-01"),
                     on_nas("S01E03", "Something Else", "2009-06-08")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("2010-01-11", "S01E02", False)],
                         "its number is taken: known by its date, or left out when it has none")

    def test_a_story_in_more_parts_here_than_in_the_list_gets_no_title_and_no_date(self):
        """Which half of the list's long part a file is, nobody says. Its number is another story's in the list, and
        Plex's date for it follows that number."""
        days = ["2010-01-04", "2010-01-11", "2010-01-18", "2010-01-25"]
        night = [row("S01E03", "Long Night, Part One", days[2]), row("S01E04", "Long Night, Part Two", days[3])]
        for rows, said in (([row("S01E01", "Quiet Harbour, Part One", days[0]), row("S01E02", "Quiet Harbour, Part Two", days[1])],
                            "Quiet Harbour: Part {}"),
                           ([row("S01E01", "Quiet Harbour", days[0]), row("S01E02", "Quiet Harbour (2)", days[1])], "Harbour {}"),
                           ([row("S01E01", "Quiet Harbour, Parts 1 & 2", days[0]), row("S01E02", "Quiet Harbour (Parts 3 and 4)", days[1])], "")):
            with self.subTest(rows=[r.title for r in rows]):
                files = [on_nas(f"S01E0{n}", said.format(word), day, named=f"Quiet Harbour ({n})")
                         for n, (word, day) in enumerate(zip(("One", "Two", "Three", "Four"), days), 1)]
                files += [on_nas("S01E05", "Long Night (1)", days[2], named="Long Night (1)"),
                          on_nas("S01E06", "Long Night (2)", days[3], named="Long Night (2)")]
                got = align(listing(*rows, *night), files)
                self.assertEqual([(r.key, r.title, r.aired) for r in got.episodes],
                                 [("S01E01", "", ""), ("S01E02", "", ""),
                                  ("S01E05", "Long Night, Part One", days[2]), ("S01E06", "Long Night, Part Two", days[3])])

    def test_a_story_in_as_many_parts_here_as_in_the_list_keeps_its_titles(self):
        rows = [row("S01E01", "Quiet Harbour, Part One", "2010-01-04"), row("S01E02", "Quiet Harbour, Part Two", "2010-01-11")]
        got = align(listing(*rows), [on_nas("S01E01", "Quiet Harbour (1)", "2010-01-04", named="Quiet Harbour (1)"),
                                     on_nas("S01E01", "Quiet Harbour (1)", "2010-01-04", named="Quiet Harbour (1) (Long Version)"),
                                     on_nas("S01E02", "Quiet Harbour (2)", "2010-01-11", named="Quiet Harbour (2)")])
        self.assertEqual(list(got.episodes), rows)

    def test_a_bare_number_at_the_end_of_a_listed_title_is_a_part_too(self):
        for second in ("Quiet Harbour II", "Quiet Harbour 2"):
            with self.subTest(second=second):
                rows = [row("S01E09", "Quiet Harbour", "2010-01-04"), row("S02E01", second, "2010-09-06")]
                got = align(listing(*rows), [on_nas("S01E09", "Quiet Harbour (1)", "2010-01-04", named="Quiet Harbour Part 1"),
                                             on_nas("S02E01", "Quiet Harbour (2)", "2010-09-06", named="Quiet Harbour Part 2")])
                self.assertEqual(list(got.episodes), rows)

    def test_one_date_for_a_whole_season_does_not_hide_a_shifted_order(self):
        day = "2020-05-01"
        got = align(listing(row("S01E01", "Alpha", day), row("S01E02", "Bravo", day), row("S01E03", "Charlie", day)),
                    [on_nas("S01E01", "Bravo", day), on_nas("S01E02", "Charlie", day)])
        self.assertEqual(self.keys(got), [(day, "S01E01", False), ("S01E01", "S01E02", True), ("S01E02", "S01E03", True)])

    def test_sonarrs_record_places_two_episodes_in_one_file(self):
        f = "Season 01/Example Show - S01E01.mkv"
        got = align(listing(row("S01E01", "Alpha", "2010-01-04", file=f), row("S01E02", "Bravo", "2010-01-04", file=f),
                            row("S01E03", "Charlie", "2010-01-11", file="gone.mkv")),
                    [on_nas("S01E01", "Alpha and Bravo", "2010-01-04", file=f)])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E01", "S01E02", True), ("S01E03", "", False)],
                         "Sonarr has a file for the last one that isn't in the .nfo")

    def test_without_plexs_titles_the_number_decides(self):
        got = align(listing(row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Episode 2", "")),
                    [on_nas("S01E01"), on_nas("S01E02", "Bravo", "2010-01-11")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", True)])

    def test_a_named_title_wins_over_a_bare_number(self):
        # S01E01 has no title in Plex, and a later file is clearly the first listed episode
        got = align(listing(row("S01E01", "Alpha", "2010-01-04")),
                    [on_nas("S01E01"), on_nas("S01E09", "Alpha", "2010-01-04")])
        self.assertEqual(self.keys(got), [("S01E09", "S01E01", True)])

    def test_two_copies_of_one_episode_are_both_it(self):
        got = align(listing(row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Bravo", "2010-01-11")),
                    [on_nas("S01E01", "Alpha", "2010-01-04", "a.mkv"), on_nas("S01E01", "Alpha", "2010-01-04", "b.mkv")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", True)])

    def test_a_daily_shows_rows_take_their_air_date(self):
        got = align(listing(row("S01E01", "Monday", "2020-01-06"), row("S01E02", "Tuesday", "2020-01-07"),
                            row("S01E03", "Wednesday", "")), [on_nas("2020-01-06", "Monday", "2020-01-06")])
        self.assertEqual(self.keys(got), [("2020-01-06", "S01E01", True), ("2020-01-07", "S01E02", True)])

    def test_with_nothing_on_the_nas_the_list_stays_as_it_is(self):
        lst = listing(row("S01E01", "Alpha", "2010-01-04"), row("S01E02", "Bravo"))
        self.assertEqual(align(lst, []), lst)


TODAY = "2012-06-01"
HD = Quality.from_release(parse_release("Example.Show.S01E01.1080p.BluRay.x264.DTS.5.1-GRP"))
WEB = Quality.from_release(parse_release("Example.Show.S01E01.720p.WEB-DL.H.264.AAC2.0-GRP"))


class AlignSplits(unittest.TestCase):
    """The same episodes, split into seasons another way than the source has them (the review of 12-22)."""
    def keys(self, lst):
        return [(e.key, e.listed, e.confirmed) for e in lst.episodes]

    def week(self, n):
        return (datetime.date(2010, 1, 4) + datetime.timedelta(weeks=n)).isoformat()

    def test_one_long_season_on_the_nas_is_the_lists_two_by_their_dates(self):
        listed = [row(f"S0{1 + n // 3}E0{n % 3 + 1}", f"Listed {n}", self.week(n)) for n in range(6)]
        files = [on_nas(f"S01E0{n + 1}", f"Translated {n}", self.week(n)) for n in range(6)]
        self.assertEqual(self.keys(align(listing(*listed), files)),
                         [("S01E01", "", True), ("S01E02", "", True), ("S01E03", "", True),
                          ("S01E04", "S02E01", True), ("S01E05", "S02E02", True), ("S01E06", "S02E03", True)])

    def test_two_seasons_on_the_nas_are_the_lists_one_by_their_dates(self):
        listed = [row(f"S01E0{n + 1}", f"Listed {n}", self.week(n)) for n in range(4)]
        files = [on_nas(f"S0{1 + n // 2}E0{n % 2 + 1}", f"Translated {n}", self.week(n)) for n in range(4)]
        self.assertEqual([k for k, _, _ in self.keys(align(listing(*listed), files))], ["S01E01", "S01E02", "S02E01", "S02E02"])

    def test_a_date_two_episodes_share_places_neither(self):
        got = align(listing(row("S01E01", "A", self.week(0)), row("S02E01", "B", self.week(1)), row("S02E02", "C", self.week(1))),
                    [on_nas("S01E01", "A", self.week(0)), on_nas("S01E02", "Translated", self.week(1))])
        self.assertEqual([k for k, _, _ in self.keys(got)], ["S01E01", "S02E01", "S02E02"])

    def test_a_date_never_places_a_file_at_a_short_extra(self):
        got = align(listing(row("S01E01", "A", self.week(0)), row("S00E01", "Recap", self.week(1), kind="extra")),
                    [on_nas("S01E01", "A", self.week(0)), on_nas("S01E02", "Another", self.week(1))])
        self.assertEqual([k for k, _, _ in self.keys(got)], ["S01E01", "S00E01"])

    def test_a_short_extra_of_the_same_name_and_day_takes_no_files_own_episode(self):
        got = align(listing(row("S01E01", "Part One of the Pilot", self.week(0)), row("S00E01", "Pilot", self.week(0), kind="extra")),
                    [on_nas("S01E01", "Pilot", self.week(0))])
        self.assertEqual([k for k, _, _ in self.keys(got)], ["S01E01", "S00E01"])

    def test_the_second_episode_of_a_file_sonarr_ties_to_its_first_is_placed_too(self):
        two = [on_nas("S01E02", file="two.mkv"), on_nas("S01E03", file="two.mkv")]
        got = align(listing(row("S01E01", "A", self.week(0)), row("S01E02", "B", self.week(1), file="two.mkv"),
                            row("S01E03", "C", self.week(2))), [on_nas("S01E01"), *two])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", True), ("S01E03", "", True)])

    def test_an_episode_sonarr_has_a_file_for_is_never_surely_missing(self):
        got = align(listing(row("S01E01"), row("S01E02", file="waits for Plex.mkv"), row("S01E03")), [on_nas("S01E01")])
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E02", "", False), ("S01E03", "", True)])


def ep(key, quality=HD, on_nas=True, file=None, **kw):
    if on_nas and file is None:
        file = f"Season {key[1:3]}/Example Show - {key} [1080p BluRay x264 DTS 5.1]-GRP.mkv"
    if not on_nas and not kw.get("release") and not kw.get("made_from"):
        quality = replace(quality, group="")            # an entry made from a list has no file's release group
    base = dict(key=key, on_nas=on_nas, file=file or "", size=500 if on_nas else None, quality=quality,
                release="Example.Show.1080p.BluRay.x264.DTS.5.1-GRP" if on_nas else "")
    return Episode(**{**base, **kw})


# What Plex measured of a file: no entry made from a list has a width or a length.
MEASURED = Quality(resolution="480p", width="720", source="DVDRip", source_from="name", audio_languages="en", runtime="2640")


def show(*episodes, extras=(), **kw):
    """A show's doc; each episode sits in its key's season (a date in season 0, as the writer seats it)."""
    doc = ShowDoc(title="Example Show", year=2009, extras=list(extras), **kw)
    for e in episodes:
        n = int(e.key[1:3]) if e.key[0] == "S" else 0
        s = next((s for s in doc.seasons if s.number == n), None)
        if s is None:
            s = Season(number=n, folder=f"Season {n:02d}")
            doc.seasons.append(s)
        s.episodes.append(e)
    return doc


def aired(*keys, **kw):
    """Listed episodes that aired before TODAY."""
    return listing(*[row(k, f"T {k}", "2011-01-03", **kw) for k in keys])


class Apply(unittest.TestCase):
    def off(self, doc):
        """Every entry off the NAS: {key: missing}."""
        return {e.key: e.missing for s in doc.seasons for e in s.episodes if not e.on_nas}

    def entry(self, doc, key):
        return next(e for s in doc.seasons for e in s.episodes if e.key == key)

    def test_missing_regulars_get_entries_with_the_seasons_quality(self):
        doc = show(ep("S01E01"), ep("S01E03"), ep("S02E01", WEB), ep("S02E02", WEB), ep("S02E03", HD))
        apply_list(doc, aired("S01E01", "S01E02", "S01E03", "S02E01", "S02E02", "S02E03", "S02E04", "S03E01"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": "", "S02E04": "", "S03E01": ""})
        e = self.entry(doc, "S01E02")
        self.assertEqual((e.file, e.size, e.mtime, e.title, e.aired, e.release), ("", None, "", "T S01E02", "2011-01-03", ""))
        self.assertEqual((e.quality.resolution, e.quality.source, e.quality.group), ("1080p", "BluRay", ""),
                         "what a release can match; any group will do")
        self.assertEqual(self.entry(doc, "S02E04").quality.resolution, "720p", "the most common in its season")
        self.assertEqual(self.entry(doc, "S03E01").quality.resolution, "1080p", "the show's, for a season with none")
        self.assertEqual([e.key for e in doc.seasons[0].episodes], ["S01E01", "S01E02", "S01E03"], "in order")
        self.assertEqual([(s.number, s.folder) for s in doc.seasons],
                         [(1, "Season 01"), (2, "Season 02"), (3, "Season 03")])

    def test_a_tie_wants_the_better_quality(self):
        for pair in ((HD, WEB), (WEB, HD)):
            doc = show(ep("S01E01", pair[0]), ep("S01E02", pair[1]))
            apply_list(doc, aired("S01E01", "S01E02", "S01E03"), TODAY)
            self.assertEqual(self.entry(doc, "S01E03").quality.resolution, "1080p")

    def test_an_upscaled_season_wants_its_source_quality(self):
        up = Quality(resolution="2160p", source="BluRay", hdr="HDR10", dv="true", codec="HEVC")
        name = "Season 01/Example Show - S01E0%d - [2160p HDR10 DV upscaled].mkv"
        known = ep("S01E01", up, file=name % 1,
                   made_from=MadeFrom("Example.Show.S01E01.1080p.BluRay.x264.DTS.5.1-GRP", "visionary"))
        doc = show(known, ep("S01E02", up, file=name % 2))
        apply_list(doc, aired("S01E01", "S01E02", "S01E03"), TODAY)
        self.assertEqual(self.entry(doc, "S01E03").quality.resolution, "1080p", "no release is the upscale")
        doc = show(ep("S01E02", up, file=name % 2))
        apply_list(doc, aired("S01E02", "S01E03"), TODAY)
        self.assertEqual(self.entry(doc, "S01E03").quality, Quality(), "its source is unknown: no target")

    def test_a_season_with_an_unlisted_nas_key_marks_its_missing_unconfirmed(self):
        doc = show(ep("S01E01"), ep("S01E09"), ep("S02E01"))
        apply_list(doc, aired("S01E01", "S01E02", "S02E01", "S02E02"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": "unconfirmed", "S02E02": "unconfirmed"},
                         "it may be any season's episode: the list may split the seasons another way")

    def test_an_unlisted_air_date_puts_the_whole_show_in_doubt(self):
        doc = show(ep("S01E01"), ep("2011-01-09", file="Example Show - 2011-01-09.mkv"))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": "unconfirmed"})

    def test_an_unlisted_special_in_a_season_puts_the_specials_in_doubt(self):
        doc = show(ep("S02E00"), ep("S02E01"))
        apply_list(doc, aired("S00E01", "S02E01", "S02E02"), TODAY)
        self.assertEqual(self.off(doc), {"S00E01": "unconfirmed", "S02E02": ""})

    def test_a_season_with_a_merged_cut_marks_its_missing_unconfirmed(self):
        doc = show(ep("S01E01", file="Season 01/Example Show S01 Film Cut 1080p.mkv"), ep("S02E01"))
        apply_list(doc, aired("S01E01", "S01E02", "S02E01", "S02E02"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": "unconfirmed", "S02E02": ""}, "the cut may hold it")

    def test_a_files_length_tells_a_cut_from_a_plainly_numbered_episode(self):
        def off(name, seconds):
            q = Quality(resolution="1080p", runtime=str(seconds) if seconds else "")
            doc = show(ep("S01E01", q, file=f"Season 01/{name}.mkv"))
            apply_list(doc, aired("S01E01", "S01E02"), TODAY)               # listed at 44 minutes
            return self.off(doc)["S01E02"]
        self.assertEqual(off("01 - Alpha", 43 * 60), "", "its Season folder numbers it")
        self.assertEqual(off("01 - Alpha", 0), "unconfirmed", "no length: it may be a cut")
        self.assertEqual(off("E01 - Example Show Film Cut", 60 * 60), "unconfirmed")
        self.assertEqual(off("Example Show - S01E01", 50 * 60), "")
        self.assertEqual(off("Example Show - S01E01", 88 * 60), "unconfirmed", "two episodes in one, named as the first")

    def test_a_removed_two_episode_file_is_missing_once(self):
        doc = show(ep("S01E01"), ep("S01E02-E03", on_nas=False, release="Example.Show.S01E02E03-GRP"))
        apply_list(doc, aired("S01E01", "S01E02", "S01E03", "S01E04"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02-E03": "", "S01E04": ""})

    def test_an_episode_offloaded_from_the_other_root_is_not_missing_here(self):
        manual, auto = show(ep("S01E01")), show(ep("S01E02", MEASURED, on_nas=False, missing="offloaded"))
        lst = aired("S01E01", "S01E02")
        apply_list(manual, lst, TODAY, others=(auto,))
        apply_list(auto, lst, TODAY, others=(manual,), carries=False)
        self.assertEqual((self.off(manual), self.off(auto)), ({}, {"S01E02": "offloaded"}))

    def test_unaired_episodes_are_not_missing(self):
        doc = show(ep("S01E01"), ep("S01E04", on_nas=False))        # E04 was listed with an earlier date once
        apply_list(doc, listing(row("S01E01", "A", "2011-01-03"), row("S01E02", "B", TODAY),
                                row("S01E03", "C", ""), row("S01E04", "D", "2012-06-02")), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": ""})

    def test_a_multi_episode_file_covers_both_listed_episodes(self):
        doc = show(ep("S01E01"), ep("S01E02-E03"))
        apply_list(doc, aired("S01E01", "S01E02", "S01E03"), TODAY)
        self.assertEqual(self.off(doc), {})

    def test_short_extras_go_to_extras_and_never_count(self):
        doc = show(ep("S01E01"), ep("S00E01", file="Season 00/Example Show - S00E01.mkv"))
        lst = listing(row("S01E01", "A", "2011-01-03"), row("S00E01", "Making Of", "2011-01-03", "extra"),
                      row("S00E02", "Bloopers", "2011-01-03", "extra"))
        for _ in range(2):                                          # the second pass changes nothing
            apply_list(doc, lst, TODAY)
            self.assertEqual([(e.key, e.on_nas) for e in doc.extras], [("S00E01", True), ("S00E02", False)])
            self.assertEqual([s.number for s in doc.seasons], [1])
        derive(doc)
        self.assertEqual((doc.summary.files, doc.summary.missing), (1, 0))

    def test_a_special_found_to_be_short_stops_counting(self):
        lst = listing(row("S01E01", "A", "2011-01-03"), row("S00E01", "Bloopers", "2011-01-03", "extra"),
                      row("S00E02", "Making Of", "2011-01-03", "extra"))
        doc = show(ep("S01E01"), ep("S00E01", on_nas=False), ep("S00E02", on_nas=False, release="Example.Show.S00E02-GRP"))
        apply_list(doc, lst, TODAY)
        self.assertEqual((self.off(doc), [e.key for e in doc.extras]), ({"S00E02": "unconfirmed"}, ["S00E01"]))

    def test_an_unlabelled_extra_is_left_alone(self):
        doc = show(ep("S01E01"), extras=[ep("", file="Extras/Blooper reel.mkv")])
        apply_list(doc, aired("S01E01"), TODAY)
        self.assertEqual([e.file for e in doc.extras], ["Extras/Blooper reel.mkv"])

    def test_tvmaze_specials_are_unconfirmed(self):
        doc = show(ep("S01E01"))
        apply_list(doc, listing(row("S01E01", "A", "2011-01-03"),
                                row("2011-12-24", "The Winter Special", "2011-12-24", "special", confirmed=False),
                                source="tvmaze"), TODAY)
        self.assertEqual(self.off(doc), {"2011-12-24": "unconfirmed"})
        self.assertEqual((doc.seasons[0].number, doc.episode_list), (0, "tvmaze"))

    def test_a_landed_episode_drops_its_missing_entry(self):
        doc = show(ep("S01E01-E02"), ep("S01E02", on_nas=False), ep("S01E03", on_nas=False, missing="offloaded"), ep("S01E03"))
        apply_list(doc, aired("S01E01", "S01E02", "S01E03"), TODAY)
        self.assertEqual(self.off(doc), {})

    def test_an_entry_the_list_dropped_is_kept_unconfirmed(self):
        doc = show(ep("S01E01"), ep("S01E07", on_nas=False), ep("S01E08", on_nas=False, release="Example.Show.S01E08-GRP"))
        apply_list(doc, aired("S01E01"), TODAY)
        self.assertEqual(self.off(doc), {"S01E07": "unconfirmed", "S01E08": "unconfirmed"})

    def test_a_changed_list_replaces_what_the_last_one_said(self):
        last = listing(row("S01E01", "TBA", "2011-01-03"), row("S01E02", "Alpha", "2011-01-10"), row("S01E03", "Bravo", "2011-01-17"),
                       row("S01E04", "Charlie", "2011-01-24"))
        doc = show(ep("S01E01"), ep("S01E02-E03"), ep("S01E04"))
        apply_list(doc, last, TODAY)
        self.entry(doc, "S01E04").title = "By hand"
        new = listing(row("S01E01", "Arrival", "2011-01-04"), row("S01E02", "Alpha", "2011-01-10"), row("S01E03", "Delta", "2011-01-17"),
                      row("S01E04", "Echoes", "2011-01-25"))
        apply_list(doc, new, TODAY, was=last.episodes)
        self.assertEqual([(e.title, e.aired) for s in doc.seasons for e in s.episodes],
                         [("Arrival", "2011-01-04"), ("Alpha / Delta", "2011-01-10"), ("By hand", "2011-01-25")])

    def test_an_entry_made_from_the_last_list_goes_when_the_new_one_lacks_it(self):
        last = aired("S01E01", "S01E02", "S01E03", "S01E04", "S01E05")
        doc = show(ep("S01E01"), ep("S01E04", on_nas=False, release="Example.Show.S01E04-GRP"), ep("S01E07", on_nas=False))
        apply_list(doc, last, TODAY)
        self.assertEqual(sorted(self.off(doc)), ["S01E02", "S01E03", "S01E04", "S01E05", "S01E07"])
        doc.seasons[0].episodes.append(replace(ep("S01E09", on_nas=False), key="a note"))
        self.entry(doc, "S01E02").title = "By hand"
        apply_list(doc, aired("S01E01", "S01E02"), TODAY, pins={"S01E05": ""}, was=last.episodes)
        self.assertEqual((self.off(doc).pop("a note"), self.entry(doc, "S01E02").title), ("unconfirmed", "By hand"))
        doc.seasons[0].episodes = [e for e in doc.seasons[0].episodes if e.key != "a note"]
        self.assertEqual(self.off(doc), {"S01E02": "", "S01E04": "unconfirmed", "S01E05": "", "S01E07": "unconfirmed"},
                         "what a file here left, what was set by hand and what no list gave stay")

    def test_a_removed_file_keeps_its_own_quality(self):
        doc = show(ep("S01E01"), ep("S01E02", WEB, on_nas=False, release="Example.Show.S01E02-GRP"))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual((self.off(doc), self.entry(doc, "S01E02").quality.resolution), ({"S01E02": ""}, "720p"))

    def test_a_missing_entry_follows_its_seasons_quality(self):
        doc = show(ep("S01E01", WEB), ep("S01E02", HD, on_nas=False))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual(self.entry(doc, "S01E02").quality.resolution, "720p")

    def test_pins_win(self):
        doc = show(ep("S01E01"), ep("S01E09"))
        apply_list(doc, aired("S01E01", "S01E02", "S01E03"), TODAY, {"S01E02": "", "S01E03": "never"})
        self.assertEqual(self.off(doc), {"S01E02": "", "S01E03": "never"})

    def test_no_list_changes_nothing_but_episode_list(self):
        doc = show(ep("S01E01"), ep("S01E07", on_nas=False), episode_list="tvmaze")
        apply_list(doc, None, TODAY)
        self.assertEqual((self.off(doc), doc.episode_list), ({"S01E07": ""}, "none"))

    def test_daily_show_keys_by_air_date(self):
        doc = show(ep("2011-01-03", file="Example Show - 2011-01-03.mkv"))
        apply_list(doc, listing(row("2011-01-03", "Mon", "2011-01-03"), row("2011-01-04", "Tue", "2011-01-04")), TODAY)
        self.assertEqual(self.off(doc), {"2011-01-04": ""})
        self.assertEqual(len(doc.seasons), 1, "beside the others, where the writer seats a date")

    def test_an_episode_in_the_other_root_is_never_missing(self):
        manual, auto = show(ep("S01E01"), ep("S01E02")), show(ep("S01E03"), ep("S01E04", on_nas=False))
        lst = aired("S01E01", "S01E02", "S01E03", "S01E04")
        apply_list(manual, lst, TODAY, others=(auto,))
        apply_list(auto, lst, TODAY, others=(manual,), carries=False)
        self.assertEqual((self.off(manual), self.off(auto)), ({"S01E04": ""}, {}))

    def test_an_unlisted_key_in_the_other_root_is_a_doubt_too(self):
        doc = show(ep("S01E01"))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY, others=(show(ep("S01E09")),))
        self.assertEqual(self.off(doc), {"S01E02": "unconfirmed"})

    def test_a_show_kept_as_merged_cuts_gets_no_check(self):
        doc = show(ep("S01E01"), ep("S01E02", on_nas=False), ep("S01E03", on_nas=False, release="Example.Show.S01.Arc.Cut-GRP"),
                   cuts="kept")
        apply_list(doc, aired("S01E01", "S01E02", "S01E03", "S01E04"), TODAY)
        self.assertEqual(self.off(doc), {"S01E03": ""}, "only a file that was here")

    def test_a_show_that_is_away_has_nothing_missing(self):
        doc = show(ep("S01E01", on_nas=False, release="Example.Show.S01E01-GRP"),
                   ep("S01E02", on_nas=False, missing="unconfirmed"), ep("S01E03"))
        for lst in (aired("S01E01", "S01E02", "S01E03", "S01E04"), None):
            apply_list(doc, lst, TODAY, away=True)
            self.assertEqual(self.off(doc), {"S01E01": "offloaded", "S01E02": "offloaded"})

    def test_an_offloaded_entry_stays_so_until_it_lands(self):
        doc = show(ep("S01E01"), ep("S01E02", MEASURED, on_nas=False, missing="offloaded"),
                   ep("S01E09", on_nas=False, missing="offloaded", release="Example.Show.S01E09-GRP"))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": "offloaded", "S01E09": "offloaded"})

    def test_an_episode_that_was_never_here_is_missing_again_once_its_show_is_back(self):
        doc = show(ep("S01E01", MEASURED), ep("S01E02", on_nas=False))
        lst = aired("S01E01", "S01E02")
        apply_list(doc, lst, TODAY, away=True)
        self.assertEqual(self.off(doc), {"S01E02": "offloaded"})
        apply_list(doc, lst, TODAY)
        self.assertEqual(self.off(doc), {"S01E02": ""})

    # ---- files that were here (the review of 12-22): most have no release name -------------------
    def test_a_removed_file_with_no_release_name_keeps_its_own_quality(self):
        doc = show(ep("S01E01"), ep("S01E02", replace(MEASURED), on_nas=False))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual((self.off(doc), self.entry(doc, "S01E02").quality), ({"S01E02": ""}, MEASURED))

    def test_a_whole_show_that_was_removed_keeps_every_quality(self):
        doc = show(ep("S01E01", replace(MEASURED), on_nas=False), ep("S01E02", replace(MEASURED), on_nas=False))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual([e.quality for e in doc.seasons[0].episodes], [MEASURED, MEASURED])

    def test_a_whole_show_that_was_removed_is_still_the_target_of_its_missing_episodes(self):
        doc = show(ep("S01E01", replace(MEASURED), on_nas=False))
        apply_list(doc, aired("S01E01", "S01E02", "S02E01"), TODAY)
        for key in ("S01E02", "S02E01"):
            q = self.entry(doc, key).quality
            self.assertEqual((q.resolution, q.source), (MEASURED.resolution, MEASURED.source), key)
            self.assertEqual((q.runtime, q.audio_languages), ("", ""), "only a file has been measured")

    def test_a_master_that_was_removed_keeps_what_it_was_made_from(self):
        made = MadeFrom(release="Example.Show.S01E02.1080p.WEB-DL-GRP", by="Visionary")
        doc = show(ep("S01E01"), ep("S01E02", WEB, on_nas=False, made_from=made))
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual(self.entry(doc, "S01E02").quality, WEB)

    def test_a_merged_cut_show_under_an_offloaded_root_keeps_its_entries(self):
        doc = show(ep("S01E01", MEASURED, on_nas=False), ep("S01E02", on_nas=False), cuts="kept")
        apply_list(doc, None, TODAY, away=True)
        self.assertEqual(self.off(doc), {"S01E01": "offloaded", "S01E02": "offloaded"})

    def test_the_other_folder_keeps_what_was_here_and_the_report_has_it_once(self):
        was = [ep("S01E02", on_nas=False, release="Example.Show.S01E02-GRP"), ep("S01E08", MEASURED, on_nas=False)]
        manual, auto = show(ep("S01E01"), ep("S01E02", on_nas=False)), show(*was, ep("S01E03", on_nas=False))
        lst = aired("S01E01", "S01E02", "S01E03")
        apply_list(manual, lst, TODAY, others=(auto,))
        apply_list(auto, lst, TODAY, others=(manual,), carries=False)
        self.assertEqual((self.off(manual), self.off(auto)), ({"S01E03": ""}, {"S01E02": "", "S01E08": "unconfirmed"}))

    # ---- files whose name numbers no episode -----------------------------------------------------
    def test_a_file_with_no_number_puts_the_show_in_doubt(self):
        loose = ep("", file="Season 01/[Group] Example Show - 05 [1080p].mkv")
        doc = show(ep("S01E01"), extras=[loose])
        apply_list(doc, aired("S01E01", "S01E02", "S02E01"), TODAY)
        self.assertEqual((self.off(doc), doc.extras), ({"S01E02": "unconfirmed", "S02E01": "unconfirmed"}, [loose]))
        other = show(ep("S01E01"))
        apply_list(other, aired("S01E01", "S01E02"), TODAY, others=(doc,))
        self.assertEqual(self.off(other), {"S01E02": "unconfirmed"}, "in the show's other folder too")

    def test_an_extra_by_its_folder_or_name_puts_nothing_in_doubt(self):
        for file in ("Season 01/Featurettes/Making of.mkv", "Season 01/Example Show-trailer.mkv"):
            doc = show(ep("S01E01"), extras=[ep("", file=file)])
            apply_list(doc, aired("S01E01", "S01E02"), TODAY)
            self.assertEqual(self.off(doc), {"S01E02": ""}, file)

    def test_a_file_with_no_number_among_the_specials_puts_only_those_in_doubt(self):
        for folder in ("Specials", "Season 00"):
            doc = show(ep("S01E01"), extras=[ep("", file=f"{folder}/Reunion.mkv")])
            apply_list(doc, aired("S00E01", "S01E01", "S01E02"), TODAY)
            self.assertEqual(self.off(doc), {"S00E01": "unconfirmed", "S01E02": ""}, folder)

    def test_a_file_with_no_number_is_the_episode_plex_says(self):
        file = "Season 01/[Group] Example Show - 02 [1080p].mkv"
        loose = ep("", Quality(resolution="1080p", runtime=str(44 * 60)), file=file)
        lst = listing(row("S01E01", "A", "2011-01-03"), row("S01E02", "B", "2011-01-10", file=file), row("S01E03", "C", "2011-01-17"))
        doc = show(ep("S01E01"), extras=[loose])
        apply_list(doc, lst, TODAY)
        self.assertEqual(self.off(doc), {"S01E03": ""})
        loose.quality.runtime = str(130 * 60)
        apply_list(doc, lst, TODAY)
        self.assertEqual(self.off(doc), {"S01E03": "unconfirmed"}, "long enough to hold others: a merged cut")

    def test_a_special_version_of_a_show_is_unsure_until_it_says_what_is_wanted(self):
        doc = show(ep("S01E01"), edition="Extended Episodes")
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": "unconfirmed"})
        doc.wanted = "S01"
        apply_list(doc, aired("S01E01", "S01E02"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": ""})

    def test_only_the_wanted_seasons_can_be_missing(self):
        doc = show(ep("S01E01"), ep("S02E01", on_nas=False), wanted="S01")
        apply_list(doc, aired("S01E01", "S01E02", "S02E01", "S02E02"), TODAY)
        self.assertEqual(self.off(doc), {"S01E02": ""})
        self.assertEqual([s.number for s in doc.seasons], [1], "a season with no entry left goes")

    def test_sonarrs_number_is_kept_where_it_differs(self):
        doc = show(ep("S01E01"), ep("S02E00"))
        lst = align(listing(row("S01E01", "Alpha", "2011-01-03", file="a.mkv"), row("S01E02", "Bravo", "2011-01-03", file="a.mkv"),
                            row("S00E03", "The Winter Special", "2011-12-24", "special")),
                    [on_nas("S01E01", "Alpha", "2011-01-03", "a.mkv"), on_nas("S02E00", "The Winter Special", "2011-12-24")])
        apply_list(doc, lst, TODAY)
        self.assertEqual({e.key: e.listed for s in doc.seasons for e in s.episodes},
                         {"S01E01": "S01E01, S01E02", "S02E00": "S00E03"})
        self.assertEqual(self.off(doc), {})
        apply_list(doc, aired("S01E01", "S02E00"), TODAY)
        self.assertEqual([e.listed for s in doc.seasons for e in s.episodes], ["", ""], "and dropped when it no longer does")

    def test_a_file_gets_its_title_date_and_absolute_number_where_it_has_none(self):
        doc = show(ep("S01E01"), ep("S01E02", title="Its Own", aired="2011-01-10"))
        lst = listing(Listed("S01E01", 1, 1, 101, "Alpha", "2011-01-03", 44, "regular", True),
                      Listed("S01E02", 1, 2, 102, "Bravo", "2011-01-11", 44, "regular", True))
        apply_list(doc, lst, TODAY)
        self.assertEqual([(e.title, e.aired, e.abs) for e in doc.seasons[0].episodes],
                         [("Alpha", "2011-01-03", "101"), ("Its Own", "2011-01-10", "102")])

    def test_derive_lists_the_confirmed_missing_keys(self):
        doc = show(ep("S01E01"), ep("S02E01", file="Season 02/Example Show S02 Film Cut.mkv"))
        apply_list(doc, aired("S01E01", "S01E02", "S01E03", "S02E01", "S02E02"), TODAY)
        derive(doc)
        self.assertEqual((doc.summary.missing, doc.summary.missing_keys), (2, "S01E02, S01E03"))


if __name__ == "__main__":
    unittest.main()
