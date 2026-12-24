"""W4 Task 12: search queries, I4 search jobs, candidates from the worker's rows, pick, backfill order.
Made-up names; the real parse_release, match and rank (W1)."""
import ast
import base64
import datetime
import os
import unittest
import urllib.parse

from automatic.nfo import search
from automatic.nfo.constants import MAX_LINKS
from automatic.nfo.doc import Episode, Quality, Season, ShowDoc
from automatic.nfo.release import parse_release
from automatic.nfo.step1 import describe
from automatic.nfo.search import (SEARCH_JOB_MAX, SITES, Pick, attach_known, backfill_targets, candidates, next_search, pick,
                                  query_for, search_jobs, searched)
from automatic.nfo.types import Candidate

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
WEB = "Example Film (2017) [1080p WEB-DL x264 DDP 5.1]-GRP.mkv"
REMUX = "Example Film (2017) [2160p UHD BluRay REMUX DV HDR10 HEVC 10bit TrueHD 7.1 Atmos]-GROUP.mkv"


def hx(n):
    return "%040x" % (0xfeed0000 + n)


def cand(name, n, seeders=10, size=None, tol=0):
    return Candidate(name, hx(n), "magnet:?xt=urn:btih:" + hx(n), seeders, 1, size, None, "apibay", tol)


def web(group, n, seeders=10):
    return cand(f"Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-{group}", n, seeders)


def link(id, c, alive=True, kind="exact"):
    return {"id": id, "infohash": c.infohash, "match": kind, "alive": alive, "candidate": c}


def ago(**kw):
    return (NOW - datetime.timedelta(**kw)).isoformat(timespec="seconds")


def item(id, kind="movie", score=None, last="", nxt="", alive=0, made_from=None, release=WEB, season=None,
         episodes=(), covered=False, imdb=None):
    return {"id": id, "kind": kind, "title": "Example Film" if kind == "movie" else "Example Show",
            "year": 2017 if kind == "movie" else None, "release": release, "made_from": made_from,
            "search": {"last": last, "result": "matched" if last else "", "next": nxt} if last or nxt else None,
            "score": score, "alive_links": alive, "season": season, "episodes": episodes, "air_date": None,
            "imdb": imdb, "covered": covered}


class QueryTest(unittest.TestCase):
    def test_query_normalises_ampersand_unicode_punctuation(self):
        t = {"kind": "movie", "title": "Am\u00e9 & Li\u00e9: D\u00e9j\u00e0 Vu (Cut)", "year": 2017, "resolution": "2160p"}
        self.assertEqual(query_for(t), "Ame and Lie Deja Vu Cut 2017 2160p")
        self.assertEqual(query_for(dict(t, title="It's [Not] {A} \"Test\"!?, Really.", resolution=None)),
                         "Its Not A Test Really 2017")

    def test_query_drops_apostrophes_so_names_join(self):
        movie = {"kind": "movie", "title": "Example\u2019s Eleven", "year": 2001, "resolution": "1080p"}
        self.assertEqual(query_for(movie), "Examples Eleven 2001 1080p")
        self.assertEqual(query_for(dict(movie, title="Example's Eleven")), "Examples Eleven 2001 1080p")

    def test_season_and_episode_and_daily_queries(self):
        show = {"title": "Example Show", "year": None, "resolution": None}
        self.assertEqual(query_for(dict(show, kind="season", season=1)), "Example Show S01")
        self.assertEqual(query_for(dict(show, kind="episode", season=1, episodes=(5,))), "Example Show S01E05")
        self.assertEqual(query_for(dict(show, kind="episode", season=2, episodes=(3, 4))), "Example Show S02E03")
        self.assertEqual(query_for(dict(show, kind="episode", season=None, episodes=(), air_date="2026-03-14")),
                         "Example Show 2026 03 14")

    def test_jobs_dedupe_queries_and_cap_25(self):
        targets = [{"kind": "movie", "title": f"Example Film {n}", "year": 2017, "resolution": None} for n in range(27)]
        targets += targets[:3]                                       # the same queries again
        ids = iter(["j1", "j2", "j3"])
        jobs = search_jobs(targets, lambda: next(ids))
        self.assertEqual(SEARCH_JOB_MAX, 25)
        self.assertEqual([(j["id"], j["kind"], len(j["items"])) for j in jobs], [("j1", "search", 25), ("j2", "search", 2)])
        self.assertEqual(len({i["query"] for j in jobs for i in j["items"]}), 27)
        self.assertEqual(jobs[0]["items"][0]["sites"], list(SITES))
        self.assertEqual(SITES, ("apibay", "torrents-csv", "limetorrents", "knaben", "eztv"))

    def test_episode_job_items_carry_the_imdb_id_when_known(self):
        ep = {"kind": "episode", "title": "Example Show", "year": None, "resolution": None, "season": 1,
              "episodes": (5,), "imdb": "tt0000001"}
        movie = {"kind": "movie", "title": "Example Film", "year": 2017, "resolution": None}
        [job] = search_jobs([ep, movie], lambda: "j")
        self.assertEqual(job["items"][0], {"query": "Example Show S01E05", "sites": list(SITES), "imdb": "tt0000001"})
        self.assertNotIn("imdb", job["items"][1])


class CandidatesTest(unittest.TestCase):
    def test_candidates_merge_sites_by_hash_and_build_magnet(self):
        short = "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-G"            # cut, as Knaben and LimeTorrents do
        full = "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP"
        b32 = base64.b32encode(bytes.fromhex(hx(1))).decode()
        items = [
            {"query": "q", "site": "knaben", "error": "", "results": [
                {"name": short, "infohash": b32, "magnet": "", "seeders": 9, "leechers": 1, "size": 2000,
                 "size_tol": 5, "page": "https://example.invalid/a"},
                {"name": full, "infohash": "not-a-hash", "magnet": "", "seeders": 50, "leechers": 0, "size": 1,
                 "size_tol": 0, "page": ""}]},
            {"query": "q", "site": "apibay", "error": "", "results": [
                {"name": full, "infohash": hx(1).upper(), "magnet": "", "seeders": 4, "leechers": 2, "size": 2003,
                 "size_tol": 0, "page": "https://example.invalid/b"}]},
            {"query": "q", "site": "limetorrents", "error": "challenge", "results": []}]
        [c] = candidates(items)
        self.assertEqual((c.infohash, c.name, c.seeders, c.page), (hx(1), full, 9, "https://example.invalid/a"))
        self.assertEqual((c.size, c.size_tol), (2003, 0))               # the exact size, with its own tolerance
        parts = urllib.parse.parse_qs(urllib.parse.urlsplit(c.magnet).query)
        self.assertEqual(parts["xt"], ["urn:btih:" + hx(1)])
        self.assertEqual(parts["dn"], [full])
        self.assertEqual(parts["tr"], list(search.DEFAULT_TRACKERS))

    def test_default_trackers_match_the_workers(self):
        path = os.path.join(os.path.dirname(__file__), "..", "..", "..", "seedbox", "magnet_worker.py")
        tree = ast.parse(open(path).read())
        worker = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                      and any(getattr(t, "id", "") == "DEFAULT_TRACKERS" for t in n.targets))
        self.assertEqual(tuple(worker), tuple(search.DEFAULT_TRACKERS))

    def test_site_error_does_not_count_as_no_match(self):
        errs = [{"query": "q", "site": s, "error": "network", "results": []} for s in SITES]
        self.assertFalse(searched(errs))
        self.assertFalse(searched([]))
        self.assertTrue(searched(errs[:-1] + [{"query": "q", "site": "eztv", "error": "", "results": []}]))


class PickTest(unittest.TestCase):
    def test_an_hfr_release_never_joins_a_regular_versions_links(self):
        nas = parse_release(WEB)                    # the hub's ruling: frame rate matches the original's class
        hfr = cand("Example.Film.2017.1080p.HFR.WEB-DL.x264.DDP5.1-GRP", 1, seeders=90)
        p = pick(nas, None, [], [hfr, web("XYZ", 2)], set())
        self.assertEqual([c.infohash for c, _ in p.adds], [hx(2)])

    def test_worse_release_is_never_added(self):
        nas = parse_release(REMUX)
        p = pick(nas, None, [], [cand("Example.Film.2017.1080p.BluRay.x264.DTS-GRP", 1, seeders=500)], set())
        self.assertEqual(p, Pick((), ()))

    def test_better_ones_come_after_the_exact_one(self):
        nas = parse_release(WEB)
        bluray = cand("Example.Film.2017.1080p.BluRay.x264.DDP5.1-ABC", 2, seeders=90)
        self.assertEqual(pick(nas, None, [link("L1", web("GRP", 1))], [bluray], set()).adds, ((bluray, "better"),))
        self.assertEqual(pick(nas, None, [], [bluray, web("XYZ", 3)], set()).adds, ((web("XYZ", 3), "exact"), (bluray, "better")))
        self.assertEqual(pick(nas, None, [], [bluray], set()).adds, ((bluray, "better"),))   # no exact anywhere
        self.assertEqual(pick(nas, None, [], [web("XYZ", 4, seeders=1)], set()).adds, ())    # under ALIVE_MIN_SEEDERS

    def test_fills_to_five_preferring_new_groups(self):
        nas = parse_release(WEB)
        cands = [web("GRP", 2, 50), web("GRP", 3, 40), web("AAA", 4, 30), web("BBB", 5, 20), web("CCC", 6, 10)]
        p = pick(nas, None, [link("L1", web("GRP", 1))], cands, set())
        self.assertEqual(len(p.adds), MAX_LINKS - 1)
        self.assertEqual([c.name[-3:] for c, _ in p.adds], ["AAA", "BBB", "CCC", "GRP"])
        self.assertEqual(p.adds[-1][0].infohash, hx(2))              # the rest by rank: the one with more seeders
        self.assertEqual(p.displaced, ())

    def test_full_list_displaces_weakest_only_when_beaten(self):
        nas = parse_release(WEB)
        held = [link(f"L{i}", web(g, i, s)) for i, (g, s) in enumerate([("GRP", 90), ("AAA", 80), ("BBB", 70),
                                                                        ("CCC", 60), ("DDD", 30)], 1)]
        self.assertEqual(pick(nas, None, held, [web("EEE", 9, 20)], set()), Pick((), ()))
        stronger = web("EEE", 9, 40)
        self.assertEqual(pick(nas, None, held, [stronger], set()), Pick(((stronger, "exact"),), ("L5",)))
        held[1]["alive"] = False                                     # a dead link is the weakest, however it ranks
        self.assertEqual(pick(nas, None, held, [web("EEE", 9, 20)], set()), Pick(((web("EEE", 9, 20), "exact"),), ("L2",)))

    def test_a_live_link_with_one_seeder_is_displaced_only_when_beaten(self):
        # Its checks decide that it is alive (one seeder, seen on a second tracker): rank's floor,
        # which judges new results, never drops it from the comparison.
        nas = parse_release(WEB)
        held = [link(f"L{i}", web(g, i, s)) for i, (g, s) in enumerate([("GRP", 90), ("AAA", 80), ("BBB", 70),
                                                                        ("CCC", 60), ("GRP", 1)], 1)]
        self.assertEqual(pick(nas, None, held, [web("EEE", 9, 3)], set()), Pick((), ()),
                         "3 seeders of another group: the same tier, under 5 like it, and not the master's group")
        self.assertEqual(pick(nas, None, held, [web("EEE", 9, 1)], set()), Pick((), ()),
                         "a new result with one seeder is not alive")

    def test_the_nas_files_language_from_its_nfo_joins_its_parse(self):
        from dataclasses import replace

        from automatic.nfo import search
        from test_nfo_doc import movie_doc, version as doc_version
        v = doc_version()
        v.quality = replace(v.quality, language="fr")
        self.assertEqual(search._unit(movie_doc(versions=[v], links=[]), "", "movie", v.file)[0].languages, ("fr",))
        plain = doc_version()
        self.assertEqual(search._unit(movie_doc(versions=[plain], links=[]), "", "movie", plain.file)[0].languages, ())
        v.quality = replace(v.quality, fps="50.000", scan="progressive")
        nas = search._unit(movie_doc(versions=[v], links=[]), "", "movie", v.file)[0]
        self.assertEqual((nas.fps, nas.scan), ("50.000", "progressive"), "and its measured frame rate (A33)")

    def test_excluded_hash_never_returns(self):
        nas = parse_release(WEB)
        self.assertEqual(pick(nas, None, [], [web("AAA", 7, 99)], {hx(7)}).adds, ())
        self.assertEqual(pick(nas, None, [link("L1", web("AAA", 7, 99))], [web("AAA", 7, 99)], set()).adds, ())

    def test_next_search(self):
        self.assertEqual(next_search(True, NOW), "")
        self.assertEqual(next_search(False, NOW), "2027-01-20T12:00:00+00:00")


class BackfillTest(unittest.TestCase):
    def test_backfill_order_movies_seasons_episodes_lowest_first(self):
        items = [item("ep-covered", "episode", season=1, episodes=(1,), covered=True),
                 item("ep-open", "episode", season=1, episodes=(2,)),
                 item("season", "season", score=10, season=1, release=""),
                 item("movie-low", score=20, last=ago(days=10)),
                 item("movie-new"),
                 item("movie-waiting", score=0, last=ago(days=3), nxt=(NOW + datetime.timedelta(days=27)).isoformat()),
                 item("movie-full", score=90, alive=MAX_LINKS, last=ago(days=90)),
                 item("movie-good", score=80, alive=2, last=ago(days=60))]
        out = backfill_targets(items, NOW, 10)
        self.assertEqual([t["id"] for t in out], ["movie-new", "movie-low", "season", "ep-open"])
        self.assertEqual([t["id"] for t in backfill_targets(items, NOW, 2)], ["movie-new", "movie-low"])
        movie = out[0]
        self.assertEqual((movie["kind"], movie["title"], movie["year"], movie["resolution"], movie["release"]),
                         ("movie", "Example Film", 2017, "1080p", WEB))
        self.assertEqual(query_for(out[3]), "Example Show S01E02")

    def test_made_from_version_searches_its_source_release(self):
        source = "Example.Film.2017.1080p.BluRay.x264.DTS-GRP"
        master = item("master", release=REMUX, made_from={"release": source, "by": "visionary"})
        unknown = item("unknown", release=REMUX, made_from={"release": "", "by": "visionary"})
        out = {t["id"]: t for t in backfill_targets([master, unknown], NOW, 10)}
        t = out["master"]
        self.assertEqual((t["release"], t["resolution"], t["stand_in"]), (source, "1080p", False))
        self.assertEqual(query_for(t), "Example Film 2017 1080p")
        self.assertTrue(out["unknown"]["stand_in"])           # the owner's ruling: stand-in sources (Task 18)

    def test_master_with_an_unknown_source_is_searched_without_its_resolution(self):
        m = "Example Film (2017) [2160p BluRay HEVC 10bit DTS-HD MA 5.1]-GRP HDR10 DV upscaled.mkv"
        [t] = backfill_targets([item("m", release=m, made_from={"release": "", "by": "visionary"})], NOW, 10)
        self.assertEqual((t["stand_in"], t["resolution"]), (True, None))
        self.assertEqual(query_for(t), "Example Film 2017")     # the master's 2160p is its own

    def test_stand_in_pick_with_no_bracket_takes_the_top_ranked_release(self):
        nas = describe("Example Film (2017) HDR10 DV upscaled.mkv", "", None, "movie").release
        cands = [cand("Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-AAA", 1, seeders=50),
                 cand("Example.Film.2017.1080p.BluRay.x264.DTS-BBB", 2, seeders=10),
                 cand("Example.Film.2017.2160p.UHD.BluRay.REMUX.HDR.HEVC.TrueHD.7.1-CCC", 3, seeders=5)]
        p = pick(nas, None, [], cands, set(), stand_in=True)
        self.assertEqual([(c.infohash, k) for c, k in p.adds], [(hx(3), "stand-in"), (hx(2), "stand-in"), (hx(1), "stand-in")])
        self.assertNotIn("stand-in", {k for _, k in pick(nas, None, [], cands, set()).adds})   # only when asked

    def test_stand_in_pick_meets_the_bracket_but_never_the_masters_video(self):
        nas = describe("Example Film (2017) [2160p BluRay HEVC 10bit DTS-HD MA 5.1]-GRP HDR10 DV upscaled.mkv",
                       "", None, "movie").release
        cands = [cand("Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP", 1, seeders=90),          # source worse
                 cand("Example.Film.2017.720p.BluRay.x264.DTS-HD.MA.5.1-OTHER", 2, seeders=40),  # 720p, SDR: fine
                 cand("Example.Film.2017.1080p.BluRay.x264.DTS-HD.MA.5.1-GRP", 3, seeders=5),
                 cand("Example.Film.2017.1080p.BluRay.x264.AAC2.0-ZZZ", 4, seeders=60)]          # audio worse
        p = pick(nas, None, [], cands, set(), stand_in=True)
        self.assertEqual([c.infohash for c, _ in p.adds], [hx(3), hx(2)])       # the master's group first
        cands[2] = cand("Example.Film.2017.1080p.BluRay.x264.DTS-HD.MA.5.1-GRP", 3, seeders=4)
        p = pick(nas, None, [], cands, set(), stand_in=True)
        self.assertEqual([c.infohash for c, _ in p.adds], [hx(2), hx(3)], "under 5 seeders: after (the hub's P2)")


    def test_low_score_target_researched_after_seven_days(self):
        def ids(items):
            return [t["id"] for t in backfill_targets(items, NOW, 10)]
        self.assertEqual(ids([item("a", score=40, last=ago(days=6, hours=23))]), [])
        self.assertEqual(ids([item("a", score=40, last=ago(days=7))]), ["a"])
        self.assertEqual(ids([item("b", score=70, last=ago(days=30))]), [])       # good enough: left alone
        self.assertEqual(ids([item("c", score=70, last=ago(days=31), nxt=ago(days=1))]), ["c"])   # a no-match retry due


def version(id, name, size=None, hashes=()):
    return {"id": id, "release": parse_release(name), "files": [name], "size": size, "infohashes": set(hashes)}


def known(name, n, nas_path=""):
    return {"infohash": hx(n), "name": name, "nas_path": nas_path, "trackers": [], "magnet": "", "first_seen": "",
            "sources": ["choice-log"]}


class MissingEpisodesTest(unittest.TestCase):
    """W6's entries for real episodes that aren't on the NAS: searched last, and only when sure."""
    SHOW = "/queue/Disk2/TV-Shows/Example Show"
    HD = Quality.from_release(parse_release("Example.Show.S01E01.1080p.BluRay.x264.DTS.5.1-GRP"))

    def ep(self, key, on_nas=False, **kw):
        base = dict(key=key, on_nas=on_nas, quality=self.HD)
        if on_nas:
            base.update(size=2000, file=f"Season {key[1:3]}/Example Show - {key} [1080p BluRay x264 DTS 5.1]-GRP.mkv",
                        release=f"Example.Show.{key}.1080p.BluRay.x264.DTS.5.1-GRP")
        return Episode(**{**base, **kw})

    def doc(self, *episodes, extras=()):
        seasons = {}
        for e in episodes:
            n = int(e.key[1:3]) if e.key[0] == "S" else 0
            seasons.setdefault(n, Season(number=n, folder=f"Season {n:02d}")).episodes.append(e)
        return ShowDoc(title="Example Show", seasons=list(seasons.values()), extras=list(extras))

    def asked(self, doc):
        """What would be asked for, in order."""
        return [t["id"].rsplit("|", 1)[1] for t in backfill_targets(search._items(self.SHOW, doc), NOW, 25)]

    def test_a_confirmed_missing_episode_is_searched_after_everything_on_the_nas(self):
        doc = self.doc(self.ep("S01E01"), self.ep("S01E02", on_nas=True), self.ep("S02E01", on_nas=True))
        doc.seasons[0].redownload, doc.seasons[1].redownload = 0, 90        # its season's low score puts it no sooner
        self.assertEqual(self.asked(doc), ["all", "S01", "S02", "S01E02", "S02E01", "S01E01"])
        film = item("film", last=ago(days=40), nxt=ago(days=10))
        items = search._items(self.SHOW, doc)[::-1] + [film]
        self.assertEqual(backfill_targets(items, NOW, 25)[-1]["id"], f"{self.SHOW}|S01E01")

    def test_unconfirmed_offloaded_and_extra_entries_are_not_searched(self):
        doc = self.doc(self.ep("S01E01", missing="unconfirmed"), self.ep("S01E02", missing="offloaded"),
                       extras=[self.ep("S00E01")])
        self.assertEqual(self.asked(doc), [])

    def test_a_missing_episode_with_no_target_quality_is_not_searched(self):
        self.assertEqual(self.asked(self.doc(self.ep("S01E01", quality=Quality()), self.ep("S01E02"))), ["S01E02"])

    def test_a_missing_episode_a_link_covers_is_not_searched(self):
        self.assertEqual(self.asked(self.doc(self.ep("S01E01", covered_by="L1"), self.ep("S01E02"))), ["S01E02"])

    def test_a_season_unit_leaves_missing_episodes_out(self):
        doc = self.doc(self.ep("S01E01", on_nas=True), self.ep("S01E02"))
        self.assertEqual(search._unit(doc, "S01", "season", "")[4], ["S01E01"])
        self.assertIsNone(search._unit(self.doc(self.ep("S01E02")), "S01", "season", ""), "a season with no file has none")

    def test_a_missing_episode_is_looked_for_in_its_target_quality(self):
        doc = self.doc(self.ep("S01E02"), self.ep("2011-01-04"), self.ep("S01E03", quality=Quality()))
        nas, size, existing, _, record, stand_in, season = search._unit(doc, "S01E02", "episode", "", target=self.SHOW)
        self.assertEqual((nas.title, nas.season, nas.episodes, nas.resolution, nas.source, size, record, stand_in, season),
                         ("Example Show", 1, (2,), "1080p", "BluRay", None, ["S01E02"], False, None))

        def adds(unit, *names):
            got = search._unit(doc, unit, "episode", "", target=self.SHOW)
            cands = [cand(n, i, size=2000) for i, n in enumerate(names) if search._names_unit(n, unit) is not False]
            return [c.name for c, _ in pick(got[0], got[1], [], cands, set()).adds]
        good, daily = "Example.Show.S01E02.1080p.BluRay.x264.DTS.5.1-AAA", "Example.Show.2011.01.04.1080p.BluRay.x264.DTS.5.1-AAA"
        self.assertEqual(adds("S01E02", good, "Example.Show.S01E02.720p.HDTV.x264-AAA",
                              "Example.Show.S01E03.1080p.BluRay.x264.DTS.5.1-AAA"), [good])
        self.assertEqual(adds("2011-01-04", daily, "Example.Show.2011.01.05.1080p.BluRay.x264.DTS.5.1-AAA"), [daily])
        self.assertIsNone(search._unit(doc, "S01E03", "episode", ""), "no target")


class AttachKnownTest(unittest.TestCase):
    def setUp(self):
        self.versions = [version("v1080", "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP", hashes=[hx(1)]),
                         version("v2160", REMUX[:-4]),
                         version("other", "Other.Film.2019.1080p.WEB-DL.x264.DDP5.1-GRP")]

    def test_attach_by_release_name_is_exact(self):
        for name in ("example.film.2017.1080p.web-dl.x264.ddp5.1-grp", "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP.mkv",
                     "Example Film 2017 1080p WEB-DL x264 DDP5 1-GRP[EZTVx.to]"):
            self.assertEqual(attach_known(known(name, 5), self.versions)[0], [("v1080", "exact")])

    def test_an_hfr_known_row_is_not_attached_to_a_regular_version(self):
        self.assertEqual(attach_known(known("Example.Film.2017.1080p.HFR.WEB-DL.x264.DDP5.1-ABC", 7), self.versions)[0], [])

    def test_attach_skips_already_linked_hash(self):
        self.assertEqual(attach_known(known("Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP", 1), self.versions)[0], [])

    def test_attach_by_parse_needs_match(self):
        self.assertEqual(attach_known(known("Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-ABC", 6), self.versions)[0],
                         [("v1080", "exact")])                     # another group's copy of the same release
        self.assertEqual(attach_known(known("Example.Film.2017.720p.WEB-DL.x264.DDP5.1-GRP", 7), self.versions)[0], [])
        self.assertEqual(attach_known(known("Example.Film.2018.1080p.WEB-DL.x264.DDP5.1-GRP", 8), self.versions)[0], [])
        bluray = attach_known(known("Example.Film.2017.1080p.BluRay.x264.DDP5.1-ABC", 9), self.versions)[0]
        self.assertEqual(bluray, [("v1080", "better")])            # not the 2160p remux: it is worse than that

    def test_stale_nas_path_is_ignored(self):
        row = known("Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-ABC", 10,
                    nas_path="/queue/Vol/Movies/Other Film (2019)/Other.Film.2019.1080p.WEB-DL.x264.DDP5.1-GRP.mkv")
        self.assertEqual(attach_known(row, self.versions)[0], [("v1080", "exact")])


if __name__ == "__main__":
    unittest.main()


class FakeSonarr:
    def __init__(self, hits, fail=False):
        self.hits, self.fail, self.calls = hits, fail, 0

    def get(self, path, **params):
        from automatic.sonarr import SonarrError
        self.calls += 1
        if self.fail:
            raise SonarrError("GET series/lookup: 503")
        return self.hits


class ShowIdentityTest(unittest.TestCase):
    # The hub's A35: the show side passes its own year; TVDB knowing another show by the title
    # makes a yearless match's identity unknown.
    def setUp(self):
        import shutil
        import tempfile
        from automatic.store import Store
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        self.store = Store(os.path.join(tmp, "t.db"))
        self.addCleanup(self.store.close)

    def doc(self, year=2016):
        from automatic.nfo.doc import Season
        from test_nfo_doc import ep, show_doc
        d = show_doc([Season(1, "Season 01", [ep("S01E01")])], links=[])
        d.year = year
        return d

    def test_the_show_side_passes_its_own_year(self):
        self.assertEqual(search._unit(self.doc(2016), "S01E01", "episode", None)[0].year, 2016)
        self.assertEqual(search._unit(self.doc(2016), "S01", "season", None)[0].year, 2016)
        folder = "/queue/Media/TV-Shows/Example Show (2016)"
        self.assertEqual(search._unit(self.doc(None), "S01", "season", None, target=folder)[0].year, 2016,
                         "else the folder's last (YYYY)")
        self.assertIsNone(search._unit(self.doc(None), "S01", "season", None)[0].year)
        self.assertEqual(search._unit(self.doc(), "S01", "season", None)[0].show_ids, ("tvdb:100001",),
                         "and its own ids, for a release's own .nfo to be checked against")

    def test_a_shared_title_comes_from_a_cached_sonarr_lookup(self):
        unit = lambda: search._unit(self.doc(), "S01", "season", None, store=self.store)[0].shared_title
        self.assertIsNone(unit(), "not looked up yet")
        two = FakeSonarr([{"title": "Example Show", "year": 1985}, {"title": "Example Show", "year": 2016},
                          {"title": "Example Show Returns", "year": 2020}])
        self.assertIs(search.look_up_title(self.store, two, "Example Show", NOW), True)
        self.assertIs(unit(), True)
        again = FakeSonarr([])
        self.assertIs(search.look_up_title(self.store, again, "Example Show", NOW), True)
        self.assertEqual(again.calls, 0, "cached: no new call")
        one = FakeSonarr([{"title": "Example Show", "year": 2016}, {"title": "Example Show Returns", "year": 2020}])
        later = NOW + datetime.timedelta(days=search.TITLE_LOOKUP_DAYS + 1)
        self.assertIs(search.look_up_title(self.store, one, "Example Show", later), False, "looked up again when old")
        self.assertIs(unit(), False)
        down = FakeSonarr([], fail=True)
        self.assertIsNone(search.look_up_title(self.store, down, "Other Show", NOW), "Sonarr down: not looked up")
        self.assertIsNone(search.look_up_title(self.store, FakeSonarr([]), "Unheard Show", NOW), "TVDB knows none")
        none = FakeSonarr([])
        search.look_up_title(self.store, none, "Unheard Show", NOW)
        self.assertEqual(none.calls, 0, "an empty answer is kept too")
