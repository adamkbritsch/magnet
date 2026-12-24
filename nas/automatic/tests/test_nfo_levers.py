"""The owner's levers on a title's links: the list, remove, put back, use first (made-up titles only)."""
import datetime
import os
import shutil
import threading
import unittest
from urllib.parse import quote

import test_nfo_api
import test_nfo_whole_show as W
from automatic.nfo import check, levers, search
from automatic.nfo.doc import Found, Link, MovieDoc, Quality, Version
from automatic.nfo.doc import render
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
                                    "used": False, "chosen": "", "removed": "", "list": "", "place": 0, "fake": ""})
        self.assertEqual((by["L3"]["used"], by["L3"]["seeders"], by["L4"]["seeders"], by["L4"]["checked"]), (True, 0, None, ""))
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
        self.assertTrue(levers.ask(self.ctx, "find", MOVIE)["queued"], "answered: the owner may ask again")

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
        self.ctx.store.put(check.BOX_KEY, {"at": ago(), "tasks": 107})
        self.assertEqual(levers.ask(self.ctx, "find", SHOW, "S02")["waits"], "", "107 of 150 is room enough")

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


FILM = "Quiet.Bay.2015.1080p.BluRay.x264.DTS-NEW"
GB = 10 ** 9


class Looking(Levers):
    def setUp(self):
        super().setUp()
        self.ctx.docs[MOVIE], self.ctx.docs[SHOW] = film(film_link("L1", 1, BLURAY.format("A"))), W.three()

    def look(self, target=MOVIE, unit="", n=7, name=FILM, files=(("a.mkv", 9 * GB),), verdict="ok", per_tracker=None, file=""):
        """The owner looks at link n, both answers come back: what the owner is told."""
        levers.look(self.ctx, target, unit, uri(n), file=file)
        check.tick(self.ctx, checker=FakeChecker())
        for jid in [j for j in self.ctx.store.get(check.JOBS_KEY, {}) if per_tracker is not None]:
            self.ctx.relay.files[f"{check.WORKER_ROOT}/results/{jid}.json"] = check.json.dumps(
                {"id": jid, "items": [{"infohash": hx(n), "per_tracker": per_tracker}], "finished": ago()}).encode()
        done = {"infohash": hx(n), "verdict": verdict}
        if files:
            done.update(name=name, files=[list(f) for f in files])
        check.tick(self.ctx, checker=FakeChecker([done]))
        return levers.seen(self.ctx, hx(n))

    def pack(self, *eps, season=1, name=None):
        return dict(name=name or W.name(f"S{season:02d}"), files=[(f"Example.Show.S{season:02d}E{n:02d}.1080p.WEB-DL.x264-AAA.mkv", 2 * GB) for n in eps])


class PastedLink(Looking):
    """A magnet the owner gives is read inside before anything changes."""
    def test_it_is_read_first_and_the_nfo_stays_as_it_is(self):
        self.assertEqual(levers.look(self.ctx, MOVIE, "", uri(7, "http://t.example.invalid/announce?passkey=secret")), {"infohash": hx(7), "waits": ""})
        self.assertEqual(levers.seen(self.ctx, hx(7))["state"], "waiting")
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.firsts, [hx(7)])
        self.assertNotIn("secret", checker.queued[0][1] + repr(self.ctx.relay.files) + repr(self.ctx.store.kv))
        [job] = self.ctx.relay.job_files().values()
        self.assertEqual((job["id"][:8], [it["infohash"] for it in job["items"]]), ("now-chk-", [hx(7)]))
        self.assertEqual(levers.seen(self.ctx, hx(7))["state"], "reading")
        got = self.look(per_tracker=[pt(41), pt(9)])
        self.assertEqual({k: got[k] for k in ("state", "name", "title", "year", "size", "seeders", "videos", "fake", "doubts", "missing")},
                         {"state": "ready", "name": FILM, "title": "Quiet Bay", "year": 2015, "size": 9 * GB, "seeders": 41, "videos": 1,
                          "fake": "", "doubts": [], "missing": []})
        self.assertEqual((got["quality"]["resolution"], got["quality"]["source"], got["quality"]["audio"]), ("1080p", "BluRay", "DTS"))
        self.assertEqual(self.ctx.rows, [], "nothing for the writer")

    def test_a_hash_by_itself_will_do_and_nothing_else(self):
        self.assertEqual(levers.look(self.ctx, MOVIE, "", f" {hx(8).upper()} ")["infohash"], hx(8))
        for bad in ("", "https://example.invalid/x.torrent", "magnet:?xt=urn:btih:zz", None, "Quiet Bay 2015"):
            with self.assertRaisesRegex(ValueError, "magnet"):
                levers.look(self.ctx, MOVIE, "", bad)
        checker = FakeChecker()
        levers.look(self.ctx, MOVIE, "", uri(9) + "\nhttp://example.invalid/other.torrent")
        check.tick(self.ctx, checker=checker)
        self.assertNotIn("other", repr(checker.queued), "one paste is one torrent")

    def test_one_read_before_is_ready_at_once(self):
        self.ctx.store.put(check.META_FILES_PREFIX + hx(7), {"at": ago(days=1), "verdict": "ok", "files": [["a.mkv", 9 * GB]], "name": FILM})
        levers.look(self.ctx, MOVIE, "", uri(7))
        self.assertEqual(levers.seen(self.ctx, hx(7))["state"], "ready")
        checker = FakeChecker()
        check.tick(self.ctx, checker=checker)
        self.assertEqual((checker.queued, len(self.ctx.relay.job_files())), ([], 1), "only its seeders are still asked for")

    def test_one_nobody_sends_says_so_and_may_be_tried_again(self):
        got = self.look(files=None, verdict="dead")
        self.assertEqual(got["state"], "failed")
        self.assertIn("nobody", got["why"])
        levers.look(self.ctx, MOVIE, "", uri(7))
        self.assertEqual(levers.seen(self.ctx, hx(7))["state"], "waiting")

    def test_while_someone_streams_it_waits_and_says_so(self):
        self.ctx.watching = True
        self.assertEqual(levers.look(self.ctx, MOVIE, "", uri(7))["waits"], "stream")
        check.tick(self.ctx, checker=FakeChecker())
        self.assertEqual({k: levers.seen(self.ctx, hx(7))[k] for k in ("state", "waits")}, {"state": "waiting", "waits": "stream"})

    def test_a_running_check_does_not_make_it_wait(self):
        self.ctx.store.put(check.FULL_KEY, ago(minutes=1))
        checker = FakeChecker()
        checker.run = True
        levers.look(self.ctx, MOVIE, "", uri(7))
        check.tick(self.ctx, checker=checker)
        self.assertEqual(checker.firsts, [hx(7)])

    def test_what_does_not_look_like_the_title_is_said_in_words(self):
        for name, says in (("Other.Thing.2015.1080p.BluRay.x264.DTS-NEW", "another title"), ("Quiet.Bay.2015.720p.BluRay.x264.DTS-NEW", "resolution"),
                           ("Quiet.Bay.2015.1080p.HDCAM.x264-NEW", "cinema"), ("Quiet.Bay.2015.3D.1080p.BluRay.x264.DTS-NEW", "3D")):
            self.ctx.store.kv.clear()
            [doubt] = self.look(name=name)["doubts"]
            self.assertIn(says, doubt)

    def test_a_fake_is_refused_whatever_the_owner_says(self):
        for files, says in (((("a.mkv", 9 * GB), ("Setup.exe", 5)), "program"), ((("a.7z", 9 * GB),), "7z"), ((("a.txt", 5),), "no video"),
                            ((("a.mkv", 2 * GB), ("b/a.r00", GB), ("b/a.r01", GB), ("b/a.rar", GB)), "archive")):
            self.ctx.store.kv.clear()
            self.assertIn(says, self.look(files=files, verdict="wrong")["fake"])
            with self.assertRaisesRegex(ValueError, says):
                levers.use(self.ctx, MOVIE, "", hx(7), anyway=True)
        self.assertEqual(self.ctx.rows, [])

    def test_a_small_archive_beside_the_video_is_just_not_used(self):
        self.assertEqual(self.look(files=(("a.mkv", 9 * GB), ("subs.7z", 10 ** 6), ("subs.zip", 10 ** 6)))["fake"], "")

    def test_what_a_pack_holds_and_lacks(self):
        got = self.look(SHOW, "S01", **self.pack(1, 2))
        self.assertEqual({k: got[k] for k in ("holds", "missing", "doubts", "videos")}, {"holds": "S01", "missing": [], "doubts": [], "videos": 2})
        got = self.look(SHOW, "S01", n=8, **self.pack(1))
        self.assertEqual((got["holds"], got["missing"]), ("S01E01", ["S01E02"]))
        self.assertIn("S01E02", got["doubts"][0])
        got = self.look(SHOW, "S02", n=9, **self.pack(1, 2))
        self.assertEqual(got["missing"], ["S02E01", "S02E02"])
        self.assertIn("nothing of S02", got["doubts"][0])
        got = self.look(SHOW, "all", n=10, name=W.name("S01-S03"), files=sum((self.pack(1, 2, season=n)["files"] for n in (1, 2, 3)), []))
        self.assertEqual((got["holds"], got["missing"], got["doubts"]), ("S01-S03", [], []))

    def test_using_it_gives_the_writer_the_link_and_the_choice(self):
        self.look()
        levers.use(self.ctx, MOVIE, "", hx(7), file=HD_FILE)
        [r] = self.rows("choose")
        self.assertEqual((r["unit"], r["infohash"], r["file"]), ("", hx(7), HD_FILE))
        ln = r["link"]
        self.assertEqual((ln["infohash"], ln["name"], ln["size"], ln["kind"], ln["covers"], ln["status"], ln["match"], ln["found"]["how"]),
                         (hx(7), FILM, 9 * GB, "movie", "", "unchecked", "exact", "by-hand"))
        self.ctx.rows.clear()
        self.look(SHOW, "S01", n=8, **self.pack(1, 2))
        levers.use(self.ctx, SHOW, "S01", hx(8))
        ln = self.rows("choose")[0]["link"]
        self.assertEqual((ln["kind"], ln["covers"], ln["covers_from"]), ("season-pack", "S01", "file-list"))

    def test_one_with_doubts_only_when_the_owner_says_so(self):
        self.look(name="Quiet.Bay.2015.720p.BluRay.x264.DTS-NEW")
        with self.assertRaises(levers.Doubts) as e:
            levers.use(self.ctx, MOVIE, "", hx(7))
        self.assertIn("resolution", e.exception.doubts[0])
        self.assertEqual(self.ctx.rows, [])
        levers.use(self.ctx, MOVIE, "", hx(7), anyway=True)
        self.assertEqual(self.rows("choose")[0]["link"]["match"], "")

    def test_one_nobody_looked_at_is_not_used(self):
        with self.assertRaisesRegex(ValueError, "look"):
            levers.use(self.ctx, MOVIE, "", hx(7))
        levers.look(self.ctx, MOVIE, "", uri(7))
        with self.assertRaisesRegex(ValueError, "look"):
            levers.use(self.ctx, MOVIE, "", hx(7))
        with self.assertRaises(ValueError):
            levers.seen(self.ctx, hx(99))

    def test_a_link_the_title_has_is_only_chosen(self):
        levers.use(self.ctx, MOVIE, "", hx(1))
        [r] = self.rows("choose")
        self.assertEqual((r["infohash"], r["link"]), (hx(1), None))
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"at": ago(days=1), "verdict": "wrong", "files": [["a.exe", 5]], "name": FILM})
        with self.assertRaisesRegex(ValueError, "program"):
            levers.use(self.ctx, MOVIE, "", hx(1), anyway=True)

    def test_a_film_with_two_copies_is_judged_by_the_one_the_owner_means(self):
        self.ctx.docs[MOVIE] = film(files=(HD_FILE, UHD_FILE))
        self.assertEqual(self.look()["doubts"], [], "it is good for one of them")
        self.assertIn("resolution", self.look(n=8, file=UHD_FILE)["doubts"][0])

    def test_a_file_of_exactly_our_size_is_our_file_whatever_its_name(self):
        self.assertEqual(self.look(name="qb2015", files=(("a.mkv", 10 ** 10),))["doubts"], [])

    def test_a_look_is_forgotten_after_a_day(self):
        self.look()
        self.ctx.now += datetime.timedelta(days=2)
        levers.look(self.ctx, MOVIE, "", uri(8))
        self.assertEqual(list(self.ctx.store.get(levers.LOOK_KEY)), [hx(8)])


class Http(unittest.TestCase):
    """The same levers over HTTP, with the real store and a real .nfo."""
    call = test_nfo_api.Endpoints.call

    def setUp(self):
        test_nfo_api.Endpoints.setUp(self)
        self.target = "/queue/Disk2/Movies/Quiet Bay (2015)"
        folder = os.path.join(self.disk, "Movies", "Quiet Bay (2015)")
        os.makedirs(folder)
        with open(os.path.join(folder, "movie.nfo"), "wb") as f:
            f.write(render(film(film_link("L1", 1, BLURAY.format("A")), film_link("L2", 2, BLURAY.format("B")),
                                history=[film_link("L3", 3, BLURAY.format("C"), status="abandoned", reason="removed", removed=AT)])))
        self.nfo.checks = True

    def queued(self):
        return [(r["kind"], r["hash"].rsplit(":", 1)[-1].split("@")[0]) for r in self.store.nfo_due(2e9, 100)]


class Routes(Http):
    def test_the_list(self):
        code, got = self.call("GET", f"/v1/nfo/links?target={quote(self.target)}")
        self.assertEqual((code, [r["id"] for r in got["links"]], got["units"][0]["order"]), (200, ["L1", "L2", "L3"], ["L1", "L2"]))

    def test_remove_put_back_and_choose(self):
        for method, path, body in (("POST", "remove", {"infohash": hx(1)}), ("POST", "put-back", {"infohash": hx(3)}),
                                   ("PUT", "choice", {"infohash": hx(2)}), ("PUT", "choice", {"infohash": None})):
            code, got = self.call(method, f"/v1/nfo/links/{path}", dict(body, target=self.target))
            self.assertEqual((code, got), (200, {"ok": True}), path)
        self.assertEqual([k for k, _ in self.queued()], ["remove_link", "put_back", "choose", "choose"])

    def test_a_title_outside_the_library_shows_its_links_and_says_they_cannot_be_changed(self):
        """An offloaded one: the writer doesn't take its folder, so an "ok" would be a promise nobody keeps."""
        away = "/queue/Disk2/movies-offloaded/Quiet Bay (2015)"
        shutil.copytree(os.path.join(self.disk, "Movies", "Quiet Bay (2015)"), os.path.join(self.disk, "movies-offloaded", "Quiet Bay (2015)"))
        self.assertEqual(self.call("GET", f"/v1/nfo/links?target={quote(away)}")[0], 200)
        for method, path, body in (("POST", "remove", {"infohash": hx(1)}), ("POST", "remove", {"infohash": hx(1), "again": True}),
                                   ("POST", "put-back", {"infohash": hx(3)}), ("PUT", "choice", {"infohash": hx(2)}),
                                   ("PUT", "choice", {"infohash": None}), ("POST", "find", {}), ("POST", "check", {}),
                                   ("POST", "look", {"uri": f"magnet:?xt=urn:btih:{hx(9)}"})):
            code, got = self.call(method, f"/v1/nfo/links/{path}", dict(body, target=away))
            self.assertEqual((code, list(got)), (409, ["error"]), path)
            self.assertIn("can't be changed", got["error"])
        self.assertEqual(self.queued(), [])

    def test_taking_off_the_link_a_file_came_from_can_ask_for_it_again(self):
        body = {"target": self.target, "infohash": hx(1), "again": True}
        self.nfo.checks = False
        self.assertEqual(self.call("POST", "/v1/nfo/links/remove", body)[0], 409, "nothing would fetch it: the link stays too")
        self.assertEqual(self.queued(), [])
        self.nfo.checks = True
        code, got = self.call("POST", "/v1/nfo/links/remove", body)
        self.assertEqual((code, got), (200, {"ok": True, "again": [], "stays": "Nothing on the NAS came from it."}))
        self.assertEqual(self.call("GET", f"/v1/nfo/links?target={quote(self.target)}")[1]["again"], [])

    def test_what_is_wrong_is_said_with_a_400(self):
        for path, body in (("remove", {"infohash": hx(9)}), ("put-back", {"infohash": hx(1)}), ("find", {"unit": "S01"}), ("look", {"uri": "x"})):
            code, got = self.call("POST", f"/v1/nfo/links/{path}", dict(body, target=self.target))
            self.assertEqual(code, 400, path)
            self.assertTrue(got["error"])
        for target in ("/queue/Disk2/Movies/../Movies/Quiet Bay (2015)", "/queue/Disk9/Movies/X", "/etc", "", None):
            code, _ = self.call("POST", "/v1/nfo/links/remove", {"target": target, "infohash": hx(1)})
            self.assertEqual(code, 400, target)
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.call("GET", "/v1/nfo/links/other")[0], 404)
        self.assertEqual(self.call("GET", f"/v1/nfo/links?target={quote(self.target)}", token="")[0], 401)

    def test_now_and_look(self):
        self.assertEqual(self.call("POST", "/v1/nfo/links/find", {"target": self.target}), (200, {"queued": True, "waits": ""}))
        self.assertEqual(self.call("POST", "/v1/nfo/links/check", {"target": self.target}), (200, {"queued": False, "waits": ""}), "nothing in the index yet")
        self.assertEqual(self.call("POST", "/v1/nfo/links/look", {"target": self.target, "uri": uri(7)}), (200, {"infohash": hx(7), "waits": ""}))
        code, got = self.call("GET", f"/v1/nfo/links/look?infohash={hx(7)}")
        self.assertEqual((code, got["state"]), (200, "waiting"))

    def test_a_link_with_doubts_is_a_409_with_them_until_the_owner_says_anyway(self):
        self.call("POST", "/v1/nfo/links/look", {"target": self.target, "uri": uri(7)})
        self.store.put(check.META_FILES_PREFIX + hx(7), {"at": AT, "verdict": "ok", "files": [["a.mkv", 9 * GB]], "name": "Other.Thing.2015.1080p.BluRay.x264.DTS-NEW"})
        body = {"target": self.target, "infohash": hx(7)}
        code, got = self.call("PUT", "/v1/nfo/links/choice", body)
        self.assertEqual((code, len(got["doubts"])), (409, 1))
        self.assertEqual(self.call("PUT", "/v1/nfo/links/choice", dict(body, anyway="yes"))[0], 409, "only a true yes")
        self.assertEqual(self.call("PUT", "/v1/nfo/links/choice", dict(body, anyway=True)), (200, {"ok": True}))
        self.store.put(check.META_FILES_PREFIX + hx(7), {"at": AT, "verdict": "wrong", "files": [["a.exe", 9]], "name": FILM})
        code, got = self.call("PUT", "/v1/nfo/links/choice", dict(body, anyway=True))
        self.assertEqual((code, "doubts" in got), (409, False))

    def test_with_the_checks_switched_off_nothing_is_asked_for(self):
        self.nfo.checks = False
        for path, body in (("find", {}), ("check", {}), ("look", {"uri": uri(7)})):
            code, got = self.call("POST", f"/v1/nfo/links/{path}", dict(body, target=self.target))
            self.assertEqual((code, got["error"]), (409, "link checks are switched off"))
        self.assertEqual(self.call("POST", "/v1/nfo/links/remove", {"target": self.target, "infohash": hx(1)})[0], 200, "the marks work all the same")


if __name__ == "__main__":
    unittest.main()
