"""A title on its way into the Trash while the mover waits for a stream: what the owner does then still counts. The real mover, Trash,
week and Keep on temporary folders, with the tests' fake Plex (made-up titles)."""
import os
import threading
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
from automatic.nfo.paths import Roots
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

    def up(self, **trash):
        """The service as it comes up. trash: on=False, for one whose Trash is off."""
        self.make()
        clock = OwnerClock("", lambda: self.now)
        self.trash = Trash(self.store, self.paths, self.roots, self.mover, None, libraries=self.mover.items.folders,
                           streaming=lambda: self.watching, log=self.log.append, clock=lambda: self.now, **trash)
        self.mover.trash, self.trash.week = lambda: self.trash, lambda: self.week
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


class WhereItCameFrom(Base):
    """What the owner took out of their own folders keeps its thirty days in the Trash, whichever way it went there."""

    def up(self, **trash):
        super().up(**trash)
        self.week.move, self.week.whole = self.mover, lambda t: t.__class__(**{**t.__dict__, "units": self.title.units})

    def fresh(self):
        facts, around = super().fresh()
        if self.there(self.dest):                       # it stays: nothing of it is in the pool
            facts.titles[GUID] = self.title.__class__(**{**self.title.__dict__, "folder": self.dest, "pool": False, "units": {}})
        return facts, around

    def moves(self, folder, to):
        self.mover.enqueue(folder, to=to)
        self.stream_ends()

    def made_room(self):
        """What is left of it when its volume is full."""
        self.assertEqual(self.items(), ["in"])
        self.trash.free, self.trash.floor = lambda disk: 0, 1
        self.trash.make_room([self.home], 1, "Quiet Orbit (2020)")
        self.trash._floors()
        return self.items()

    def test_one_that_stays_and_is_let_go_on_the_list(self):
        self.moves(self.home, "library")
        self.assertTrue(self.there(self.dest))
        self.week.ask({"guid": GUID, "folder": self.dest, "title": "Example Show", "units": 1, "why": "Long finished.", "codes": []})
        self.assertEqual(self.week.yes(self.row()["id"], self.row()["files"])["state"], "moving")
        for _ in range(3):
            self.stream_ends()
        self.assertEqual((self.row()["state"], self.trash.items()[0]["from"]), ("gone", self.home), "from the automated folder, so that alone says nothing")
        self.assertEqual(self.made_room(), ["in"])

    def test_one_that_the_owner_had_moved_there_before(self):
        self.moves(self.home, "library")
        self.moves(self.dest, "automated")
        self.listed()
        self.week.yes(self.row()["id"], self.row()["files"])
        self.stream_ends()
        self.assertEqual(self.made_room(), ["deleting"])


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
        self.assertEqual((set(self.items()), self.there(self.home)), ({"moving"}, True))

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


class RightBeforeItBegins(WhileItWaits.__bases__[0]):
    """Since the last look of the minute something was said against the yes, and the mover is about to begin."""
    stays, by_hand = WhileItWaits.stays, WhileItWaits.by_hand

    def begins(self):
        """The stream is over, and the mover is the first to know."""
        self.watching = False
        self.mover.tick()

    def job(self):
        return next(j for j in self.store.get("library.moves") if j["to"] == "trash")

    def test_a_lower_stage(self):
        self.sent()
        self.stage = "ask"
        self.begins()
        self.assertEqual((self.there(self.home), self.job()["state"], self.row()["state"]), (True, "refused", "off"), "at once")
        self.stays("nothing leaves by itself any more")

    def test_a_new_tag(self):
        self.sent()
        self.store.tag_put(GUID, "waiting", "2027-01-01", "", "viewer")
        self.begins()
        self.stays("it stays now")

    def test_a_new_tag_and_the_owners_own_yes(self):
        self.listed()
        self.watching = True
        self.week.yes(self.row()["id"], self.row()["files"])
        self.stage = "off"
        self.store.tag_put(GUID, "waiting", "2027-01-01", "", "viewer")
        self.begins()
        self.stays("it stays now")

    def test_the_owners_own_yes_minds_no_stage(self):
        self.listed()
        self.watching = True
        self.week.yes(self.row()["id"], self.row()["files"])
        self.stage = "off"
        self.begins()
        self.assertFalse(self.there(self.home))

    def test_the_owners_own_move_to_trash_has_no_line(self):
        self.by_hand()
        self.stage = "off"
        self.begins()
        self.assertFalse(self.there(self.home))

    def test_the_list_is_not_there_yet(self):
        """The mover is up before it, and a restart is where a stage goes down."""
        self.sent()
        self.up()
        self.trash.week = lambda: None
        self.stage = "ask"
        self.begins()
        self.trash.tick()
        self.assertEqual((self.there(self.home), self.items(), self.trash.view()["items"][0]["why"]),
                         (True, ["moving"], "the week's list isn't there yet"))
        self.trash.week = lambda: self.week
        self.begins()
        self.stays("nothing leaves by itself any more")

    def test_a_list_that_fails_holds_up_nothing_else(self):
        self.sent()
        other = self.mover.enqueue(self.film, to="automated")["id"]
        with mock.patch.object(self.week, "ask_again", side_effect=OSError("the disk is away")):
            self.begins()
        self.assertEqual((self.job()["state"], self.job()["note"], self.there(self.home)), ("queued", "not answering: the disk is away", True))
        self.assertEqual(self.mover.view(other)["state"], "moved")

    def test_every_folder_of_the_yes_is_named(self):
        """The mover may begin with the one that the line doesn't have."""
        self.put(f"TV-Shows/{SHOW}/Season 01/other.mkv")
        self.by_hand()
        asked = []
        self.trash.week = lambda: mock.Mock(ask_again=asked.append)
        self.trash.ask_again(self.dest)
        self.assertEqual(asked, [{self.home, self.dest}])

    def two_folders(self):
        """The owner's yes to a title in two automated folders, while somebody watches."""
        self.roots = lambda: Roots([f"{Q}/Movies", f"{Q}/movies-automated"], [f"{Q}/TV-Shows", f"{Q}/tv-automated", f"{Q}/kids-automated"])
        self.put(f"kids-automated/{SHOW}/Season 01/other.mkv")
        self.up()
        self.listed()
        self.watching = True
        self.week.yes(self.row()["id"], self.row()["files"])
        self.assertEqual(len(self.items()), 2)

    def test_another_file_in_either_of_two_folders(self):
        """The mover refuses that folder itself, and the other one stays with it."""
        for changed in ("tv-automated", "kids-automated"):
            with self.subTest(changed):
                self.setUp()
                self.two_folders()
                self.minute()
                self.put(f"{changed}/{SHOW}/late.mkv")
                begun = []
                with mock.patch.multiple(self.mover, _find=lambda job: None, _work=lambda job: begun.append(job["src"])):
                    self.begins()
                self.assertEqual((begun, {j["state"] for j in self.mover._jobs}), ([], {"refused"}))
                self.assertEqual((self.row()["state"], self.row()["said"]), ("off", "its files are other ones now"))

    def begun(self):
        """The folders the mover begins to take to the Trash once the stream is over."""
        begun = []
        with mock.patch.multiple(self.mover, _find=lambda job: None, _work=begun.append):
            self.begins()
        return [job["src"] for job in begun if job["to"] == "trash"]

    def one_refused(self, changed="tv-automated"):
        """A file comes into one of two folders while the stream goes on. The mover refuses that one, and the Trash hears of it first."""
        self.setUp()
        self.two_folders()
        self.minute()
        self.put(f"{changed}/{SHOW}/late.mkv")
        self.now += 60
        self.mover.tick()
        self.trash.tick()
        self.assertEqual(sorted(self.items()), ["moving", "not moved"])

    def test_one_of_two_folders_refused_while_the_stream_goes_on(self):
        for changed in ("tv-automated", "kids-automated"):
            for looks in (True, False):
                with self.subTest(changed, looks=looks):
                    self.one_refused(changed)
                    if looks:
                        self.week.tick()
                    self.assertEqual((self.begun(), self.items(), self.row()["state"]), ([], [], "off"))
                    self.assertEqual(self.row()["said"], "one of its folders can't go: late.mkv is not as it was when it was put in the Trash")

    def test_one_of_two_folders_refused_for_something_else(self):
        self.two_folders()
        self.minute()
        os.makedirs(self.paths.to_disk(self.mover._jobs[0]["dest"]))
        self.assertEqual((self.begun(), self.row()["state"]), ([], "off"))
        self.assertIn("one of its folders can't go: ", self.row()["said"])

    def test_one_of_two_folders_is_not_there_now(self):
        """Its volume is away for a while, or somebody took it out by hand: it isn't in the Trash, so the yes is still one that waits."""
        for where in ("tv-automated", "kids-automated"):
            for what in (where, f"{where}/{SHOW}"):
                with self.subTest(what):
                    self.setUp()
                    self.two_folders()
                    self.minute()
                    place = self.paths.to_disk(f"{Q}/{what}")
                    os.rename(place, place + ".away")
                    self.assertEqual((self.begun(), self.row()["state"]), ([], "off"))

    def test_the_yes_that_is_on_its_way_and_not_an_older_one(self):
        self.two_folders()
        first, _ = self.trash._items
        first.update(state="in", folder=f"{Q}/magnet-trash/{SHOW} #1", until=self.now + DAY)
        self.trash._items.append({**first, "id": 77, "with": 77, "state": "moving", "folder": None, "until": None, "move": None})
        self.assertEqual([i["id"] for i in self.trash._those(first["from"])], [77])

    def test_the_levers_when_one_of_two_folders_was_refused(self):
        for what, do in (("no", lambda: self.week.off(self.row()["id"])), ("take back", lambda: self.week.take_back(self.row()["id"])),
                         ("keep", lambda: self.keeping.act({"folder": self.home, "keep": True})), ("stop", lambda: self.trash.stop(self.home.replace("tv-", "kids-")))):
            with self.subTest(what):
                self.one_refused()
                do()
                self.assertEqual((self.begun(), self.items()), ([], []))

    def test_one_folder_gone_and_the_other_refused(self):
        """What has gone is in the Trash, and what didn't go is told: nothing is taken back then."""
        self.two_folders()
        self.minute()
        self.watching, ask = False, self.trash.ask_again

        def comes(folder):
            if folder != self.home:
                self.put(f"kids-automated/{SHOW}/late.mkv")
            return ask(folder)
        with mock.patch.object(self.trash, "ask_again", comes):
            self.mover.tick()
        self.minute()
        self.assertEqual((sorted(self.items()), self.there(self.home)), (["in", "not moved"], False))

    def test_a_yes_to_two_folders_taken_back_holds_up_nothing_else(self):
        self.two_folders()
        other = self.mover.enqueue(self.film, to="automated")["id"]
        self.store.tag_put(GUID, "waiting", "2027-01-01", "", "viewer")
        self.begins()
        self.assertEqual((self.row()["said"], self.mover.view(other)["state"]), ("it stays now", "moved"))

    def test_all_three_busy_at_once(self):
        """The list, the Trash and the mover each have a lock, always taken in this order. The mover asks while another has the first or the
        second of them, and that one then needs the mover's."""
        no = {"the owner's no": (lambda: self.week._lock, lambda: self.week.off(self.row()["id"])),
              "the Trash": (lambda: self.trash._lock, lambda: self.trash.call_off(self.home))}
        for what, (lock, takes_back) in no.items():
            with self.subTest(what):
                self.setUp()
                self.sent()
                has_it, asks, ask, failed = threading.Event(), threading.Event(), self.trash.ask_again, []

                def comes(folder):
                    asks.set()
                    return ask(folder)

                def other():
                    try:
                        with lock():
                            has_it.set()
                            self.assertTrue(asks.wait(10), "the mover never asked")
                            takes_back()
                    except Exception as e:
                        failed.append(e)
                self.trash.ask_again = comes
                two = [threading.Thread(target=other, daemon=True), threading.Thread(target=self.begins, daemon=True)]
                two[0].start()
                self.assertTrue(has_it.wait(10))
                two[1].start()
                for t in two:
                    t.join(20)
                self.assertEqual(([t.is_alive() for t in two], failed), ([False, False], []), "they wait for each other for ever")
                self.assertEqual((self.job()["state"], self.job()["error"], self.there(self.home)), ("refused", "it was taken back", True))


class NobodyTold(Base):
    def test_it_went_and_the_move_was_never_written_down(self):
        """The Trash asks for it once more, and the mover refuses: there is no such folder. It is in the Trash all the same."""
        self.listed()
        self.watching, put, fails = True, self.store.put, [OSError("disk full")]

        def full(key, value):
            if key == "library.moves" and fails and value and value[-1]["to"] == "trash":
                raise fails.pop()
            return put(key, value)
        with mock.patch.object(self.store, "put", full):
            self.week.yes(self.row()["id"], self.row()["files"])
        self.assertIsNone(self.trash.items()[0]["move"])
        self.watching = False
        self.mover.tick()
        self.assertFalse(self.there(self.home))
        self.trash.tick()
        self.week.tick()
        for _ in range(2):
            self.minute()
        self.assertEqual((self.items(), self.row()["state"]), (["in"], "gone"))


class SwitchedOff(WhileItWaits.__bases__[0]):
    """The service comes up with the Trash off."""
    by_hand = WhileItWaits.by_hand

    def off(self):
        self.up(on=False)
        self.watching = False
        self.mover.tick()

    def told(self):
        return [(e["kind"], e["message"], e["folder"]) for e in reversed(self.store.events()) if "Trash is off" in e["message"]]

    def jobs(self):
        return [(j["to"], j["state"], j["error"]) for j in self.store.get("library.moves")]

    def test_what_waits_stays(self):
        for by, sends in (("you", self.by_hand), ("week", self.sent)):
            with self.subTest(by):
                self.setUp()
                sends()
                self.off()
                self.assertEqual((self.jobs(), self.there(self.home)), ([("trash", "refused", "the Trash is off")], True))
                self.assertEqual(self.told(), [("move", f"{SHOW}: move to the Trash refused -- the Trash is off", self.home),
                                               ("trash", "Example Show: the Trash is off", self.home)])
                self.off()
                self.assertEqual(len(self.told()), 2, "once")
                self.up()
                self.stream_ends()
                self.assertTrue(self.there(self.home), "nor does it go when the Trash is on again")

    def test_a_yes_the_mover_has_not_heard_of(self):
        self.watching = True
        with mock.patch.object(self.mover, "enqueue", side_effect=OSError("no answer")):
            self.trash.put_in(self.home, self.trash.question(self.home)[0]["confirm"], by="you")
        self.assertIsNone(self.trash.items()[0]["move"])
        self.off()
        self.assertEqual((self.jobs(), self.told()), ([], [("trash", "Example Show: the Trash is off", self.home)]))
        self.up()
        self.stream_ends()
        self.assertTrue(self.there(self.home))

    def test_what_has_begun_goes_on(self):
        self.by_hand()
        self.watching = False

        def cut(job):
            raise SystemExit
        self.mover._rename = cut
        self.assertRaises(SystemExit, self.mover.tick)
        self.assertEqual(self.jobs(), [("trash", "running", None)])
        self.off()
        self.assertEqual((self.jobs(), self.there(self.home), self.told()), ([("trash", "moved", None)], False, []))
        self.up()
        self.trash.tick()
        self.assertEqual(self.items(), ["in"], "and the Trash knows it when it is on again")

    def test_one_that_had_begun_and_waits_again(self):
        """Nothing of it has moved yet, and it would go hours after the switch."""
        self.by_hand()
        self.watching = False
        with mock.patch.object(self.mover, "_rename", side_effect=SystemExit):
            self.assertRaises(SystemExit, self.mover.tick)
        self.up(on=False)
        self.watching = True
        self.mover.tick()
        self.assertEqual(self.jobs(), [("trash", "queued", None)])
        self.watching = False
        self.mover.tick()
        self.assertEqual((self.jobs(), self.there(self.home)), ([("trash", "refused", "the Trash is off")], True))
        self.assertEqual(len(self.told()), 2, "its two lines, once")

    def test_one_refused_before_keeps_its_own_reason(self):
        self.by_hand()
        self.put(f"tv-automated/{SHOW}/late.mkv")
        self.watching = False
        self.mover.tick()
        why = self.jobs()[0][2]
        self.off()
        self.assertEqual((self.trash.items()[0]["state"], self.trash.items()[0]["why"], self.told()), ("not moved", why, []))

    def test_a_way_back_goes_on(self):
        self.by_hand()
        self.stream_ends()
        self.assertFalse(self.there(self.home))
        self.watching = True
        self.trash.put_back(self.trash.items()[0]["folder"])
        self.off()
        self.assertEqual((self.jobs()[-1], self.there(self.home), self.told()), (("back", "moved", None), True, []))

    def test_what_is_in_it_stays_there(self):
        self.by_hand()
        self.stream_ends()
        before = self.trash.items()
        self.now += 400 * DAY
        self.off()
        self.assertEqual((self.trash.items(), self.told()), (before, []))

    def test_a_title_of_which_one_folder_has_begun(self):
        self.put(f"TV-Shows/{SHOW}/Season 01/other.mkv")
        self.by_hand()
        self.mover._jobs[0]["state"] = "running"
        self.mover._save()
        self.up(on=False)
        self.assertEqual([j["state"] for j in self.store.get("library.moves")], ["running", "refused"])
        self.assertEqual([i["state"] for i in self.trash.items()], ["moving", "not moved"])
        self.assertEqual(self.trash.items()[1]["why"], "the Trash is off")


class StopKeeping(WhileItWaits.__bases__[0]):
    """The other lever, on a title that Plex still lists while it leaves or comes back."""
    by_hand = WhileItWaits.by_hand

    def refused(self, said):
        known = Facts(self.now, {GUID: self.title}, None), Around(self.now, date.fromtimestamp(self.now))
        with mock.patch.object(self.keeping, "fresh", lambda: known):
            with self.assertRaises(Conflict) as no:
                self.keeping.act({"folder": self.home, "keep": False})
        self.assertEqual((str(no.exception), self.store.tags(), self.keeping.view()), (said, [], {"waiting": []}))

    def test_on_its_way(self):
        self.by_hand()
        self.refused("it is on its way to the Trash: once it is there, use Put Back")
        self.stream_ends()
        self.assertEqual(self.items(), ["in"], "it goes all the same")

    def test_in_it_and_on_its_way_back(self):
        self.by_hand()
        self.stream_ends()
        self.refused("it is in the Trash: use Put Back there")
        self.watching = True
        self.trash.put_back(self.trash.items()[0]["folder"])
        self.refused("it is on its way back from the Trash: ask again once it is home")
        self.stream_ends()
        self.assertTrue(self.keeping.act({"folder": self.home, "keep": False})["kept"] is False, "home again, it can")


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
