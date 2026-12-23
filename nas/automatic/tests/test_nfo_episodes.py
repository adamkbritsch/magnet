"""A show's real episodes: from Sonarr or TVmaze, in Plex's order, and applied to its tvshow.nfo
(made-up titles only)."""
import json
import os
import unittest

from automatic.nfo.episodes import (EpisodeList, Held, Listed, ListUnavailable, TVMaze, align, from_sonarr,
                                    from_tvmaze)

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


def on_nas(key, title="", aired="", file=""):
    """One episode a file holds, with Plex's title and date for it."""
    if key[0] != "S":
        return Held(None, None, key, title, aired, file or f"{key}.mkv")
    return Held(int(key[1:3]), int(key[4:]), "", title, aired, file or f"{key}.mkv")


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
        self.assertEqual(self.keys(got), [("S01E01", "", True), ("S01E01", "S01E02", True), ("S01E03", "", True)])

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


if __name__ == "__main__":
    unittest.main()
