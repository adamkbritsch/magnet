"""The owner's levers on a title's links: the list, remove, put back, use first (made-up titles only)."""
import datetime
import threading
import unittest

import test_nfo_whole_show as W
from automatic.nfo import check, levers, search
from automatic.nfo.doc import Found, Link, MovieDoc, Quality, Version
from automatic.nfo.release import parse_release
from automatic.nfo.types import Check
from test_nfo_runners import FakeChecker, MOVIE, NOW, OTHER, SearchFixture, ago, hx, pt, row, uri
from test_nfo_writer import HD_FILE, UHD_FILE

SHOW = W.SHOW
AT = "2026-12-23T08:00:00-07:00"
BLURAY = "Quiet.Bay.2015.1080p.BluRay.x264.DTS-{}"


def film_link(lid, n, name, status="alive", seeders=20, **kw):
    checks = [Check(ago(days=1), seeders, 0, 0, 2, "scrape", 2)] if status != "unchecked" else []
    return Link(**{**dict(id=lid, kind="movie", infohash=hx(n), uri=uri(n), name=name, size=10 ** 10, status=status, match="exact",
                          found=Found(how="search"), checks=checks), **kw})


def film(*links, files=(HD_FILE,), history=()):
    return MovieDoc(title="Quiet Bay", year=2015, links=list(links), history=list(history), versions=[
        Version(file=f, size=10 ** 10, quality=Quality.from_release(parse_release(f))) for f in files])


class Levers(SearchFixture):
    def rows(self, kind):
        return [r[3] for r in self.ctx.kinds(kind)]


class Listed(Levers):
    def order(self, got):
        return {(u["unit"], u["file"]): u["order"] for u in got["units"]}

    def test_a_films_links_in_the_order_they_would_be_used(self):
        self.ctx.docs[MOVIE] = film(
            film_link("L1", 1, BLURAY.format("LOW"), seeders=1), film_link("L2", 2, BLURAY.format("TOP"), seeders=90),
            film_link("L3", 3, HD_FILE, seeders=0, status="no-seeders", found=Found(how="original-download")),
            film_link("L4", 4, "Quiet.Bay.2015.480p.DVDRip.x264-POOR", status="unchecked"),
            history=[film_link("L5", 5, BLURAY.format("OFF"), status="abandoned", reason="removed", removed=AT),
                     film_link("L6", 6, BLURAY.format("OLD"), status="abandoned", reason="dead-a-month")])
        got = levers.links(self.ctx, MOVIE)
        self.assertEqual((got["target"], got["kind"], got["title"], got["year"]), (MOVIE, "movie", "Quiet Bay", 2015))
        self.assertEqual(self.order(got), {("", HD_FILE): ["L2", "L1"]}, "what is dead, or no match for the copy, is not used")
        by = {r["id"]: r for r in got["links"]}
        self.assertEqual(list(by), ["L1", "L2", "L3", "L4", "L5"], "an old one nobody removed is no choice")
        self.assertEqual(by["L2"], {"id": "L2", "infohash": hx(2), "name": BLURAY.format("TOP"), "size": 10 ** 10, "seeders": 90,
                                    "checked": ago(days=1), "covers": "", "status": "alive", "match": "exact", "how": "search",
                                    "original": False, "chosen": "", "removed": ""})
        self.assertEqual((by["L3"]["original"], by["L3"]["seeders"], by["L4"]["seeders"], by["L4"]["checked"]), (True, 0, None, ""))
        self.assertEqual((by["L5"]["removed"], by["L5"]["status"]), (AT, "abandoned"))

    def test_the_chosen_one_is_first_even_when_it_is_no_match(self):
        poor = film_link("L2", 2, "Quiet.Bay.2015.480p.DVDRip.x264-POOR", chosen="movie")
        self.ctx.docs[MOVIE] = doc = film(film_link("L1", 1, BLURAY.format("A")), poor, files=(HD_FILE, UHD_FILE))
        self.assertEqual(self.order(levers.links(self.ctx, MOVIE)), {("", HD_FILE): ["L2", "L1"], ("", UHD_FILE): ["L2"]})
        poor.chosen, doc.versions[1].chosen = "", hx(2)
        got = levers.links(self.ctx, MOVIE)
        self.assertEqual(self.order(got), {("", HD_FILE): ["L1"], ("", UHD_FILE): ["L2"]})
        self.assertEqual([r["chosen"] for r in got["links"]], ["", UHD_FILE], "for which copy")

    def test_a_shows_links_by_whole_show_season_and_episode(self):
        self.ctx.docs[SHOW] = W.three(links=[
            W.link("L1", 1, "S01-S03", "multi-season", seeders=9), W.link("L2", 2, "S01-S03", "complete-series", seeders=80),
            W.link("L3", 3, "S01", "season-pack", group="BBB", seeders=30), W.link("L4", 4, "S02E01", "episode", group="CCC"),
            W.link("L5", 5, "S01-S03", "multi-season", status="no-seeders", seeders=0)])
        got = self.order(levers.links(self.ctx, SHOW))
        self.assertEqual(got[("all", "")], ["L2", "L1"])
        self.assertEqual(set(got[("S01", "")]), {"L1", "L2", "L3"})
        self.assertEqual(set(got[("S02E01", "")]), {"L1", "L2", "L4"})
        self.assertEqual(set(got), {("all", ""), ("S01", ""), ("S02", ""), ("S03", ""), ("S02E01", "")})
        self.assertNotIn("L4", got[("S02", "")], "one episode is no season")

    def test_the_order_starts_with_the_link_the_checker_reads_first(self):
        self.ctx.docs[SHOW] = doc = W.three(links=[
            W.link(f"L{n}", n, "S01", "season-pack", group=g, seeders=s, name=W.name("S01", g, q)) for n, (g, s, q) in enumerate(
                [("A", 3, "1080p.WEB-DL.x264.DDP5.1"), ("B", 70, "1080p.WEB-DL.x264.DDP5.1"), ("C", 9, "2160p.WEB-DL.x265.DDP5.1")], 1)])
        got = self.order(levers.links(self.ctx, SHOW))
        self.assertEqual(got[("S01", "")][0], check.primary_links(doc)[0].id)
        self.assertEqual(len(got[("S01", "")]), 3)

    def test_a_folder_without_an_nfo_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no .nfo"):
            levers.links(self.ctx, "/queue/Vol/Movies/Nothing Here (2000)")


class Marks(Levers):
    def setUp(self):
        super().setUp()
        self.ctx.docs[MOVIE] = film(film_link("L1", 1, BLURAY.format("A")), film_link("L2", 2, BLURAY.format("B")),
                                    history=[film_link("L3", 3, BLURAY.format("C"), status="abandoned", reason="removed", removed=AT)])

    def test_remove_and_put_back_ask_the_writer(self):
        levers.remove(self.ctx, MOVIE, hx(1).upper())
        levers.put_back(self.ctx, MOVIE, hx(3))
        now = check._iso(NOW)
        self.assertEqual(self.rows("remove_link"), [{"infohash": hx(1), "at": now}])
        self.assertEqual(self.rows("put_back"), [{"infohash": hx(3), "at": now}])

    def test_only_a_link_of_the_title_and_only_a_removed_one_comes_back(self):
        for do, n, says in ((levers.remove, 9, "not one of"), (levers.put_back, 9, "not one of"), (levers.put_back, 1, "not removed"),
                            (levers.remove, 3, "already")):
            with self.assertRaisesRegex(ValueError, says):
                do(self.ctx, MOVIE, hx(n))
        with self.assertRaisesRegex(ValueError, "not one of"):
            levers.remove(self.ctx, MOVIE, "")
        self.assertEqual(self.ctx.rows, [])

    def test_the_same_click_twice_in_one_second_is_two_rows(self):
        taken, enqueue = set(), self.ctx.enqueue
        self.ctx.enqueue = lambda r: r[:3] not in taken and (taken.add(r[:3]) or enqueue(r))      # as the store keys them
        for _ in range(2):
            levers.choose(self.ctx, MOVIE, "", hx(1))
            levers.choose(self.ctx, MOVIE, "", "")
        self.assertEqual([r["infohash"] for r in self.rows("choose")], [hx(1), "", hx(1), ""])

    def test_a_link_is_chosen_for_what_it_holds(self):
        levers.choose(self.ctx, MOVIE, "", hx(2))
        levers.choose(self.ctx, MOVIE, "", hx(2), file=HD_FILE)
        levers.choose(self.ctx, MOVIE, "", "")
        self.assertEqual([(r["unit"], r["infohash"], r["file"]) for r in self.rows("choose")],
                         [("", hx(2), ""), ("", hx(2), HD_FILE), ("", "", "")])
        self.ctx.docs[SHOW] = W.three(links=[W.link("L1", 1, "S01-S03", "multi-season"), W.link("L2", 2, "S02E01", "episode")])
        self.ctx.rows.clear()
        for unit, n in (("all", 1), ("S02", 1), ("S02E01", 1), ("S02E01", 2)):
            levers.choose(self.ctx, SHOW, unit, hx(n))
        self.assertEqual([r["unit"] for r in self.rows("choose")], ["all", "S02", "S02E01", "S02E01"])
        for target, unit, n, file, says in ((SHOW, "S02", 2, "", "doesn't hold S02"), (SHOW, "all", 2, "", "whole show"),
                                            (SHOW, "", 1, "", "all, a season"), (MOVIE, "S01", 1, "", "film"),
                                            (MOVIE, "", 1, "other.mkv", "no copy"), (MOVIE, "", 3, "", "removed"), (MOVIE, "", 9, "", "not one of")):
            with self.assertRaisesRegex(ValueError, says):
                levers.choose(self.ctx, target, unit, hx(n), file=file)


class LeftForTheAi(Levers):
    def test_what_is_a_link_already_or_was_removed_is_not_on_its_list(self):
        self.ctx.docs[MOVIE] = film(film_link("L1", 1, BLURAY.format("A")),
                                    history=[film_link("L3", 3, BLURAY.format("C"), status="abandoned", reason="removed", removed=AT)])
        rows = [[BLURAY.format(g), hx(n), 5, 9, "title"] for n, g in ((1, "A"), (2, "B"), (3, "C"))]
        self.ctx.store.put(f"{search.OPEN_PREFIX}{MOVIE}|{HD_FILE}", {"at": AT, "asked": {"q": 3}, "open": rows})
        got = search.left_open(self.ctx, MOVIE, HD_FILE)
        self.assertEqual((got["asked"], [r[1] for r in got["open"]]), ({"q": 3}, [hx(2)]))
        self.assertIsNone(search.left_open(self.ctx, MOVIE, "another.mkv"))


class FindNow(Levers):
    def setUp(self):
        super().setUp()
        self.ctx.docs[MOVIE] = film(film_link("L1", 1, BLURAY.format("A")))
        self.ctx.docs[SHOW] = W.three()

    def jobs(self):
        """{id: its queries} of what the worker was sent."""
        return {j["id"]: [it["query"] for it in j["items"]] for j in self.ctx.relay.job_files().values() if j["kind"] == "search"}

    def test_a_title_asked_for_goes_first_alone_whatever_is_out_and_whenever_it_was_searched(self):
        doc = self.ctx.docs[MOVIE]
        doc.versions[0].search = W.Search(last=ago(hours=1), result="found", next="", rules=W.RULES)
        doc.versions[0].redownload = 99
        for n in range(search.SEARCH_JOBS_OUT):
            self.pending(f"srch-{n}", {f"q{n}": [[OTHER, "", "movie", f"{n}.mkv"]]})
        self.assertEqual(levers.ask(self.ctx, "find", MOVIE), {"queued": True, "waits": ""})
        search.tick(self.ctx)
        [(jid, queries)] = self.jobs().items()
        self.assertTrue(jid.startswith("now-srch-"), jid)
        self.assertEqual(queries, ["Quiet Bay 2015 1080p"])
        self.assertEqual(self.ctx.store.get(search.SEARCH_JOBS_KEY)[jid]["queries"], {queries[0]: [[MOVIE, "", "movie", HD_FILE]]})
        self.assertEqual(levers.asked(self.ctx, "find"), [])

    def test_a_second_press_while_it_is_out_does_nothing(self):
        levers.ask(self.ctx, "find", MOVIE)
        self.assertEqual(levers.ask(self.ctx, "find", MOVIE), {"queued": False, "waits": ""}, "it still waits")
        search.tick(self.ctx)
        self.assertEqual(levers.ask(self.ctx, "find", MOVIE), {"queued": False, "waits": ""}, "its job is out")
        search.tick(self.ctx)
        self.assertEqual(len(self.jobs()), 1)
        [jid] = self.jobs()
        self.put_result(jid, self.site_rows([], query="Quiet Bay 2015 1080p"))
        search.tick(self.ctx)
        self.assertTrue(levers.ask(self.ctx, "find", MOVIE)["queued"], "answered: he may ask again")

    def test_a_season_out_is_no_reason_to_refuse_one_of_its_episodes(self):
        self.pending("now-srch-1", {"Example Show S01": [[SHOW, "S01", "season", ""]]})
        self.assertFalse(levers.ask(self.ctx, "find", SHOW, "S01")["queued"])
        self.assertTrue(levers.ask(self.ctx, "find", SHOW, "S01E02")["queued"])
        self.assertTrue(levers.ask(self.ctx, "find", SHOW, "all")["queued"])

    def test_a_season_and_a_show_with_links_already_are_asked_again(self):
        self.ctx.docs[SHOW] = doc = W.three(links=[W.link("L1", 1, "S01-S03", "multi-season"), W.link("L2", 2, "S01", "season-pack", group="BBB")])
        for e in [e for s in doc.seasons for e in s.episodes]:
            e.covered_by = "L1"
        levers.ask(self.ctx, "find", SHOW)
        search.tick(self.ctx)
        self.assertEqual(list(self.jobs().values()), [[W.COMPLETE, W.RANGE, "Example Show S01", "Example Show S02", "Example Show S03"]])

    def test_a_show_is_asked_for_whole_by_season_and_by_the_episodes_no_link_covers(self):
        doc = self.ctx.docs[SHOW]
        doc.seasons[0].episodes[0].covered_by = "L1"
        doc.seasons[2].episodes[1] = W.ep(3, 2, on_nas=False, file="", missing="")
        levers.ask(self.ctx, "find", SHOW)
        search.tick(self.ctx)
        [queries] = self.jobs().values()
        self.assertEqual(queries, [W.COMPLETE, W.RANGE, "Example Show S01", "Example Show S02", "Example Show S03", "Example Show S01E02",
                                   "Example Show S02E01", "Example Show S02E02", "Example Show S03E01"], "nothing for one that is missing")

    def test_one_season_or_one_episode_by_itself(self):
        self.ctx.docs[SHOW].seasons[2].episodes[1] = W.ep(3, 2, on_nas=False, file="", missing="")
        for unit, says in (("S02", ["Example Show S02", "Example Show S02E01", "Example Show S02E02"]), ("S01E02", ["Example Show S01E02"]),
                           ("S03E02", ["Example Show S03E02"]), ("all", [W.COMPLETE, W.RANGE])):
            self.ctx.relay.files.clear()
            self.ctx.store.put(search.SEARCH_JOBS_KEY, {})
            levers.ask(self.ctx, "find", SHOW, unit)
            search.tick(self.ctx)
            self.assertEqual(list(self.jobs().values()), [says], unit)

    def test_a_long_show_takes_several_jobs_one_after_the_other(self):
        self.ctx.docs[SHOW] = W.show(*([W.ep(n, e) for e in range(1, 11)] for n in range(1, 5)))
        levers.ask(self.ctx, "find", SHOW)
        seen = []
        for _ in range(4):
            search.tick(self.ctx)
            out = [j for j, v in self.ctx.store.get(search.SEARCH_JOBS_KEY).items() if not v.get("saved")]
            if not out:
                break
            self.assertEqual(len(out), 1)
            seen.append(self.jobs()[out[0]])
            self.put_result(out[0], sum((self.site_rows([], query=q) for q in seen[-1]), []))
        self.assertEqual([len(q) for q in seen], [25, 21])
        self.assertEqual(len(set(sum(seen, []))), 2 + 4 + 40)

    def test_while_someone_streams_it_is_kept_and_says_so(self):
        self.ctx.watching = True
        self.assertEqual(levers.ask(self.ctx, "find", MOVIE), {"queued": True, "waits": "stream"})
        search.tick(self.ctx)
        self.assertEqual(self.jobs(), {})
        self.ctx.watching = False
        search.tick(self.ctx)
        self.assertEqual(len(self.jobs()), 1)

    def test_it_says_when_the_worker_is_what_it_waits_for(self):
        self.pending("srch-1", {"q": [[OTHER, "", "movie", "a.mkv"]]})
        self.assertEqual(levers.ask(self.ctx, "find", MOVIE)["waits"], "", "ten minutes is no silence")
        self.ctx.now += datetime.timedelta(hours=1)
        self.assertEqual(levers.ask(self.ctx, "find", SHOW)["waits"], "worker")
        self.ctx.store.put(search.SEARCH_JOBS_KEY, {})
        self.assertEqual(levers.ask(self.ctx, "find", SHOW, "S01")["waits"], "")
        self.ctx.store.put(check.BOX_KEY, {"at": ago(), "tasks": 130})
        self.assertEqual(levers.ask(self.ctx, "find", SHOW, "S02")["waits"], "worker", "the box is full")

    def test_what_it_refuses(self):
        for target, unit in (("/queue/Vol/Movies/None (2000)", ""), (MOVIE, "S01"), (SHOW, "Season 1")):
            with self.assertRaises(ValueError):
                levers.ask(self.ctx, "find", target, unit)
        with self.assertRaises(ValueError):
            levers.ask(self.ctx, "delete", MOVIE)

    def test_a_title_that_went_meanwhile_is_dropped(self):
        levers.ask(self.ctx, "find", MOVIE)
        self.ctx.docs[MOVIE] = None
        search.tick(self.ctx)
        self.assertEqual((self.jobs(), levers.asked(self.ctx, "find")), ({}, []))

    def test_asking_wakes_the_loop_that_does_it(self):
        for kind in ("find", "check"):
            woken, sleep = threading.Event(), levers.sleeper(kind)
            t = threading.Thread(target=lambda: (sleep(30), woken.set()), daemon=True)
            t.start()
            self.ctx.store.links = [row(MOVIE, "L1", 1)]
            levers.ask(self.ctx, kind, MOVIE)
            self.assertTrue(woken.wait(5), kind)


class CheckNow(Levers):
    def setUp(self):
        super().setUp()
        self.ctx.docs[MOVIE], self.ctx.docs[SHOW] = film(), W.three()

    def jobs(self):
        return {j["id"]: [it["infohash"] for it in j["items"]] for j in self.ctx.relay.job_files().values() if j["kind"] == "scrape"}

    def test_its_links_are_checked_at_once_whatever_the_pace(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1, checked=ago(days=2)), row(MOVIE, "L2", 2, checked=ago(minutes=30)), row(OTHER, "L1", 3)]
        self.ctx.store.put(check.LAST_SUBMIT_KEY, ago(minutes=5))
        self.ctx.store.put(check.JOBS_KEY, {"chk-1": {"at": ago(minutes=5), "links": []}})
        self.assertEqual(levers.ask(self.ctx, "check", MOVIE), {"queued": True, "waits": ""})
        check.tick(self.ctx)
        [(jid, hashes)] = self.jobs().items()
        self.assertTrue(jid.startswith("now-chk-"), jid)
        self.assertEqual(hashes, [hx(1)], "not one checked half an hour ago, nor another title's")
        self.assertEqual(self.ctx.store.get(check.LAST_SUBMIT_KEY), ago(minutes=5), "the hourly job keeps its own pace")
        self.assertEqual(levers.ask(self.ctx, "check", MOVIE), {"queued": False, "waits": ""}, "its job is out")
        self.ctx.relay.files[f"{check.WORKER_ROOT}/results/{jid}.json"] = check.json.dumps(
            {"id": jid, "items": [{"infohash": hx(1), "per_tracker": [pt(9)]}], "finished": ago()}).encode()
        check.tick(self.ctx)
        self.assertEqual([r["check"]["seeders"] for r in self.rows("check")], [9])
        self.assertEqual(levers.ask(self.ctx, "check", MOVIE)["queued"], False, "checked a moment ago")

    def test_links_whose_files_nobody_read_go_to_the_front(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1), row(MOVIE, "L2", 2)]
        self.ctx.store.put(check.META_FILES_PREFIX + hx(2), {"at": ago(days=1), "verdict": "ok", "files": [["a.mkv", 5]]})
        levers.ask(self.ctx, "check", MOVIE)
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.firsts, [hx(1)])

    def test_a_season_means_its_packs_and_its_episodes(self):
        self.ctx.store.links = [row(SHOW, "L1", 1, covers="S01-S03", kind="multi-season"), row(SHOW, "L2", 2, covers="S02", kind="season-pack"),
                                row(SHOW, "L3", 3, covers="S01E02", kind="episode"), row(SHOW, "L4", 4, covers="S01", kind="season-pack")]
        for unit, says in (("S01", {1, 3, 4}), ("S01E02", {1, 3, 4}), ("S01E01", {1, 4}), ("all", {1}), ("", {1, 2, 3, 4})):
            self.ctx.relay.files.clear()
            self.ctx.store.put(check.JOBS_KEY, {})
            levers.ask(self.ctx, "check", SHOW, unit)
            check.tick(self.ctx)
            self.assertEqual({h for hs in self.jobs().values() for h in hs if any(i.startswith("now-") for i in self.jobs())}, {hx(n) for n in says}, unit)

    def test_a_show_s_check_out_only_holds_back_the_links_in_it(self):
        self.ctx.store.links = [row(SHOW, "L1", 1, covers="S01-S03", kind="multi-season"), row(SHOW, "L2", 2, covers="S01E02", kind="episode")]
        levers.ask(self.ctx, "check", SHOW, "all")
        check.tick(self.ctx)
        self.assertEqual(levers.ask(self.ctx, "check", SHOW, "all"), {"queued": False, "waits": ""})
        self.assertTrue(levers.ask(self.ctx, "check", SHOW, "S01E02")["queued"], "the episode's own link isn't out")
        self.ctx.relay.files.clear()
        check.tick(self.ctx)
        self.assertEqual(list(self.jobs().values()), [[hx(2)]])

    def test_with_no_link_to_check_nothing_is_queued(self):
        self.assertEqual(levers.ask(self.ctx, "check", MOVIE), {"queued": False, "waits": ""})
        self.ctx.store.links = [row(MOVIE, "L1", 1, status="dead-a-month")]
        self.assertFalse(levers.ask(self.ctx, "check", MOVIE)["queued"])

    def test_one_asked_for_while_checks_run_does_not_wait_for_the_whole_tick(self):
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        self.ctx.store.put(check.FULL_KEY, ago(minutes=1))
        checker = FakeChecker()
        checker.run = True
        levers.ask(self.ctx, "check", MOVIE)
        check.tick(self.ctx, checker=checker)
        self.assertEqual([h for i, h in self.jobs().items() if i.startswith("now-")], [[hx(1)]])


if __name__ == "__main__":
    unittest.main()
