"""What the owner decided about a link, kept in the .nfo: "removed" and "chosen" (made-up titles only)."""
import datetime as dt
import os
import unittest
from types import SimpleNamespace

import test_nfo_whole_show as W
from automatic.nfo import check, queue, scoring, search, units
from automatic.nfo.constants import MAX_LINKS
from automatic.nfo.doc import Found, Link, MovieDoc, Quality, ShowDoc, Version, derive, read_doc, render
from automatic.nfo.release import parse_release
from automatic.nfo.types import Check
from test_nfo_runners import hx
from test_nfo_writer import H1, H2, H3, HD_FILE, MOVIES, TV, UHD, UHD_FILE, WriterFixture, streams

AT, LATER = "2026-12-23T08:00:00-07:00", "2026-12-23T09:00:00-07:00"
FILM, AGAIN = f"{MOVIES}/Quiet Bay (2015)", f"{MOVIES}/Quiet Bay Again (2015)"
EP = "Example Show (2015) - S01E0{} - One [1080p WEB-DL x264 AAC 2.0]-GRP.mkv"


def found(h, name="Quiet.Bay.2015.1080p.BluRay.x264.DTS-OTHER", kind="movie", covers="", how="search"):
    return {"infohash": h, "uri": f"magnet:?xt=urn:btih:{h}", "name": name, "kind": kind, "covers": covers, "size": 9,
            "found": {"how": how, "site": "s1", "at": "x"}}


class Marks(WriterFixture):
    def film(self, *hashes, file=HD_FILE):
        self.lib.answers[file] = streams()
        t = self.arrive(f"{FILM}/{file}", infohash=H1)
        self.w.tick()
        self.send(*[queue.link(t, "", found(h)) for h in hashes])
        return t

    def send(self, *rows):
        for r in rows:
            self.store.nfo_enqueue(*r)
        self.w.tick()

    def doc(self, t=FILM, name="movie.nfo"):
        return read_doc(self.nfo(t, name))

    def links(self, t=FILM, name="movie.nfo"):
        return [ln.infohash for ln in self.doc(t, name).links]

    def gone(self, t=FILM, name="movie.nfo"):
        return {ln.infohash: ln.removed for ln in self.doc(t, name).history}


class Removed(Marks):
    def test_a_link_taken_off_stays_in_the_file_with_its_date_and_counts_for_nothing(self):
        t = self.film()
        alone = self.doc().versions[0].redownload
        self.send(queue.link(t, "", found(H2)))
        self.send(queue.check(t, H2, Check("2026-12-22T00:00:00+00:00", 9, 0, 0, 3, "scrape", 2), "alive", 0.9))
        self.assertGreater(self.doc().versions[0].redownload, alone)
        self.send(queue.remove_link(t, H2, AT))
        doc = self.doc()
        self.assertEqual((self.links(), self.gone()), ([H1], {H2: AT}))
        self.assertIn(b'removed="' + AT.encode() + b'"', self.bytes_of(t))
        self.assertEqual((doc.summary.links, doc.versions[0].covered_by), (1, "L1"))
        self.assertEqual(doc.versions[0].redownload, alone)
        self.assertEqual([r["infohash"] for r in self.store.nfo_links(target=t)], [H1], "nothing checks it again")

    def test_what_the_owner_decides_about_a_folder_without_a_file_waits_and_is_given_up_after_30_days(self):
        empty, gone = FILM, f"{MOVIES}/Another Bay (2016)"
        os.makedirs(self.paths.to_host(empty))
        self.now = start = dt.datetime.fromisoformat(LATER).timestamp()
        for t in (empty, gone):
            self.send(queue.choose(t, "", H2, LATER), queue.remove_link(t, H3, LATER), queue.put_back(t, H3, LATER))

        def states(after):
            self.now = start + after * 86400
            self.w.tick()
            return sorted((r["target"], r["state"]) for r in self.rows().values())
        self.assertEqual(states(29), [(t, "waiting") for t in (gone, empty) for _ in range(3)])
        self.assertEqual(states(31), [(t, "failed") for t in (gone, empty) for _ in range(3)])

    def test_what_the_owner_decides_about_a_title_left_alone_waits_and_is_done_later(self):
        t = self.film(H2, H3)
        before = self.bytes_of(t)
        self.store.put("nfo.skip", [t])
        self.send(queue.choose(t, "", H2, AT), queue.remove_link(t, H3, AT))
        self.assertEqual(self.bytes_of(t), before)
        self.store.put("nfo.skip", [])
        self.now += 7200
        self.w.tick()
        self.assertEqual(([ln.infohash for ln in self.doc().links if ln.chosen], self.gone()), ([H2], {H3: AT}))

    def test_only_the_owners_put_back_takes_the_mark_off(self):
        t = self.film(H2)
        self.send(queue.remove_link(t, H2, AT))
        self.send(queue.link(t, "", dict(found(H2), size=10)), queue.rejudge(t, H2, "exact", 9, None),
                  queue.abandon(t, H2, "dead-a-month", LATER, "2027-06-20T00:00:00+00:00"),
                  queue.check(t, H2, Check("2026-12-23T00:00:00+00:00", 9, 0, 0, 3, "scrape", 2), "alive", 0.9),
                  queue.evidence(t, H2, {"name": "", "attrs": {"atmos": {"value": "true", "source": "mediainfo"}}, "at": LATER}))
        self.put(f"{FILM}/{HD_FILE}", b"y" * 11)
        self.store.nfo_enqueue(*queue.arrival(t, f"{FILM}/{HD_FILE}", H2, "", "", "sorter", size=11, mtime=5))
        self.store.nfo_enqueue(*queue.again(t, f"{FILM}/{HD_FILE}", 11, 5))
        self.w.tick()
        self.assertEqual((self.links(), self.gone()), ([H1], {H2: AT}))
        self.assertEqual(self.doc().versions[0].size, 11, "the arrival itself was written")
        self.send(queue.put_back(t, H2, LATER))
        back = next(ln for ln in self.doc().links if ln.infohash == H2)
        self.assertEqual((back.removed, back.reason, back.since, back.recheck_until, back.status), ("", "", "", "", "unchecked"))
        self.assertEqual(self.gone(), {})

    def test_one_put_back_counts_again_only_once_it_was_checked(self):
        t = self.film()
        alone = self.doc().versions[0].redownload
        self.send(queue.link(t, "", found(H2)))
        old = queue.check(t, H2, Check("2026-12-22T00:00:00+00:00", 9, 0, 0, 3, "scrape", 2), "alive", 0.9)
        self.send(old)
        before = self.doc().versions[0].redownload
        self.send(queue.remove_link(t, H2, AT))
        self.send(queue.put_back(t, H2, LATER))
        self.assertEqual(self.doc().versions[0].redownload, alone)
        self.assertEqual({r["infohash"]: r["checked"] for r in self.store.nfo_links(target=t)}[H2], "", "it is due at once")
        self.send(queue.check(t, H2, Check("2026-12-24T00:00:00+00:00", 9, 0, 0, 3, "scrape", 2), "alive", 0.9))
        self.assertEqual(self.doc().versions[0].redownload, before)

    def test_the_one_the_file_came_from_can_go_too(self):
        t = self.film(H2)
        self.send(queue.remove_link(t, H1, AT))
        self.send(queue.again(t, f"{FILM}/{HD_FILE}", 10, 1))
        self.assertEqual((self.links(), self.gone()), ([H2], {H1: AT}))

    def test_an_old_link_of_the_history_can_be_removed_too(self):
        t = self.film(H2)
        self.send(queue.abandon(t, H2, "dead-a-month", AT, "2027-06-20T00:00:00+00:00"))
        self.send(queue.remove_link(t, H2, LATER))
        self.assertEqual(self.gone(), {H2: LATER})
        self.assertEqual([r["infohash"] for r in self.store.nfo_links(target=t)], [H1], "no monthly look either")

    def test_removing_it_twice_keeps_the_first_date_and_a_strange_hash_changes_nothing(self):
        t = self.film(H2)
        self.send(queue.remove_link(t, H2, AT))
        was = self.bytes_of(t)
        self.send(queue.remove_link(t, H2, LATER), queue.remove_link(t, H3, LATER), queue.put_back(t, H3, LATER))
        self.assertEqual(self.bytes_of(t), was)

    def test_it_goes_with_a_file_that_moves_to_another_folder(self):
        t = self.film(H2)
        self.send(queue.remove_link(t, H2, AT))
        new = f"{MOVIES}/Quiet Bay Again (2015)"
        self.put(f"{new}/{HD_FILE}")
        os.remove(self.paths.to_host(f"{FILM}/{HD_FILE}"))
        self.send(queue.moved(new, f"{FILM}/{HD_FILE}", f"{new}/{HD_FILE}", False))
        self.assertEqual(self.gone(new), {H2: AT})
        self.send(queue.link(new, "", found(H2)))
        self.assertEqual(self.links(new), [H1])

    def two_folders(self, *hashes):
        """A film with these links, and another folder of it with a copy of its own (from H3)."""
        t = self.film(*hashes)
        self.lib.answers[UHD_FILE] = streams(guids=("imdb://tt0000002",))
        self.arrive(f"{AGAIN}/{UHD_FILE}", infohash=H3)
        self.w.tick()
        self.assertEqual(self.links(AGAIN), [H3])
        return t

    def move_over(self):
        self.put(f"{AGAIN}/{HD_FILE}")
        os.remove(self.paths.to_host(f"{FILM}/{HD_FILE}"))
        self.send(queue.moved(AGAIN, f"{FILM}/{HD_FILE}", f"{AGAIN}/{HD_FILE}", False))

    def test_a_copy_that_moves_in_does_not_bring_it_back(self):
        t = self.two_folders(H2)
        self.send(queue.link(AGAIN, "", found(H2)))
        self.send(queue.remove_link(AGAIN, H2, AT))
        self.send(queue.choose(t, "", H2, AT), queue.choose(t, "", H2, AT, file=HD_FILE))
        self.move_over()
        self.assertEqual((sorted(self.links(AGAIN)), self.gone(AGAIN)), (sorted([H1, H3]), {H2: AT}))
        doc = self.doc(AGAIN)
        self.assertEqual([v.chosen for v in doc.versions], ["", ""], "it is chosen for nothing there")

    def test_the_mark_a_copy_brings_takes_the_link_off_where_it_lands(self):
        for dead in (False, True):
            with self.subTest(dead_there=dead):
                self.setUp()
                t = self.two_folders(H2)
                self.send(queue.remove_link(t, H2, AT))
                self.send(queue.link(AGAIN, "", found(H2)))
                self.send(queue.choose(AGAIN, "", H2, AT, file=UHD_FILE))
                if dead:
                    self.send(queue.abandon(AGAIN, H2, "dead-a-month", LATER, "2027-06-20T00:00:00+00:00"))
                self.move_over()
                doc = self.doc(AGAIN)
                self.assertEqual((sorted(self.links(AGAIN)), self.gone(AGAIN)), (sorted([H1, H3]), {H2: AT}))
                self.assertEqual([ln.reason for ln in doc.history], ["removed"])
                self.assertEqual([v.chosen for v in doc.versions], ["", ""])

    def test_it_outlives_a_lost_nfo(self):
        t = self.film(H2)
        self.send(queue.remove_link(t, H2, AT))
        os.remove(self.nfo(t))
        self.send(queue.again(t, f"{FILM}/{HD_FILE}", 10, 2))
        self.assertEqual((self.links(), self.gone()), ([H1], {H2: AT}))


class Chosen(Marks):
    def chosen(self, t=FILM, name="movie.nfo"):
        doc = self.doc(t, name)
        return {ln.infohash: ln.chosen for ln in doc.links + doc.history if ln.chosen}

    def test_a_film_has_one_chosen_link(self):
        t = self.film(H2, H3)
        self.send(queue.choose(t, "", H2, AT))
        self.assertEqual(self.chosen(), {H2: "movie"})
        self.send(queue.choose(t, "", H3, LATER))
        self.assertEqual(self.chosen(), {H3: "movie"})
        self.assertEqual(units.chosen_for(self.doc(), "", HD_FILE).infohash, H3)
        self.send(queue.choose(t, "", "", LATER))
        self.assertEqual((self.chosen(), units.chosen_for(self.doc(), "", HD_FILE)), ({}, None))

    def test_one_copy_of_a_film_has_its_own_and_keeps_it_when_it_is_renamed_or_described_again(self):
        t = self.film(H2, H3)
        self.lib.answers[UHD_FILE] = UHD
        self.arrive(f"{FILM}/{UHD_FILE}")
        self.w.tick()
        self.send(queue.choose(t, "", H2, AT), queue.choose(t, "", H3, AT, file=UHD_FILE))
        new = UHD_FILE.replace("-GRP", "-NEW")
        os.rename(self.paths.to_host(f"{FILM}/{UHD_FILE}"), self.paths.to_host(f"{FILM}/{new}"))
        self.lib.answers[new] = UHD
        self.send(queue.moved(t, f"{FILM}/{UHD_FILE}", f"{FILM}/{new}", False))
        self.send(queue.again(t, f"{FILM}/{new}", 10, 3))
        doc = self.doc()
        self.assertEqual({v.file: v.chosen for v in doc.versions}, {HD_FILE: "", new: H3})
        self.assertEqual((units.chosen_for(doc, "", new).infohash, units.chosen_for(doc, "", HD_FILE).infohash), (H3, H2))
        self.send(queue.choose(t, "", "", LATER, file=new))
        self.assertEqual(units.chosen_for(self.doc(), "", new).infohash, H2, "the film's own again")

    def test_it_goes_with_a_film_that_moves_to_another_folder(self):
        t = self.film()
        self.send(queue.choose(t, "", H2, AT, link=found(H2, "Quiet.Bay.2015.480p.DVDRip.x264-OTHER", how="by-hand")))
        self.assertEqual(self.doc().versions[0].covered_by, "L1", "it is no match for the copy")
        new = f"{MOVIES}/Quiet Bay Again (2015)"
        self.put(f"{new}/{HD_FILE}")
        os.remove(self.paths.to_host(f"{FILM}/{HD_FILE}"))
        self.send(queue.moved(new, f"{FILM}/{HD_FILE}", f"{new}/{HD_FILE}", False))
        self.assertEqual((self.links(new), self.chosen(new)), ([H1, H2], {H2: "movie"}))

    def test_a_copy_without_a_choice_takes_no_link_along_as_its_own(self):
        """The record of what another copy was made from may have no hash, and no choice is no hash either."""
        self.lib.answers[UHD_FILE] = streams()
        self.arrive(f"{FILM}/{UHD_FILE}")
        t = self.film()
        doc = self.doc()
        name = "Quiet.Bay.2015.480p.DVDRip.x264-OTHER"
        doc.links.append(Link(id="L9", kind="movie", name=name, status="unchecked", found=Found(how="known-record"),
                              quality=Quality.from_release(parse_release(name))))
        with open(self.paths.to_host(f"{t}/movie.nfo"), "wb") as f:
            f.write(render(doc))
        new = f"{MOVIES}/Quiet Bay Again (2015)"
        self.put(f"{new}/{HD_FILE}")
        os.remove(self.paths.to_host(f"{FILM}/{HD_FILE}"))
        self.send(queue.moved(new, f"{FILM}/{HD_FILE}", f"{new}/{HD_FILE}", False))
        self.assertEqual((self.links(), self.links(new)), ([""], [H1]))

    def test_a_pasted_link_comes_with_the_choice_and_an_old_one_comes_back(self):
        t = self.film(H2)
        self.send(queue.abandon(t, H2, "displaced", AT, ""))
        self.send(queue.choose(t, "", H3, AT, link=found(H3, how="by-hand")))
        self.assertEqual((self.links(), self.chosen()), ([H1, H3], {H3: "movie"}))
        self.assertEqual(self.doc().links[1].found.how, "by-hand")
        self.send(queue.choose(t, "", H2, LATER))
        back = next(ln for ln in self.doc().links if ln.infohash == H2)
        self.assertEqual((back.chosen, back.status, back.reason, back.since), ("movie", "unchecked", "", ""))
        self.send(queue.choose(t, "", "9" * 40, LATER))
        self.assertEqual(self.chosen(), {H2: "movie"}, "one nobody knows, sent without its link, changes nothing")

    def test_a_removed_link_is_not_chosen_and_taking_a_link_off_ends_its_choice(self):
        t = self.film(H2, H3)
        self.send(queue.choose(t, "", H2, AT), queue.choose(t, "", H2, AT, file=HD_FILE))
        self.send(queue.remove_link(t, H2, LATER))
        self.assertEqual((self.chosen(), self.doc().versions[0].chosen), ({}, ""))
        self.send(queue.choose(t, "", H2, LATER, link=found(H2)))
        self.assertEqual((self.chosen(), self.gone()), ({}, {H2: LATER}), "only put back takes the mark off")
        self.send(queue.put_back(t, H2, LATER))
        self.assertEqual((self.chosen(), self.gone()), ({}, {}), "nor is it chosen again")

    def test_the_mark_stays_on_a_link_that_dies_and_counts_when_it_comes_back(self):
        t = self.film(H2)
        until = dt.datetime.fromtimestamp(self.now + 90 * 86400, dt.timezone.utc).isoformat()
        self.send(queue.choose(t, "", H2, AT), queue.abandon(t, H2, "dead-a-month", AT, until))
        self.assertEqual((self.chosen(), units.chosen_for(self.doc(), "", HD_FILE)), ({H2: "movie"}, None))
        self.send(queue.check(t, H2, Check("2027-02-20T00:00:00+00:00", 5, 0, 0, 3, "scrape", 1), "alive", 0.6))
        self.assertEqual(units.chosen_for(self.doc(), "", HD_FILE).infohash, H2)

    def test_nothing_magnet_does_by_itself_drops_a_chosen_link(self):
        t = self.film(H2)
        self.send(queue.choose(t, "", H2, AT))
        self.send(queue.abandon(t, H2, "displaced", LATER, ""), queue.abandon(t, H2, "wrong", AT, ""))
        self.assertEqual((self.links(), self.chosen()), ([H1, H2], {H2: "movie"}))

    def test_nor_one_chosen_for_a_single_copy_until_that_choice_ends(self):
        t = self.film(H2)
        self.send(queue.choose(t, "", H2, AT, file=HD_FILE))
        self.send(queue.abandon(t, H2, "wrong", LATER, ""))
        self.assertEqual((self.links(), self.doc().versions[0].chosen), ([H1, H2], H2))
        self.send(queue.choose(t, "", "", LATER, file=HD_FILE), queue.abandon(t, H2, "wrong", "2026-12-23T10:00:00-07:00", ""))
        self.assertEqual(self.links(), [H1])

    def test_a_shows_season_and_episode_have_their_own(self):
        t = f"{TV}/Example Show (2015)"
        for n in (1, 2):
            self.lib.answers[EP.format(n)] = streams(plex_title="Example Show")
            self.arrive(f"{t}/Season 01/{EP.format(n)}")
        self.w.tick()
        pack = lambda h, covers, kind: queue.link(t, covers, found(h, f"Example.Show.{covers}.1080p.WEB-DL.x264-A", kind, covers))
        self.send(pack(H1, "S01-S02", "multi-season"), pack(H2, "S01", "season-pack"), pack(H3, "S01E02", "episode"))
        self.send(queue.choose(t, "all", H1, AT), queue.choose(t, "S01", H2, AT), queue.choose(t, "S01E02", H3, AT),
                  queue.choose(t, "S02", H1, AT))
        self.assertEqual(self.chosen(t, "tvshow.nfo"), {H1: "all, S02", H2: "S01", H3: "S01E02"})
        doc = self.doc(t, "tvshow.nfo")
        got = {u: units.chosen_for(doc, u).infohash for u in ("S01E01", "S01E02", "S01", "S02", "all")}
        self.assertEqual(got, {"S01E01": H2, "S01E02": H3, "S01": H2, "S02": H1, "all": H1})
        self.assertEqual([units.chosen_for(doc, u) for u in ("S03", "S03E01")], [None, None], "it holds no season 3")
        self.send(queue.choose(t, "S01", "", LATER))
        self.assertEqual(self.chosen(t, "tvshow.nfo"), {H1: "all, S02", H3: "S01E02"})

    def test_a_choice_for_a_folder_with_no_nfo_yet_waits(self):
        self.send(queue.choose(FILM, "", H2, AT, link=found(H2)), queue.remove_link(FILM, H2, AT))
        self.assertFalse(os.path.exists(self.nfo(FILM)))
        self.assertEqual({r["state"] for r in self.rows().values()}, {"waiting"})


class Shows(W.ShowFixture):
    """The choice against what Magnet does by itself: the search, the checker's first links, the number."""

    def test_a_search_puts_no_other_in_its_place(self):
        five = [W.link(f"L{i}", i, "S01", "season-pack", group=f"G{i}", status="no-seeders" if i == 3 else "alive",
                       seeders=0 if i == 3 else 50, chosen="S01" if i == 3 else "") for i in range(1, MAX_LINKS + 1)]
        self.assertEqual(self.found("S01", "season", W.res(12, W.name("S01", "ZZZ")), doc=W.three(links=five)), {})
        five[2].chosen = ""
        self.assertEqual(set(self.found("S01", "season", W.res(12, W.name("S01", "ZZZ")), doc=W.three(links=five))), {12})
        whole = [W.link(f"L{i}", i, "S01-S03", "multi-season", group=f"G{i}", status="no-seeders" if i == 3 else "alive",
                        seeders=0 if i == 3 else 50, chosen="all" if i == 3 else "") for i in range(1, MAX_LINKS + 1)]
        self.assertEqual(self.found("all", "show", W.res(12, W.name("S01-S03", "ZZZ")), doc=W.three(links=whole)), {})

    def test_new_rules_do_not_take_it_off(self):
        poor = dict(name=W.name("S01", quality="480p.DVDRip.x264.AC3"), rules=1)
        for chosen, says in (("", ["abandon"]), ("S01", ["rejudge"])):
            self.found("S01", "season", doc=W.three(links=[W.link("L1", 1, "S01", "season-pack", chosen=chosen, **poor)]))
            self.assertEqual([r[1] for r in self.ctx.rows if r[1] in ("abandon", "rejudge")], says, chosen)

    def test_it_is_the_first_link_of_its_unit_while_it_lives(self):
        mine = W.link("L2", 2, "S01", "season-pack", seeders=2, chosen="S01", name=W.name("S01", quality="720p.WEB-DL.x264.AAC"))
        doc = W.three(links=[W.link("L1", 1, "S01", "season-pack", seeders=90), mine])
        self.assertEqual(check.primary_links(doc)[0].id, "L2")
        mine.status = "no-seeders"
        self.assertEqual(check.primary_links(doc)[0].id, "L1")

    def rate(self, links, read=(), **how):
        store = SimpleNamespace(get=lambda k, d=None: {"files": [["x/a.mkv", 5]]} if any(hx(n) in k for n in read) else d)
        doc = W.show([W.ep(1, 1), W.ep(1, 2)], links=links)
        derive(doc)
        scoring.rate(doc, store, **how)
        return doc.summary.redownload, doc.summary.uncovered, doc.seasons[0].episodes[0].covered_by

    def test_the_number_counts_it_whatever_its_quality_and_no_delete_rests_on_it(self):
        low = W.name("S01", quality="480p.DVDRip.x264.AC3")
        poor = dict(name=low, odds=0.9, quality=Quality.from_release(parse_release(low)))
        self.assertEqual(self.rate([W.link("L1", 1, "S01", "season-pack", **poor)], read=[1]), (0, "S01E01, S01E02", ""))
        for chosen in ("S01", "all"):
            self.assertEqual(self.rate([W.link("L1", 1, "S01", "season-pack", chosen=chosen, **poor)], read=[1]), (90, "S01E01, S01E02", ""))
        self.assertEqual(self.rate([W.link("L1", 1, "S01", "season-pack", chosen="S01", **poor)])[0], 45, "its files are not read yet")
        self.assertEqual(self.rate([W.link("L1", 1, "S01", "season-pack", chosen="S01E01", **poor)], read=[1])[0], 0, "for one episode only")

    def test_the_number_can_be_asked_for_without_the_choices(self):
        """What a delete asks: a poor link the owner chose adds nothing to a weak one that matches."""
        low = W.name("S01", quality="480p.DVDRip.x264.AC3")
        def links(chosen):
            return [W.link("L1", 1, "S01", "season-pack", odds=0.2),
                    W.link("L2", 2, "S01", "season-pack", group="OTHER", chosen=chosen, name=low, odds=0.95,
                           quality=Quality.from_release(parse_release(low)))]
        plain = self.rate(links(""), read=[1, 2])[0]
        self.assertGreater(self.rate(links("S01"), read=[1, 2])[0], 90)
        self.assertLess(plain, 30)
        self.assertEqual(self.rate(links("S01"), read=[1, 2], choices=False)[0], plain)

    def test_the_number_of_a_film_counts_the_link_chosen_for_that_copy(self):
        store = SimpleNamespace(get=lambda k, d=None: d)
        low = "Quiet.Bay.2015.480p.DVDRip.x264-A"
        poor = Link(id="L1", kind="movie", infohash=H1, name=low, status="alive", odds=0.8, size=9, found=Found(how="by-hand"),
                    quality=Quality.from_release(parse_release(low)))
        for chosen, says in (("", [0, 0]), (H1, [40, 0])):
            doc = MovieDoc(title="Quiet Bay", year=2015, links=[poor], versions=[
                Version(file=f, size=9, chosen=c, quality=Quality.from_release(parse_release(f))) for f, c in ((HD_FILE, chosen), (UHD_FILE, ""))])
            derive(doc)
            scoring.rate(doc, store)
            self.assertEqual([v.redownload for v in doc.versions], says)
            scoring.rate(doc, store, choices=False)
            self.assertEqual([v.redownload for v in doc.versions], [0, 0])

    def test_the_import_of_old_downloads_leaves_a_removed_one_out(self):
        off = W.link("L1", 7, "S01", "season-pack", removed=AT, status="abandoned")
        row = {"infohash": hx(7), "name": W.name("S01"), "nas_path": "", "trackers": [], "magnet": "", "first_seen": AT, "sources": []}
        for history, why in (([], ""), ([off], "dropped before")):
            self.ctx.docs[W.SHOW] = doc = W.three()
            self.ctx.store.put(search.TITLE_LOOKUP_KEY, {"exampleshow": {"n": 1, "ids": ["1"]}})
            doc.history = history
            links, said = search.known_links(self.ctx, row, search.known_index(self.ctx.docs.items()))
            self.assertEqual((bool(links), said), (not history, why))


class File(unittest.TestCase):
    def test_a_file_without_marks_has_no_trace_of_them_and_one_with_them_reads_back(self):
        plain = MovieDoc(title="Quiet Bay", year=2015, versions=[Version(file="a.mkv")], links=[Link(id="L1", infohash=H1)],
                         history=[Link(id="L2", infohash=H2, status="abandoned", reason="wrong")])
        text = render(plain)
        self.assertNotIn(b"chosen", text)
        self.assertNotIn(b"removed", text)

    def test_usable_is_alive_or_unchecked_and_not_removed(self):
        for status, removed, says in (("alive", "", True), ("unchecked", "", True), ("no-seeders", "", False),
                                      ("abandoned", "", False), ("alive", AT, False)):
            self.assertIs(units.usable(Link(status=status, removed=removed)), says, (status, removed))

    def test_chosen_for_a_doc_without_choices_is_nothing(self):
        self.assertIsNone(units.chosen_for(ShowDoc(links=[Link(infohash=H1, status="alive", covers="S01")]), "S01"))


if __name__ == "__main__":
    unittest.main()
