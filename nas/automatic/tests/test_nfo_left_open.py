"""What a search leaves for the AI to judge: the releases no rule could settle. Made-up names and hashes only."""
import unittest

from automatic.nfo import search
from automatic.nfo.doc import Link, Found, MovieDoc, UniqueId, Version
from test_nfo_runners import MOVIE, QUERY, SearchFixture, ago, hx, movie_doc, res, uri, web_name
from test_nfo_whole_show import COMPLETE, RANGE, SHOW, ShowFixture, ep, name, show

END = "1080p.WEB-DL.x264.DDP5.1"


class Films(SearchFixture):
    def left(self, *names, doc=None, **kw):
        """{name: why} of what one search leaves open."""
        self.ctx.docs[MOVIE] = doc or movie_doc()
        self.ctx.store.put(search.SEARCH_JOBS_KEY, {})
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", self.ctx.docs[MOVIE].versions[0].file]]})
        self.put_result("srch-1", self.site_rows([res(i, n, **kw) for i, n in enumerate(names, 1)]))
        search.tick(self.ctx)
        return {n: why for n, _, _, _, why in self.record()["open"]}

    def record(self):
        return search.left_open(self.ctx.store, MOVIE, self.ctx.docs[MOVIE].versions[0].file)

    def test_what_the_rules_settle_is_not_kept(self):
        self.assertEqual(self.left(web_name("AAA"), "Example.Film.2017.720p.WEB-DL.x264-AAA", "Example.Film.2017.1080p.HDCAM.x264-AAA",
                                   "Example.Film.2017.3D.1080p.BluRay.x264-AAA", "Other.Thing.2017." + END + "-AAA"), {})

    def test_another_year_a_box_set_and_an_unknown_edition_are(self):
        year, box, many = f"Example.Film.2009.{END}-AAA", f"Example.Film.Trilogy.{END}-AAA", f"Example Film 1-3 Box Set 2009-2017 {END}-AAA"
        lead = f"The.Complete.Example.Film.Collection.{END}-AAA"
        self.assertEqual(self.left(year, box, many, lead), {year: "year", box: "title", many: "title", lead: "title"})
        cut = MovieDoc(title="Example Film", year=2017, ids=[UniqueId("imdb", "tt0000001")], versions=[
            Version(file="Example Film (2017) {edition-Extended} [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=2000,
                    release=f"Example.Film.2017.Extended.{END}-GRP")])
        self.assertEqual(self.left(web_name("AAA"), doc=cut), {web_name("AAA"): "edition"})

    def test_a_stated_fact_keeps_one_out_whatever_else_is_odd(self):
        self.assertEqual(self.left("Example.Film.2009.1080p.HDCAM.x264-AAA", "Example.Film.Trilogy.720p.WEB-DL.x264-AAA",
                                   "Example.Film.Trilogy.3D.1080p.BluRay.x264-AAA"), {})
        self.assertEqual(self.left(f"Example.Film.Trilogy.{END}-AAA", seeders=0), {}, "nobody shares it")

    def test_a_title_with_a_dash_is_still_the_title(self):
        doc = MovieDoc(title="Big Saga - The Example", year=2017, ids=[UniqueId("imdb", "tt0000001")], versions=[
            Version(file="Big Saga - The Example (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=2000)])
        n = f"Big.Saga.The.Example.Trilogy.{END}-AAA"
        self.assertEqual(self.left(n, doc=doc), {n: "title"})

    def test_a_sequel_or_a_longer_title_is_no_package(self):
        self.assertEqual(self.left(f"Example.Film.2.2019.{END}-AAA", f"Example.Film.Origins.Collection.{END}-AAA",
                                   f"My.Example.Film.Trilogy.{END}-AAA"), {})

    def test_the_record_says_what_was_asked_and_forty_at_most(self):
        self.left(*[f"Example.Film.Trilogy.{END}-G{i}" for i in range(1, 46)])
        got = self.record()
        self.assertEqual((got["asked"], got["at"][:10], len(got["open"])), ({QUERY: 45}, self.ctx.now.isoformat()[:10], search.OPEN_MAX))
        self.assertEqual(got["open"][0], [f"Example.Film.Trilogy.{END}-G1", hx(1), 2000, 30, "title"])

    def test_the_most_shared_come_first(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", self.ctx.docs[MOVIE].versions[0].file]]})
        self.put_result("srch-1", self.site_rows([res(i, f"Example.Film.Trilogy.{END}-G{i}", seeders=i) for i in range(1, 46)]))
        search.tick(self.ctx)
        self.assertEqual([row[3] for row in self.record()["open"]], list(range(45, 5, -1)))

    def test_a_new_search_replaces_it_and_a_miss_leaves_an_empty_one(self):
        self.assertTrue(self.left(f"Example.Film.Trilogy.{END}-AAA"))
        self.assertEqual(self.left(web_name("AAA")), {})
        self.assertEqual(self.record()["asked"], {QUERY: 1})
        self.assertIsNone(search.left_open(self.ctx.store, MOVIE, "another.mkv"))

    def test_one_dropped_before_never_comes_back(self):
        gone = Link(id="L9", kind="movie", infohash=hx(1), uri=uri(1), name="x", status="abandoned", reason="wrong", found=Found(how="search"))
        self.assertEqual(self.left(f"Example.Film.Trilogy.{END}-AAA", doc=movie_doc(history=[gone])), {})

    def test_the_macs_answer_and_the_shorter_titles_add_to_it(self):
        file = self.ctx.docs[MOVIE].versions[0].file
        self.left(f"Example.Film.Trilogy.{END}-AAA")
        self.ctx.store.put(search.LIVE_RESULTS_KEY, [{"query": QUERY, "site": "1337x", "units": [[MOVIE, "", "movie", file]],
                                                      "results": [res(7, f"Example.Film.Collection.{END}-BBB", seeders=90), res(8, web_name("CCC"))]}])
        search.tick(self.ctx)
        got = self.record()
        self.assertEqual([row[1] for row in got["open"]], [hx(7), hx(1)])
        self.assertEqual(got["asked"], {QUERY: 3}, "how many came back in all")

    def test_a_film_asked_by_its_shorter_titles_keeps_all_its_answers(self):
        title, file = "Big Saga - The Example", "Big Saga - The Example (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"
        self.ctx.docs[MOVIE] = MovieDoc(title=title, year=2017, ids=[UniqueId("imdb", "tt0000001")], versions=[Version(file=file, size=2000)])
        self.ctx.store.items = [{"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": None}]
        found = {"Big Saga - The Example 2017 1080p": [res(1, f"Big.Saga.The.Example.2009.{END}-AAA")],
                 "The Example 2017 1080p": [res(2, f"The.Example.2017.{END}-AAA")]}
        search.tick(self.ctx)
        for _ in range(2):
            for jid, job in list(self.ctx.store.get(search.SEARCH_JOBS_KEY).items()):
                self.put_result(jid, [r for q in job["queries"] for r in self.site_rows(found.get(q, []), query=q)])
            search.tick(self.ctx)
        got = search.left_open(self.ctx.store, MOVIE, file)
        self.assertEqual({row[1]: row[4] for row in got["open"]}, {hx(1): "year", hx(2): "identity"})
        self.assertEqual(sorted(got["asked"].values()), [0, 1, 1])


class Shows(ShowFixture):
    def left(self, unit, kind, *names, doc=None):
        self.found(unit, kind, *[res(i, n) for i, n in enumerate(names, 1)], doc=doc)
        return {n: why for n, _, _, _, why in search.left_open(self.ctx.store, SHOW, unit)["open"]}

    def test_a_name_with_no_season_and_odd_packages_are_kept(self):
        bare, box, volume = f"Example.Show.{END}-AAA", f"Example.Show.Box.Set.{END}-AAA", f"Example.Show.Volume.1.{END}-AAA"
        for unit, kind in (("all", "show"), ("S01", "season")):
            self.assertEqual(self.left(unit, kind, bare, box, volume, name("S01"), name("S01-S03"), name("COMPLETE"), name("S07E01"),
                                       f"Example.Show.Origins.S01.{END}-AAA", "Example.Show.Box.Set.480p.DVDRip.x264-AAA"),
                             {bare: "coverage", box: "title", volume: "title"})

    def test_the_right_title_with_another_year_is_kept(self):
        doc = show([ep(1, 1), ep(1, 2)], [ep(2, 1)], year=2019)
        later, other = f"Example Show (2020) Season 2 {END}-AAA", f"Other Show (2020) Season 2 {END}-AAA"
        self.assertEqual(self.left("S02", "season", later, other, "Example Show (2020) Season 2 480p DVDRip-AAA", doc=doc), {later: "year"},
                         "a season's own year, or another show's")
        self.assertEqual(self.left("S01", "season", later, doc=doc), {}, "it says which season it is")

    def test_an_episodes_search_keeps_its_own(self):
        bare = f"Example.Show.{END}-AAA"
        self.found("S01E01", "episode", res(1, bare, size=2 * 10 ** 9), res(2, name("S01E02"), size=2 * 10 ** 9))
        self.assertEqual([row[0] for row in search.left_open(self.ctx.store, SHOW, "S01E01")["open"]], [bare])

    def test_both_questions_count_as_one_search(self):
        search.tick(self.ctx)
        self.answer({COMPLETE: [res(1, f"Example.Show.Box.Set.{END}-AAA")], RANGE: [res(1, f"Example.Show.Box.Set.{END}-AAA"), res(2, name("S02"))]})
        got = search.left_open(self.ctx.store, SHOW, "all")
        self.assertEqual((got["asked"], len(got["open"])), ({COMPLETE: 1, RANGE: 2}, 1))


if __name__ == "__main__":
    unittest.main()
