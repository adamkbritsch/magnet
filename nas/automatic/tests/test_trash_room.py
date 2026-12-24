"""The Trash gives way to what is new: the oldest in it that came from automated folders are deleted early, as many as it takes. With the real remover, on made-up folders."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import test_trash as real                   # as a module: its tests aren't run again here
from automatic.nfo.paths import Roots
from automatic.trash import DAYS, FRESH_S, SPARE, import_room
from test_remover import DAY

AUTO, FILMS, MINE = real.AUTO, "/queue/Disk3/movies-automated", real.TV
OLD, MID, NEW = (f"{AUTO}/{name}" for name in ("Old Harbour (2011)", "Quiet Bay (2015)", "Example Show (2016)"))
COMING = "Quiet Orbit (2020)"


class Room(real.Base):
    """Three titles of 100 bytes wait in one volume's trash folder, a day apart, and 50 bytes are free there."""

    def setUp(self):
        self.size, self.floor, self.links = {}, 20, {}
        super().setUp()
        for folder in (real.SHOW, real.FILM):
            self.gone(folder)
        self.roots = Roots([real.FILMS, FILMS], [MINE, AUTO])
        for folder in (OLD, MID, NEW):
            self.put(f"{folder}/Season 01/a.mkv", "x" * 100)
        self.size["/queue/Disk2"] = 350
        for folder in (OLD, MID, NEW):
            self.in_the_trash(folder)
            self.runs(DAY)

    def gone(self, folder):
        real.shutil.rmtree(self.disk(folder))

    def start(self):
        super().start()
        self.trash.floor, self.trash.free = self.floor, self.free

    def free(self, disk):
        """What is left of the volume that this folder is on."""
        volume = "/".join(disk[len(self.tmp):].split("/")[:3])
        used = sum(os.path.getsize(os.path.join(at, f)) for at, _, files in os.walk(self.disk(volume)) for f in files)
        return self.size.get(volume, 10 ** 6) - used

    def ask_room(self, size, folders=(AUTO,), title=COMING):
        return self.trash.make_room(list(folders), size, title)

    def states(self):
        return {i["from"]: i["state"] for i in self.trash.items()}

    def told(self):
        return [e["message"] for e in self.store.events(20) if "deleted" in e["message"]]


class ForWhatIsNew(Room):
    def test_it_frees_just_enough_the_oldest_first(self):
        until = {i["from"]: i["until"] for i in self.trash.items()}
        self.assertTrue(self.ask_room(180))             # with the floor 200, and 50 are free
        self.trash.tick()
        self.assertEqual((self.states(), self.free(self.disk(AUTO))), ({NEW: "in"}, 250))
        self.assertEqual(self.trash.items()[0]["until"], until[NEW])
        self.assertFalse(self.ask_room(180), "it fits now")
        self.trash.tick()
        self.assertEqual(self.states(), {NEW: "in"})

    def test_with_nothing_new_the_thirty_days_stay(self):
        for _ in range(DAYS - 4):
            self.runs(DAY)
            self.trash.tick()
        self.assertEqual((set(self.states().values()), self.told()), ({"in"}, []))
        self.assertFalse(self.ask_room(30), "and one that fits needs nothing")
        self.trash.tick()
        self.assertEqual(set(self.states().values()), {"in"})

    def test_when_all_of_it_is_not_enough_nothing_is_deleted(self):
        self.assertFalse(self.ask_room(331))
        self.trash.tick()
        self.assertEqual((set(self.states().values()), len(self.states())), ({"in"}, 3))
        self.assertTrue(self.ask_room(330))

    def test_the_owner_sees_why_and_the_title_stays_in_offloaded(self):
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.told(), ["Old Harbour: deleted from the Trash early to make room for Quiet Orbit (2020)"])
        self.assertEqual([e["title"] for e in self.trash.departed()["titles"]], ["Example Show", "Quiet Bay", "Old Harbour"])

    def test_asked_for_twice_it_frees_no_more(self):
        for _ in range(3):
            self.assertTrue(self.ask_room(80))
        self.assertEqual(self.states(), {OLD: "deleting", MID: "in", NEW: "in"})
        self.assertTrue(self.ask_room(80, title="Another Film (2021)"), "each is new, and fits one after the other")
        self.trash.tick()
        self.assertEqual(self.states(), {MID: "in", NEW: "in"})

    def test_it_waits_for_a_stream_and_stays_when_nobody_needs_the_room_any_more(self):
        until = self.trash.items()[0]["until"]
        self.watching = True
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.states()[OLD], "deleting")
        self.now += FRESH_S - 60
        self.assertTrue(self.ask_room(80))
        self.now += FRESH_S - 60
        self.trash.tick()
        self.assertEqual(self.states()[OLD], "deleting", "it was asked for again")
        self.now += 120
        self.watching = False
        self.trash.tick()
        self.assertEqual((self.states()[OLD], self.trash.items()[0]["until"], self.trash.items()[0]["why"], self.told()), ("in", until, "", []))

    def test_what_was_freed_by_others_meanwhile_counts(self):
        self.watching = True
        self.ask_room(180)
        self.trash.tick()
        self.size["/queue/Disk2"] += 100
        self.watching = False
        self.trash.tick()
        self.assertEqual(self.states(), {MID: "in", NEW: "in"}, "one was enough then")

    def test_what_has_its_room_takes_no_more(self):
        """Its own copy fills the volume again, and nothing else may go for that."""
        self.watching = True
        self.ask_room(80)
        self.trash.tick()
        self.size["/queue/Disk2"] += 100
        self.assertFalse(self.ask_room(80, ()), "it begins now, so it says that it needs none any more")
        self.put(f"{AUTO}/{COMING}/a.mkv", "x" * 80)
        self.watching = False
        self.trash.tick()
        self.assertEqual(self.states(), dict.fromkeys((OLD, MID, NEW), "in"))

    def test_when_it_is_not_enough_any_more_nothing_is_deleted_either(self):
        self.watching = True
        self.assertTrue(self.ask_room(330))
        self.trash.tick()
        self.ask(self.trash.items()[0]["folder"], "back")
        self.assertFalse(self.ask_room(330))
        self.watching = False
        self.trash.tick()
        self.assertEqual(self.states(), {OLD: "going back", MID: "in", NEW: "in"})

    def test_the_oldest_is_the_one_that_came_first_not_the_one_that_was_sent_first(self):
        items = {i["from"]: i for i in self.trash._items}
        items[OLD]["at"] = items[MID]["at"] + 10
        self.watching = True
        self.ask_room(180)
        self.size["/queue/Disk2"] += 60                 # so one is enough
        self.watching = False
        self.trash.tick()
        self.assertEqual(self.states(), {OLD: "in", NEW: "in"})

    def test_it_begins_at_once(self):
        self.trash._wake.clear()
        self.ask_room(80)
        self.assertTrue(self.trash._wake.is_set())

    def test_a_name_with_a_stroke_in_it(self):
        """What the owner reads has no paths in it, so it would be cut there."""
        self.ask_room(80, title="Harbor/Night")
        self.trash.tick()
        self.assertEqual(self.told(), ["Old Harbour: deleted from the Trash early to make room for Harbor-Night"])

    def test_one_that_is_half_deleted_goes_on(self):
        folder = self.trash.items()[0]["folder"]
        self.ask_room(80)
        self.trash._items[0]["list"].append(dict(self.trash._items[0]["list"][0], path="Season 01/b.mkv"))      # this one is gone
        with mock.patch.object(self.trash, "remove", return_value={"state": "waiting", "removed": [], "why": ["no answer"]}):
            self.trash.tick()
        self.size["/queue/Disk2"] += 1000               # nobody needs it any more
        self.trash.tick()
        self.assertEqual((OLD in self.states(), self.there(folder)), (False, False))

    def test_after_a_restart_it_is_asked_again(self):
        self.watching = True
        self.ask_room(80)
        self.trash.tick()
        self.watching = False
        self.start()
        self.trash.tick()
        self.assertEqual((set(self.states().values()), self.told()), ({"in"}, []))

    def test_the_owners_put_back_still_goes_first(self):
        self.watching = True
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.ask(self.trash.items()[0]["folder"], "back")[1]["state"], "going back")
        self.watching = False
        self.trash.tick()
        self.assertEqual((self.states()[OLD], self.told()), ("going back", []))
        self.assertNotIn("early", self.trash.items()[0])

    def test_the_owners_own_delete_is_theirs(self):
        self.watching = True
        self.ask_room(80)
        self.assertEqual(self.yes(self.trash.items()[0]["folder"], "now")[1]["state"], "deleting")
        self.now += 2 * FRESH_S
        self.watching = False
        self.trash.tick()
        self.assertEqual((OLD in self.states(), self.told()), (False, ["Old Harbour: deleted for good"]))


class ForAnImport(unittest.TestCase):
    """Sonarr says where a show is."""

    def setUp(self):
        self.asked, self.made = [], []
        sonarr = SimpleNamespace(get=lambda what: self.asked.append(what) or {"path": "/tv/Quiet Harbor", "title": "Quiet Harbor"})
        paths = SimpleNamespace(from_sonarr=lambda path: path and path.replace("/tv", AUTO))
        self.fits = False
        self.room = import_room(sonarr, paths, SimpleNamespace(make_room=lambda *a: self.made.append(a) or self.answer, fits=lambda *a: self.fits))

    def test_it_asks_for_room_where_the_show_is(self):
        for self.answer in (True, False):
            self.assertIs(self.room([9], 80), self.answer)
        self.assertEqual((self.asked, self.made), (["series/9"] * 2, [([f"{AUTO}/Quiet Harbor"], 80, "Quiet Harbor")] * 2))

    def test_one_that_fits_goes_at_once(self):
        """Also when less than the floor is left then: the Trash frees that again by itself, and the import waits for no stream."""
        self.fits, self.answer = True, False
        self.assertIs(self.room([9], 80), False)
        self.assertEqual(self.made, [([], 80, "Quiet Harbor")], "it needs no room, or none any more")

    def test_one_that_is_no_show_of_its_asks_for_nothing(self):
        self.assertIs(self.room([], 80), False)
        self.assertEqual((self.asked, self.made), ([], []))


class WhetherItFits(Room):
    def test_it_does_with_a_little_to_spare_and_when_nobody_knows(self):
        self.size["/queue/Disk2"] = 300 + SPARE + 80
        self.assertEqual([self.trash.fits(f"{AUTO}/Quiet Harbor", n) for n in (80, 81)], [True, False])
        with mock.patch.object(self.trash, "free", side_effect=OSError("no answer")):
            self.assertIs(self.trash.fits(f"{AUTO}/Quiet Harbor", 10 ** 15), True)


class WhatItLeaves(Room):
    def test_one_on_its_way_back(self):
        self.ask(self.trash.items()[0]["folder"], "back")
        self.assertTrue(self.ask_room(80))
        self.trash.tick()
        self.assertEqual(self.states(), {OLD: "going back", NEW: "in"})

    def test_one_folder_of_a_title_whose_other_one_is_on_its_way_back(self):
        twin = f"{FILMS}/Two Homes (2018)"
        self.roots = Roots([FILMS, "/queue/Disk2/movies-automated"], [AUTO])
        for folder in (twin, "/queue/Disk2/movies-automated/Two Homes (2018)"):
            self.put(f"{folder}/a.mkv", "x" * 100)
        self.size["/queue/Disk2"] += 100
        self.in_the_trash(twin)
        self.ask(next(i["folder"] for i in self.trash.items() if i["from"] == twin), "back")
        for item in self.trash._items:                  # as if it were the oldest
            if "Two Homes" in item["title"]:
                item["at"] = 1_600_000_000
        self.assertTrue(self.ask_room(80))
        self.assertEqual([f for f, s in self.states().items() if s == "deleting"], [OLD])

    def test_one_of_a_name_that_is_on_its_way_back(self):
        """Its two folders went into the Trash one after the other, so no yes is to both."""
        name = "Two Homes (2018)"
        for root in (AUTO, FILMS):
            self.put(f"{root}/{name}/a.mkv", "x" * 100)
            self.size[f"/queue/{root.split('/')[2]}"] = self.size.get(f"/queue/{root.split('/')[2]}", 1000) + 100
            self.in_the_trash(f"{root}/{name}")
        for item in self.trash._items:
            if item["title"] == name:
                item["at"] = 1_600_000_000
        self.ask(next(i["folder"] for i in self.trash.items() if i["from"] == f"{FILMS}/{name}"), "back")
        self.ask_room(80)
        self.assertEqual([f for f, s in self.states().items() if s == "deleting"], [OLD])

    def test_one_whose_other_folder_is_put_back_after_all(self):
        """It was to be deleted early, and a stream is in the way."""
        name = "Two Homes (2018)"
        for root in (AUTO, FILMS):
            self.put(f"{root}/{name}/a.mkv", "x" * 100)
            self.size[f"/queue/{root.split('/')[2]}"] = self.size.get(f"/queue/{root.split('/')[2]}", 1000) + 100
            self.in_the_trash(f"{root}/{name}")
        for item in self.trash._items:
            if item["title"] == name:
                item["at"] = 1_600_000_000
        self.watching = True
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.states()[f"{AUTO}/{name}"], "deleting")
        self.ask(next(i["folder"] for i in self.trash.items() if i["from"] == f"{FILMS}/{name}"), "back")
        self.watching = False
        self.trash.tick()
        self.assertEqual(self.states().get(f"{AUTO}/{name}"), "in")

    def test_one_that_stopped(self):
        self.put(f"{self.trash.items()[0]['folder']}/new.mkv", "x")
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.states(), {OLD: "stopped", MID: "in", NEW: "in"}, "its files are other ones, so it waits for the owner")
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.states(), {OLD: "stopped", NEW: "in"})

    def test_what_frees_nothing(self):
        """A file that has a second name somewhere is still there when this one is deleted."""
        os.link(self.disk(f"{self.trash.items()[0]['folder']}/Season 01/a.mkv"), os.path.join(self.tmp, "elsewhere.mkv"))
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.states(), {OLD: "in", NEW: "in"})

    def test_what_frees_nothing_is_no_room_on_its_way_either(self):
        os.link(self.disk(f"{self.trash.items()[0]['folder']}/Season 01/a.mkv"), os.path.join(self.tmp, "elsewhere.mkv"))
        self.watching = True
        self.yes(self.trash.items()[0]["folder"], "now")
        self.assertFalse(self.ask_room(330 - 100 + 1))
        self.assertTrue(self.ask_room(330 - 100))
        self.assertEqual(self.states(), dict.fromkeys((OLD, MID, NEW), "deleting"))

    def test_a_volume_that_is_away(self):
        """What lies at its place then isn't it."""
        self.trash.floor = 1000
        with mock.patch.object(self.trash, "_mounted", return_value=False):
            self.assertFalse(self.ask_room(80))
            self.trash._floors()
        self.assertEqual(set(self.states().values()), {"in"})

    def test_the_trash_of_another_volume(self):
        self.put(f"{FILMS}/Quiet Reef (2017)/a.mkv", "x" * 100)
        self.in_the_trash(f"{FILMS}/Quiet Reef (2017)")
        self.size["/queue/Disk3"] = 130
        self.assertTrue(self.ask_room(80))
        self.trash.tick()
        self.assertEqual(self.states(), {MID: "in", NEW: "in", f"{FILMS}/Quiet Reef (2017)": "in"})

    def test_of_two_volumes_it_keeps_to_the_one_it_began_with(self):
        self.put(f"{FILMS}/Quiet Reef (2017)/a.mkv", "x" * 100)
        self.in_the_trash(f"{FILMS}/Quiet Reef (2017)")
        self.size["/queue/Disk3"] = 110                 # 10 are free there, and 50 on the other one
        self.watching = True
        self.assertTrue(self.ask_room(80, (AUTO, FILMS)))
        self.size["/queue/Disk3"] = 160                 # now that one has more
        self.assertTrue(self.ask_room(80, (AUTO, FILMS)))
        self.assertEqual([f for f, s in self.states().items() if s == "deleting"], [OLD])

    def test_a_volume_that_says_nothing(self):
        with mock.patch.object(self.trash, "free", side_effect=OSError("no answer")):
            self.assertFalse(self.ask_room(80))
            self.trash.tick()
        self.assertEqual(set(self.states().values()), {"in"})

    def test_a_trash_that_is_off(self):
        self.trash.on = False
        self.assertFalse(self.ask_room(80))
        self.assertEqual(set(self.states().values()), {"in"})


class FromTheOwnersOwnFolders(Room):
    """What the owner took out of their own folders has all of its thirty days."""

    def mine(self, *folders):
        """One more title of 100 bytes a folder, and as if it were the oldest."""
        for folder in folders:
            self.put(f"{folder}/Season 01/a.mkv", "x" * 100)
            self.size["/queue/Disk2"] += 100
        self.in_the_trash(folders[0])
        for item in self.trash._items:
            if item["from"] in folders:
                item["at"] = 1_600_000_000
        self.assertEqual({self.states()[f] for f in folders}, {"in"})

    def activity(self):
        return [e["message"] for e in self.store.events(40) if "can be deleted early" in e["message"]]

    def test_one_is_never_deleted_early(self):
        own = f"{MINE}/Quiet Harbor (2019)"
        self.mine(own)
        self.assertFalse(self.ask_room(331), "it doesn't count as room either")
        self.assertTrue(self.ask_room(80))
        self.trash.tick()
        self.assertEqual(self.states(), {own: "in", MID: "in", NEW: "in"})

    def test_also_under_the_floor_and_activity_says_so_once(self):
        own = f"{MINE}/Quiet Harbor (2019)"
        self.mine(own)
        self.trash.floor = 1000
        for _ in range(3):
            self.trash.tick()
        self.assertEqual(self.states(), {own: "in"})
        said = "Disk2 has less than 0 GB free, and nothing that is still in its Trash can be deleted early"
        self.assertEqual(self.activity(), [said])
        self.floor = 1000
        self.start()
        for _ in range(3):
            self.trash.tick()
        self.assertEqual((self.states(), self.activity()), ({own: "in"}, [said]), "once, over a restart too")
        self.size["/queue/Disk2"] += 5000
        self.trash.tick()
        self.size["/queue/Disk2"] -= 5000
        self.trash.tick()
        self.assertEqual(self.activity(), [said] * 2, "and again when it happens again")

    def test_one_whose_folder_of_the_owners_comes_after_it(self):
        """It was to be deleted early, and a stream is in the way."""
        self.watching = True
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.states()[OLD], "deleting")
        own = OLD.replace(AUTO, MINE)
        self.mine(own)
        self.watching = False
        self.ask_room(80)
        self.trash.tick()
        self.assertEqual(self.states(), {OLD: "in", own: "in", NEW: "in"})

    def test_a_title_with_a_folder_in_each_is_the_owners(self):
        both = f"{MINE}/Quiet Harbor (2019)", f"{AUTO}/Quiet Harbor (2019)"
        self.mine(*both)
        self.trash.floor = 1000
        for _ in range(3):
            self.trash.tick()
        self.assertEqual(self.states(), dict.fromkeys(both, "in"))

    def test_also_when_its_folders_went_one_after_the_other(self):
        both = f"{MINE}/Quiet Harbor (2019)", f"{AUTO}/Quiet Harbor (2019)"
        for folder in both:
            self.mine(folder)
        self.trash.floor = 1000
        for _ in range(3):
            self.trash.tick()
        self.assertEqual(self.states(), dict.fromkeys(both, "in"))

    def test_one_that_went_through_an_automated_folder_on_its_way(self):
        """The week's list moves one that stays there first, once the owner says yes. put_in is told so, and it counts for each folder of the yes."""
        twins = f"{AUTO}/Two Homes (2018)", "/queue/Disk2/tv2-automated/Two Homes (2018)"
        self.roots = Roots([], [AUTO, os.path.dirname(twins[1])])
        for folder in twins:
            self.put(f"{folder}/a.mkv", "x" * 100)
            self.size["/queue/Disk2"] += 100
        self.trash.put_in(twins[0], self.trash.question(twins[0])[0]["confirm"], by="you", own=True)
        self.mover.ends()
        self.trash.tick()
        self.trash.floor = 10 ** 6
        for _ in range(3):
            self.trash.tick()
        self.assertEqual((self.states(), len(self.activity())), (dict.fromkeys(twins, "in"), 1))
        self.start()
        self.trash.tick()
        self.assertEqual(self.states(), dict.fromkeys(twins, "in"), "also after a restart")

    def test_after_thirty_days_it_goes_as_always(self):
        self.mine(f"{MINE}/Quiet Harbor (2019)")
        self.runs(DAYS * DAY)
        self.trash.tick()
        self.assertEqual((self.states(), self.told()[-1]), ({}, "Quiet Harbor: deleted for good"), "the oldest, so it is the first")


class UnderTheFloor(Room):
    def test_it_frees_back_to_it(self):
        self.size["/queue/Disk2"] = 300                 # nothing is free
        self.trash.floor = 120
        for _ in range(3):
            self.trash.tick()
        self.assertEqual((self.states(), self.free(self.disk(AUTO))), ({NEW: "in"}, 200))
        self.assertEqual(self.told()[-1], "Old Harbour: deleted from the Trash early, as Disk2 had less than 0 GB free")

    def test_also_when_all_of_it_is_not_enough(self):
        self.size["/queue/Disk2"] = 300
        self.trash.floor = 1000
        for _ in range(3):
            self.trash.tick()
        self.assertEqual(self.states(), {})

    def test_the_owner_hears_that_what_is_left_waits_for_them(self):
        for item in self.trash.items():                 # its files are other ones then, so none goes without a word of theirs
            self.put(f"{item['folder']}/new.mkv", "x")
        self.trash.floor = 1000
        for _ in range(3):
            self.trash.tick()
        self.assertEqual([e["message"] for e in self.store.events(40) if "GB free" in e["message"]],
                         ["Disk2 has less than 0 GB free, and nothing that is still in its Trash can be deleted early"])
        self.assertEqual(set(self.states().values()), {"stopped"})

    def test_at_the_floor_nothing_goes(self):
        self.trash.floor = 50
        for _ in range(3):
            self.trash.tick()
        self.assertEqual(len(self.states()), 3)


if __name__ == "__main__":
    unittest.main()
