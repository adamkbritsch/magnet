"""A title on its way into the Trash while the mover waits for a stream: what the owner does then still counts. The real mover, Trash,
week and Keep on temporary folders, with the tests' fake Plex (made-up titles)."""
import os
import unittest
from datetime import date
from unittest import mock

import test_library_move_trash as real      # as a module: its tests aren't run again here
from automatic.decider.clock import OwnerClock
from automatic.decider.facts import Facts
from automatic.decider.keeping import Keeping
from automatic.decider.service import Conflict
from automatic.decider.stays import Around
from automatic.decider.trashed import IntoTheTrash
from automatic.decider.week import DAY, WEEK_S, Week
from automatic.library_move import exact_files
from automatic.trash import Trash
from test_decider_choose_page import show
from test_library_move import SHOW, Q

GUID = "plex://show/10"


class Base(real.WithTheTrash.__bases__[0]):
    def setUp(self):
        super().setUp()
        self.stage, self.log, self.playing = "auto", [], frozenset()
        t = show("Example Show", seen=0, folder=self.home)
        self.title = t.__class__(**{**t.__dict__, "guid": GUID})
        self.up()

    def up(self):
        """The service as it comes up."""
        self.make()
        clock = OwnerClock("", lambda: self.now)
        self.trash = Trash(self.store, self.paths, self.roots, self.mover, None, libraries=self.mover.items.folders,
                           streaming=lambda: self.watching, log=self.log.append, clock=lambda: self.now)
        self.week = Week(self.store, clock, IntoTheTrash(self.trash), self.fresh, lambda: self.stage, self.log.append)
        self.keeping = Keeping(self.store, clock, self.fresh, lambda: self.week, self.mover, self.log.append, self.trash)

    def fresh(self):
        tags = tuple((t["reason"], t["until"]) for t in self.store.tags() if not t["ended"])
        there = [self.title.__class__(**{**self.title.__dict__, "tags": tags})] if self.there(self.home) else []
        return Facts(self.now, {t.guid: t for t in there}, None), Around(self.now, date.fromtimestamp(self.now), self.playing)

    def minute(self, seconds=60):
        self.now += seconds
        self.mover.tick()
        self.trash.tick()
        self.week.tick()
        self.keeping.tick()

    def runs(self, seconds):
        """So long the service runs, with a look every minute."""
        self.now += seconds
        for key in ("trash.ticked", "decider.week_ticked"):
            self.store.put(key, {"at": self.now, "set": True})

    def row(self):
        return self.week.rows()[-1]

    def items(self):
        return [i["state"] for i in self.trash.view()["items"]]

    def listed(self):
        self.week.put([{"guid": GUID, "folder": self.home, "title": "Example Show", "units": 1, "why": "Long finished.", "codes": []}])

    def sent(self):
        """The week lets it go by itself, and the mover waits: somebody watches another title."""
        self.listed()
        self.watching = True
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.minute()
        self.assertEqual((self.row()["state"], self.items(), self.there(self.home)), ("agreed", ["moving"], True))

    def stream_ends(self):
        self.watching, self.playing = False, frozenset()
        for _ in range(3):
            self.minute()


class WhileItWaits(Base):
    def stays(self, said):
        self.stream_ends()
        self.assertEqual((self.row()["state"], self.row()["said"], self.items(), self.there(self.home)), ("off", said, [], True))
        self.assertEqual([j["state"] for j in self.store.get("library.moves") if j["to"] == "trash"], ["refused"])

    def played(self):
        self.store.play_add(self.now, guid=GUID, episode_guid="e1", rating_key="12", kind="episode", account_id="1", watched_s=2400, last=self.now + 2400)

    def test_with_nothing_said_it_goes(self):
        self.sent()
        self.stream_ends()
        self.assertEqual((self.row()["state"], self.items(), self.there(self.home)), ("gone", ["in"], False))

    def test_a_play(self):
        self.sent()
        self.played()
        self.minute(2400)
        self.stays("it was played")

    def test_the_owners_no(self):
        self.sent()
        self.assertEqual(self.week.off(self.row()["id"])["state"], "off")
        self.assertEqual([t["reason"] for t in self.store.tags()], ["no"])
        self.stays("you said no")

    def test_the_owners_take_back(self):
        self.sent()
        self.assertEqual(self.week.take_back(self.row()["id"])["state"], "listed")
        self.stream_ends()
        self.assertEqual((self.row()["state"], self.row()["due"] - self.row()["at"], self.items(), self.there(self.home)), ("listed", WEEK_S, [], True))

    def test_the_owners_keep(self):
        self.sent()
        self.assertTrue(self.keeping.act({"folder": self.home, "keep": True})["kept"])
        self.stream_ends()
        self.assertEqual((self.row()["state"], self.row()["said"], self.items()), ("off", "you are keeping it", []))
        self.assertTrue(self.there(self.dest), "it went to the owner's own folder instead")

    def by_hand(self):
        """The owner's own Move to Trash, while somebody watches: no line of the week's list has it."""
        self.watching = True
        self.trash.put_in(self.home, self.trash.question(self.home)[0]["confirm"], by="you")
        self.minute()
        self.assertEqual((self.items(), self.there(self.home)), (["moving"], True))

    def test_keep_after_the_owners_own_move_to_trash(self):
        self.by_hand()
        self.assertTrue(self.keeping.act({"folder": self.home, "keep": True})["kept"])
        self.stream_ends()
        self.assertEqual((self.items(), self.there(self.home), self.there(self.dest)), ([], False, True))

    def test_keep_when_the_move_has_begun(self):
        """It is refused, and nothing is taken back halfway: the line and the Trash go on as they were."""
        self.sent()
        before, real, seen = self.store.tags(), self.mover._left, []

        def left(job):
            if not seen:
                with self.assertRaisesRegex(Conflict, "on its way to the Trash"):
                    self.keeping.act({"folder": self.home, "keep": True})
                seen.append(self.store.tags() == before)
            real(job)
        self.mover._left = left
        self.stream_ends()
        self.assertEqual((seen, self.row()["state"], self.items()), ([True], "gone", ["in"]))

    def test_a_keep_that_is_refused_leaves_the_list_alone(self):
        """The owner's own move has begun, and the week's list happens to have the title too."""
        self.listed()
        self.by_hand()
        look, seen = self.mover._last_look, []

        def begun(job):
            with self.assertRaisesRegex(Conflict, "on its way to the Trash"):
                self.keeping.act({"folder": self.home, "keep": True})
            seen.append(self.row()["state"])
            look(job)
        self.watching = False
        with mock.patch.object(self.mover, "_last_look", begun):
            self.mover.tick()
        self.assertEqual((seen, self.items()), (["listed"], ["moving"]))

    def test_keep_when_it_had_begun_and_waits_again(self):
        self.listed()
        self.runs(WEEK_S + 60)
        self.week.tick()
        look = self.mover._last_look

        def starts(job):
            self.week.tick()
            self.watching = True
            look(job)
        with mock.patch.object(self.mover, "_last_look", starts):
            self.mover.tick()
        self.assertEqual(self.row()["state"], "going")
        self.assertTrue(self.keeping.act({"folder": self.home, "keep": True})["kept"])
        self.assertEqual((self.row()["state"], self.row()["said"], self.items()), ("off", "you are keeping it", []))

    def lines(self, *kinds):
        return {(e["kind"], e["folder"]) for e in self.store.events() if e["kind"] in kinds}

    def test_each_line_names_the_titles_folder(self):
        self.by_hand()
        self.stream_ends()
        self.assertEqual(self.lines("move", "trash"), {("move", self.home), ("trash", self.home)}, "the one it left")
        self.trash.put_back(self.trash.view()["items"][0]["folder"])
        for _ in range(3):
            self.minute()
        self.assertTrue(self.there(self.home))
        self.assertEqual(self.lines("move", "trash"), {("move", self.home), ("trash", self.home)})
        self.keeping.act({"folder": self.home, "keep": True})
        for _ in range(3):
            self.minute()
        self.assertEqual(self.lines("move", "decider"), {("move", self.home), ("move", self.dest), ("decider", self.home)}, "the new one after a move")

    def test_a_way_back_that_fails_names_the_old_folder(self):
        """The folder in the Trash is no title's own."""
        self.by_hand()
        self.stream_ends()
        os.makedirs(self.paths.to_disk(self.home))          # something else took its place
        self.mover.enqueue(self.trash.view()["items"][0]["folder"], "the owner", to="back", journal=self.store.get("library.moves")[-1]["id"])
        for _ in range(3):
            self.minute()
        self.assertEqual(self.store.get("library.moves")[-1]["state"], "refused")
        self.assertEqual(self.lines("move"), {("move", self.home)})

    def test_a_tag(self):
        self.sent()
        self.store.tag_put(GUID, "keeping", "2027-01-01", "", "viewer")
        self.minute()
        self.stays("it stays now")

    def test_the_ai_switched_off(self):
        self.sent()
        self.stage = "off"
        self.minute()
        self.stays("the AI was turned off")

    def test_a_lower_stage(self):
        for stage in ("ask", "paper"):
            with self.subTest(stage):
                self.setUp()
                self.sent()
                self.stage = stage
                self.minute()
                self.stays("nothing leaves by itself any more")

    def test_the_ai_switched_off_and_a_restart(self):
        self.sent()
        self.stage = "off"
        self.up()
        self.minute()
        self.stays("the AI was turned off")

    def test_this_very_title_is_started(self):
        self.listed()
        self.runs(WEEK_S + 60)
        self.week.tick()                                # nobody watched while Plex was read
        self.watching, self.playing = True, frozenset({GUID})
        self.store.play_add(self.now + 5, guid=GUID, episode_guid="e1", rating_key="12", kind="episode", account_id="1", watched_s=5, last=self.now + 1400)
        self.minute(1500)
        self.stays("it was played")

    def test_another_file(self):
        self.sent()
        self.put(f"tv-automated/{SHOW}/late.mkv")
        self.week.tick()                                # the week may look before the mover does
        self.stays("its files are other ones now")

    def test_its_nfo_may_be_written_to(self):
        self.sent()
        self.put(f"tv-automated/{SHOW}/tvshow.nfo", b"<tvshow>more</tvshow>")
        self.stream_ends()
        self.assertEqual(self.row()["state"], "gone")

    def test_once_it_has_begun_it_is_only_said(self):
        self.listed()
        self.runs(WEEK_S + 60)
        self.week.tick()
        self.mover.tick()                               # it is in the Trash's folder already, and nobody has looked
        for do in (self.week.off, self.week.take_back):
            with self.assertRaisesRegex(Conflict, "use Put Back there"):
                do(self.row()["id"])
        self.played()
        self.week.tick()
        self.minute()
        self.assertEqual((self.row()["state"], self.items()), ("gone", ["in"]))
        self.assertEqual([m for m in self.log if "Conflict" in m], [])

    def test_one_that_had_begun_and_waits_again(self):
        """The mover puts a move off when somebody starts to watch at the last moment."""
        self.listed()
        self.runs(WEEK_S + 60)
        self.week.tick()
        look, seen = self.mover._last_look, []

        def starts(job):
            self.week.tick()
            seen.append(self.row()["state"])
            self.watching = True
            look(job)
        with mock.patch.object(self.mover, "_last_look", starts):
            self.mover.tick()
        self.assertEqual((seen, self.row()["state"]), (["going"], "going"))
        self.assertEqual(self.week.off(self.row()["id"])["state"], "off")
        self.stays("you said no")

    def test_the_owners_own_yes_minds_no_stage(self):
        self.stage = "ask"
        self.listed()
        self.watching = True
        self.assertEqual(self.week.yes(self.row()["id"], self.row()["files"])["state"], "agreed")
        self.stage = "off"
        self.minute()
        self.stream_ends()
        self.assertEqual((self.row()["state"], self.there(self.home)), ("gone", False))

    def test_the_owners_own_yes_and_a_play(self):
        self.listed()
        self.watching = True
        self.week.yes(self.row()["id"], self.row()["files"])
        self.played()
        self.minute()
        self.stays("it was played")


class TheMover(Base):
    """library_move.LibraryMove.call_off."""

    def sends(self, folder, name):
        return self.mover.enqueue(folder, "the owner", to="trash", name=name, files=exact_files(self.paths.to_disk(folder)))["id"]

    def test_all_or_none(self):
        self.watching = True
        ids = {f"{SHOW} #1": self.sends(self.home, f"{SHOW} #1"), "Example Film #2": self.sends(self.film, "Example Film #2")}
        other = self.mover.enqueue(self.home, to="library")["id"]
        state = lambda: [self.mover.view(n)["state"] for n in ids.values()]
        for n in range(2):
            self.mover._jobs[n]["state"] = "running"
            self.assertFalse(self.mover.call_off(ids))
            self.mover._jobs[n]["state"] = "queued"
        self.assertEqual(state(), ["queued", "queued"])
        self.assertTrue(self.mover.call_off(ids))
        self.assertEqual((state(), self.mover.view(other)["state"]), (["refused", "refused"], "queued"))
        self.assertEqual([j["error"] for j in self.store.get("library.moves")], ["it was taken back"] * 2 + [None], "written down")
        self.assertEqual(self.attention(), [])
        self.watching = False
        self.up()
        self.mover.tick()
        self.assertFalse(os.listdir(self.paths.to_disk(f"{Q}/magnet-trash")))

    def test_its_journal_goes_too(self):
        with mock.patch.object(self.mover, "_last_look", side_effect=real.Wait("somebody watches")):
            jid = self.sends(self.home, f"{SHOW} #1")
            self.mover.tick()
        self.assertEqual((self.mover.view(jid)["state"], len(self.kept())), ("queued", 1), "it had begun before")
        self.assertTrue(self.mover.call_off({f"{SHOW} #1": jid}))
        self.assertEqual(self.kept(), [])

    def test_what_it_does_not_know(self):
        self.assertTrue(self.mover.call_off({f"{SHOW} #1": None}), "it never heard of it")
        self.assertFalse(self.mover.call_off({f"{SHOW} #1": 7}), "it did, and forgot it since")


if __name__ == "__main__":
    unittest.main()
