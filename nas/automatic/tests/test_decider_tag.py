"""The "do not offload" tag of a show its owner is watching (made-up titles only)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

from automatic.decider.clock import OwnerClock
from automatic.decider.tag import ShowFolders, Tags
from automatic.nfo.doc import Keep, MovieDoc, ShowDoc
from automatic.nfo.paths import Paths, Roots
from automatic.store import Store

SHOW, OTHER = "plex://show/s1", "plex://show/s2"
TV = "/queue/Disk2/TV-Shows"
A, B = f"{TV}/Example Show (2016)", "/queue/Disk1/TV-Shows/Example Show (2016)"


def noon(day):
    return datetime.fromisoformat(day + "T12:00:00").replace(tzinfo=timezone.utc).timestamp()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.now = noon("2027-04-20")
        self.places = {SHOW: ([A], True)}           # guid -> (folders, every one found out)
        self.docs, self.rows, self.asked, self.said = {A: ShowDoc(), B: ShowDoc()}, [], [], []
        self.tags = self.make()

    def make(self, **kw):
        def folders(guid, file=""):
            self.asked.append((guid, file))
            return self.places.get(guid, ([], False))
        return Tags(self.store, "1", folders, enqueue=self.enqueue, read=self.docs.get,
                    clock=OwnerClock("", lambda: self.now), log=self.said.append, **kw)

    def enqueue(self, row):
        """The writer, at once."""
        target, kind, key, body = row
        self.rows.append(row)
        doc = self.docs[target]
        doc.keeps = [k for k in doc.keeps if k.reason != body["reason"]] + ([Keep(**body["keep"])] if body["keep"] else [])
        return True

    def play(self, watched, length=3000, episode="e1", guid=SHOW, account="1", kind="episode", file=f"/data/x/{SHOW[-2:]}.mkv", **kw):
        return self.store.play_add(self.now, last=self.now, watched_s=watched, duration_s=length, episode_guid=episode, guid=guid,
                                   account_id=account, kind=kind, file=file, **kw)

    def watch(self, day, episode="e1", **kw):
        self.now = noon(day)
        self.play(1500, episode=episode, **kw)
        self.tags.tick(quiet=True)

    def live(self):
        return [(t["start"], t["until"]) for t in self.store.tags() if not t["ended"] and t["state"] != "outside"]


class When(Base):
    def test_ten_minutes_or_half_of_a_short_one(self):
        for n, (length, watched, tagged) in enumerate(((3000, 599, False), (3000, 600, True), (900, 449, False), (900, 450, True),
                                                       (None, 599, False), (None, 600, True))):
            guid = f"plex://show/n{n}"
            self.play(watched, length, episode=f"n{n}", guid=guid)
            self.tags.tick(quiet=False)
            self.assertEqual(guid in [t["guid"] for t in self.store.tags()], tagged, (length, watched))

    def test_each_episode_starts_the_four_months_again(self):
        self.watch("2027-04-20")
        self.assertEqual(self.live(), [("2027-04-20", "2027-08-20")])
        self.watch("2027-06-01", episode="e2")
        self.assertEqual(self.live(), [("2027-04-20", "2027-10-01")])

    def test_a_show_nobody_played_for_months_is_not_read_each_minute(self):
        def plays(guid, *days):
            for d in days:
                self.store.play_add(self.now - d * 86400, last=self.now - d * 86400, kind="episode", account_id="1", guid=guid, watched_s=900.0)
        plays("plex://show/old", 700, 200)
        plays("plex://show/new", 700, 100)
        got = self.store.episode_plays("1", self.now - 124 * 86400)
        self.assertEqual([p["guid"] for p in got], ["plex://show/new"] * 2, "all of its plays: the tag's start may be long ago")

    def test_after_a_long_break_it_starts_anew(self):
        self.watch("2027-01-05")
        self.watch("2027-06-01", episode="e2")
        self.assertEqual(self.live(), [("2027-06-01", "2027-10-01")])

    def test_two_short_sittings_add_up(self):
        self.play(360)
        self.tags.tick(quiet=True)
        self.assertEqual(self.store.tags(), [])
        self.now += 86400
        self.play(360)
        self.tags.tick(quiet=True)
        self.assertEqual(self.live(), [("2027-04-21", "2027-08-21")])
        self.now += 86400
        self.play(360)
        self.tags.tick(quiet=True)
        self.assertEqual(self.live(), [("2027-04-21", "2027-08-21")], "the sum starts again once it counted")

    def test_two_episodes_do_not_add_up(self):
        self.play(360, episode="e1"), self.play(360, episode="e2")
        self.tags.tick(quiet=True)
        self.assertEqual(self.store.tags(), [])

    def test_a_film_or_another_person_starts_nothing(self):
        self.play(3000, kind="movie", guid="plex://movie/m1")
        self.play(3000, account="2")
        self.play(3000, account="t:1")
        self.play(3000, kind="other")
        self.play(3000, guid="")
        self.tags.tick(quiet=True)
        self.assertEqual((self.store.tags(), self.rows), ([], []))

    def test_an_episode_left_paused_starts_nothing(self):
        self.play(0, reached_s=2900)
        self.tags.tick(quiet=True)
        self.assertEqual(self.store.tags(), [])

    def test_the_owners_day_counts(self):
        self.now = datetime(2027, 4, 21, 3, 0, tzinfo=timezone.utc).timestamp()      # still the 20th in New York
        self.tags = Tags(self.store, "1", lambda g, f="": ([A], True), enqueue=self.enqueue, read=self.docs.get,
                         clock=OwnerClock("America/New_York", lambda: self.now), log=self.said.append)
        self.play(1500)
        self.tags.tick(quiet=True)
        self.assertEqual(self.live(), [("2027-04-20", "2027-08-20")])


class Nfo(Base):
    def test_the_nfo_gets_it_when_nobody_watches(self):
        self.play(700)
        self.tags.tick(quiet=False)
        self.assertEqual(self.live(), [("2027-04-20", "2027-08-20")], "the database has it at once")
        self.assertEqual((self.asked, self.rows), ([], []))
        self.tags.tick(quiet=True)
        self.assertEqual(self.docs[A].keeps, [Keep("watching", "2027-04-20", "2027-08-20", "magnet")])

    def test_it_is_written_only_when_the_date_changes(self):
        self.watch("2027-04-20")
        for _ in range(5):
            self.now += 60
            self.tags.tick(quiet=True)
        self.assertEqual((len(self.rows), len(self.asked)), (1, 1))
        self.watch("2027-04-20", episode="e2")
        self.assertEqual(len(self.rows), 1, "the same day")
        self.watch("2027-04-21", episode="e3")
        self.assertEqual(self.docs[A].keeps[0].until, "2027-08-21")

    def test_both_folders_of_a_show_get_it(self):
        self.places[SHOW] = ([A, B], True)
        self.watch("2027-04-20")
        self.assertEqual([len(self.docs[f].keeps) for f in (A, B)], [1, 1])

    def test_it_runs_out_and_leaves_the_nfo(self):
        self.watch("2027-04-20")
        self.now = noon("2027-08-20")
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.docs[A].keeps), 1, "the last day counts")
        self.now = noon("2027-08-21")
        self.tags.tick(quiet=True), self.tags.tick(quiet=True)
        self.assertEqual((self.docs[A].keeps, len(self.rows)), ([], 2))
        self.watch("2027-09-01", episode="e9")
        self.assertEqual(self.docs[A].keeps, [Keep("watching", "2027-09-01", "2028-01-01", "magnet")])

    def test_a_missing_entry_is_put_back_within_a_day(self):
        self.watch("2027-04-20")
        self.assertEqual([t["state"] for t in self.store.tags()], ["queued"])
        self.now += 3600
        self.tags.tick(quiet=True)
        self.assertEqual([t["state"] for t in self.store.tags()], ["in the .nfo"], "seen there")
        self.docs[A].keeps = []
        self.now += 7200
        self.tags.tick(quiet=True)
        self.assertEqual(self.docs[A].keeps, [])
        self.now += 86400
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.docs[A].keeps), 1)

    def test_a_new_folder_gets_it_within_a_day(self):
        self.watch("2027-04-20")
        self.places[SHOW] = ([B], True)             # moved, or renamed
        self.now += 86400
        self.tags.tick(quiet=True)
        self.assertEqual(self.docs[B].keeps[0].until, "2027-08-20")

    def test_thirty_shows_at_once_take_five_a_minute(self):
        for n in range(12):
            self.play(1500, episode=f"n{n}", guid=f"plex://show/n{n}")
        looks = []
        for _ in range(4):
            before = len(self.asked)
            self.tags.tick(quiet=True)
            looks.append(len(self.asked) - before)
            self.now += 60
        self.assertEqual((looks, len({guid for guid, _ in self.asked})), ([5, 5, 2, 0], 12), "the play log runs in the same thread")

    def test_no_folder_is_said_and_tried_again(self):
        self.places[SHOW] = ([], False)
        self.watch("2027-04-20")
        self.assertEqual([(t["state"], t["until"]) for t in self.store.tags()], [("no folder found", "2027-08-20")])
        self.now += 3600
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.asked), 1, "not every minute")
        self.places[SHOW] = ([A], True)
        self.now += 86400
        self.tags.tick(quiet=True)
        self.assertEqual(([t["state"] for t in self.store.tags()], len(self.docs[A].keeps)), (["queued"], 1))

    def test_a_folder_outside_tv_gets_none(self):
        self.places[SHOW] = ([], True)
        self.watch("2027-04-20")
        self.assertEqual((self.live(), self.rows), ([], []))
        self.now += 60
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.asked), 1)

    def test_an_unreadable_nfo_is_left_for_the_next_day(self):
        def read(folder):
            raise ValueError("not XML")
        self.tags.read = read
        self.watch("2027-04-20")
        self.assertEqual((self.rows, [t["state"] for t in self.store.tags()]), ([], ["no .nfo yet"]))

    def test_without_nfo_files_the_database_still_has_it(self):
        tags = Tags(self.store, "1", clock=OwnerClock("", lambda: self.now), log=self.said.append)
        self.play(1500)
        tags.tick(quiet=True)
        self.assertEqual(self.live(), [("2027-04-20", "2027-08-20")])


class Owner(Base):
    def test_the_owner_ends_it_and_the_next_episode_starts_it(self):
        self.watch("2027-04-20")
        self.now += 3600
        self.assertTrue(self.tags.end(SHOW, "watching"))
        self.tags.tick(quiet=True)
        self.assertEqual((self.live(), self.docs[A].keeps), ([], []))
        self.watch("2027-04-22", episode="e2")
        self.assertEqual(self.live(), [("2027-04-22", "2027-08-22")])
        self.assertEqual(self.docs[A].keeps, [Keep("watching", "2027-04-22", "2027-08-22", "magnet")])

    def test_ended_and_watched_again_on_one_day(self):
        self.watch("2027-04-20")
        self.now += 3600
        self.tags.end(SHOW, "watching")
        self.tags.tick(quiet=True)
        self.now += 3600
        self.play(1500, episode="e2")
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.docs[A].keeps), 1)
        self.assertEqual(len({r[2] for r in self.rows}), 3, "three rows, each its own: the queue drops one it had before")

    def test_what_was_under_way_when_it_was_ended_does_not_count(self):
        self.watch("2027-04-20")
        play = self.play(100, episode="e2")
        self.now += 60
        self.tags.end(SHOW, "watching")
        self.store.play_update(play, 2000, 1900, self.now + 1800)
        self.now += 1800
        self.tags.tick(quiet=True)
        self.assertEqual(self.live(), [])

    def test_ending_what_is_not_there(self):
        self.assertFalse(self.tags.end(SHOW, "watching"))

    def test_the_list(self):
        self.store.title_put(SHOW, "show", "Example Show", 2016, "", 45)
        self.watch("2027-04-20")
        self.now += 3600
        self.tags.tick(quiet=True)
        self.assertEqual(self.tags.listed(), [{"guid": SHOW, "title": "Example Show", "reason": "watching", "start": "2027-04-20",
                                               "until": "2027-08-20", "by": "magnet", "state": "in the .nfo", "folders": [A]}])
        self.now = noon("2028-01-01")
        self.tags.tick(quiet=True)
        self.assertEqual(self.tags.listed(), [])

    def test_the_numbers_for_the_import(self):
        self.watch("2027-04-20")
        play = {"kind": "episode", "account_id": "1", "watched_s": 1500, "duration_s": 3000, "episode_guid": "z1", "file": "", "rating_key": "9"}
        plays = [{**play, "guid": SHOW, "at": self.now, "last": self.now}, {**play, "guid": OTHER, "at": self.now - 86400, "last": self.now - 86400},
                 {**play, "guid": "plex://show/old", "at": self.now - 200 * 86400, "last": self.now - 200 * 86400}]
        self.assertEqual(self.tags.preview(plays), (2, 1), "one of them has no folder; the third ran out long ago")
        self.assertEqual(len(self.store.tags()), 1, "nothing is kept")


class Folders(unittest.TestCase):
    """Where a show lies: from Plex, the played file and the ids in the .nfo files, never from a library's name."""

    def setUp(self):
        self.shows = {SHOW: [("50", ["/data/disk2/TV-Shows/Example Show (2016)"])]}
        self.elsewhere = []
        self.f = ShowFolders(self.plex, Paths({"/queue/Disk1": "/vol1", "/queue/Disk2": "/vol2"}, {"/vol1": "/data/disk1", "/vol2": "/data/disk2"}),
                             lambda: Roots(["/queue/Disk2/Movies"], ["/queue/Disk1/TV-Shows", TV]), lambda ids: self.elsewhere if "tvdb://7" in ids else [])

    def plex(self, path):
        if self.shows is None:
            raise OSError("timed out")
        if path.startswith("/library/all?type=2&guid="):
            hits = self.shows.get(path.split("guid=")[1].replace("%3A", ":").replace("%2F", "/"), [])
            return {"Metadata": [{"ratingKey": k} for k, _ in hits]}
        key = path.split("/")[3].split("?")[0]
        return {"Metadata": [{"Guid": [{"id": "tvdb://7"}], "Location": [{"path": p} for p in dict(sum(self.shows.values(), []))[key]]}]}

    def test_plexs_own_folder(self):
        self.assertEqual(self.f(SHOW), ([A], True))

    def test_a_show_in_two_libraries_and_one_more_by_its_ids(self):
        self.shows[SHOW].append(("51", ["/data/disk1/TV-Shows/Example Show (2016)"]))
        self.elsewhere = [A, f"{TV}/Example Show Superfan", "/queue/Disk2/Movies/Example Film (2016)"]
        self.assertEqual(self.f(SHOW), (sorted([A, B, f"{TV}/Example Show Superfan"]), True), "a film can have the same number")

    def test_a_show_that_is_no_tv(self):
        self.shows[SHOW] = [("50", ["/data/disk2/YouTube/A Channel"])]
        self.assertEqual(self.f(SHOW, "/data/disk2/YouTube/A Channel/one.mkv"), ([], True))

    def test_a_file_is_enough_when_plex_does_not_answer_but_not_sure(self):
        self.shows = None
        self.assertEqual(self.f(SHOW, "/data/disk2/TV-Shows/Example Show (2016)/Season 01/e.mkv"), ([A], False))
        self.assertEqual(self.f(SHOW), ([], False))

    def test_unknown_to_plex_or_to_the_maps(self):
        self.assertEqual(self.f(OTHER), ([], False))
        self.shows[SHOW] = [("50", ["/elsewhere/TV/Example Show"])]
        self.assertEqual(self.f(SHOW), ([], False))


class NoEnd(Base):
    def test_a_tag_without_an_end_is_not_taken_out(self):
        self.store.tag_put(SHOW, "keeping", "2027-04-20", "", "viewer")
        self.store.tag_seen(SHOW, "keeping", "in the .nfo", [A], "2027-04-20", 0)
        self.now = noon("2028-04-20")
        self.tags.tick(quiet=True)
        self.assertEqual(self.rows, [])
        self.assertEqual([t["reason"] for t in self.tags.listed()], ["keeping"])
        self.tags.end(SHOW, "keeping")
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.rows), 1, "only the owner ends it")


class MovedHere(Base):
    """One the owner moved to Visiting themselves, a film as well as a show: decider/keeping.py says in which folder it lies."""
    OWN, FILM = "/queue/Disk2/Movies/Example Film (2019)", "/queue/Disk2/movies-automated/Example Film (2019)"

    def setUp(self):
        super().setUp()
        self.docs.update({self.OWN: MovieDoc(), self.FILM: MovieDoc()})

    def moved(self, guid, folder, start="2027-04-20", until="2027-05-20"):
        self.store.tag_put(guid, "moved", start, until, "viewer")
        self.lies(guid, folder)

    def lies(self, guid, folder):
        t = next(t for t in self.store.tags() if (t["guid"], t["reason"]) == (guid, "moved"))
        self.store.tag_seen(guid, "moved", t["state"], [folder], t["told"], 0)

    def test_the_nfo_of_a_film_and_of_a_show_gets_it_and_plex_is_not_asked(self):
        for guid, folder in (("plex://movie/m1", self.OWN), (SHOW, A)):
            self.moved(guid, folder)
        self.tags.tick(quiet=False)
        self.assertEqual(self.rows, [], "somebody watches")
        self.tags.tick(quiet=True)
        for folder in (self.OWN, A):
            self.assertEqual(self.docs[folder].keeps, [Keep("moved", "2027-04-20", "2027-05-20", "viewer")])
        self.assertEqual((self.asked, self.docs[B].keeps), ([], []))
        self.now += 3600
        self.tags.tick(quiet=True)
        self.assertEqual(({t["state"] for t in self.store.tags()}, len(self.rows)), ({"in the .nfo"}, 2))

    def test_it_is_taken_out_where_the_title_lies_when_it_is_over(self):
        self.moved("plex://movie/m1", self.OWN)
        self.tags.tick(quiet=True)
        self.docs[self.FILM].keeps, self.docs[self.OWN].keeps = self.docs[self.OWN].keeps, []        # its folder moved, and the .nfo in it
        self.lies("plex://movie/m1", self.FILM)
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.rows), 1, "it is there already")
        self.now = noon("2027-05-20")
        self.tags.tick(quiet=True)
        self.assertEqual(len(self.docs[self.FILM].keeps), 1, "the last day counts")
        self.now = noon("2027-05-21")
        self.tags.tick(quiet=True)
        self.assertEqual((self.docs[self.FILM].keeps, self.rows[-1][0], self.tags.listed()), ([], self.FILM, []))

    def test_moved_back_and_forth_on_one_day(self):
        for _ in range(3):
            self.moved("plex://movie/m1", self.OWN)
            self.tags.tick(quiet=True)
            self.assertEqual(len(self.docs[self.OWN].keeps), 1)
            self.now += 60
            self.tags.end("plex://movie/m1", "moved")
            self.tags.tick(quiet=True)
            self.assertEqual(self.docs[self.OWN].keeps, [])
            self.now += 60
        self.assertEqual(len({r[2] for r in self.rows}), 6, "the queue drops a row it had before")

    def test_a_show_the_owner_watches_too_has_both(self):
        self.watch("2027-04-20")
        self.moved(SHOW, A)
        self.tags.tick(quiet=True)
        self.assertEqual({k.reason for k in self.docs[A].keeps}, {"watching", "moved"})
        self.tags.end(SHOW, "moved")
        self.tags.tick(quiet=True)
        self.assertEqual([k.reason for k in self.docs[A].keeps], ["watching"])


class Alone(unittest.TestCase):
    def test_the_tag_knows_nothing_of_an_ai(self):
        code = ("import sys, automatic.decider.tag\n"
                "print([m for m in sys.modules if m.startswith('automatic.decider.') and m.rsplit('.', 1)[1] not in ('tag', 'clock')])")
        app = os.path.join(os.path.dirname(__file__), "..", "app")
        out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": app}, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "[]", out.stderr)


if __name__ == "__main__":
    unittest.main()
