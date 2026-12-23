"""A show's real episodes: from Sonarr or TVmaze, in Plex's order, and applied to its tvshow.nfo
(made-up titles only)."""
import json
import os
import unittest

from automatic.nfo.episodes import ListUnavailable, TVMaze, from_sonarr, from_tvmaze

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


if __name__ == "__main__":
    unittest.main()
