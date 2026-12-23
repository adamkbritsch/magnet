"""The hub's list (2026-12-22) on the search side: which copy a unit is searched for, which results are kept as
backups, what a name that says little still leaves open, and what counts. Made-up names; the real match rule."""
import datetime
import tempfile
import types
import unittest
from unittest.mock import patch

from automatic.nfo import check, search
from automatic.nfo.doc import (Episode, Link, MadeFrom, MovieDoc, Quality, Search, Season, ShowDoc, UniqueId, Version,
                               read_doc, render)
from automatic.nfo.match import RULES, match_detail, rank, unconfirmed
from automatic.nfo.release import parse_release
from automatic.nfo.search import _names_unit, pick
from automatic.nfo.types import Check
from test_nfo_runners import (MOVIE, NOW, QUERY, SHOW, FakeChecker, FakeCtx, SearchFixture, ago, hx, link_obj, movie_doc, res,
                              row, web_name)
from test_nfo_search import WEB, FakeSonarr, cand, link, web

SIXTY = "Example Film (2017) {edition-60 FPS} [2160p UHD BluRay HEVC 10bit TrueHD 7.1 Atmos AI-Enhanced RIFE]-GRP.mkv"
MASTER = "Example Film (2017) [2160p BluRay HEVC 10bit DTS-HD MA 5.1]-GRP HDR10 DV upscaled.mkv"
UHD = "Example.Film.2017.2160p.UHD.BluRay.{}TrueHD.7.1.Atmos.x265-{}"


def bluray(group, n, seeders=300):
    return cand(f"Example.Film.2017.1080p.BluRay.DDP5.1.x264-{group}", n, seeders)


class MadeHere(SearchFixture):
    """step1 marks every 60fps or RIFE file "ai"; only one named as a master, or with a pairing record, was made here."""

    def film(self, file, by="ai", release=""):
        d = MovieDoc(title="Example Film", year=2017, ids=[UniqueId("imdb", "tt0000001")], versions=[
            Version(file=file, size=2000, quality=Quality(fps="59.940"), made_from=MadeFrom(release=release, by=by))])
        self.ctx.docs[MOVIE] = d
        return d

    def target(self, *a, **kw):
        [t] = search.backfill_targets(search._items(MOVIE, self.film(*a, **kw)), NOW, 5)
        return t["stand_in"], t["resolution"], search._unit(self.ctx.docs[MOVIE], "", "movie", a[0])[5]

    def test_a_downloaded_60fps_film_is_searched_as_itself(self):
        self.assertEqual(self.target(SIXTY), (False, "2160p", False))
        q = "Example Film 2017 2160p"
        self.pending("srch-1", {q: [[MOVIE, "", "movie", SIXTY]]})
        self.put_result("srch-1", self.site_rows([res(5, UHD.format("60fps.AI-Enhanced.RIFE.", "GRP")),
                                                  res(6, UHD.format("23.976fps.", "OTHER"))], query=q))
        search.tick(self.ctx)
        self.assertEqual([(r[3]["link"]["infohash"], r[3]["link"]["match"]) for r in self.ctx.kinds("link")], [(hx(5), "exact")])

    def test_a_master_and_a_paired_file_are_still_made_here(self):
        self.assertEqual(self.target(MASTER, by="visionary"), (True, None, True))
        self.assertEqual(self.target(MASTER, by="ai"), (True, None, True))
        self.assertEqual(self.target(SIXTY, release="Example.Film.2017.1080p.BluRay.x264.DTS.5.1-GRP"), (False, "1080p", False))

    def test_a_downloaded_60fps_episode_counts_in_its_seasons_size(self):
        e = Episode(key="S01E01", file="Season 01/Example Show - S01E01 [1080p WEB-DL RIFE 60fps]-GRP.mkv", size=5,
                    made_from=MadeFrom(by="ai"))
        self.assertFalse(search._master(e))
        self.assertTrue(search._master(Episode(key="S01E01", file=e.file, size=5, made_from=MadeFrom(by="visionary"))))


class Backups(unittest.TestCase):
    NAS = parse_release(WEB)

    def names(self, p):
        return [(c.name.rsplit("-", 1)[1], k) for c, k in p.adds]

    def test_better_links_fill_the_places_exact_ones_leave(self):
        strong = [bluray(f"G{n}", n) for n in range(2, 7)]
        p = pick(self.NAS, None, [], [web("ONE", 1, seeders=2)] + strong, set())
        self.assertEqual(self.names(p), [("ONE", "exact")] + [(f"G{n}", "better") for n in range(2, 6)])
        held = [link("L1", web("ONE", 1))]
        self.assertEqual(len(pick(self.NAS, None, held, strong, set()).adds), 4)

    def test_a_better_link_never_takes_a_living_exact_links_place(self):
        held = [link(f"L{n}", web(g, n, 2)) for n, g in enumerate("ABCDE", 1)]
        self.assertEqual(pick(self.NAS, None, held, [bluray("G9", 9)], set()).adds, ())
        held[2]["alive"] = False
        p = pick(self.NAS, None, held, [bluray("G9", 9)], set())
        self.assertEqual((self.names(p), p.displaced), ([("G9", "better")], ("L3",)), "a dead one's, yes")

    def test_an_exact_link_takes_a_better_ones_place(self):
        held = [link(f"L{n}", web(g, n, 20)) for n, g in enumerate("ABCD", 1)] + [link("L5", bluray("G5", 5), kind="better")]
        p = pick(self.NAS, None, held, [web("NEW", 9, 5)], set())
        self.assertEqual((self.names(p), p.displaced), ([("NEW", "exact")], ("L5",)))

    def test_a_better_link_ranks_after_the_exact_ones_of_its_tier(self):
        got = rank(self.NAS, None, [bluray("G2", 2, 900), web("ONE", 1, 6)])
        self.assertEqual([c.infohash for c in got], [web("ONE", 1).infohash, bluray("G2", 2).infohash])
        silent = cand("Example.Film.2017.1080p.WEB-DL.x264-ONE", 1, 900)
        self.assertEqual([c.infohash for c in rank(self.NAS, None, [silent, bluray("G2", 2, 6)])],
                         [bluray("G2", 2).infohash, silent.infohash], "an unconfirmed one still goes last")


class Seasons(SearchFixture):
    def test_extras_and_bonus_discs_are_not_the_season(self):
        for name in ("Show.S01.Extras.1080p.BluRay.x264-GRP", "Show.S01.Bonus.Disc.1080p.BluRay.x264-GRP",
                     "Show.S01.Featurettes.1080p-GRP", "Show.S01.Deleted.Scenes.1080p-GRP", "Show.Specials.1080p.WEB.x264-GRP",
                     "Show.Season.1.Extras.1080p-GRP"):
            self.assertIs(_names_unit(name, "S01"), False, name)
        for name in ("Show.S01.1080p.BluRay.x264-GRP", "Show.S01.Complete.+.Extras.1080p-GRP", "Show.S01.with.Bonus.Disc.1080p-GRP",
                     "Show.S01.1080p.BluRay.incl.Extras.x264-GRP", "Extras.S01.1080p.WEB.x264-GRP", "Show.S01-S04.Complete.Extras.1080p-GRP"):
            self.assertIs(_names_unit(name, "S01"), True, name)
        self.assertIs(_names_unit("Show.S01E05.The.Bonus.1080p.WEB.x264-GRP", "S01E05"), True, "an episode's title")
        self.assertIsNot(_names_unit("Show.Specials.1080p.WEB.x264-GRP", "S00"), False)

    def test_seasons_named_one_after_the_other(self):
        for name, says in (("Show Season 1 2 3 - somebody", "S01-S03"), ("Show Season 2 - 3 WEB", "S02-S03"), ("Show Season 4 5.1 1080p", "S04"),
                           ("Show Season 1 3", "S01"), ("Show Season 1 2160p", "S01"), ("Show Season 9 10bit", "S09")):
            self.assertEqual(search._claims(name), says, name)

    def test_a_name_that_says_no_season_is_unknown_until_its_files_are_read(self):
        nas = parse_release("Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv")
        states = lambda name: unconfirmed(match_detail(nas, parse_release(name), cand_name=name)[1])
        self.assertEqual(states("Example.Show.COMPLETE.1080p.WEB-DL.x264.DDP5.1-AAA"), ["coverage"])
        for said in ("S01", "S01-S03", "Seasons.1-3", "S01E01"):
            self.assertEqual(states(f"Example.Show.{said}.1080p.WEB-DL.x264.DDP5.1-AAA"), [], said)
        doc = self.show(4)
        ln = Link(id="L1", kind="season-pack", covers="S01", name="Example.Show.COMPLETE.1080p.WEB-DL.x264.DDP5.1-AAA", infohash=hx(1))
        self.assertIn("coverage", check.link_unknowns(doc, ln, gating=True))
        self.assertNotIn("coverage", check.link_unknowns(doc, ln, gating=True, files=[["a.mkv", 5]] * 4))
        self.assertNotIn("coverage", check.link_unknowns(doc, ln), "no text would settle it")

    def show(self, n):
        eps = [Episode(key=f"S01E0{i}", file=f"Season 01/Example Show - S01E0{i} [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=9)
               for i in range(1, n + 1)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=eps)])
        return self.ctx.docs[SHOW]

    def verdict(self, name, files, covers="S01"):
        self.setUp()
        self.show(4)
        self.ctx.store.links = [dict(row(SHOW, "L1", 1, covers=covers), name=name)]
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": files}]))
        return [r[3]["reason"] for r in self.ctx.kinds("abandon")]

    def test_a_silent_pack_with_fewer_videos_than_the_season_is_wrong(self):
        silent = "Example.Show.COMPLETE.1080p.WEB-DL.x264-AAA"
        plain = [[f"Example Show - {i:02d}.mkv", 500] for i in range(1, 5)]
        self.assertEqual(self.verdict(silent, plain), [])
        self.assertEqual(self.verdict(silent, plain[:3]), ["wrong"])
        self.assertEqual(self.verdict(silent, plain[:3] + [["Sample/sample.mkv", 5], ["info.nfo", 1]]), ["wrong"], "a sample is no episode")
        keyed = [[f"Example.Show.S0{s}E0{e}.mkv", 500] for s in (1, 2) for e in (1, 2)]
        self.assertEqual(self.verdict(silent, keyed), ["wrong"], "only two of its four are season 1")
        self.assertEqual(self.verdict(silent, [["Example.Show.S01E01-E04.mkv", 900]]), [], "one file, four episodes")
        self.assertEqual(self.verdict("Example.Show.S01.1080p.WEB-DL.x264-AAA", plain[:3]), [], "its name says the season")


class Identity(SearchFixture):
    OFF = "Example.Film.2018.1080p.WEB-DL.x264.DDP5.1-AAA"

    def link(self, name=OFF, ids=""):
        return Link(id="L1", kind="movie", name=name, size=2000, infohash=hx(1), status="alive", ids=ids,
                    quality=Quality.from_release(parse_release(name)))

    def test_a_films_own_ids_reach_the_match_rule(self):
        self.assertEqual(search._unit(movie_doc(), "", "movie", movie_doc().versions[0].file)[0].show_ids, ("imdb:tt0000001",))

    def test_an_unknown_identity_is_reported_until_the_release_says_who_it_is(self):
        self.assertEqual(check.link_unknowns(movie_doc(), self.link()), ["identity"], "its own text may say")
        self.assertIn("identity", check.link_unknowns(movie_doc(), self.link(), gating=True))
        self.assertEqual(check.link_unknowns(movie_doc(), self.link(ids="imdb:tt0000001")), [])
        cut = self.link("Example.Film.2017.Zebra.Edition.1080p.WEB-DL.x264.DDP5.1-AAA")
        self.assertIn("edition", check.link_unknowns(movie_doc(), cut, gating=True), "nor does a delete wait on a guess")


class ShorterTitle(SearchFixture):
    FILE = "Big Saga - The Example (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"
    FULL = "Big Saga - The Example 2017 1080p"
    SHORT = ("Big Saga 2017 1080p", "The Example 2017 1080p")

    def setUp(self):
        super().setUp()
        self.ctx.docs[MOVIE] = MovieDoc(title="Big Saga - The Example", year=2017, ids=[UniqueId("imdb", "tt0000001")],
                                        versions=[Version(file=self.FILE, size=2000)])
        self.ctx.store.items = [{"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": None}]
        [self.full] = [search.query_for(t) for t in search.backfill_targets(search._items(MOVIE, self.ctx.docs[MOVIE]), NOW, 1)]

    def answer(self, job, results):
        """Every query of a job answered: results is {query: [rows]}."""
        jobs = self.ctx.store.get(search.SEARCH_JOBS_KEY)
        self.put_result(job, [r for q in jobs[job]["queries"] for r in self.site_rows(results.get(q, []), query=q)])
        search.tick(self.ctx)

    def job(self):
        [(jid, j)] = [(k, v) for k, v in (self.ctx.store.get(search.SEARCH_JOBS_KEY) or {}).items() if not v.get("saved")]
        return jid, sorted(j["queries"])

    def test_nothing_under_the_full_title_is_searched_once_more_by_the_shorter_ones(self):
        search.tick(self.ctx)
        jid, asked = self.job()
        self.assertEqual(asked, [self.full])
        self.answer(jid, {})
        self.assertEqual((self.ctx.kinds("search"), search._live_items(self.ctx.store)), ([], {}), "not a miss yet")
        jid, asked = self.job()
        self.assertEqual(asked, sorted(self.SHORT))
        self.answer(jid, {self.SHORT[1]: [res(5, "The.Example.2017.1080p.WEB-DL.x264.DDP5.1-AAA")]})
        self.assertEqual([r[3]["link"]["infohash"] for r in self.ctx.kinds("link")], [hx(5)])
        self.assertEqual([r[3]["result"] for r in self.ctx.kinds("search")], ["no-match"], "it may be another film")
        self.assertEqual([v["query"] for v in search._live_items(self.ctx.store).values()], [self.full])

    def test_a_shorter_title_that_brings_up_the_full_one_finds_it(self):
        search.tick(self.ctx)
        self.answer(self.job()[0], {})
        self.answer(self.job()[0], {self.SHORT[1]: [res(5, "Big.Saga.The.Example.2017.1080p.WEB-DL.x264.DDP5.1-AAA")]})
        self.assertEqual([r[3]["result"] for r in self.ctx.kinds("search")], ["matched"])
        self.assertEqual(search._live_items(self.ctx.store), {}, "the other shorter title's miss queues nothing")

    def test_a_miss_by_every_title_is_recorded_once_and_queued_by_its_full_title(self):
        search.tick(self.ctx)
        self.answer(self.job()[0], {})
        self.answer(self.job()[0], {})
        self.assertEqual([r[3]["result"] for r in self.ctx.kinds("search")], ["no-match"])
        self.assertEqual([v["query"] for v in search._live_items(self.ctx.store).values()], [self.full])
        self.assertEqual(self.ctx.store.get(search.SHORT_KEY), {}, "and it is not asked a third time")

    def test_a_site_that_failed_the_first_time_still_brings_it_back_tomorrow(self):
        search.tick(self.ctx)
        jid = self.job()[0]
        rows = self.site_rows([], query=self.full)
        rows[1]["error"] = "network"
        self.put_result(jid, rows)
        search.tick(self.ctx)
        self.answer(self.job()[0], {})
        [r] = self.ctx.kinds("search")
        self.assertEqual(r[3]["next"], ago(days=-search.PARTIAL_RETRY_DAYS))

    def test_a_result_that_may_be_another_film_is_kept_but_finds_nothing(self):
        search.tick(self.ctx)
        self.answer(self.job()[0], {self.full: [res(5, "Big.Saga.The.Example.2018.1080p.WEB-DL.x264.DDP5.1-AAA")]})
        self.assertEqual([r[3]["link"]["infohash"] for r in self.ctx.kinds("link")], [hx(5)])
        self.assertEqual(self.ctx.kinds("search"), [])
        self.assertIn("refused: identity 1", self.ctx.logs[-1])
        self.answer(self.job()[0], {})
        self.assertEqual([r[3]["result"] for r in self.ctx.kinds("search")], ["no-match"])
        self.assertEqual(len(search._live_items(self.ctx.store)), 1)

    def test_a_film_found_by_its_full_title_is_not_searched_again(self):
        search.tick(self.ctx)
        self.answer(self.job()[0], {self.full: [res(5, "Big.Saga.The.Example.2017.1080p.WEB-DL.x264.DDP5.1-AAA")]})
        self.assertEqual([r[3]["result"] for r in self.ctx.kinds("search")], ["matched"])
        self.assertFalse(self.ctx.store.get(search.SHORT_KEY))


class TwoNames(SearchFixture):
    """A show whose folder says "Harbour" and that Plex calls "Example": a release may carry either name."""
    THERE = "/queue/Vol/TV/Harbour (2017)"
    BOTH = ["Example S01", "Harbour S01"]

    def setUp(self):
        super().setUp()
        ep = Episode(key="S01E01", file="Harbour - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=9,
                     covered_by="L1", search=Search(last=ago(days=1), result="matched", rules=RULES))
        self.ctx.docs[self.THERE] = ShowDoc(title="Example", ids=[UniqueId("tvdb", "5")], seasons=[Season(number=1, episodes=[ep])])
        self.ctx.store.items = [{"path": self.THERE + "/tvshow.nfo", "kind": "show", "redownload": None}]
        self.ctx.store.put(search.TITLE_LOOKUP_KEY, {t: {"n": 1, "ids": ["5"], "at": ago(days=1)} for t in ("example", "harbour")})
        self.unit = [self.THERE, "S01", "season", ""]

    def answers(self, query, *results):
        self.pending("srch-1", {q: [self.unit] for q in self.BOTH})
        self.put_result("srch-1", [r for q in self.BOTH for r in self.site_rows(results if q == query else [], query=q)])
        search.tick(self.ctx)

    def test_both_names_are_asked_in_one_job(self):
        self.ctx.docs[self.THERE].seasons[0].episodes[0].search.rules = RULES - 1
        search.tick(self.ctx)
        [job] = self.ctx.relay.job_files().values()
        self.assertEqual([it["query"] for it in job["items"]], self.BOTH)
        [saved] = self.ctx.store.get(search.SEARCH_JOBS_KEY).values()
        self.assertEqual(saved["queries"], {q: [self.unit] for q in self.BOTH})

    def test_a_shows_special_version_reaches_the_search(self):
        doc = self.ctx.docs[self.THERE]
        doc.title, doc.edition, doc.seasons[0].episodes[0].search.rules = "Harbour", "Superfan Episodes", RULES - 1
        search.tick(self.ctx)
        [job] = self.ctx.relay.job_files().values()
        self.assertEqual([it["query"] for it in job["items"]], ["Harbour superfan S01"])

    def test_a_shows_two_names_never_part_at_a_jobs_end(self):
        one = {"kind": "season", "title": "Other", "season": 1}
        two = {"kind": "season", "title": "Example", "also": "Harbour", "season": 1}
        names = lambda n: [search.query_for(t) for t in search.by_name([one, two], n)]
        self.assertEqual((names(2), names(3)), (["Other S01"], ["Other S01"] + self.BOTH))

    def test_a_find_under_either_name_is_a_find(self):
        for query, name in zip(self.BOTH, ("Example", "Harbour")):
            with self.subTest(name):
                self.ctx.rows.clear()
                self.answers(query, res(5, f"{name}.S01.1080p.WEB-DL.DDP5.1.x264-AAA"))
                self.assertEqual([r[3]["link"]["infohash"] for r in self.ctx.kinds("link")], [hx(5)])
                self.assertEqual({r[3]["result"] for r in self.ctx.kinds("search")}, {"matched"})
                self.assertEqual(search._live_items(self.ctx.store), {}, "the other name's miss queues nothing")

    def test_a_miss_under_both_queues_both(self):
        self.answers("")
        self.assertEqual({r[3]["result"] for r in self.ctx.kinds("search")}, {"no-match"})
        self.assertEqual({v["query"] for v in search._live_items(self.ctx.store).values()}, set(self.BOTH))

    def test_another_show_by_the_folders_name_leaves_it_unknown(self):
        doc, seen = self.ctx.docs[self.THERE], self.ctx.store.get(search.TITLE_LOOKUP_KEY)
        shared = lambda: search._unit(doc, "S01", "season", "", target=self.THERE, store=self.ctx.store)[0].shared_title
        self.assertIs(shared(), False)
        for harbour, want in (({"n": 0, "ids": []}, False), ({"n": 1, "ids": ["9"]}, True), ({"n": 2, "ids": ["5", "9"]}, True), (None, None)):
            self.ctx.store.put(search.TITLE_LOOKUP_KEY, {**seen, "harbour": harbour})
            self.assertIs(shared(), want, harbour)

    def test_both_names_are_looked_up(self):
        self.ctx.store.put(search.TITLE_LOOKUP_KEY, {})
        self.ctx.sonarr = types.SimpleNamespace(get=lambda path, term: [{"title": term, "tvdbId": 5}])
        self.answers("Harbour S01", res(5, "Harbour.S01.1080p.WEB-DL.DDP5.1.x264-AAA"))
        self.assertEqual({k: v["ids"] for k, v in self.ctx.store.get(search.TITLE_LOOKUP_KEY).items()}, {"example": ["5"], "harbour": ["5"]})


class ShowsWait(SearchFixture):
    """A show is searched only once its .nfo says who it is: its ids, year and special version come together."""
    def setUp(self):
        super().setUp()
        ep = Episode(key="S01E01", file="Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=9)
        self.ctx.docs = {SHOW: ShowDoc(title="Example Show", year=2017, seasons=[Season(number=1, episodes=[ep])])}
        self.ctx.store.items = [{"path": SHOW + "/tvshow.nfo", "kind": "show", "redownload": None}]

    def asked(self):
        search.tick(self.ctx)
        return [it["query"] for job in self.ctx.relay.job_files().values() for it in job["items"]]

    def waits(self):
        return [m for m in self.ctx.logs if "wait" in m and "ids" in m]

    def test_a_show_with_no_ids_is_not_searched_and_is_counted(self):
        self.assertEqual(self.asked(), [])
        self.assertEqual(self.waits(), ["nfo: 1 shows wait for their ids before they are searched"])

    def test_it_is_searched_once_it_has_them(self):
        self.ctx.docs[SHOW].ids = [UniqueId("tvdb", "5")]
        self.assertEqual(self.asked(), ["Example Show S01"])      # its episode, once no pack covers it
        self.assertEqual(self.waits(), [])

    def test_the_count_is_logged_when_it_changes(self):
        for _ in range(2):
            self.ctx.store.put(search.SCAN_IDLE_KEY, "")
            search.tick(self.ctx)
        self.assertEqual(len(self.waits()), 1)
        self.ctx.docs[SHOW].ids = [UniqueId("tvdb", "5")]
        self.ctx.store.put(search.SCAN_IDLE_KEY, "")
        search.tick(self.ctx)
        self.assertEqual(self.waits()[1:], ["nfo: no show waits for its ids any more"])

    def test_a_scan_that_stops_early_forgets_no_waiting_show(self):
        search.tick(self.ctx)
        self.ctx.store.put(search.SCAN_IDLE_KEY, "")
        self.ctx.docs[MOVIE] = movie_doc()
        self.ctx.docs[MOVIE].versions[0].search = None
        self.ctx.store.items.insert(0, {"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": None})
        with patch.object(search, "SEARCH_JOB_MAX", 1):
            search.tick(self.ctx)
        self.assertEqual(self.waits(), ["nfo: 1 shows wait for their ids before they are searched"])

    def test_a_show_that_left_the_library_waits_no_more(self):
        search.tick(self.ctx)
        self.ctx.store.put(search.SCAN_IDLE_KEY, "")
        self.ctx.store.items = []
        search.tick(self.ctx)
        self.assertEqual(self.waits()[1:], ["nfo: no show waits for its ids any more"])

    def test_a_changing_count_is_logged_once_an_hour(self):
        for n in range(3):
            there = f"/queue/Vol/TV/Example {n}"
            self.ctx.docs[there] = ShowDoc(title=f"Example {n}")
            self.ctx.store.items.append({"path": there + "/tvshow.nfo", "kind": "show", "redownload": None})
            self.ctx.store.put(search.SCAN_IDLE_KEY, "")
            search.tick(self.ctx)
        self.assertEqual([m.split()[1] for m in self.waits()], ["2"])
        self.ctx.store.put(search.SCAN_IDLE_KEY, "")
        self.ctx.now += datetime.timedelta(hours=1)
        search.tick(self.ctx)
        self.assertEqual([m.split()[1] for m in self.waits()], ["2", "4"])

    def test_a_film_never_waits(self):
        self.ctx.docs = {MOVIE: movie_doc()}
        self.ctx.docs[MOVIE].ids, self.ctx.docs[MOVIE].versions[0].search = [], None
        self.ctx.store.items = [{"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": None}]
        self.assertEqual(len(self.asked()), 1)
        self.assertEqual(self.waits(), [])


class NumberedTitleLookup(SearchFixture):
    def test_tvdb_is_asked_about_the_whole_name(self):
        ep = Episode(key="S01E01", file="Harbour.2099.S01E01.1080p.WEB-DL.DDP5.1.x264-GRP.mkv", size=9)
        doc = ShowDoc(title="Harbour 2099", year=2026, ids=[UniqueId("tvdb", "5")], seasons=[Season(number=1, episodes=[ep])])
        self.ctx.sonarr = FakeSonarr([{"title": "Harbour 2099", "tvdbId": 5}, {"title": "Harbour", "tvdbId": 6}, {"title": "Harbour (2005)", "tvdbId": 7}])
        there = "/queue/Vol/TV/Harbour 2099 (2026)"
        search.look_up_names(self.ctx, there, doc, NOW)
        self.assertIs(search._unit(doc, "S01", "season", "", target=there, store=self.ctx.store)[0].shared_title, False)
        self.ctx.sonarr.hits.append({"title": "Harbour 2099", "tvdbId": 8})
        self.ctx.store.put(search.TITLE_LOOKUP_KEY, {})
        search.look_up_names(self.ctx, there, doc, NOW)
        self.assertIs(search._unit(doc, "S01", "season", "", target=there, store=self.ctx.store)[0].shared_title, True)


class RulesVersion(SearchFixture):
    """Each search and each link it found says which rules judged it; one judged by older rules is due at once."""
    SOON = "2027-01-15T00:00:00+00:00"          # a no-match's next search

    def film(self, rules, *links, result="no-match"):
        self.ctx.docs[MOVIE] = movie_doc(links, search_state=Search(last=ago(days=2), result=result,
                                                                    next=self.SOON if result == "no-match" else "", rules=rules))
        self.ctx.store.items = [{"path": MOVIE + "/movie.nfo", "kind": "movie", "redownload": None}]
        return self.ctx.docs[MOVIE]

    def found(self, n, name, rules):
        ln = link_obj(f"L{n}", n, "GRP", 20)
        ln.name, ln.rules, ln.found.how = name, rules, "search"
        return ln

    def due(self, doc):
        return [t["id"] for t in search.backfill_targets(search._items(MOVIE, doc), NOW, 5)]

    def test_a_search_by_older_rules_is_due_at_once(self):
        self.assertEqual(len(self.due(self.film(None))), 1, "saved before there was a version")
        self.assertEqual(len(self.due(self.film(RULES - 1))), 1)
        self.assertEqual(self.due(self.film(RULES)), [], "a no-match by today's rules waits out its 30 days")

    def test_a_link_by_older_rules_makes_its_film_due_whatever_its_score(self):
        links = [self.found(n, web_name(g), RULES) for n, g in enumerate("ABCDE", 1)]
        doc = self.film(RULES, *links, result="matched")
        doc.versions[0].redownload = 99
        self.assertEqual(self.due(doc), [])
        links[2].rules = RULES - 1
        self.assertEqual(len(self.due(doc)), 1)
        links[2].found.how = "original-download"
        self.assertEqual(self.due(doc), [], "no rule chose the file's own download")

    def test_a_season_is_due_by_its_oldest_rules_and_an_episode_by_its_own(self):
        done = lambda rules: Search(last=ago(days=2), result="matched", rules=rules)
        eps = [Episode(key=f"S01E0{n}", file=f"Example Show - S01E0{n} [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=9,
                       covered_by="L1", search=done(r)) for n, r in ((1, RULES), (2, RULES - 1))]
        doc = ShowDoc(title="Example Show", seasons=[Season(number=1, episodes=eps)])
        due = lambda: [t["kind"] for t in search.backfill_targets(search._items(SHOW, doc), NOW, 5)]
        self.assertEqual(due(), ["season"], "a covered episode is judged with its season")
        eps[1].search = done(RULES)
        self.assertEqual(due(), [])

    def test_what_a_search_saves_carries_the_rules(self):
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(5, web_name("AAA"))]))
        search.tick(self.ctx)
        self.assertEqual([r[3]["link"]["rules"] for r in self.ctx.kinds("link")], [RULES])
        self.assertEqual([r[3]["rules"] for r in self.ctx.kinds("search")], [RULES])

    def test_a_search_judges_the_older_links_again(self):
        good, bad = self.found(1, web_name("AAA"), None), self.found(2, "Example.Film.2017.1080p.HDTS.x264-BBB", None)
        kept = self.found(3, "Example.Film.2017.1080p.HDTS.x264-CCC", None)
        kept.found.how = "original-download"
        self.film(None, good, bad, kept)
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([res(2, bad.name)]))
        search.tick(self.ctx)
        self.assertEqual([r[3] for r in self.ctx.kinds("rejudge")], [
            {"infohash": hx(1), "match": "exact", "rules": RULES,
             "states": {"resolution": "stated", "source": "stated", "audio": "stated", "channels": "stated"}}])
        self.assertEqual([(r[3]["infohash"], r[3]["reason"]) for r in self.ctx.kinds("abandon")], [(hx(2), "wrong")])
        self.assertEqual(self.ctx.kinds("link"), [], "nor is it found again")

    def test_an_older_link_that_holds_our_very_file_is_never_dropped(self):
        big = 2 * 10 ** 9
        bad = self.found(2, "Example.Film.2017.1080p.HDTS.x264-BBB", None)
        self.film(None, bad).versions[0].size = big
        for size, kinds in ((big, ["rejudge"]), (big + 1, ["abandon"])):
            self.ctx.rows.clear()
            self.ctx.store.put(check.META_FILES_PREFIX + hx(2), {"at": ago(days=1), "verdict": "ok", "files": [["a.mkv", size]]})
            search._rejudge(self.ctx, MOVIE, self.ctx.docs[MOVIE], "", ago())
            self.assertEqual([r[1] for r in self.ctx.rows], kinds)

    def test_nor_is_an_older_pack_that_holds_one_of_our_episodes(self):
        big = 10 ** 9
        pack = self.found(1, "Example.Show.S01.720p.WEB-DL.DDP5.1.x264-AAA", None)
        pack.covers, pack.kind = "S01", "season-pack"
        eps = [Episode(key=f"S01E0{n}", file=f"Example Show - S01E0{n} [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=big + n) for n in (1, 2)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", links=[pack], seasons=[Season(number=1, episodes=eps)])
        for size, kinds in ((big + 2, ["rejudge"]), (big, ["abandon"])):
            self.ctx.rows.clear()
            self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"at": ago(days=1), "verdict": "ok", "files": [["a.mkv", 5], ["b.mkv", size]]})
            search._rejudge(self.ctx, SHOW, self.ctx.docs[SHOW], "S01", ago())
            self.assertEqual([r[1] for r in self.ctx.rows], kinds)

    def test_an_older_link_that_also_covers_an_offloaded_season_stays(self):
        # it isn't S01's any more, but no copy of S02 is left to judge it by: unknown is not a no
        pack = self.found(1, "Example.Show.S01-S02.720p.WEB-DL.DDP5.1.x264-AAA", None)
        pack.covers = "S01,S02"
        only = self.found(2, "Example.Show.S01.720p.WEB-DL.DDP5.1.x264-AAA", None)
        only.covers = "S01"
        eps = [Episode(key="S01E01", file="Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=9),
               Episode(key="S02E01", on_nas=False)]
        self.ctx.docs[SHOW] = ShowDoc(title="Example Show", links=[pack, only],
                                      seasons=[Season(number=n, episodes=[e]) for n, e in enumerate(eps, 1)])
        self.pending("srch-1", {QUERY: [[SHOW, "S01", "season", ""]]})
        self.put_result("srch-1", self.site_rows([res(9, "Example.Show.S01.1080p.WEB-DL.DDP5.1.x264-BBB")]))
        search.tick(self.ctx)
        self.assertEqual([r[3] for r in self.ctx.kinds("rejudge")], [
            {"infohash": hx(1), "match": pack.match, "rules": RULES, "states": None}])
        self.assertEqual([r[3]["infohash"] for r in self.ctx.kinds("abandon")], [hx(2)])

    def test_a_result_no_site_answered_judges_nothing(self):
        self.film(None, self.found(2, "Example.Film.2017.1080p.HDTS.x264-BBB", None))
        self.pending("srch-1", {QUERY: [[MOVIE, "", "movie", WEB]]})
        self.put_result("srch-1", self.site_rows([], error="network"))
        search.tick(self.ctx)
        self.assertEqual(self.ctx.rows, [])

    def test_the_nfo_keeps_the_rules_and_an_older_file_stays_as_it_was(self):
        doc = self.film(RULES, self.found(1, web_name("AAA"), RULES))
        with tempfile.NamedTemporaryFile() as f:
            f.write(render(doc))
            f.flush()
            again = read_doc(f.name)
        self.assertEqual((again.versions[0].search.rules, again.links[0].rules), (RULES, RULES))
        self.assertNotIn(b"rules=", render(self.film(None, self.found(1, web_name("AAA"), None))))


class Country(unittest.TestCase):
    def test_a_shows_country_comes_from_sonarrs_title_for_its_own_id(self):
        store = FakeCtx().store
        doc = ShowDoc(title="Example Show", ids=[UniqueId("tvdb", "100001")], seasons=[Season(number=1, episodes=[
            Episode(key="S01E01", file="Example Show - S01E01 [1080p WEB-DL x264 DDP 5.1]-GRP.mkv", size=9)])])
        unit = lambda: search._unit(doc, "S01", "season", None, store=store)[0]
        self.assertEqual(unit().country, "")
        hits = [{"title": "Example Show (US)", "tvdbId": 100001}, {"title": "Example Show (UK)", "tvdbId": 100002}]
        search.look_up_title(store, FakeSonarr(hits), "Example Show", NOW)
        self.assertEqual(unit().country, "us")
        kind = lambda name: match_detail(unit(), parse_release(name), cand_name=name)[0]
        self.assertEqual(kind("Example.Show.US.S01.1080p.WEB-DL.x264.DDP5.1-AAA"), "exact")
        self.assertIsNone(kind("Example.Show.UK.S01.1080p.WEB-DL.x264.DDP5.1-AAA"))


if __name__ == "__main__":
    unittest.main()
