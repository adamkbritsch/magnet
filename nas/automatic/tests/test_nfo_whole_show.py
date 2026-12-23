"""A show is searched whole first, then season by season, then episode by episode. Made-up names and hashes only."""
import datetime
import unittest
from types import SimpleNamespace
from unittest import mock

from automatic.nfo import check, scoring, search
from automatic.nfo.constants import MAX_LINKS
from automatic.nfo.doc import Episode, Found, Link, Quality, Search, Season, ShowDoc, UniqueId, derive
from automatic.nfo.match import RULES
from automatic.nfo.types import Check, Candidate
from test_nfo_runners import NOW, SearchFixture, ago, hx, res, uri

SHOW = "/queue/Vol/TV-Shows/Example Show"
COMPLETE, RANGE = "Example Show complete", "Example Show season 1-3"


def ep(season, n, resolution="1080p", **kw):
    f = f"Season {season:02d}/Example Show - S{season:02d}E{n:02d} [{resolution} WEB-DL x264 DDP 5.1]-GRP.mkv"
    return Episode(key=f"S{season:02d}E{n:02d}", **{"file": f, "size": 2 * 10 ** 9, "release": f, "quality": Quality(
        resolution=resolution, source="WEB-DL", audio="DDP", channels="5.1"), **kw})


def show(*seasons, links=(), **kw):
    return ShowDoc(title="Example Show", ids=[UniqueId("tvdb", "1")], links=list(links), seasons=[
        Season(number=n, folder=f"Season {n:02d}", episodes=eps) for n, eps in enumerate(seasons, 1)], **kw)


def three(**kw):
    return show(*([ep(n, 1), ep(n, 2)] for n in (1, 2, 3)), **kw)


def name(holds, group="AAA", quality="1080p.WEB-DL.x264.DDP5.1"):
    return f"Example.Show.{holds}.{quality}-{group}"


def link(lid, n, covers, kind, seeders=50, status="alive", group="AAA", **kw):
    checks = [] if status == "unchecked" else [Check(ago(days=2), seeders, 0, 0, 2, "scrape", 2)]
    return Link(**{**dict(id=lid, kind=kind, covers=covers, covers_from="name", match="exact", status=status, uri=uri(n), infohash=hx(n),
                          name=name(covers or "COMPLETE", group), size=10 ** 10, rules=RULES, found=Found(how="search"), checks=checks), **kw})


class ShowFixture(SearchFixture):
    def setUp(self):
        super().setUp()
        self.ctx.docs[SHOW] = self.doc = three()
        self.ctx.store.items = [{"path": SHOW + "/tvshow.nfo", "kind": "show", "redownload": None}]

    def out(self):
        """What is asked and not answered yet."""
        return sorted(q for job in self.ctx.store.get(search.SEARCH_JOBS_KEY, {}).values() if not job.get("saved")
                      for q in job["queries"])

    def answer(self, found=None):
        """Every job out comes back, with {query: results}; the writer writes what is recorded on the episodes."""
        for jid, job in self.ctx.store.get(search.SEARCH_JOBS_KEY).items():
            self.put_result(jid, sum((self.site_rows((found or {}).get(q, []), query=q) for q in job["queries"]), []))
        self.ctx.rows.clear()
        search.tick(self.ctx)
        for r in self.ctx.kinds("search"):
            for e in [e for s in self.doc.seasons for e in s.episodes if e.key == r[3]["unit"]]:
                e.search = Search(last=self.ctx.now.isoformat(), result=r[3]["result"], next=r[3]["next"], rules=RULES)

    def later(self, **kw):
        self.ctx.now += datetime.timedelta(**kw)
        search.tick(self.ctx)

    def found(self, unit, kind, *results, doc=None):
        """The links recorded when one question is answered with these results: {hash number: the link row}."""
        if doc is not None:
            self.ctx.docs[SHOW] = self.doc = doc
        self.ctx.rows.clear()
        self.ctx.store.put(search.SEARCH_JOBS_KEY, {})
        self.pending("srch-1", {"q": [[SHOW, unit, kind, ""]]})
        self.put_result("srch-1", self.site_rows(list(results), query="q"))
        self.ctx.store.items = []
        search.tick(self.ctx)
        return {int(r[3]["link"]["infohash"], 16) - 0xbeef0000: r[3]["link"] for r in self.ctx.kinds("link")}


class Steps(ShowFixture):
    def test_a_show_is_asked_for_whole_before_its_seasons(self):
        search.tick(self.ctx)
        self.assertEqual(self.out(), [COMPLETE, RANGE])
        self.answer()
        self.assertEqual(self.out(), ["Example Show S01", "Example Show S02", "Example Show S03"], "at once: nothing to wait for")
        self.answer()
        self.later(minutes=5)
        self.assertEqual(len(self.out()), 6, "and then its episodes")

    def test_a_show_with_another_name_is_asked_by_both(self):
        [t] = [t for t in search.backfill_targets(search._items(SHOW, self.doc), NOW, 25) if t["kind"] == "show"]
        asked = [search.query_for(x) for x in search.by_name([dict(t, also="Other Name")])]
        self.assertEqual(asked, [COMPLETE, RANGE, "Other Name complete", "Other Name season 1-3"])

    def test_a_show_with_one_season_has_no_step_of_its_own(self):
        self.ctx.docs[SHOW] = show([ep(1, 1)])
        search.tick(self.ctx)
        self.assertEqual(self.out(), ["Example Show S01"])
        self.assertEqual(self.found("S01", "season", res(1, name("S01"))).keys(), {1})

    def test_specials_are_no_second_season(self):
        self.doc.seasons = [Season(number=0, episodes=[Episode(key="S00E01", file="Specials/x.mkv", size=1)]), self.doc.seasons[0]]
        search.tick(self.ctx)
        self.assertNotIn(COMPLETE, self.out())

    def test_its_search_puts_off_no_season_and_is_repeated_like_any_other(self):
        search.tick(self.ctx)
        self.answer()
        self.assertEqual(self.ctx.kinds("search"), [], "nothing is written on an episode")
        said = self.ctx.store.get(search.SHOW_PREFIX + SHOW)
        self.assertEqual((said["result"], said["next"], said["rules"]), ("no-match", "2027-01-20T12:00:00+00:00", RULES))
        self.answer()
        self.later(minutes=5)
        self.answer()
        self.later(days=29)
        self.assertEqual(self.out(), [])
        self.later(days=2)
        self.assertEqual(self.out(), [COMPLETE, RANGE], "whole again, before its seasons")

    def test_a_miss_with_a_site_away_is_asked_again_the_next_day(self):
        search.tick(self.ctx)
        [jid] = self.ctx.store.get(search.SEARCH_JOBS_KEY)
        rows = self.site_rows([], query=COMPLETE) + self.site_rows([], query=RANGE)
        next(r for r in rows if r["site"] == "knaben")["error"] = "network"
        self.put_result(jid, rows)
        search.tick(self.ctx)
        self.assertEqual(self.ctx.store.get(search.SHOW_PREFIX + SHOW)["next"], "2026-12-22T12:00:00+00:00")

    def test_older_rules_make_it_due(self):
        self.ctx.store.put(search.SHOW_PREFIX + SHOW, {"last": ago(days=1), "result": "matched", "next": "", "rules": RULES - 1})
        search.tick(self.ctx)
        self.assertEqual(self.out(), [COMPLETE, RANGE])


class Missing(ShowFixture):
    """An episode that is not on the NAS and that no link has makes its season's number 0. A search for the files that
    are here goes by theirs."""
    def lacking(self, seeders=60, missing=True):
        done = Search(last=ago(days=8), result="matched", rules=RULES)
        eps = [[ep(s, n, search=done) for n in (1, 2)] + [Episode(key=f"S{s:02d}E03", on_nas=not missing, file="" if missing else "x.mkv",
                                                                  quality=Quality(resolution="1080p"), search=done)] * missing for s in (1, 2)]
        links = [link(f"L{i}", i, f"S{s:02d}E{n:02d}", "episode", seeders, group=g, size=2 * 10 ** 9 + i * 10 ** 7)
                 for i, (s, n, g) in enumerate(((s, n, g) for s in (1, 2) for n in (1, 2) for g in ("AAA", "BBB", "CCC")), 1)]
        self.ctx.docs[SHOW] = self.doc = show(*eps, links=links)
        for ln in links:
            self.ctx.store.put(check.META_FILES_PREFIX + ln.infohash, {"at": ago(days=1), "verdict": "ok", "files": [[ln.name + ".mkv", ln.size]]})
        self.ctx.store.put(search.TITLE_LOOKUP_KEY, {search.show_title("Example Show")[0]: {"at": NOW.isoformat(), "n": 1}})
        derive(self.doc)
        scoring.rate(self.doc, self.ctx.store, SHOW)
        self.ctx.store.put(search.SHOW_PREFIX + SHOW, {"last": ago(days=8), "result": "matched", "next": "", "rules": RULES})

    def due(self):
        return [t["where"][1] for t in search._targets(self.ctx, self.ctx.now)]

    def test_files_with_good_links_are_not_searched_again_each_week_for_it(self):
        self.lacking()
        self.assertEqual([s.redownload for s in self.doc.seasons] + [self.doc.summary.redownload], [0, 0, 0], "the number itself stays")
        self.assertEqual(self.due(), [])
        self.assertEqual([s.redownload for s in self.doc.seasons], [0, 0])

    def test_files_with_weak_links_still_are(self):
        self.lacking(seeders=1)
        self.assertEqual(self.due(), ["all"])
        self.ctx.store.put(search.SHOW_PREFIX + SHOW, {"last": ago(days=1), "result": "no-match", "next": ago(days=-29), "rules": RULES})
        self.ctx.store.put(search.SCAN_IDLE_KEY, "")
        self.assertEqual(self.due()[:2], ["S01", "S02"])

    def test_the_missing_episode_keeps_its_own_turn(self):
        self.lacking()
        self.ctx.store.put(search.SEARCH_MISSING_KEY, True)
        self.assertEqual(self.due(), ["S01E03", "S02E03"])


class Unsafe(ShowFixture):
    """A season under SAFE_SCORE once its links are checked gets its episodes searched too."""
    def scored(self, score, status="alive"):
        self.setUp()
        done = Search(last=ago(days=1), result="matched", rules=RULES)
        self.doc = show([ep(1, 1, covered_by="L1", search=done), ep(1, 2, covered_by="L1", search=done)],
                        links=[link("L1", 1, "S01", "season-pack", status=status)])
        self.doc.seasons[0].redownload = score
        self.ctx.docs[SHOW] = self.doc
        search.tick(self.ctx)
        return self.out()

    def test_its_episodes_are_asked_once_by_themselves(self):
        own = ["Example Show S01E01", "Example Show S01E02"]
        self.assertEqual(self.scored(search.SAFE_SCORE - 1), own)
        self.answer()
        self.later(days=1)
        self.assertEqual(self.out(), [])

    def test_a_safe_one_and_one_not_checked_yet_wait(self):
        self.assertEqual(self.scored(search.SAFE_SCORE), [])
        self.assertEqual(self.scored(None), [])
        self.assertEqual(self.scored(70, status="unchecked"), [])


class Links(ShowFixture):
    def test_a_pack_of_several_seasons_is_one_link_for_all_of_them(self):
        got = self.found("all", "show", res(1, name("S01-S03")), res(2, name("COMPLETE", "BBB")), res(3, name("Seasons.1-2", "CCC")))
        self.assertEqual({n: (x["kind"], x["covers"], x["match"]) for n, x in got.items()},
                         {1: ("multi-season", "S01-S03", "exact"), 2: ("complete-series", "S01-S03", "exact"),
                          3: ("multi-season", "S01-S02", "exact")})
        self.assertEqual({r[3]["unit"] for r in self.ctx.kinds("link")}, {"all"})
        self.assertEqual(self.ctx.store.get(search.SHOW_PREFIX + SHOW)["result"], "matched")
        self.assertEqual(search._live_items(self.ctx.store), {})

    def test_it_is_judged_season_by_season(self):
        mixed = show([ep(1, 1)], [ep(2, 1)], [ep(3, 1, "2160p")])
        self.assertEqual(self.found("all", "show", res(1, name("S01-S03")), doc=mixed)[1]["covers"], "S01-S03",
                         "good enough for two: the third goes on to links of its own")
        low = show([ep(1, 1, "2160p")], [ep(2, 1, "2160p")])
        self.assertEqual(self.found("all", "show", res(1, name("S01-S03")), doc=low), {})
        self.assertEqual(self.ctx.store.get(search.SHOW_PREFIX + SHOW)["result"], "no-match")
        self.assertEqual([i["query"] for i in search._live_items(self.ctx.store).values()], ["q"])

    def test_places_of_their_own(self):
        full = [link(f"L{i}", i, "S01", "season-pack", group=f"G{i}") for i in range(1, MAX_LINKS + 1)]
        got = self.found("all", "show", res(11, name("S01-S03")), doc=three(links=full))
        self.assertEqual(set(got), {11}, "a full season doesn't refuse one")
        self.assertEqual(self.ctx.kinds("abandon"), [])
        whole = [link(f"L{i}", i, "S01-S03", "multi-season", group=f"G{i}") for i in range(1, MAX_LINKS + 1)]
        got = self.found("S01", "season", res(12, name("S01", "ZZZ")), doc=three(links=whole))
        self.assertEqual(set(got), {12}, "and they use up none of a season's")
        self.assertEqual(self.ctx.kinds("abandon"), [])

    def test_a_sixth_one_takes_a_dead_ones_place(self):
        whole = [link(f"L{i}", i, "S01-S03", "multi-season", group=f"G{i}", status="dead" if i == 3 else "alive",
                      seeders=0 if i == 3 else 50) for i in range(1, MAX_LINKS + 1)]
        self.assertEqual(set(self.found("all", "show", res(12, name("S01-S03", "ZZZ")), doc=three(links=whole))), {12})
        self.assertEqual([r[3]["infohash"] for r in self.ctx.kinds("abandon")], [hx(3)])

    def test_one_that_states_no_quality_comes_after_those_that_do(self):
        packs = [res(i, name("S01-S02", f"G{i}"), seeders=9) for i in range(1, MAX_LINKS + 1)]
        self.assertEqual(set(self.found("all", "show", res(20, "Example.Show.S01-S03.x264-ZZZ", seeders=500), *packs)), {1, 2, 3, 4, 5})
        self.assertEqual({n: x["covers"] for n, x in self.found("all", "show", res(20, "Example.Show.S01-S03.x264-ZZZ")).items()},
                         {20: "S01-S03"}, "with nothing better it is taken, and its files are read")

    def test_five_in_all_the_best_of_every_question_that_found_some(self):
        search.tick(self.ctx)
        self.answer({COMPLETE: [res(i, name("COMPLETE", f"G{i}"), seeders=20 + i) for i in range(1, 7)],
                     RANGE: [res(i, name("S01-S03", f"G{i}"), seeders=20 + i) for i in range(6, 12)]})
        got = [r[3] for r in self.ctx.kinds("link")]
        self.assertEqual({int(x["link"]["infohash"], 16) - 0xbeef0000 for x in got}, {7, 8, 9, 10, 11}, "those that say what they hold")
        self.assertEqual(len(got), MAX_LINKS)

    def test_a_season_pack_two_episodes_searches_found_is_one_of_its_seasons_five(self):
        self.ctx.docs[SHOW] = self.doc = show([ep(1, 1), ep(1, 2)])
        self.pending("srch-1", {q: [[SHOW, u, "episode", ""]] for q, u in (("a", "S01E01"), ("b", "S01E02"))})
        self.put_result("srch-1", sum((self.site_rows([res(n + i, name("S01", f"G{n + i}"), seeders=20 + i) for i in range(5)], query=q)
                                       for q, n in (("a", 1), ("b", 11))), []))
        self.ctx.store.items = []
        search.tick(self.ctx)
        self.assertEqual(len(self.ctx.kinds("link")), MAX_LINKS)

    def test_the_widest_come_first(self):
        packs = [res(i, name("S01-S02", f"G{i}"), seeders=500) for i in range(1, MAX_LINKS + 1)]
        self.assertIn(20, self.found("all", "show", *packs, res(20, name("S01-S03", "ZZZ"), seeders=9)))

    def test_one_found_in_a_seasons_search_is_the_whole_shows(self):
        got = self.found("S02", "season", res(1, name("S01-S03")), res(2, name("S02", "BBB")))
        self.assertEqual({n: (x["kind"], x["covers"]) for n, x in got.items()},
                         {1: ("multi-season", "S01-S03"), 2: ("season-pack", "S02")})
        self.assertEqual({r[3]["result"] for r in self.ctx.kinds("search")}, {"matched"})

    def test_a_pack_that_doesnt_fit_the_season_asked_for_is_no_match_for_it(self):
        mixed = show([ep(1, 1)], [ep(2, 1, "2160p")])
        self.assertEqual(set(self.found("S02", "season", res(1, name("S01-S02")), doc=mixed)), {1})
        self.assertEqual({r[3]["result"] for r in self.ctx.kinds("search")}, {"no-match"})

    def test_a_season_found_on_the_way_goes_to_its_season(self):
        got = self.found("all", "show", res(1, name("S02")), res(2, name("S02E01", "BBB")), res(3, name("S07", "CCC")))
        self.assertEqual({n: (x["kind"], x["covers"]) for n, x in got.items()}, {1: ("season-pack", "S02")})
        self.assertEqual(self.ctx.store.get(search.SHOW_PREFIX + SHOW)["result"], "no-match", "that is no whole show")
        got = self.found("S01E02", "episode", res(4, name("S01", "DDD")), res(5, name("S01E02", "EEE"), size=2 * 10 ** 9))
        self.assertEqual({n: (x["kind"], x["covers"]) for n, x in got.items()}, {4: ("season-pack", "S01"), 5: ("episode", "S01E02")})

    def test_an_episodes_own_links_dont_push_out_its_seasons(self):
        packs = [link(f"L{i}", i, "S01", "season-pack", group=f"G{i}", status="dead", seeders=0) for i in range(1, MAX_LINKS + 1)]
        self.assertEqual(set(self.found("S01E01", "episode", res(9, name("S01E01", "ZZZ"), size=2 * 10 ** 9), doc=three(links=packs))), {9})
        self.assertEqual(self.ctx.kinds("abandon"), [])


class FileLists(unittest.TestCase):
    """What a pack holds comes from its file list, once that is read."""
    def files(self, *keys):
        return [[f"Example.Show/Example.Show.{k}.1080p.WEB-DL.mkv", 1000 + i] for i, k in enumerate(keys)] + [["x/readme.txt", 5]]

    def test_whole_seasons_and_single_episodes(self):
        doc = three()
        both = ("S01E01", "S01E02", "S02E01", "S02E02")
        self.assertEqual(check.pack_covers(doc, self.files(*both, "S03E01", "S03E02")), "S01-S03")
        self.assertEqual(check.pack_covers(doc, self.files(*both, "S03E02")), "S01-S02,S03E02")
        self.assertEqual(check.pack_covers(doc, self.files("S01E01", "S01E02", "S03E01", "S03E02")), "S01,S03")
        self.assertEqual(check.pack_covers(doc, self.files("S01E01-E02", "S07E01", "S07E02", "S07E04")), "S01,S07E01-E02,S07E04")

    def test_a_season_is_whole_only_with_the_episodes_that_are_missing_here_too(self):
        doc = show([ep(1, 1), Episode(key="S01E02", on_nas=False), Episode(key="S01E03", on_nas=False, missing="unconfirmed")], [ep(2, 1)])
        self.assertEqual(check.pack_covers(doc, self.files("S01E01")), "S01E01")
        self.assertEqual(check.pack_covers(doc, self.files("S01E01", "S01E02")), "S01")

    def test_samples_dont_count_and_names_without_numbers_say_nothing(self):
        self.assertIsNone(check.pack_covers(three(), [["Example.Show/01 - Pilot.mkv", 1], ["Example.Show/Sample/Example.Show.S01E01.sample.mkv", 1]]))


class Reading(ShowFixture):
    """The metadata check's result for a link (check._save_metadata)."""
    def read(self, ln, files, verdict="ok", doc=None):
        self.ctx.docs[SHOW] = doc or three(links=[ln])
        self.ctx.rows.clear()
        self.ctx.store.links = [{"target": SHOW, "link_id": ln.id, "kind": ln.kind, "covers": ln.covers, "infohash": ln.infohash,
                                 "uri": ln.uri, "name": ln.name, "size": ln.size, "status": ln.status}]
        check._save_metadata(self.ctx, {"infohash": ln.infohash, "verdict": verdict, "files": files}, NOW)
        return [r[3].get("covers") for r in self.ctx.kinds("evidence")], [r[3]["reason"] for r in self.ctx.kinds("abandon")]

    def files(self, *keys):
        return FileLists.files(self, *keys)

    def test_the_link_says_what_its_files_hold(self):
        whole = link("L1", 1, "S01-S03", "complete-series")
        held = self.files("S01E01", "S01E02", "S02E01", "S02E02")
        self.assertEqual(self.read(whole, held, verdict="wrong"), (["S01-S02"], []), "a guess of ours is no lie of its name")
        self.assertEqual(self.read(link("L2", 2, "S01", "season-pack"), self.files("S01E01")), (["S01E01"], []))

    def test_one_that_holds_none_of_the_show_goes(self):
        whole = link("L1", 1, "S01-S03", "complete-series")
        self.assertEqual(self.read(whole, self.files("S08E01"))[1], ["wrong"])
        self.assertEqual(self.read(whole, [["Example.Show/01.mkv", 1], ["Example.Show/02.mkv", 1]])[1], ["wrong"], "two files for six episodes")
        self.assertEqual(self.read(whole, [[f"Example.Show/{n:02d}.mkv", 1] for n in range(6)]), ([], []))

    def test_a_fake_goes_whatever_episodes_it_holds(self):
        pack, held = link("L1", 1, "S01", "season-pack"), self.files("S01E01", "S01E02")
        self.assertEqual(self.read(pack, held + [["Setup.exe", 5]])[1], ["wrong"])
        self.assertEqual(self.read(pack, held + [["a.7z", 10 ** 6]])[1], ["wrong"], "the archive is the bigger part")
        self.assertEqual(self.read(pack, held + [["subs.zip", 5]])[1], [])
        self.read(pack, held + [["Setup.exe", 5]])
        self.assertEqual([r[3].get("fake") for r in self.ctx.kinds("abandon")][-1:], [True], "even one the owner chose goes")

    def test_an_episodes_link_stays_what_it_says(self):
        self.assertEqual(self.read(link("L1", 1, "S01E01", "episode"), self.files("S01E01")), ([], []))


class Counting(unittest.TestCase):
    def rate(self, doc, lists=None):
        lists = {search.TITLE_LOOKUP_KEY: {"exampleshow": {"n": 1, "ids": ["1"]}}, **(lists or {})}
        store = SimpleNamespace(get=lambda key, default=None: lists.get(key, default))
        for s in doc.seasons:
            for e in s.episodes:
                e.covered_by = " ".join(ln.id for ln in doc.links if search.unit_held(ln.covers, e.key))
        scoring.rate(doc, store)
        return [s.redownload for s in doc.seasons]

    def test_a_season_the_pack_is_too_poor_for_gets_nothing_from_it(self):
        doc = show([ep(1, 1)], [ep(2, 1, "2160p")], links=[link("L1", 1, "S01-S02", "multi-season", odds=0.9)])
        first, second = self.rate(doc)
        self.assertTrue(first > 0 and second == 0, (first, second))

    def test_a_complete_series_counts_once_its_files_are_read(self):
        doc = three(links=[link("L1", 1, "S01-S03", "complete-series", odds=0.9, name=name("COMPLETE"))])
        self.assertEqual(self.rate(doc), [0, 0, 0])
        files = [[f"Example.Show.S{s:02d}E{n:02d}.mkv", 2 * 10 ** 9 + 1] for s in (1, 2, 3) for n in (1, 2)]
        read = {check.META_FILES_PREFIX + hx(1): {"files": files}}
        self.assertTrue(min(self.rate(doc, read)) > 80, self.rate(doc, read))

    def test_a_fake_gives_nothing_back(self):
        """No download with a program in it, or one that is mostly an archive, is ever taken in."""
        doc = show([ep(1, 1)], links=[link("L1", 1, "S01", "season-pack", odds=0.9)])
        video = [["Example.Show.S01E01.mkv", 2 * 10 ** 9 + 1]]
        for more, counts in (([], True), ([["Setup.exe", 5]], False), ([["a.7z", 3 * 10 ** 9]], False), ([["subs.zip", 5]], True)):
            read = {check.META_FILES_PREFIX + hx(1): {"files": video + more}}
            for how in ("search", "original-download"):     # a fake is refused on its way back, even where our file came from it
                doc.links[0].found.how = how
                self.assertEqual(self.rate(doc, read)[0] > 0, counts, (more, how))

    def test_a_fake_with_our_very_file_in_it_gives_nothing_back_either(self):
        doc = show([ep(1, 1)], links=[link("L1", 1, "S01", "season-pack", odds=0.9, name=name("S01", quality="480p.DVDRip.x264"))])
        ours = [["Example.Show.S01E01.mkv", 2 * 10 ** 9]]
        for more, counts in (([], True), ([["Setup.exe", 5]], False)):
            self.assertEqual(self.rate(doc, {check.META_FILES_PREFIX + hx(1): {"files": ours + more}})[0] > 0, counts, more)

    def test_half_a_season_pack_is_judged_against_its_season(self):
        """Its size is a season's, not an episode's: a poor one must not pass for a good episode."""
        doc = show([ep(1, 1), ep(1, 2)], [ep(2, 1)], links=[link("L1", 1, "S01E01", "season-pack", odds=0.9)])
        asked = []
        with mock.patch.object(scoring, "_weight", side_effect=lambda d, ln, unit, *a: asked.append(unit) or 1.0):
            self.rate(doc)
        self.assertEqual(asked, ["S01"])


if __name__ == "__main__":
    unittest.main()
