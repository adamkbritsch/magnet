"""The organizer's plan: which film gets which folder, and which is left where it is (made-up titles only)."""
import json
import os
import time
import unittest
from dataclasses import replace
from unittest import mock

from automatic.nfo.constants import HOLD_REASONS
from automatic.nfo.organize_plan import Move, Plan, find_libraries, folder_name, sidecars
from automatic.nfo.plexinfo import PlexFilm
from automatic.sorter import FILM_FOLDER
from organize_base import AUTO, BAY, FERRY, HOOK, MASTER, ONE_TRACK, ROOT, SIGNAL, TWO_TRACKS, OrganizeBase, free


class PlanCase(OrganizeBase):
    def scan(self, root=ROOT):
        self.plan = self.planner.scan(root)
        return self.plan

    def only(self, root=ROOT):
        entries = self.scan(root).entries
        self.assertEqual(len(entries), 1, [e.files for e in entries])
        return entries[0]

    def assertHeld(self, reason, says, entry=None):
        entry = entry or self.only()
        self.assertEqual((entry.action, entry.reason), ("hold", reason), entry.detail)
        self.assertIn(says, entry.detail)


class Folders(PlanCase):
    def test_loose_film_in_the_root_gets_its_own_folder_where_it_is(self):
        self.put("Quiet.Bay.2015.1080p.BluRay-GRP.mkv")
        self.plex.film(7, "Quiet Bay", 2015, "Movies/Quiet.Bay.2015.1080p.BluRay-GRP.mkv")
        e = self.only()
        self.assertEqual((e.action, e.kind, e.folder, e.named_from, e.join, e.master, e.rating_keys),
                         ("move", "loose", f"{ROOT}/{BAY}", "plex", False, False, ("7",)))
        self.assertEqual([(m.src, m.dst, m.role) for m in e.files],
                         [(f"{ROOT}/Quiet.Bay.2015.1080p.BluRay-GRP.mkv",
                           f"{ROOT}/{BAY}/Quiet.Bay.2015.1080p.BluRay-GRP.mkv", "video")])

    def test_versions_sidecars_and_stack_parts_share_one_folder(self):
        for n in ("[1080p].mkv", "[2160p].mkv", "[1080p].en.srt", "- cd1.mkv", "- cd2.mkv", "[1080p]-poster.jpg"):
            self.put(f"{BAY} {n}")
        e = self.only()
        self.assertEqual({os.path.dirname(m.dst) for m in e.files}, {f"{ROOT}/{BAY}"})
        self.assertEqual([m.role for m in e.files], ["video"] * 4 + ["sidecar"] * 2, "the videos go first")

    def test_extras_named_after_the_film_move_with_it(self):
        self.put(f"{BAY}.mkv")
        self.put(f"{BAY}-trailer.mkv")
        self.assertEqual([(m.dst, m.role) for m in self.only().files],
                         [(f"{ROOT}/{BAY}/{BAY}.mkv", "video"), (f"{ROOT}/{BAY}/{BAY}-trailer.mkv", "sidecar")])

    def test_sidecar_goes_to_the_longest_matching_stem(self):
        got = sidecars(["Sky-Hook.mkv", "Sky-Hook.Returns.mkv"],
                       ["Sky-Hook.srt", "Sky-Hook.Returns.en.srt", "sky-hook.JPG", "Skyline.srt", "poster.jpg"])
        self.assertEqual(got, {"Sky-Hook.mkv": ["Sky-Hook.srt", "sky-hook.JPG"],
                               "Sky-Hook.Returns.mkv": ["Sky-Hook.Returns.en.srt"]})

    def test_revised_copy_is_a_video_and_partials_are_never_sidecars(self):
        self.put(f"{BAY}.mkv")
        self.put(f"{BAY}.revised.mkv")
        for n in (f"{BAY}.mkv.part", f"{BAY}.mkv.tmp", f"._{BAY}.mkv", f"{BAY}.nfo.magnet-tmp", f"{BAY}.x.ug-tmp",
                  f".plexify-{BAY}"):
            self.put(n)
        e = self.only()
        self.assertEqual([os.path.basename(m.src) for m in e.files if m.role == "video"],
                         [f"{BAY}.mkv", f"{BAY}.revised.mkv"])
        self.assertEqual(len(e.files), 2)

    def test_loose_film_in_a_collection_folder_gets_its_folder_inside_it(self):
        self.put(f"Movies/Bay Set/{BAY}/{BAY}.mkv")
        self.put(f"Movies/Bay Set/{HOOK}.mkv")
        e = self.only()
        self.assertEqual((e.kind, e.folder), ("loose", f"{ROOT}/Bay Set/{HOOK}"))

    def test_folder_of_several_films_becomes_a_collection_folder(self):
        for n in (BAY, HOOK, FERRY):
            self.put(f"Movies/Box Set/{n}.mkv")
        self.assertEqual([(e.kind, e.folder) for e in self.scan().entries],
                         [("several", f"{ROOT}/Box Set/{n}") for n in (FERRY, BAY, HOOK)])

    def test_film_and_collection_folders_are_left_as_they_are(self):
        self.put(f"Movies/{BAY}/{BAY}.mkv")
        self.put(f"Movies/Bay Set/{HOOK}/{HOOK}.mkv")
        plan = self.scan()
        self.assertEqual((plan.entries, plan.left), ((), {"film_folders": 2, "collection_folders": 1, "listed": []}))

    def test_folder_names_use_the_sorters_film_folder(self):
        film = PlexFilm("1", "plex://movie/a", "Sky-Hook: Part II/III?", 2011, "", True)
        name = folder_name(film, "whatever.mkv")
        self.assertEqual(name, ("Sky-Hook - Part II III (2011)", "Sky-Hook: Part II/III?", 2011, "plex"))
        self.assertTrue(FILM_FOLDER.match(name[0]))

    def test_a_title_that_begins_with_dots_gives_no_hidden_folder(self):
        named = lambda title: folder_name(PlexFilm("7", "plex://movie/a", title, 2015, "", True), "x.mkv")[0]
        self.assertEqual((named("...And Quiet Bay"), named("...")), ("And Quiet Bay (2015)", None))

    def test_named_from_the_file_when_plex_does_not_know_it(self):
        want = (BAY, "Quiet Bay", 2015, "name")
        self.assertEqual(folder_name(None, "Quiet Bay (2015) {edition-Extended} [2160p].mkv"), want)
        unmatched = PlexFilm("1", "local://77", "quiet bay web", 1901, "", False)
        self.assertEqual(folder_name(unmatched, f"{BAY}.mkv"), want)

    def test_a_folder_of_that_name_in_another_case_is_that_folder(self):
        self.put(f"Movies/quiet bay (2015)/{BAY} [720p].mkv")
        self.put(f"{BAY} [1080p].mkv")
        e = self.only()
        self.assertEqual((e.action, e.join, e.folder), ("move", True, f"{ROOT}/quiet bay (2015)"))

    def test_a_loose_film_in_movies_automated_gets_its_folder_there(self):
        self.put(f"movies-automated/{BAY}.mkv")
        e = self.only(AUTO)
        self.assertEqual((e.action, e.folder), ("move", f"{AUTO}/{BAY}"))

    def test_extras_folder_in_a_folder_of_several_films_is_left_and_listed(self):
        for n in (BAY, HOOK):
            self.put(f"Movies/Box Set/{n}.mkv")
        self.put("Movies/Box Set/Featurettes/x.mkv")
        plan = self.scan()
        self.assertEqual([x["path"] for x in plan.left["listed"]], [f"{ROOT}/Box Set/Featurettes"])
        self.assertNotIn("Featurettes", json.dumps(plan.to_json()["entries"]))

    def test_libraries_are_top_level_movies_folders_and_plex_movie_locations(self):
        there = {"/queue/Media/Movies", "/queue/Disk2/Movies", "/queue/Disk3/Films", "/queue/Disk2/movies-automated"}
        got = find_libraries(["/queue/Media", "/queue/Disk2", "/queue/Disk3"],
                             ["/queue/Disk2/Movies", "/queue/Disk3/Films", "/queue/Disk2/movies-automated",
                              "/queue/Disk2/Movies/Bay Set", "/queue/Disk2/TV-Shows/Films", "/queue/Disk3/Gone"],
                             ["/queue/Disk2/TV-Shows"], exists=lambda p: p in there or "Set" in p or "TV" in p)
        self.assertEqual(got, sorted(there))

    def test_plan_round_trips_through_json(self):
        self.put(f"{BAY}.mkv")
        self.put("VID_0001.mkv")
        plan = self.scan()
        doc = json.loads(json.dumps(plan.to_json()))
        self.assertEqual(Plan.from_json(doc), plan)
        self.assertEqual(doc["counts"], {"films_to_move": 1, "files_to_move": 1, "held": 1})
        self.assertEqual(doc["visionary"]["answered"], True)

    def test_a_name_that_is_no_text_is_listed_and_stops_nothing(self):
        self.put(f"{BAY}.mkv")
        self.put(f"{HOOK}.mkv")
        bad, real = b"Caf\xe9 (2015).mkv".decode("utf-8", "surrogateescape"), self.planner._film

        def film(kind, here, videos):
            if videos == [f"{HOOK}.mkv"]:
                with mock.patch.object(self.planner, "_files", lambda *a: ()):
                    e = real(kind, here, [bad])
                return replace(e, files=(Move(f"{ROOT}/{bad}", f"{ROOT}/x/{bad}", "video", 1, 1.0),))
            return real(kind, here, videos)
        self.planner._film = film
        plan = self.scan()
        self.assertEqual([e.title for e in plan.entries], ["Quiet Bay"])
        self.assertEqual([(x["path"].isprintable(), "name" in x["why"]) for x in plan.left["listed"]], [(True, True)])
        json.dumps(plan.to_json(), ensure_ascii=False).encode()

    def test_an_entrys_id_is_the_same_in_the_next_scan(self):
        self.put(f"{BAY}.mkv")
        first = self.only().id
        self.put(f"{HOOK}.mkv")
        self.assertIn(first, [e.id for e in self.scan().entries])


class Size(PlanCase):
    def test_a_thousand_loose_films_are_planned_quickly(self):
        for i in range(1000):
            self.put(f"Film {i} (2001).mkv")
            self.put(f"Film {i} (2001).en.srt")
        begin = time.monotonic()
        self.assertEqual(self.scan().to_json()["counts"], {"films_to_move": 1000, "files_to_move": 2000, "held": 0})
        self.assertLess(time.monotonic() - begin, 30)


class Holds(PlanCase):
    def test_hold_reasons_constant(self):
        self.assertEqual(HOLD_REASONS, (
            "visionary-master", "visionary-busy", "recent", "two-track-idx", "unidentified", "year-mismatch",
            "name-shared", "folder-taken", "target-exists", "other-volume", "same-name-parent", "changed", "gone",
            "mkdir-failed", "interrupted"))

    def test_unidentified_is_held(self):
        self.put("VID_0001.mkv")
        self.assertHeld("unidentified", "which film")

    def test_an_episode_is_no_film(self):
        self.put("Example.Show.2016.S01E01.1080p.WEB-GRP.mkv")
        self.assertHeld("unidentified", "which film")

    def test_year_mismatch_is_held(self):
        self.put("Quiet Bay (2014).mkv")
        self.plex.film(7, "Quiet Bay", 2015, "Movies/Quiet Bay (2014).mkv")
        self.assertHeld("year-mismatch", "2014")

    def test_same_name_different_plex_films_are_held_name_shared(self):
        self.loose(7, BAY, f"{BAY} [1080p].mkv")
        self.loose(8, BAY, f"{BAY} [720p].mkv")
        plan = self.scan()
        self.assertEqual([(e.action, e.reason) for e in plan.entries], [("hold", "name-shared")] * 2)

    def test_existing_folder_is_joined_only_when_it_holds_the_same_film(self):
        self.put(f"Movies/{BAY}/{BAY} [720p].mkv")
        self.loose(7, BAY, f"{BAY} [1080p].mkv")
        self.assertEqual((self.only().action, self.only().join), ("move", True))
        self.plex.film(8, "Quiet Bay", 2015, f"Movies/{BAY}/{BAY} [720p].mkv")
        self.assertHeld("folder-taken", BAY)

    def test_a_folder_without_a_video_is_joined(self):
        self.put(f"Movies/{BAY}/poster.jpg")
        self.put(f"{BAY}.mkv")
        self.assertEqual((self.only().action, self.only().join), ("move", True))

    def test_a_file_in_the_folders_place_is_no_folder(self):
        self.put(BAY)
        self.put(f"{BAY}.mkv")
        self.assertHeld("folder-taken", BAY)

    def test_a_file_already_at_the_destination_is_held(self):
        self.put(f"Movies/{BAY}/{BAY}.mkv")
        self.put(f"{BAY}.mkv")
        self.assertHeld("target-exists", f"{BAY}.mkv")

    def test_other_device_is_held(self):
        self.put(f"{BAY}.mkv")
        self.planner = self.make_planner(dev=lambda p: 2 if p.endswith(".mkv") else 1)
        self.assertHeld("other-volume", "drive")

    def test_never_makes_a_folder_inside_one_of_the_same_name(self):
        self.put(f"Movies/{BAY}/{BAY}.mkv")
        self.put(f"Movies/{BAY}/Quiet.Bay.2015.2160p-GRP/Quiet.Bay.2015.2160p-GRP.mkv")
        self.assertHeld("same-name-parent", BAY)

    def test_a_film_in_a_folder_named_after_its_release_has_its_folder(self):
        d = "Quiet.Bay.2015.1080p.BluRay-GRP"
        self.put(f"Movies/{d}/{d}.mkv")
        self.put(f"Movies/{d}/poster.jpg")
        self.put(f"Movies/{d}/Special Features/Making Of.mkv")
        self.plex.film(7, "Quiet Bay", 2015, f"Movies/{d}/{d}.mkv")
        self.assertHeld("same-name-parent", d)

    def test_a_folder_of_films_named_after_the_first_of_them_is_organized(self):
        self.put(f"Movies/Quiet Bay/{BAY}.mkv")
        self.put(f"Movies/Quiet Bay/{HOOK}/{HOOK}.mkv")
        self.assertEqual((self.only().action, self.only().folder), ("move", f"{ROOT}/Quiet Bay/{BAY}"))

    def test_a_film_visionary_has_in_work_is_held_whole(self):
        self.put(f"{BAY} [1080p].mkv")
        self.put(f"{BAY} [2160p].mkv")
        self.page = free(movies={"selected": {"items": [{"name": f"{BAY} [2160p].mkv"}]}})
        self.visionary.refresh()
        self.assertHeld("visionary-busy", "in work")

    def test_a_folder_visionary_keeps_records_under_is_not_made(self):
        self.put(f"{BAY}.mkv")
        self.page = free(keyed_folders=[f"{ROOT}/{BAY}"])
        self.visionary.refresh()
        self.visionary.follows = False
        self.assertHeld("visionary-busy", "records")

    def test_a_file_just_written_is_held(self):
        self.put(f"{BAY}.mkv", at=self.now - 14 * 60)
        self.assertHeld("recent", "15 minutes")
        self.put(f"{BAY}.mkv", at=self.now - 16 * 60)
        self.assertEqual(self.only().action, "move")

    def test_a_finished_master_is_offered_marked_as_a_master(self):
        self.put(MASTER)
        self.put(f"{BAY} [1080p].mkv")
        e = self.only()
        self.assertEqual((e.action, e.master, len(e.files)), ("move", True, 2))

    def test_a_master_in_an_automated_folder_is_held(self):
        self.put(f"movies-automated/{MASTER}")
        self.assertHeld("visionary-master", "automated", self.only(AUTO))

    def test_a_folder_with_a_two_track_idx_is_held(self):
        self.put(f"{BAY}.mkv")
        self.put(f"{BAY}.idx", ONE_TRACK)
        self.put(f"{BAY}.sub")
        self.assertEqual(self.only().action, "move")
        self.put(f"{HOOK}.idx", TWO_TRACKS)
        self.assertHeld("two-track-idx", f"{HOOK}.idx")
        self.put(f"{HOOK}.idx", TWO_TRACKS.replace(b"id: fr", b"id: --") + b"\n")
        self.assertHeld("two-track-idx", f"{HOOK}.idx")

    def test_an_idx_that_cannot_be_read_holds_its_folder_and_stops_nothing(self):
        self.put(f"{BAY}.mkv")
        os.chmod(self.put(f"{BAY}.idx", ONE_TRACK), 0)
        self.assertHeld("two-track-idx", "could not be read")

    def test_a_film_does_not_join_a_folder_with_a_two_track_idx(self):
        self.put(f"Movies/{BAY}/{BAY} [720p].mkv")
        self.put(f"Movies/{BAY}/{BAY} [720p].idx", TWO_TRACKS)
        self.put(f"{BAY} [1080p].mkv")
        self.assertHeld("two-track-idx", ".idx")


class Again(PlanCase):
    """The same look at one film, just before its batch."""

    def test_recheck_finds_gone_changed_and_taken(self):
        self.put(f"{BAY}.mkv")
        e = self.only()
        self.assertEqual(self.planner.recheck(e), e)
        self.put(f"{BAY}.mkv", b"longer than before")
        self.assertHeld("changed", BAY, self.planner.recheck(e))
        os.rename(self.put(f"{BAY}.mkv"), os.path.join(self.disk, "Movies", "elsewhere.mkv"))
        self.assertHeld("gone", BAY, self.planner.recheck(e))
        self.put(f"{BAY}.mkv")
        self.put(f"Movies/{BAY}/{HOOK}.mkv")
        self.assertHeld("folder-taken", BAY, self.planner.recheck(e))

    def test_a_folder_made_since_for_the_same_film_is_joined(self):
        self.put(f"{BAY}.mkv")
        e = self.only()
        self.put(f"Movies/{BAY}/{BAY} [720p].mkv")
        again = self.planner.recheck(e)
        self.assertEqual((again.action, again.join, again.id), ("move", True, e.id))

    def test_a_subtitle_that_came_since_goes_too(self):
        self.put(f"{BAY}.mkv")
        e = self.only()
        self.put(f"{BAY}.en.srt")
        self.assertEqual([os.path.basename(m.src) for m in self.planner.recheck(e).files], [f"{BAY}.mkv", f"{BAY}.en.srt"])

    def test_recheck_asks_visionary_again(self):
        self.put(f"{BAY}.mkv")
        e = self.only()
        self.page = free(movies={"selected": {"items": [{"name": f"{BAY}.mkv"}]}})
        self.visionary.refresh()
        self.assertHeld("visionary-busy", "in work", self.planner.recheck(e))


if __name__ == "__main__":
    unittest.main()
