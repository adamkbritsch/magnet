"""The owner's own order of a title's links, and the one lever that takes their whole edited list (made-up titles only)."""
import os
import unittest
from unittest import mock
from urllib.parse import quote

import test_nfo_api
import test_nfo_levers as L
import test_nfo_marks as M
import test_nfo_redo as R
import test_nfo_whole_show as W
from automatic.nfo import arrange, check, levers, queue, redo, scoring, units
from automatic.nfo.doc import Found, read_doc, render
from test_nfo_levers import AT, BLURAY, film, film_link
from test_nfo_runners import MOVIE, hx
from test_nfo_marks import FILM
from test_nfo_writer import H1, H2, H3, HD_FILE, MOVIES, UHD_FILE, streams

SHOW, GB = W.SHOW, 10 ** 9
LATER = "2026-12-23T09:00:00-07:00"


def off(lid, n, **kw):
    return film_link(lid, n, BLURAY.format(lid), status="abandoned", reason="removed", removed=AT, **kw)


class Order(unittest.TestCase):
    """What the owner's order means, in the .nfo and for whoever asks which link comes first."""
    def test_a_file_without_the_owners_order_has_no_trace_of_it_and_one_with_it_reads_back(self):
        plain = film(film_link("L1", 1, HD_FILE), film_link("L2", 2, HD_FILE))
        self.assertNotIn(b"place", render(plain))
        plain.links[1].place = 2
        self.assertEqual(render(plain).count(b'place="2"'), 1)
        with mock.patch("builtins.open", mock.mock_open(read_data=render(plain))):
            self.assertEqual([ln.place for ln in read_doc("x").links], [0, 2])

    def test_every_link_is_in_one_list(self):
        doc = W.three()
        for covers, kind, home in (("S01-S03", "multi-season", "all"), ("S01", "complete-series", "all"), ("S01, S02", "", "all"),
                                   ("S01", "season-pack", "S01"), ("S01E01", "episode", "S01E01"), ("S01E01-E02", "episode", "S01E01-E02"),
                                   ("S01E01, S01E02", "season-pack", "S01"), ("S01, S02E01", "season-pack", "S01"),
                                   ("S01E01, S02E01", "season-pack", "all"), ("2026-01-02", "episode", "2026-01-02"), ("", "season-pack", "all")):
            self.assertEqual(units.list_of(doc, W.link("L1", 1, covers, kind)), home, (covers, kind))
        self.assertEqual(units.list_of(film(), film_link("L1", 1, HD_FILE)), "")

    def test_the_first_working_link_of_the_owners_order_counts_as_their_choice(self):
        doc = film(film_link("L1", 1, HD_FILE), film_link("L2", 2, HD_FILE, place=2), film_link("L3", 3, HD_FILE, place=1),
                   film_link("L4", 4, HD_FILE, place=3))
        self.assertEqual([ln.id for ln in units.owners(doc, "", HD_FILE)], ["L3", "L2", "L4"])
        doc.links[2].status = "no-seeders"
        self.assertEqual(units.chosen_for(doc, "", HD_FILE).id, "L2", "the next one takes over, the dead one keeps its place")
        doc.links[3].chosen = "movie"
        self.assertEqual([ln.id for ln in units.owners(doc, "", HD_FILE)], ["L4", "L2"], "what the owner picked by itself wins")
        doc.versions[0].chosen = hx(1)
        self.assertEqual([ln.id for ln in units.owners(doc, "", HD_FILE)], ["L1", "L4", "L2"])
        for ln in doc.links:
            ln.status = "no-seeders"
        self.assertIsNone(units.chosen_for(doc, "", HD_FILE), "with none working Magnet's own order follows")

    def test_an_episode_takes_its_own_list_before_its_seasons_before_the_whole_shows(self):
        doc = W.three(links=[W.link("L1", 1, "S01-S03", "multi-season", place=1), W.link("L2", 2, "S01", "season-pack", place=1),
                             W.link("L3", 3, "S01E01", "episode", place=1), W.link("L4", 4, "S02E01, S02E02", "season-pack", place=1)])
        for unit, ids in (("S01E01", ["L3", "L2", "L1"]), ("S01E02", ["L2", "L1"]), ("S01", ["L2", "L1"]), ("S03", ["L1"]), ("all", ["L1"]),
                          ("S02E02", ["L4", "L1"])):
            self.assertEqual([ln.id for ln in units.owners(doc, unit)], ids, unit)

    def test_links_found_later_come_after_the_owners(self):
        order = [("L1", 1, 5, 2), ("L2", 2, 90, 0), ("L3", 3, 1, 1), ("L4", 4, 50, 0)]
        doc = film(*(film_link(i, n, BLURAY.format(i), seeders=s, place=p) for i, n, s, p in order))
        self.assertEqual([ln.id for ln in check.in_order(doc, "", "movie", HD_FILE, doc.links)[0]], ["L3", "L1", "L2", "L4"])

    def test_a_fake_the_owner_put_first_counts_for_nothing(self):
        doc = film(film_link("L1", 1, HD_FILE, place=1))
        store = L.check.SimpleNamespace(get=lambda key, default=None: {check.META_FILES_PREFIX + hx(1): {"files": files}}.get(key, default))
        for files, weight in (([["a.mkv", 9 * GB]], {"L1": 1.0}), ([["a.mkv", 9 * GB], ["a.exe", 5]], {})):
            self.assertEqual(scoring._choice(doc, "", HD_FILE, store), weight)


class Writer(M.Marks):
    """One row takes the whole edited list, and the file is written once."""
    def places(self, t=FILM):
        doc = self.doc(t)
        return {ln.infohash: ln.place for ln in doc.links + doc.history if ln.place}

    def edit(self, t, at=AT, **body):
        self.send(queue.links(t, at, body))

    def test_the_owners_order_is_saved_changed_and_taken_away(self):
        t = self.film(H2, H3)
        self.edit(t, order={"": [H3, H1, H2]})
        self.assertEqual(self.places(), {H3: 1, H1: 2, H2: 3})
        self.edit(t, LATER, order={"": [H2, H3]})
        self.assertEqual(self.places(), {H2: 1, H3: 2}, "one that isn't in it comes after the owner's")
        self.edit(t, LATER + "x", sort=[""])
        self.assertEqual(self.places(), {})
        self.assertNotIn(b"place", open(self.nfo(t, "movie.nfo"), "rb").read())

    def test_the_owners_new_order_replaces_what_they_picked_before(self):
        for what in ({"order": {"": [H3, H2]}}, {"sort": [""]}):
            t = self.film(H2, H3)
            self.send(queue.choose(t, "", H2, AT), queue.choose(t, "", H2, AT, file=HD_FILE))
            self.edit(t, LATER + str(len(what)), **what)
            doc = self.doc()
            self.assertEqual(([ln.chosen for ln in doc.links], [v.chosen for v in doc.versions]), (["", "", ""], [""]), what)

    def test_a_copy_of_several_keeps_the_link_the_owner_picked_for_it(self):
        t = self.film(H2, H3)
        self.lib.answers[UHD_FILE] = M.UHD
        self.arrive(f"{FILM}/{UHD_FILE}")
        self.w.tick()
        self.send(queue.choose(t, "", H2, AT, file=UHD_FILE))
        self.edit(t, LATER, order={"": [H3, H2]})
        self.assertEqual({v.file: v.chosen for v in self.doc().versions}, {HD_FILE: "", UHD_FILE: H2})

    def test_removed_put_back_and_added_go_in_the_same_row(self):
        t = self.film(H2, H3)
        self.send(queue.remove_link(t, H2, AT))
        new = "4" * 40
        self.edit(t, LATER, remove=[H3], put_back=[H2], add=[M.found(new, how="by-hand")], order={"": [new, H1, H2]})
        self.assertEqual((self.gone(), self.places()), ({H3: LATER}, {new: 1, H1: 2, H2: 3}))
        self.assertEqual([ln.found.how for ln in self.doc().links if ln.infohash == new], ["by-hand"])

    def test_one_taken_off_loses_its_place(self):
        t = self.film(H2, H3)
        self.edit(t, order={"": [H3, H2]})
        self.send(queue.remove_link(t, H3, LATER))
        self.assertEqual(self.places(), {H2: 2})

    def test_an_added_one_that_died_long_ago_is_among_the_links_again(self):
        t = self.film(H2)
        self.send(queue.abandon(t, H2, "dead-a-month", AT, ""))
        self.edit(t, LATER, add=[M.found(H2, how="by-hand")], order={"": [H2]})
        self.assertEqual((self.links(), self.places()), ([H1, H2], {H2: 1}))

    def test_nothing_magnet_does_by_itself_takes_one_off_but_a_fake_goes(self):
        t = self.film(H2, H3)
        self.edit(t, order={"": [H2, H3]})
        self.send(queue.abandon(t, H2, "wrong", LATER, ""), queue.abandon(t, H2, "displaced", LATER + "x", ""))
        self.assertEqual(self.links(), [H1, H2, H3])
        self.send(queue.abandon(t, H2, "wrong", LATER + "y", "", fake=True))
        self.assertEqual((self.links(), self.places()), ([H1, H3], {H2: 1, H3: 2}), "it keeps its place and is skipped")
        self.assertEqual(units.chosen_for(self.doc(), "", HD_FILE).infohash, H3)

    def test_it_goes_with_a_film_that_moves_and_comes_after_the_order_there(self):
        t, new = self.film(H2, H3), f"{MOVIES}/Quiet Bay Again (2015)"
        self.edit(t, order={"": [H3, H2]})
        self.lib.answers[UHD_FILE] = streams()
        self.arrive(f"{new}/{UHD_FILE}")
        self.w.tick()
        self.send(queue.link(new, "", M.found("5" * 40)))
        self.edit(new, order={"": ["5" * 40]})
        self.put(f"{new}/{HD_FILE}")
        os.remove(self.paths.to_host(f"{FILM}/{HD_FILE}"))
        self.send(queue.moved(new, f"{FILM}/{HD_FILE}", f"{new}/{HD_FILE}", False))
        self.assertEqual(self.places(new), {"5" * 40: 1, H3: 2, H2: 3})

    def test_a_folder_with_no_nfo_yet_waits_for_its_first_file(self):
        self.edit(FILM, order={"": [H2]})
        self.assertEqual([r["state"] for r in self.store._rows("SELECT state FROM nfo_queue WHERE kind='links'")], ["waiting"])

    def test_the_store_says_whether_the_owners_word_still_waits(self):
        t = self.film(H2)
        self.assertFalse(self.store.nfo_waiting(t, queue.OWNER_KINDS))
        self.store.nfo_enqueue(*queue.links(t, AT, {"order": {"": [H2]}}))
        self.assertEqual((self.store.nfo_waiting(t, queue.OWNER_KINDS), self.store.nfo_waiting(MOVIES, queue.OWNER_KINDS)), (True, False))
        self.w.tick()
        self.assertFalse(self.store.nfo_waiting(t, queue.OWNER_KINDS))


class ShowWriter(W.ShowFixture):
    def test_a_pack_that_holds_something_else_than_it_said_loses_its_place(self):
        """Its place was one in another list."""
        doc = W.three(links=[W.link("L1", 1, "S01", "season-pack", place=2)])
        arrange.cover(doc, doc.links[0], "S01E01, S01E02")
        self.assertEqual((doc.links[0].covers, doc.links[0].place), ("S01E01, S01E02", 2), "still the season's")
        arrange.cover(doc, doc.links[0], "S02")
        self.assertEqual((doc.links[0].covers, doc.links[0].place), ("S02", 0))


class Edit(L.Looking):
    """What the lever answers before Done, and gives the writer at Done."""
    def setUp(self):
        super().setUp()
        self.ctx.docs[MOVIE] = film(film_link("L1", 1, BLURAY.format("A"), seeders=9), film_link("L2", 2, BLURAY.format("B"), seeders=90),
                                    film_link("L3", 3, BLURAY.format("C"), seeders=0, status="no-seeders"), history=[off("L4", 4)])

    def seen(self, target=MOVIE):
        return levers.links(self.ctx, target)["seen"]

    def edit(self, target=MOVIE, checks=True, **body):
        return levers.edit(self.ctx, target, dict({"seen": self.seen(target)}, **body), checks=checks)

    def sent(self):
        [r] = self.rows("links")
        return {k: v for k, v in r.items() if k != "at"}

    def test_the_list_says_where_each_link_belongs_and_in_what_order(self):
        self.ctx.docs[MOVIE].links[0].place = 1
        self.ctx.docs[MOVIE].links[2].place = 2
        got = levers.links(self.ctx, MOVIE)
        self.assertEqual(got["lists"], [{"list": "", "by": "you", "works": True, "order": ["L1", "L3", "L2"], "removed": ["L4"]}])
        self.assertEqual([(r["id"], r["list"], r["place"]) for r in got["links"]], [("L1", "", 1), ("L2", "", 0), ("L3", "", 2), ("L4", "", 0)])
        self.assertIs(got["saving"], False)
        self.ctx.docs[SHOW] = W.three(links=[
            W.link("L1", 1, "S01-S03", "multi-season"), W.link("L2", 2, "S01", "season-pack", seeders=1),
            W.link("L3", 3, "S01", "season-pack", group="BBB", seeders=80), W.link("L4", 4, "S02E01", "episode")])
        self.assertEqual([(x["list"], x["by"], x["order"]) for x in levers.links(self.ctx, SHOW)["lists"]],
                         [("all", "magnet", ["L1"]), ("S01", "magnet", ["L3", "L2"]), ("S02E01", "magnet", ["L4"])])

    def test_it_says_when_none_of_the_owners_links_works_and_magnets_order_is_used(self):
        def says():
            [got] = levers.links(self.ctx, MOVIE)["lists"]
            return got["by"], got["works"]
        self.assertEqual(says(), ("magnet", True))
        self.ctx.docs[MOVIE].links[2].place = 1
        self.assertEqual(says(), ("you", False), "the owner's only one is dead")
        self.ctx.docs[MOVIE].links[0].place = 2
        self.assertEqual(says(), ("you", True))
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"files": [["a.exe", 5]]})
        self.assertEqual(says(), ("you", False), "nor does a fake")

    def test_a_fake_says_why_it_counts_for_nothing(self):
        self.ctx.docs[MOVIE].links[0].chosen = "movie"
        self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"files": [["a.mkv", 9 * GB], ["a.exe", 5]]})
        self.assertEqual(["program" in r["fake"] for r in levers.links(self.ctx, MOVIE)["links"]], [True, False, False, False])

    def test_one_that_died_a_month_ago_stays_in_the_owners_order(self):
        self.ctx.docs[MOVIE].history.append(film_link("L5", 5, HD_FILE, status="abandoned", reason="dead-a-month", place=1))
        got = levers.links(self.ctx, MOVIE)
        self.assertEqual((got["lists"][0]["order"][0], [r["id"] for r in got["links"]]), ("L5", ["L1", "L2", "L3", "L4", "L5"]))

    def test_a_try_says_what_done_would_do_and_changes_nothing(self):
        body = {"order": {"": [hx(3), hx(1), hx(2)]}}
        tried = self.edit(**body, **{"try": True})
        self.assertEqual((self.ctx.rows, self.ctx.store.get(redo.REDO_KEY)), ([], None))
        self.assertEqual(tried, {"ok": True, "order": {"": [hx(3), hx(1), hx(2)]}, "downloads": [], "stays": [], "empty": [], "also": []})
        self.assertEqual(self.edit(**body), tried)
        self.assertEqual(self.sent(), {"order": {"": [hx(3), hx(1), hx(2)]}, "sort": [], "remove": [], "put_back": [], "add": []})

    def test_let_magnet_sort_them(self):
        self.ctx.docs[MOVIE].links[0].place = 1
        self.assertEqual(self.edit(sort=[""])["order"], {"": [hx(2), hx(1), hx(3)]})
        self.assertEqual((self.sent()["sort"], self.sent()["order"]), ([""], {}))

    def test_one_put_back_goes_to_the_end_of_the_owners_order_or_where_they_put_it(self):
        self.assertEqual(self.edit(put_back=[hx(4)], **{"try": True})["order"], {"": [hx(2), hx(4), hx(1), hx(3)]}, "Magnet's order: by who shares it")
        self.ctx.docs[MOVIE].links[0].place = 1
        self.edit(put_back=[hx(4)])
        self.assertEqual(self.sent()["order"], {"": [hx(1), hx(4)]})
        self.ctx.rows.clear()
        self.edit(put_back=[hx(4)], order={"": [hx(4), hx(1)]})
        self.assertEqual(self.sent()["order"], {"": [hx(4), hx(1)]})

    def test_what_cannot_be_changes_nothing_at_all(self):
        for body, says in (({"order": {"": [hx(1), hx(1)]}}, "twice"), ({"order": {"": [hx(4)]}}, "put it back"),
                           ({"order": {"S01": [hx(1)]}}, "another list"), ({"order": {"": [hx(1)]}, "remove": [hx(1)]}, "removed"),
                           ({"order": {"": [hx(1)]}, "sort": [""]}, "one or the other"), ({"put_back": [hx(1)]}, "not removed"),
                           ({"remove": [hx(4)]}, "already"), ({"add": [hx(7)]}, "look at that link first"), ({"order": [hx(1)]}, "order"),
                           ({"remove": hx(1)}, "remove"), ({"add": [5]}, "add"), ({"seen": None}, "load the list")):
            for more in ({}, {"try": True}):
                with self.assertRaisesRegex(ValueError, says):
                    self.edit(**{"remove": [hx(2)], **body}, **more)
        self.assertEqual((self.ctx.rows, self.ctx.store.get(redo.REDO_KEY)), ([], None))

    def test_a_list_that_changed_since_the_owner_opened_it_is_refused(self):
        old = self.seen()
        self.ctx.docs[MOVIE].links[0].checks.clear()
        self.ctx.docs[MOVIE].links.append(film_link("L6", 6, HD_FILE))
        self.assertEqual(self.seen(), old, "a check, or a link Magnet found, is no change of the owner's")
        self.ctx.docs[MOVIE].links[0].place = 1
        with self.assertRaisesRegex(levers.Refused, "changed"):
            self.edit(seen=old, remove=[hx(1)])
        with self.assertRaisesRegex(levers.Refused, "gone"):
            self.edit(remove=[hx(9)])
        self.ctx.store.waiting.add(MOVIE)
        self.assertIs(levers.links(self.ctx, MOVIE)["saving"], True)
        with self.assertRaisesRegex(levers.Refused, "being saved"):
            self.edit(remove=[hx(1)])
        self.assertEqual(self.ctx.rows, [])

    def test_a_pasted_link_goes_on_top_of_the_list_it_belongs_to(self):
        self.look()
        self.assertEqual(self.edit(add=[hx(7)])["order"], {"": [hx(7), hx(2), hx(1), hx(3)]})
        self.assertEqual((self.sent()["order"], [ln["infohash"] for ln in self.sent()["add"]]), ({"": [hx(7)]}, [hx(7)]))
        self.assertEqual(self.sent()["add"][0]["found"]["how"], "by-hand")
        self.ctx.rows.clear()
        self.edit(add=[hx(7)], order={"": [hx(1), hx(7)]})
        self.assertEqual(self.sent()["order"], {"": [hx(1), hx(7)]}, "where the owner dragged it afterwards")

    def test_the_owner_is_never_asked_what_a_pasted_link_is_for(self):
        got = self.look(SHOW, "", **self.pack(1, 2))
        self.assertEqual((got["unit"], got["list"], got["also"], got["missing"], got["doubts"]), ("", "S01", [], [], []))
        got = self.look(SHOW, "", n=8, **self.pack(1, name=W.name("S01E01")))
        self.assertEqual((got["list"], got["missing"]), ("S01E01", []))
        files = self.pack(1, 2)["files"] + self.pack(1, season=2)["files"]
        got = self.look(SHOW, "", n=9, name=W.name("S01"), files=files)
        self.assertEqual((got["list"], got["also"]), ("S01", ["S02E01"]), "the other part is named")
        self.assertEqual(self.edit(SHOW, add=[hx(8), hx(9)]), {
            "ok": True, "order": {"S01": [hx(9)], "S01E01": [hx(8)]}, "downloads": [], "stays": [], "empty": [],
            "also": [{"infohash": hx(9), "list": "S01", "holds": ["S02E01"]}]})
        self.assertEqual([(ln["kind"], ln["covers"]) for ln in self.sent()["add"]], [("episode", "S01E01"), ("season-pack", "S01,S02E01")])

    def test_one_that_says_nothing_of_what_it_holds_is_not_guessed_at(self):
        got = self.look(SHOW, "", name="Something.Else.1080p.WEB-DL-AAA", files=[("a.mkv", 2 * GB)])
        self.assertEqual((got["list"], got["fake"]), ("", "nothing in it says which episodes of this show it holds"))
        with self.assertRaisesRegex(levers.Refused, "which episodes"):
            self.edit(SHOW, add=[hx(7)])

    def test_a_pasted_fake_is_refused_with_everything_else_the_owner_did(self):
        self.look(files=(("a.mkv", 9 * GB), ("Setup.exe", 5)))
        with self.assertRaisesRegex(levers.Refused, "program"):
            self.edit(add=[hx(7)], remove=[hx(1)])
        self.assertEqual(self.ctx.rows, [])

    def test_pasting_one_the_owner_removed_or_has_brings_it_back_on_top(self):
        self.edit(add=[hx(4), hx(1)])
        self.assertEqual({k: self.sent()[k] for k in ("order", "put_back", "add")}, {"order": {"": [hx(4), hx(1)]}, "put_back": [hx(4)], "add": []})

    def test_a_list_left_without_a_working_link_is_said(self):
        self.assertEqual(self.edit(remove=[hx(1)], **{"try": True})["empty"], [])
        self.assertEqual(self.edit(remove=[hx(1), hx(2)], **{"try": True})["empty"], [""])
        self.ctx.store.put(check.META_FILES_PREFIX + hx(2), {"files": [["a.exe", 5]]})
        self.assertEqual(self.edit(remove=[hx(1)], **{"try": True})["empty"], [""], "a fake doesn't work")
        self.assertEqual(self.edit(remove=[hx(1), hx(2)], put_back=[hx(4)], **{"try": True})["empty"], [])


class Replace(R.Redo):
    """The link in use is gone at Done, or another one is on top and the owner wants what is on the NAS replaced too."""
    def edit(self, target=MOVIE, checks=True, **body):
        return levers.edit(self.ctx, target, dict({"seen": levers.links(self.ctx, target)["seen"]}, **body), checks=checks)

    def order(self, *ns):
        """The writer saved the owner's order."""
        for ln in self.ctx.docs[MOVIE].links:
            ln.place = ns.index(int(ln.id[1:])) + 1 if int(ln.id[1:]) in ns else 0

    def test_without_the_link_in_use_the_next_one_downloads(self):
        self.read(2)
        want = [{"unit": "", "file": HD_FILE, "infohash": hx(2)}]
        self.assertEqual(self.edit(remove=[hx(1)], **{"try": True})["downloads"], want)
        self.assertEqual(redo.of(self.ctx, MOVIE), [])
        with self.assertRaisesRegex(levers.Refused, "switched off"):
            self.edit(remove=[hx(1)], checks=False)
        self.assertEqual((self.ctx.rows, redo.of(self.ctx, MOVIE)), ([], []))
        self.assertEqual(self.edit(remove=[hx(1)])["downloads"], want)
        self.take_off()
        self.tick(2)
        self.assertEqual((self.job()["state"], self.job()["infohash"]), ("downloading", hx(2)))

    def test_with_no_other_link_it_says_so_and_searches(self):
        self.nfo(self.first)
        got = self.edit(remove=[hx(1)], **{"try": True})
        self.assertEqual((got["downloads"], got["empty"]), ([{"unit": "", "file": HD_FILE, "infohash": ""}], [""]))

    def test_a_file_that_was_made_here_stays_and_the_owner_reads_why(self):
        self.nfo(self.first, film_link("L2", 2, R.NEW[:-4]), files=("Quiet Bay (2015) [2160p BluRay HEVC DTS 5.1]-GRP upscaled.mkv",))
        for body in ({"remove": [hx(1)]}, {"order": {"": [hx(2), hx(1)]}, "replace": True}):
            got = self.edit(**body, **{"try": True})
            self.assertEqual((got["downloads"], ["here, and no link has that version, so it stays." in s["why"] for s in got["stays"]]), ([], [True]), body)

    def test_another_on_top_replaces_the_file_only_when_the_owner_says_so(self):
        order = {"": [hx(2), hx(1)]}
        self.assertEqual(self.edit(order=order, **{"try": True})["downloads"], [])
        self.assertEqual(self.edit(order={"": [hx(1), hx(2)]}, replace=True, **{"try": True})["downloads"], [], "it is in use already")
        self.assertEqual(self.edit(order=order, replace=True)["downloads"], [{"unit": "", "file": HD_FILE, "infohash": hx(2)}])
        self.read(2)
        self.ctx.store.waiting.add(MOVIE)
        self.tick(2)
        self.assertEqual((self.job()["state"], self.done), ("looking", []), "not before the owner's order is saved")
        self.ctx.store.waiting.clear()
        self.order(2, 1)
        self.tick(2)
        self.assertEqual((self.job()["state"], self.job()["infohash"]), ("downloading", hx(2)))
        self.assertEqual(self.ctx.sorter.calls, [(hx(2), f"{MOVIE}/{HD_FILE}")])

    def test_only_what_the_owner_put_above_the_one_in_use_takes_its_place(self):
        self.nfo(self.first, *(film_link(f"L{n}", n, f"Quiet.Bay.2015.1080p.BluRay.x264.DTS-N{n}") for n in (2, 3, 4)))
        self.edit(order={"": [hx(2), hx(3), hx(1), hx(4)]}, replace=True)
        self.order(2, 3, 1, 4)
        self.read(2, ("a.exe", 5))
        self.read(3, ("New.mkv", 9 * GB))
        self.read(4)
        self.tick()
        self.assertEqual((self.job()["state"], self.job()["infohash"]), ("adding", hx(3)), "the next one of the owner's")
        self.edit(order={"": [hx(2), hx(3), hx(1), hx(4)]})
        self.assertEqual(self.job()["state"], "adding", "one that is under way goes on")

    def test_when_none_of_them_works_the_file_stays(self):
        self.edit(order={"": [hx(2), hx(1)]}, replace=True)
        self.order(2, 1)
        self.read(2, ("a.exe", 5))
        self.tick()
        self.assertEqual((self.job()["state"], self.job()["infohash"], self.done), ("stopped", "", []))
        self.assertEqual(self.job()["why"], "None of the links above the one in use works, so the file stays.")
        self.assertEqual(self.ctx.store.get(levers.ASK_KEYS["find"]), None, "the owner asked for these, not for a search")

    def test_a_later_edit_without_it_calls_it_off(self):
        self.edit(order={"": [hx(2), hx(1)]}, replace=True)
        self.edit(order={"": [hx(1), hx(2)]})
        self.assertEqual(redo.of(self.ctx, MOVIE), [])

    def test_a_download_that_runs_already_stops_the_whole_edit(self):
        self.downloading()
        self.nfo(film_link("L3", 3, HD_FILE, found=Found(how="original-download")), film_link("L2", 2, R.NEW[:-4]))
        self.ctx.rows.clear()
        with self.assertRaisesRegex(ValueError, "downloading"):
            self.edit(remove=[hx(3)])
        self.assertEqual(self.ctx.rows, [])

    def test_an_edit_the_writer_did_not_get_starts_nothing(self):
        self.ctx.enqueue = mock.Mock(side_effect=OSError("disk full"))
        with self.assertRaises(OSError):
            self.edit(remove=[hx(1)])
        self.assertEqual(redo.of(self.ctx, MOVIE), [])

    def test_several_copies_or_a_whole_season_stay_and_the_owner_reads_why(self):
        self.nfo(self.first, film_link("L2", 2, R.NEW[:-4]), files=(HD_FILE, UHD_FILE))
        got = self.edit(order={"": [hx(2), hx(1)]}, replace=True, **{"try": True})
        self.assertEqual((got["downloads"], got["stays"][0]["why"]), ([], "There are several copies here, so they all stay."))
        self.nfo(target=SHOW, doc=W.three(links=[W.link("L1", 1, "S01", "season-pack"), W.link("L2", 2, "S01", "season-pack", group="BBB")]))
        got = self.edit(SHOW, order={"S01": [hx(2), hx(1)]}, replace=True, **{"try": True})
        self.assertEqual((got["downloads"], got["stays"][0]["why"]), ([], "It holds more than one episode, so the files here stay."))

    def test_the_next_working_link_of_the_owners_order_needs_no_proof_either(self):
        self.nfo(self.first, film_link("L2", 2, "Quiet.Bay.2015.720p.WEB-DL.x264-AA", place=2), film_link("L3", 3, "Quiet.Bay.2015.720p.WEB-DL.x264-BB", place=3))
        self.read(2, ("a.exe", 5))
        self.read(3, ("New.mkv", 9 * GB))
        self.take_off()
        self.tick()
        self.assertEqual((self.job()["state"], self.job()["infohash"]), ("adding", hx(3)))


class Routes(L.Http):
    def put(self, **body):
        got = self.call("GET", f"/v1/nfo/links?target={quote(self.target)}")[1]
        return self.call("PUT", "/v1/nfo/links/list", {"target": self.target, "seen": got["seen"], **body})

    def test_the_whole_edit_in_one_call(self):
        code, got = self.put(order={"": [hx(2), hx(1)]}, **{"try": True})
        self.assertEqual((code, got["order"], self.queued()), (200, {"": [hx(2), hx(1)]}, []))
        self.assertEqual(self.put(order={"": [hx(2), hx(1)]}, put_back=[hx(3)])[0], 200)
        self.assertEqual([k for k, _ in self.queued()], ["links"])
        code, got = self.put(remove=[hx(1)])
        self.assertEqual((code, "being saved" in got["error"]), (409, True))
        self.assertIs(self.call("GET", f"/v1/nfo/links?target={quote(self.target)}")[1]["saving"], True)

    def test_what_is_wrong_is_a_400_and_what_went_a_409(self):
        self.assertEqual(self.put(order={"": [hx(1), hx(1)]})[0], 400)
        self.assertEqual(self.put(remove=[hx(9)])[0], 409)
        self.assertEqual(self.put(**{"try": "yes", "remove": [hx(1)]})[0], 400, "only a true yes: a slip would do it")
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.call("POST", "/v1/nfo/links/list", {"target": self.target})[0], 404)


if __name__ == "__main__":
    unittest.main()
