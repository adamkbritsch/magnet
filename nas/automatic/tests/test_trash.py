"""The Trash, with the real remover and a stand-in for the library mover, on made-up folders."""
import http.server
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from automatic.api import API, make_handler
from automatic.library_move import Refused
from automatic.nfo.paths import Roots
from automatic.plex_items import PlexItems
from automatic.removals import Removals
from automatic.store import Store
from automatic.trash import DAYS, Trash, without_paths
from test_remover import AT, DAY, rm

TV, AUTO, FILMS = "/queue/Disk2/TV-Shows", "/queue/Disk2/tv-automated", "/queue/Disk3/Movies"
SHOW, FILM = f"{TV}/Quiet Harbor (2019)", f"{FILMS}/Quiet Bay (2015)"
BIN = "/queue/Disk2/magnet-trash"
MASTER = "Quiet Bay (2015) [2160p] HDR10 DV upscaled.mkv"


class Mover:
    """What the Trash asks of the library mover."""

    def __init__(self, disk):
        self.disk, self.jobs, self.asked, self.forgotten = disk, {}, [], []

    def enqueue(self, path, by="", to="library", name=None, files=None, journal=None):
        n = len(self.jobs) + 1
        self.asked.append((path, to, journal))
        dest = f"/{'/'.join(path.split('/')[1:3])}/magnet-trash/{name}" if to == "trash" else self.jobs[journal]["src"]
        self.jobs[n] = {"id": n, "state": "queued", "step": "check", "src": path, "dest": dest, "note": None, "error": None}
        return {"id": n}

    def view(self, n):
        return dict(self.jobs[n]) if n in self.jobs else None

    def forget(self, n):
        self.forgotten.append(n)

    def call_off(self, stays):
        jobs = [j for j in self.jobs.values() if os.path.basename(j["dest"]) in stays]
        if len(jobs) < sum(n is not None for n in stays.values()) or any(j["state"] not in ("queued", "refused") for j in jobs):
            return False
        for j in jobs:
            j.update(state="refused", error="it was taken back")
        return True

    def ends(self, state="moved", error=None):
        for j in self.jobs.values():
            if j["state"] == "queued":
                j.update(state=state, error=error)
                if state == "moved":
                    os.makedirs(os.path.dirname(self.disk(j["dest"])), exist_ok=True)
                    os.rename(self.disk(j["src"]), self.disk(j["dest"]))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for d in ("jobs", "state"):
            os.mkdir(os.path.join(self.tmp, d))
        self.now, self.watching, self.up, self.said = AT, False, True, []
        self.plex, self.docs, self.roots = [TV, AUTO, FILMS], {}, Roots([FILMS], [TV, AUTO])
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.mover = Mover(self.disk)
        self.remover = rm.Remover(*(os.path.join(self.tmp, d) for d in ("jobs", "state", "queue")),
                                  clock=lambda: self.now, log=self.said.append)
        for d in (TV, AUTO, FILMS):
            os.makedirs(self.disk(d))
        self.start()
        self.put(f"{SHOW}/tvshow.nfo")
        for e in (1, 2):
            self.put(f"{SHOW}/Season 01/Quiet Harbor - S01E0{e}.mkv", "x" * 100 * e)
        self.put(f"{FILM}/movie.nfo")
        self.put(f"{FILM}/Quiet Bay (2015).mkv", "film")

    def start(self):
        """The service as it comes up: only what is written down is known."""
        remove = Removals(os.path.join(self.tmp, "jobs"), clock=lambda: self.now, sleep=self.sleep, log=self.said.append)
        paths = SimpleNamespace(to_disk=self.disk, to_plex=lambda p: p.replace("/queue/", "/media/"))
        self.trash = Trash(self.store, paths, lambda: self.roots, self.mover, remove,
                           libraries=self.libraries, streaming=lambda: self.watching, log=self.said.append,
                           clock=lambda: self.now, zone=ZoneInfo("Pacific/Honolulu"), read=self.read)

    def read(self, folder):
        """Its .nfo, where it still is."""
        if not self.there(folder):
            raise OSError(f"nothing at {folder}")
        doc = self.docs.get(os.path.basename(folder))
        if isinstance(doc, Exception):
            raise doc
        return doc

    def libraries(self):
        """The folders Plex's libraries read, as Plex calls them."""
        if isinstance(self.plex, Exception):
            raise self.plex
        return [p.replace("/queue", "/media") for p in self.plex]

    def sleep(self, s):
        self.now += s
        if self.up:
            self.remover.tick()

    def disk(self, path):
        return self.tmp + path

    def runs(self, seconds):
        """So long the service runs, with a look every minute."""
        self.now += seconds
        for key in ("trash.ticked", "decider.week_ticked"):
            self.store.put(key, {"at": self.now, "set": True})

    def put(self, path, text="x"):
        os.makedirs(os.path.dirname(self.disk(path)), exist_ok=True)
        with open(self.disk(path), "w") as f:
            f.write(text)
        return path

    def ask(self, folder=SHOW, do="in", **more):
        return self.trash.answer("POST", {"folder": folder, "do": do, **more})

    def yes(self, folder=SHOW, do="in"):
        code, plan = self.ask(folder, do)
        self.assertEqual((code, plan["state"]), (200, "ask"), plan)
        return self.ask(folder, do, confirm=plan["confirm"])

    def items(self):
        code, got = self.trash.answer("GET", {})
        self.assertEqual(code, 200)
        return got["items"]

    def item(self):
        got = self.items()
        self.assertEqual(len(got), 1, got)
        return got[0]

    def there(self, path):
        return os.path.exists(self.disk(path))

    def in_the_trash(self, folder=SHOW):
        self.assertEqual(self.yes(folder)[0], 202)
        self.mover.ends()
        self.trash.tick()
        return next(i["folder"] for i in self.items() if i["from"] == folder)

    def attention(self):
        return " ".join(f"{a['title']} {a['detail']}" for a in (self.store.get("attention.posted") or {}).values())


class PutIn(Base):
    def test_it_asks_with_the_title_and_its_size_and_changes_nothing(self):
        code, plan = self.ask()
        self.assertEqual((code, plan["state"], plan["title"], plan["days"]), (200, "ask", "Quiet Harbor (2019)", 30))
        self.assertEqual(plan["folders"], [{"folder": SHOW, "files": 3, "bytes": 301}])
        self.assertEqual((plan["bytes"], plan["warnings"], self.mover.asked, self.items()), (301, [], [], []))

    def test_the_owners_yes_moves_it_and_the_list_is_from_that_moment(self):
        self.put(f"{SHOW}/.plexmatch")
        self.put(f"{SHOW}/Season 01/@eaDir/thumb.jpg")
        self.put(f"{SHOW}/Season 01/.DS_Store")
        self.assertEqual(self.yes()[0], 202)
        self.assertEqual((self.item()["state"], self.mover.asked), ("moving", [(SHOW, "trash", None)]))
        self.assertEqual((self.item()["by"], self.item()["reason"]), ("you", ""))
        self.now += 7200                                # it waited for a stream
        self.mover.ends()
        self.trash.tick()
        item = self.item()
        self.assertEqual((item["state"], item["folder"], item["from"]), ("in", f"{BIN}/Quiet Harbor (2019) #1", SHOW))
        self.assertEqual((item["until"] - item["at"], item["at"]), (DAYS * DAY, self.now))
        self.assertEqual((item["files"], item["bytes"]), (4, 302))

    def test_a_restart_before_the_mover_heard_of_the_owners_yes(self):
        self.put(f"{AUTO}/Quiet Harbor (2019)/Season 02/a.mkv")
        with mock.patch.object(self.mover, "enqueue", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.yes()
        self.assertEqual([i["from"] for i in self.store.get("trash.items")], [SHOW, f"{AUTO}/Quiet Harbor (2019)"], "both are written down first")
        self.start()
        self.trash.tick()
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(([i["state"] for i in self.items()], len(self.mover.asked)), (["in", "in"], 2))

    def test_a_restart_while_the_mover_does_not_answer(self):
        with mock.patch.object(self.mover, "enqueue", side_effect=OSError("no answer")):
            self.assertEqual(self.yes()[0], 202, "it is written down, and goes when the mover answers")
            self.start()
            self.trash.tick()
        self.assertEqual([(i["state"], i["move"]) for i in self.trash.items()], [("moving", None)])
        self.trash.tick()
        self.mover.ends()
        self.trash.tick()
        self.assertEqual((self.item()["state"], len(self.mover.asked)), ("in", 1))

    def test_what_the_mover_refuses_at_once_leaves_nothing_behind(self):
        with mock.patch.object(self.mover, "enqueue", side_effect=Refused("not this one")):
            self.assertEqual((self.yes(), self.items()), ((409, {"error": "not this one"}), []))
        self.start()
        self.trash.tick()
        self.assertEqual((self.items(), self.mover.asked), ([], []))

    def test_without_the_right_yes_it_only_asks_again(self):
        _, plan = self.ask()
        for wrong in (True, "yes", "", None, 1):
            self.assertEqual(self.ask(confirm=wrong)[1]["state"], "ask", wrong)
        self.put(f"{SHOW}/Season 01/Quiet Harbor - S01E03.mkv")
        code, again = self.ask(confirm=plan["confirm"])
        self.assertEqual((code, again["state"], again["folders"][0]["files"]), (200, "ask", 4), "the owner has not seen this one")
        self.assertEqual(self.mover.asked, [])

    def test_a_yes_to_one_thing_is_no_yes_to_another(self):
        folder = self.in_the_trash()
        now = self.ask(folder, "now")[1]["confirm"]
        self.assertEqual(self.ask(FILM, confirm=now)[1]["state"], "ask")
        self.assertNotEqual(now, self.ask(FILM)[1]["confirm"])

    def test_one_yes_covers_every_copy_it_named(self):
        twin = f"{AUTO}/Quiet Harbor (2019)"
        self.put(f"{twin}/Season 02/Quiet Harbor - S02E01.mkv", "x" * 50)
        _, plan = self.ask()
        self.assertEqual([f["folder"] for f in plan["folders"]], [SHOW, twin])
        self.assertEqual(plan["bytes"], 351)
        self.yes()
        self.assertEqual([a[0] for a in self.mover.asked], [SHOW, twin])
        self.assertEqual(len(self.items()), 2)

    def test_only_a_title_in_a_library_folder_can_go(self):
        self.put(f"{AUTO}/Kept Show (2001)/a.mkv")
        os.makedirs(self.disk(f"{TV}/Empty (2000)/Season 01"))
        for folder in (TV, f"{SHOW}/Season 01", "/queue/Disk2/Other/Thing", f"{TV}/../Other/Thing",
                       "", f"{BIN}/Quiet Harbor (2019)", f"{TV}/.", f"{TV}/.."):
            with self.subTest(folder):
                code, got = self.ask(folder)
                self.assertEqual(code, 409)
                self.assertIn("only a title's own folder", got["error"])
        self.assertIn("no such folder", self.ask(f"{TV}/Nobody (2000)")[1]["error"])
        self.assertIn("nothing in it", self.ask(f"{TV}/Empty (2000)")[1]["error"])
        self.assertEqual(self.ask(f"{SHOW}/")[0], 200, "a slash at the end is no other folder")

    def test_a_link_is_not_for_the_trash(self):
        os.symlink(self.disk(FILM), self.disk(f"{SHOW}/Season 02"))
        code, got = self.ask()
        self.assertEqual(code, 409)
        self.assertIn("Season 02", got["error"])
        os.symlink(self.disk(FILM), self.disk(f"{TV}/Linked (2001)"))
        self.assertEqual(self.ask(f"{TV}/Linked (2001)")[0], 409)

    def test_the_owners_own_upscale_is_said(self):
        self.assertEqual(self.ask(FILM)[1]["warnings"], [])
        self.put(f"{FILM}/Quiet Bay (2015) [2160p Upscaled].mkv")       # somebody else's
        self.assertEqual(self.ask(FILM)[1]["warnings"], [])
        self.put(f"{FILM}/{MASTER}")
        self.assertEqual(self.ask(FILM)[1]["warnings"],
                         ["This is your own upscale. Once it's deleted, it has to be made again."])

    def test_nothing_goes_in_where_plex_would_still_show_it(self):
        for above in ("/queue/Disk2", BIN, f"{BIN}/Sub", "/queue"):
            self.plex = [FILMS, above]
            code, got = self.ask()
            self.assertEqual(code, 409, above)
            self.assertIn("Plex", got["error"])
        self.assertIn("Plex", self.trash.answer("GET", {})[1]["off"])
        self.assertEqual(self.ask(FILM)[0], 409, "that one is above every volume")
        self.plex = [FILMS, "/queue/Disk2"]
        self.assertEqual(self.ask(FILM)[0], 200, "the other volume's is fine")
        self.plex = [TV, AUTO, FILMS]
        _, plan = self.ask()
        self.plex = ["/queue/Disk2"]
        self.assertEqual(self.ask(confirm=plan["confirm"])[0], 409, "looked at again with the owner's yes")
        self.assertEqual(self.mover.asked, [])

    def test_two_languages_in_one_subtitle_file_are_said(self):
        self.put(f"{FILM}/Quiet Bay (2015).idx", "id: en, index: 0\nid: fr, index: 1\n")
        self.assertIn("subtitle", " ".join(self.ask(FILM)[1]["warnings"]))
        self.put(f"{FILM}/Quiet Bay (2015).idx", "id: en, index: 0\n")
        self.assertEqual(self.ask(FILM)[1]["warnings"], [])

    def test_a_folder_it_cannot_read_does_not_go(self):
        inside = self.disk(f"{SHOW}/Season 01")
        os.chmod(inside, 0)
        self.addCleanup(os.chmod, inside, 0o755)
        code, got = self.ask()
        self.assertEqual(code, 409)
        self.assertIn("can't be read", got["error"])

    def test_when_plex_does_not_say_nothing_goes_in(self):
        self.plex = OSError("away")
        code, got = self.ask()
        self.assertEqual(code, 409)
        self.assertIn("Plex", got["error"])
        self.assertEqual(self.trash.answer("GET", {})[0], 200, "what is in it is shown all the same")

    def test_asking_twice_is_one_move(self):
        self.yes()
        code, got = self.ask()
        self.assertEqual(code, 409)
        self.assertIn("on its way", got["error"])
        self.assertEqual(len(self.mover.asked), 1)

    def test_a_move_that_did_not_work_is_told_and_leaves_it_alone(self):
        self.yes()
        self.mover.ends("refused", "a file came that the owner has not seen")
        self.trash.tick()
        item = self.item()
        self.assertEqual((item["state"], item["why"]), ("not moved", "a file came that the owner has not seen"))
        self.assertTrue(self.there(SHOW))
        self.yes()
        self.assertEqual(self.item()["state"], "moving", "asked again, the old note is gone")
        self.mover.ends("refused", "no")
        self.trash.tick()
        self.runs(40 * DAY)
        self.trash.tick()
        self.assertEqual((self.items(), self.there(SHOW)), ([], True))
        self.assertEqual(self.ask()[0], 200, "the owner can ask again")

    def test_a_mover_that_says_no_at_once(self):
        def no(*a, **k):
            raise Refused("not this one")
        self.mover.enqueue = no
        code, got = self.yes()
        self.assertEqual((code, got["error"], self.items()), (409, "not this one", []))


    def test_when_one_of_two_copies_is_refused_the_other_is_still_shown(self):
        twin, enqueue = f"{AUTO}/Quiet Harbor (2019)", self.mover.enqueue
        self.put(f"{twin}/Season 02/Quiet Harbor - S02E01.mkv")

        def picky(path, *a, **k):
            if path == twin:
                raise Refused("not this one")
            return enqueue(path, *a, **k)
        self.mover.enqueue = picky
        self.assertEqual(self.yes()[0], 202)
        self.assertEqual([(i["from"], i["state"], i["why"]) for i in self.items()],
                         [(SHOW, "moving", ""), (twin, "not moved", "not this one")])


class CalledOff(Base):
    """What waits for the mover can be stopped, whole or not at all."""
    TWIN = f"{AUTO}/Quiet Harbor (2019)"

    def both(self):
        self.put(f"{self.TWIN}/Season 02/Quiet Harbor - S02E01.mkv")
        self.assertEqual(self.yes()[0], 202)

    def test_one_that_waits_stays_where_it_is(self):
        self.yes()
        self.assertEqual(self.ask(SHOW, "stop"), (200, {"state": "called off", "title": "Quiet Harbor (2019)"}))
        self.mover.ends()
        self.trash.tick()
        self.start()
        self.trash.tick()
        self.assertEqual((self.items(), self.there(SHOW), len(self.mover.asked)), ([], True, 1))
        self.assertEqual(self.yes()[0], 202, "and the owner can send it again")

    def test_every_folder_of_that_yes(self):
        for folder in (SHOW, self.TWIN):
            with self.subTest(folder):
                self.both()
                self.assertTrue(self.trash.call_off(folder))
                self.assertEqual((self.items(), [j["state"] for j in self.mover.jobs.values()]), ([], ["refused"] * len(self.mover.jobs)))

    def test_when_one_of_them_has_begun_nothing_is_stopped(self):
        for state in ("running", "moved"):
            with self.subTest(state):
                self.setUp()
                self.both()
                self.mover.jobs[2]["state"] = state
                self.assertFalse(self.trash.call_off(SHOW))
                code, got = self.ask(SHOW, "stop")
                self.assertEqual((code, got["error"]), (409, "it can't be stopped any more: once it is in the Trash, use Put Back there"))
                self.assertEqual(([i["state"] for i in self.items()], self.mover.jobs[1]["state"]), (["moving", "moving"], "queued"))

    def test_one_that_did_not_go_does_not_hold_up_the_other(self):
        for state in ("refused", "failed"):
            with self.subTest(state):
                self.setUp()
                self.both()
                self.mover.jobs[2].update(state=state, error="a file is open")
                self.trash.tick()
                self.assertTrue(self.trash.call_off(SHOW))
                self.assertEqual((self.items(), self.mover.jobs[1]["state"]), ([], "refused"))

    def test_nothing_waits(self):
        code, got = self.ask(SHOW, "stop")
        self.assertEqual((code, got["error"]), (409, "nothing of it waits for the Trash"))
        self.assertFalse(self.trash.call_off(SHOW))
        self.assertFalse(self.trash.call_off(""))
        folder = self.in_the_trash()
        self.assertEqual([self.ask(f, "stop")[0] for f in (SHOW, folder)], [409, 409])
        self.assertFalse(self.trash.call_off(SHOW))
        self.assertEqual(self.item()["state"], "in")

    def test_another_title_that_waits_goes_on(self):
        self.yes()
        self.yes(FILM)
        self.assertTrue(self.trash.call_off(SHOW))
        self.mover.ends()
        self.trash.tick()
        self.assertEqual([(i["from"], i["state"]) for i in self.items()], [(FILM, "in")])

    def test_one_the_mover_has_not_heard_of(self):
        """It may have heard of it all the same: the answer was lost, or a restart came in between."""
        for heard in (False, True):
            with self.subTest(heard):
                self.setUp()
                enqueue = self.mover.enqueue

                def lost(*a, **k):
                    if heard:
                        enqueue(*a, **k)
                    raise KeyboardInterrupt
                with mock.patch.object(self.mover, "enqueue", lost), self.assertRaises(KeyboardInterrupt):
                    self.yes()
                self.assertTrue(self.trash.call_off(SHOW))
                self.assertEqual((self.items(), [j["state"] for j in self.mover.jobs.values()]), ([], ["refused"] * heard))

    def test_one_the_mover_no_longer_knows_may_have_gone(self):
        self.yes()
        self.mover.jobs.clear()
        self.assertFalse(self.trash.call_off(SHOW))
        self.assertEqual(self.item()["state"], "moving")


class TwoOfOneName(Base):
    """Folders of one name are one title, unless their .nfo files say that they are two."""

    def warnings(self, *docs):
        twin = f"{AUTO}/Quiet Harbor (2019)"
        self.put(f"{twin}/b.mkv")
        with mock.patch.object(self.trash, "read", dict(zip((SHOW, twin), docs)).get):
            return self.ask()[1]["warnings"]

    def test_two_different_ones_are_told(self):
        self.assertEqual(self.warnings(SimpleNamespace(title="Quiet Harbor", year=2019), SimpleNamespace(title="Quiet Harbor", year=1996)),
                         ["Two different titles have folders of this name: Quiet Harbor (2019) in TV-Shows on Disk2, and Quiet Harbor (1996) in tv-automated on Disk2. A yes is to both."])
        self.assertEqual(self.warnings(SimpleNamespace(title="Quiet Harbor", year=None), SimpleNamespace(title="Old Harbour", year=None)),
                         ["Two different titles have folders of this name: Quiet Harbor in TV-Shows on Disk2, and Old Harbour in tv-automated on Disk2. A yes is to both."])

    def test_the_same_one_or_one_that_nobody_knows(self):
        one = SimpleNamespace(title="Quiet Harbor", year=2019)
        for docs in ((one, one), (one, None), (None, None), (one, SimpleNamespace(title="", year=None))):
            self.assertEqual(self.warnings(*docs), [])


class ItsNfo(Base):
    def test_it_may_be_written_to_between_the_question_and_the_yes(self):
        plan = self.ask()[1]
        self.put(f"{SHOW}/tvshow.nfo", "a new line")
        self.assertEqual(self.ask(confirm=plan["confirm"])[0], 202)
        plan = self.ask(FILM)[1]
        self.put(f"{FILM}/more.nfo", "no title's own")
        self.assertEqual(self.ask(FILM, confirm=plan["confirm"])[1]["state"], "ask")

    def test_another_file_of_the_same_size_is_another_file(self):
        plan = self.ask(FILM)[1]
        os.utime(self.disk(f"{FILM}/Quiet Bay (2015).mkv"), (5, 5))
        self.assertEqual(self.ask(FILM, confirm=plan["confirm"])[1]["state"], "ask")


class DeleteNow(Base):
    """It is for good, so the owner sees each file first, and the owner's yes is to these files."""

    def test_the_question_names_each_file(self):
        folder = self.in_the_trash()
        one, = self.ask(folder, "now")[1]["folders"]
        self.assertEqual(one, {"folder": folder, "files": 3, "bytes": 301, "list": [
            {"path": f"{folder}/Season 01/Quiet Harbor - S01E01.mkv", "size": 100}, {"path": f"{folder}/Season 01/Quiet Harbor - S01E02.mkv", "size": 200},
            {"path": f"{folder}/tvshow.nfo", "size": 1}]})
        self.assertIs(self.trash.view()["lists"], True, "by which the app knows that it does")
        self.assertNotIn("list", self.ask(FILM)[1]["folders"][0], "only a delete's question has it")

    def test_a_changed_file_gives_a_new_question(self):
        folder = self.in_the_trash()
        seen = {self.ask(folder, "now")[1]["confirm"]}
        self.assertEqual({self.ask(folder, "now")[1]["confirm"]}, seen, "the same as long as nothing changes")
        for n, change in enumerate((lambda: self.put(f"{folder}/a.srt"), lambda: self.put(f"{folder}/a.srt", "xx"), lambda: self.put(f"{folder}/tvshow.nfo", "more"),
                                    lambda: os.rename(self.disk(f"{folder}/a.srt"), self.disk(f"{folder}/b.srt")), lambda: os.remove(self.disk(f"{folder}/b.srt"))), 2):
            change()
            seen.add(self.ask(folder, "now")[1]["confirm"])
            self.assertEqual(len(seen), n)

    def test_the_old_yes_deletes_nothing(self):
        folder = self.in_the_trash()
        plan = self.ask(folder, "now")[1]
        self.put(f"{folder}/Season 01/new.mkv")
        code, again = self.ask(folder, "now", confirm=plan["confirm"])
        self.assertEqual((code, again["state"], [f["path"] for f in again["folders"][0]["list"]][2]), (200, "ask", f"{folder}/Season 01/new.mkv"))
        self.trash.tick()
        self.assertEqual((self.there(folder), self.item()["state"]), (True, "in"))
        self.assertEqual(self.ask(folder, "now", confirm=again["confirm"])[0], 202)


class OneAtATime(Base):
    def test_nothing_happens_between_two_questions(self):
        other = threading.Thread(target=self.trash.items)
        with self.trash.asking():
            other.start()
            other.join(0.2)
            self.assertTrue(other.is_alive(), "it waits for its turn")
        other.join(5)
        self.assertFalse(other.is_alive())

    def test_put_back_in_the_moment_it_is_deleted(self):
        """Whoever comes first: never both a way back and a delete."""
        folder, got = self.in_the_trash(), []
        self.yes(folder, "now")
        back = threading.Thread(target=lambda: got.append(self.ask(folder, "back")[0]))

        def looks():                                    # the last look before the delete takes its time
            back.start()
            back.join(0.2)
            return False
        with mock.patch.object(self.trash, "streaming", looks):
            self.trash.tick()
        back.join(5)
        self.assertEqual((got, [to for _, to, _ in self.mover.asked]), ([409], ["trash"]))

    def test_one_that_is_on_its_way_is_not_sent_twice(self):
        plan = self.ask()[1]
        self.ask(confirm=plan["confirm"])
        self.assertEqual(self.ask(confirm=plan["confirm"]), (409, {"error": "it is on its way already"}))
        self.assertEqual((len(self.items()), len(self.mover.asked)), (1, 1))

    def test_one_that_did_not_go_and_is_sent_again_is_there_once(self):
        self.yes()
        self.mover.ends("refused", "a file is open")
        self.trash.tick()
        self.assertEqual(self.item()["state"], "not moved")
        self.yes()
        self.assertEqual(self.item()["state"], "moving")


class OnTheDisk(Base):
    """When the mover no longer knows a move, or a folder is gone, the disk says what became of it."""
    PLACE = f"{BIN}/Quiet Harbor (2019) #1"

    def forgets(self, there=False, home=True):
        """there, home: whether the title is in the Trash, and where it was."""
        self.mover.jobs.clear()
        os.makedirs(self.disk(BIN), exist_ok=True)
        if there:
            shutil.copytree(self.disk(SHOW), self.disk(self.PLACE))
        if not home:
            shutil.rmtree(self.disk(SHOW))
        self.start()
        self.trash.tick()

    def test_it_has_arrived(self):
        self.yes()
        self.forgets(there=True, home=False)
        item = self.item()
        self.assertEqual((item["state"], item["folder"], item["until"] - self.now), ("in", self.PLACE, DAYS * DAY))
        self.assertEqual([e["title"] for e in self.trash.departed()["titles"]], ["Quiet Harbor"])

    def test_the_mover_was_told_twice_and_says_that_there_is_no_such_folder(self):
        """A cut came after the mover heard of it and before the Trash wrote down which move it is."""
        self.yes()
        self.mover.ends()
        item = self.trash._items[0]
        item["move"] = None
        self.trash._save()
        with mock.patch.object(self.mover, "ends"):
            self.start()
        self.mover.jobs[2].update(state="refused", error="there is no such folder")
        self.trash.tick()
        self.assertEqual((self.item()["state"], self.item()["folder"]), ("in", self.PLACE))

    def test_it_did_not_go(self):
        self.yes()
        self.forgets()
        self.assertEqual((self.item()["state"], self.item()["why"], self.item()["folder"]), ("not moved", "nobody knows what became of its move", None))

    def test_both_places_have_it(self):
        self.yes()
        self.forgets(there=True)
        item = self.item()
        self.assertEqual((item["state"], item["folder"], item["why"]), ("stopped", self.PLACE, "a folder of it is in the Trash, and one is where it was"))
        self.assertIn("Quiet Harbor", self.attention())
        self.runs(400 * DAY)
        self.trash.tick()
        self.assertTrue(self.there(self.PLACE), "nothing happens to it by itself")

    def test_no_place_has_it(self):
        self.yes()
        self.forgets(home=False)
        self.assertEqual((self.item()["state"], self.item()["why"]), ("stopped", "it is neither where it was nor in the Trash"))
        self.trash.tick()
        self.assertEqual((self.items(), self.store.events()[0]["message"]), ([], "Quiet Harbor: its folder is not there any more"))

    def back(self):
        self.ask(self.in_the_trash(), "back")

    def test_it_is_home(self):
        self.back()
        os.rename(self.disk(self.PLACE), self.disk(SHOW))
        self.forgets()
        self.assertEqual((self.items(), self.trash.came_home(), self.trash.departed()["titles"]), ([], [SHOW], []))
        self.assertEqual(self.store.events()[0]["message"], "Quiet Harbor: put back")

    def test_it_did_not_come_home(self):
        self.back()
        self.mover.jobs.clear()
        self.trash.tick()
        self.assertEqual((self.item()["state"], self.item()["why"]), ("stopped", "it could not be put back: nobody knows what became of its move"))
        self.assertEqual(self.trash.came_home(), [])

    def test_while_its_volume_is_away_nobody_can_say(self):
        for do in (self.yes, self.back):
            with self.subTest(do.__name__):
                self.setUp()
                do()
                state = self.item()["state"]
                self.mover.jobs.clear()
                os.rename(self.disk("/queue/Disk2"), self.disk("/away"))
                self.trash.tick()
                self.assertEqual((self.item()["state"], self.item()["why"]), (state, "its volume is not there now"))

    def test_a_folder_the_owner_took_out_of_the_trash_themselves(self):
        """It may be one that waits for the owner: Delete now, Put Back and the next look all say so and let it go."""
        gone = "its folder is not there any more"
        for stopped in (False, True):
            for do in ("now", "back", ""):
                with self.subTest(do, stopped=stopped):
                    self.setUp()
                    folder = self.in_the_trash()
                    if stopped:
                        self.trash._stop(self.trash._items[0], "a.mkv is not as it was")
                    shutil.rmtree(self.disk(folder))
                    if do:
                        self.assertEqual(self.ask(folder, do), (409, {"error": gone}))
                    else:
                        self.trash.tick()
                    self.assertEqual((self.items(), self.attention(), self.mover.forgotten), ([], "", [1]))
                    self.assertEqual(self.store.events()[0]["message"], f"Quiet Harbor: {gone}")
                    self.assertEqual(self.trash.came_home(), [])

    def test_a_folder_the_owner_put_back_themselves(self):
        folder = self.in_the_trash()
        os.rename(self.disk(folder), self.disk(SHOW))
        self.trash.tick()
        self.assertEqual((self.items(), self.trash.came_home(), self.store.events()[0]["message"]), ([], [SHOW], "Quiet Harbor: put back"))

    def test_an_empty_folder_in_the_place_of_a_volume_is_none(self):
        """While a volume isn't mounted, an empty magnet-trash can lie in its place."""
        folder = self.in_the_trash()
        self.runs(DAYS * DAY + 60)
        os.rename(self.disk("/queue/Disk2"), self.disk("/away"))
        os.makedirs(self.disk(BIN))
        self.trash.tick()
        self.assertEqual((self.item()["state"], self.item()["why"], self.mover.forgotten), ("deleting", "its volume is not there now", []))
        for do in ("now", "back"):
            self.assertEqual(self.ask(folder, do), (409, {"error": "its volume is not there now"}))
        shutil.rmtree(self.disk("/queue/Disk2"))
        os.rename(self.disk("/away"), self.disk("/queue/Disk2"))
        self.trash.tick()
        self.assertEqual((self.there(folder), self.items(), self.store.events()[0]["message"]), (False, [], "Quiet Harbor: deleted for good"))

    def test_a_disk_that_gives_no_answer_says_nothing(self):
        folder, lstat = self.in_the_trash(), os.lstat

        def fails(path, *a, **k):
            if str(path) == self.disk(folder):
                raise OSError(5, "Input/output error", path)
            return lstat(path, *a, **k)
        with mock.patch("os.lstat", fails):
            self.trash.tick()
        self.assertEqual(self.item()["state"], "in")

    def test_what_the_remover_ended_during_a_restart_was_deleted_for_good(self):
        folder = self.in_the_trash()
        self.yes(folder, "now")

        def stops(*a):
            shutil.rmtree(self.disk(folder))
            raise KeyboardInterrupt
        with mock.patch.object(self.trash, "remove", stops), self.assertRaises(KeyboardInterrupt):
            self.trash.tick()
        self.put(f"{SHOW}/Season 01/a.mkv")             # the owner has it anew
        self.start()
        self.trash.tick()
        self.assertEqual((self.items(), self.store.events()[0]["message"], self.trash.came_home()), ([], "Quiet Harbor: deleted for good", []))

    def test_a_volume_that_goes_while_the_remover_works(self):
        folder = self.in_the_trash()
        self.yes(folder, "now")

        def goes(*a):
            os.rename(self.disk("/queue/Disk2"), self.disk("/away"))
            return {"state": "refused", "why": ["there is no such folder"], "removed": []}
        with mock.patch.object(self.trash, "remove", goes):
            self.trash.tick()
        self.assertEqual((self.item()["state"], self.mover.forgotten), ("stopped", []))

    def test_one_the_remover_did_not_delete_and_the_owner_did(self):
        folder = self.in_the_trash()
        self.yes(folder, "now")
        self.up = False
        self.trash.tick()
        self.assertEqual(self.item()["state"], "deleting")
        shutil.rmtree(self.disk(folder))
        self.trash.tick()
        self.assertEqual((self.items(), self.store.events()[0]["message"]), ([], "Quiet Harbor: its folder is not there any more"))


class EachForItself(Base):
    """What goes wrong with one title holds up no other."""

    def test_a_move_that_raises(self):
        film = self.in_the_trash(FILM)
        self.yes()
        self.runs(DAYS * DAY + 60)
        view = self.mover.view
        with mock.patch.object(self.mover, "view", lambda n: view(n) if n == 1 else (_ for _ in ()).throw(OSError(5, "Input/output error"))):
            self.trash.tick()
        self.assertEqual((self.there(film), [(i["from"], i["state"]) for i in self.items()]), (False, [(SHOW, "moving")]))
        self.assertIn("Input/output error", self.said[-1] + " ".join(self.said))

    def test_a_delete_that_raises(self):
        for f in (SHOW, FILM):
            self.in_the_trash(f)
        self.runs(DAYS * DAY + 60)
        remove = self.trash.remove
        with mock.patch.object(self.trash, "remove", lambda folder, files: remove(folder, files) if "Bay" in folder else 1 / 0):
            self.trash.tick()
        self.assertEqual([(i["from"], i["state"]) for i in self.items()], [(SHOW, "deleting")])

    def test_a_yes_that_cannot_be_written_down_is_none(self):
        plan, put = self.ask()[1], self.store.put

        def full(key, value):
            if key == "trash.items":
                raise RuntimeError("the disk is full")
            put(key, value)
        with mock.patch.object(self.store, "put", full), self.assertRaises(RuntimeError):
            self.ask(confirm=plan["confirm"])
        self.trash.tick()
        self.assertEqual((self.items(), self.mover.asked), ([], []))


class NoPaths(Base):
    """What its owner reads has no path of the disk in it."""

    def test_a_folder_that_cannot_be_read_now(self):
        plan = self.ask()[1]
        with mock.patch("automatic.trash.exact_files", side_effect=FileNotFoundError(2, "No such file or directory", self.disk(f"{SHOW}/a.mkv"))):
            for body in ({"do": "in"}, {"do": "in", "confirm": plan["confirm"]}):
                self.assertEqual(self.trash.answer("POST", {"folder": SHOW, **body}), (409, {"error": "its folder can't be read now"}))
        self.assertIn("a.mkv", self.said[-1], "the log says which")
        self.assertEqual(self.items(), [])

    def test_the_view_when_nothing_answers(self):
        self.plex = OSError(2, "No such file or directory", "/media/Disk2/TV-Shows")
        self.assertEqual(self.trash.view()["off"], "Plex does not say which folders it reads: [Errno 2] No such file or directory: TV-Shows")
        with mock.patch.object(self.trash, "roots", side_effect=OSError(2, "No such file or directory", "/config/a.json")):
            code, got = self.trash.answer("GET", None)
        self.assertEqual((code, got["off"]), (200, "which library folders there are can't be read now"))

    def test_a_path_in_the_middle_of_a_sentence(self):
        for text, plain in (("there is no folder at /queue/Disk2/TV-Shows/Quiet Harbor (2019) now", "there is no folder at Quiet Harbor (2019) now"),
                            ("/queue/Disk2/a b/new.mkv is in the folder", "new.mkv is in the folder"),
                            ("OSError: '/queue/a/b.mkv'; Season 01/c.mkv changed", "OSError: b.mkv; c.mkv changed"),
                            ("nothing to see here", "nothing to see here")):
            self.assertEqual(without_paths(text), plain)


class CameHome(Base):
    def test_each_folder_until_somebody_saw_to_it(self):
        self.put(f"{AUTO}/Quiet Harbor (2019)/b.mkv")
        self.yes()
        self.mover.ends()
        self.trash.tick()
        for item in self.items():
            self.assertEqual(self.ask(item["folder"], "back")[0], 202)
        self.assertEqual(self.trash.came_home(), [])
        self.mover.ends()
        self.trash.tick()
        self.start()
        self.assertEqual(self.trash.came_home(), [SHOW, f"{AUTO}/Quiet Harbor (2019)"])
        self.trash.stays_now(SHOW)
        self.trash.stays_now(SHOW)
        self.start()
        self.assertEqual(self.trash.came_home(), [f"{AUTO}/Quiet Harbor (2019)"])

    def test_nobody_asks_for_ever(self):
        self.yes()
        self.ask(SHOW, "stop")
        self.assertEqual(self.trash.came_home(), [SHOW])
        self.runs(56 * DAY)
        self.trash.tick()
        self.assertEqual(self.trash.came_home(), [])


class OnlyWhileItRuns(Base):
    """The thirty days are days in which the service ran and its clock was set: the time to have a title put back."""

    def left(self):
        return self.item()["until"] - self.now

    def test_the_service_was_off(self):
        self.in_the_trash()
        until = self.item()["until"]
        self.now += 3600
        self.trash.tick()
        self.assertEqual(self.item()["until"], until, "one look an hour is enough")
        for away in (40 * DAY, 3601):
            left = self.left()
            self.now += away
            self.start()
            self.trash.tick()
            self.assertEqual((self.item()["state"], self.left()), ("in", left))
            self.trash.tick()
            self.assertEqual(self.left(), left, "once")

    def test_it_is_deleted_all_the_same(self):
        folder = self.in_the_trash()
        self.now += 40 * DAY
        self.trash.tick()
        for hour in range(DAYS * 24):
            self.assertTrue(self.there(folder), hour)
            self.now += 3600
            self.trash.tick()
        self.assertEqual((self.there(folder), self.items()), (False, []))

    def test_a_clock_that_jumps_ahead_and_comes_back(self):
        self.in_the_trash()
        self.now += 31 * DAY
        self.trash.tick()
        until = self.item()["until"]
        self.assertEqual(until - self.now, DAYS * DAY)
        for back in (31 * DAY, 400 * DAY):
            self.now -= back
            self.trash.tick()
            self.assertEqual((self.item()["state"], self.item()["until"]), ("in", until), "never earlier")

    def test_a_clock_that_was_not_set(self):
        """The NAS comes up in 1970, for ten minutes, a second time an hour long."""
        self.in_the_trash()
        for minutes in (10, 60):
            right, left = self.now, self.left()
            self.now = 60
            for _ in range(minutes):
                self.now += 60
                self.trash.tick()
            self.now = right + 60 * minutes
            self.trash.tick()
            self.assertEqual((self.item()["state"], self.left()), ("in", left))
        until = self.item()["until"]
        self.now = 60
        self.trash.tick()
        self.now = right - 5 * DAY                      # and is set to an earlier day than it had
        self.trash.tick()
        self.assertEqual(self.item()["until"], until)

    def test_it_came_while_the_clock_was_not_set(self):
        right, self.now = self.now, 60
        self.start()
        self.in_the_trash()
        self.assertEqual(self.trash.view()["items"][0]["until"], None, "nobody knows the day yet")
        self.assertEqual(self.store.events()[0]["message"], "Quiet Harbor: in the Trash for 30 days")
        self.now += 40 * DAY
        self.trash.tick()
        self.assertEqual(self.item()["state"], "in", "and it is nobody's day")
        self.now = right
        self.trash.tick()
        self.assertEqual((self.item()["at"], self.left(), self.trash.view()["items"][0]["until"]), (right, DAYS * DAY, right + DAYS * DAY))

    def test_a_cut_after_the_dates_and_before_the_look_is_written(self):
        self.in_the_trash()
        self.now += 40 * DAY
        put, cut = self.store.put, lambda key, value: put(key, value) if key != "trash.ticked" else self.fail("cut")
        with mock.patch.object(self.store, "put", cut), self.assertRaises(AssertionError):
            self.trash.tick()
        self.start()
        self.trash.tick()
        self.assertGreaterEqual(self.left(), DAYS * DAY, "later still, and never too early")

    def test_what_it_has_from_before_it_wrote_down_its_looks(self):
        self.in_the_trash()
        self.in_the_trash(FILM)
        self.trash._items[1]["until"] = self.now + 50 * DAY
        self.trash._save()
        self.store.put("trash.ticked", None)
        self.now += 40 * DAY
        self.start()
        self.trash.tick()
        self.assertEqual([i["until"] - self.now for i in self.items()], [DAYS * DAY, 10 * DAY], "how long it was off, nobody knows")

    def test_what_came_home_is_remembered_as_long(self):
        self.yes()
        self.ask(SHOW, "stop")
        self.trash.tick()
        self.now += 60 * DAY
        self.trash.tick()
        self.assertEqual(self.trash.came_home(), [SHOW])


class Leaves(Base):
    def test_a_volume_that_is_away_is_waited_for(self):
        folder = self.in_the_trash()
        self.runs(DAYS * DAY + 60)
        os.rename(self.disk(BIN), self.disk("/away"))
        self.trash.tick()
        self.assertEqual((self.item()["state"], self.mover.forgotten), ("deleting", []))
        self.assertIn("volume", self.item()["why"])
        os.rename(self.disk("/away"), self.disk(BIN))
        self.trash.tick()
        self.assertEqual((self.there(folder), self.items()), (False, []))

    def test_one_the_remover_finished_meanwhile_is_done(self):
        folder, remove = self.in_the_trash(), self.trash.remove

        def late(*a):                                   # an earlier job for it ended just before this one began
            shutil.rmtree(self.disk(folder))
            return remove(*a)
        self.trash.remove = late
        self.yes(folder, "now")
        self.trash.tick()
        self.assertEqual((self.items(), self.attention()), ([], ""))

    def test_after_thirty_days_it_is_deleted_for_good(self):
        folder = self.in_the_trash()
        self.runs(DAYS * DAY - 60)
        self.trash.tick()
        self.assertTrue(self.there(folder))
        self.now += 120
        self.trash.tick()
        self.assertEqual((self.there(folder), self.items()), (False, []))
        self.assertEqual(self.mover.forgotten, [1], "its journal and pictures go too")
        self.assertTrue(self.there(FILM))

    def test_the_time_goes_on_over_a_restart(self):
        folder = self.in_the_trash()
        self.runs(DAYS * DAY + 60)
        self.start()
        self.trash.tick()
        self.assertFalse(self.there(folder))

    def test_nothing_is_deleted_while_somebody_watches(self):
        folder = self.in_the_trash()
        self.runs(DAYS * DAY + 60)
        self.watching = True
        self.trash.tick()
        self.assertTrue(self.there(folder))
        self.assertIn("watching", self.item()["why"])
        self.watching = False
        self.trash.tick()
        self.assertFalse(self.there(folder))

    def test_nothing_is_deleted_while_plex_does_not_answer(self):
        # Nobody knows then whether somebody is watching, and streaming() says no.
        folder, self.plex = self.in_the_trash(), OSError("away")
        self.runs(DAYS * DAY + 60)
        self.trash.tick()
        self.assertTrue(self.there(folder))
        self.assertIn("Plex", self.item()["why"])
        self.plex = [TV]
        self.trash.tick()
        self.assertFalse(self.there(folder))

    def test_delete_now_asks_again_first(self):
        folder = self.in_the_trash()
        code, plan = self.ask(folder, "now")
        self.assertEqual((code, plan["state"], plan["title"], plan["bytes"]), (200, "ask", "Quiet Harbor (2019)", 301))
        self.trash.tick()
        self.assertTrue(self.there(folder))
        self.assertEqual(self.yes(folder, "now")[0], 202)
        self.trash.tick()
        self.assertEqual((self.there(folder), self.items()), (False, []))

    def test_something_that_changed_there_waits_for_the_owner(self):
        folder = self.in_the_trash()
        self.put(f"{folder}/Season 01/new.mkv")
        self.runs(DAYS * DAY + 60)
        for _ in range(3):
            self.trash.tick()
        item = self.item()
        self.assertEqual(item["state"], "stopped")
        self.assertIn("new.mkv", item["why"])
        self.assertIn("Quiet Harbor (2019)", self.attention())
        self.assertEqual(len([s for s in self.said if "refused" in s]), 1, "it is not tried again by itself")
        self.assertEqual(self.ask(folder, "now")[1]["folders"][0]["files"], 4, "the owner's next yes sees the new list")
        self.yes(folder, "now")
        self.trash.tick()
        self.assertEqual((self.there(folder), self.attention()), (False, ""))

    def test_an_nfo_written_during_the_move_is_no_change(self):
        self.yes()
        self.put(f"{SHOW}/tvshow.nfo", "written once more")
        self.mover.ends()
        self.trash.tick()
        self.runs(DAYS * DAY + 60)
        self.trash.tick()
        self.assertEqual(self.items(), [])

    def test_a_file_that_came_during_the_move_waits_for_the_owner(self):
        self.yes()
        self.put(f"{SHOW}/Season 01/Quiet Harbor - S01E03.mkv")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(self.item()["state"], "stopped")
        self.assertIn("S01E03", self.item()["why"])
        self.runs(DAYS * DAY + 60)
        self.trash.tick()
        self.assertTrue(self.there(f"{BIN}/Quiet Harbor (2019) #1/Season 01/Quiet Harbor - S01E03.mkv"))

    def test_without_the_remover_it_waits_and_nothing_else_deletes(self):
        folder = self.in_the_trash()
        self.runs(DAYS * DAY + 60)
        self.up = False
        self.trash.tick()
        self.assertEqual((self.there(folder), self.item()["state"]), (True, "deleting"))
        self.assertIn("remover", self.item()["why"])
        self.up = True
        self.trash.tick()
        self.assertEqual((self.there(folder), self.items()), (False, []))

    def test_a_title_somebody_took_out_by_hand_is_let_go(self):
        folder = self.in_the_trash()
        os.rename(self.disk(folder), self.disk(SHOW))
        self.runs(DAYS * DAY + 60)
        self.trash.tick()
        self.assertEqual((self.items(), self.there(SHOW)), ([], True))


class NamedLikeJunk(Base):
    def test_the_question_names_what_only_has_the_name_of_junk(self):
        before = self.ask()[1]["bytes"]
        self.put(f"{SHOW}/._extras/Making It.mkv", "x" * 70)
        self.put(f"{SHOW}/.DS_Store/a.mkv", "x" * 7)
        self.put(f"{SHOW}/Season 02/@eaDir", "x" * 3)
        got = self.ask()[1]
        self.assertEqual((got["bytes"], got["folders"][0]["files"]), (before + 80, 6))
        folder = self.in_the_trash()
        self.yes(folder, "now")
        self.trash.tick()
        self.assertEqual((self.there(folder), self.items()), (False, []))

    def test_a_link_is_never_junk(self):
        for name in ("@eaDir", "._link", ".DS_Store"):
            os.symlink(self.disk(f"{FILM}/a.mkv"), self.disk(f"{SHOW}/{name}"))
            self.assertIn(f"{name} is a link", self.ask()[1]["error"])
            os.remove(self.disk(f"{SHOW}/{name}"))


class Stays(Base):
    """A job the remover has begun and not ended is about one stay in the Trash, and never about a later one."""

    def begun_and_dead(self, folder):
        """The remover writes down that it begins, and its container dies before the first file."""
        self.yes(folder, "now")
        with mock.patch.object(self.remover, "_delete", mock.Mock(side_effect=KeyboardInterrupt)):
            sleep, self.up = self.sleep, False

            def dies(s):
                sleep(s)
                if not os.path.exists(os.path.join(self.tmp, "state", "state.json")):
                    self.assertRaises(KeyboardInterrupt, self.remover.tick)
            self.trash.remove.sleep = dies
            self.trash.tick()
        self.trash.remove.sleep = sleep
        self.assertEqual((self.there(folder), self.item()["state"]), (True, "deleting"))
        self.assertIn("begun", self.item()["why"])

    def jobs(self):
        return os.listdir(os.path.join(self.tmp, "jobs"))

    def test_an_old_job_never_deletes_a_later_stay(self):
        first = self.in_the_trash()
        self.begun_and_dead(first)
        self.ask(first, "back")
        self.mover.ends()
        self.trash.tick()
        self.assertTrue(self.there(SHOW))
        second = self.in_the_trash()
        self.assertNotEqual(first, second)
        self.now += 3600
        self.remover.tick()                             # the container is back
        self.trash.tick()
        self.assertEqual((self.there(second), self.item()["state"], len(self.trash._list(second))), (True, "in", 3))

    def test_even_one_that_could_not_be_taken_back_finds_nothing(self):
        first = self.in_the_trash()
        self.trash.remove._take_back = lambda path: False
        self.begun_and_dead(first)
        self.assertEqual(len(self.jobs()), 1)
        self.ask(first, "back")
        self.mover.ends()
        self.trash.tick()
        second = self.in_the_trash()
        self.remover.tick()
        self.assertEqual(len(self.trash._list(second)), 3)

    def test_one_that_is_on_its_way_back_is_safe_from_an_old_job(self):
        folder = self.in_the_trash()
        self.begun_and_dead(folder)
        self.assertEqual(self.jobs(), [], "taken back with the hour")
        self.assertEqual(self.ask(folder, "back")[0], 202)
        self.remover.tick()                             # back, while the mover still waits for a stream
        self.assertEqual(len(self.trash._list(folder)), 3)

    def test_two_copies_on_one_volume_have_a_place_each(self):
        twin = f"{AUTO}/Quiet Harbor (2019)"
        self.put(f"{twin}/Season 02/Quiet Harbor - S02E01.mkv", "x" * 50)
        self.yes()
        self.mover.ends()
        self.trash.tick()
        self.assertEqual([(i["from"], i["folder"], i["state"]) for i in self.items()],
                         [(SHOW, f"{BIN}/Quiet Harbor (2019) #1", "in"), (twin, f"{BIN}/Quiet Harbor (2019) #2", "in")])

    def test_a_long_name_still_fits(self):
        long = f"{FILMS}/" + "\u00e9" * 124 + " (2001)"  # 255 bytes, the most a name can have
        self.put(f"{long}/a.mkv")
        folder = self.in_the_trash(long)
        self.assertLessEqual(len(os.path.basename(folder).encode()), 255)
        self.assertTrue(folder.endswith(" #1"))

    def test_one_that_died_half_way_is_finished_by_the_next_job(self):
        for after in (1, 3):                            # after one file, and after the last with its folder still there
            with self.subTest(after):
                folder = self.in_the_trash(SHOW if after == 1 else FILM)
                gone = [f"{folder}/{f['path']}" for f in self.trash._list(folder)][:after]
                self.yes(folder, "now")
                for path in gone:
                    os.remove(self.disk(path))
                self.trash.tick()
                self.assertEqual((self.there(folder), self.items()), (False, []))


class PutBack(Base):
    def test_it_goes_back_to_where_it_was(self):
        folder = self.in_the_trash()
        self.assertEqual(self.ask(folder, "back")[0], 202)
        self.assertEqual((self.item()["state"], self.mover.asked[-1]), ("going back", (folder, "back", 1)))
        self.assertEqual(self.ask(folder, "back")[0], 409, "once is enough")
        self.assertEqual(self.ask(folder, "now")[0], 409)
        self.runs(DAYS * DAY + 60)
        self.trash.tick()
        self.assertTrue(self.there(folder), "it is on its way back, so its time does not count")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual((self.items(), self.there(SHOW)), ([], True))

    def test_when_it_cannot_go_back_it_is_kept(self):
        folder = self.in_the_trash()
        self.ask(folder, "back")
        self.mover.ends("refused", "a folder of that name is there again")
        self.runs(DAYS * DAY + 60)
        for _ in range(2):
            self.trash.tick()
        item = self.item()
        self.assertEqual((item["state"], self.there(folder)), ("stopped", True), "the owner wanted it: no timer takes it now")
        self.assertIn("that name", item["why"])
        self.assertEqual(self.ask(folder, "back")[0], 202, "and the owner can try again")

    def test_one_can_go_back_while_another_is_deleted(self):
        show, film = self.in_the_trash(), self.in_the_trash(FILM)
        self.runs(DAYS * DAY + 60)
        remove = self.trash.remove

        def meanwhile(folder, files):
            if folder == show:
                self.assertEqual(self.ask(show, "back")[0], 409)
                self.assertEqual(self.ask(film, "back")[0], 202)
            return remove(folder, files)
        self.trash.remove = meanwhile
        self.trash.tick()
        self.assertEqual((self.there(show), self.there(film)), (False, True))
        self.assertEqual(self.item()["state"], "going back")

    def test_only_what_is_in_the_trash(self):
        self.assertEqual(self.ask(SHOW, "back")[0], 409)
        self.assertEqual(self.ask(SHOW, "now")[0], 409)
        self.yes()
        self.assertEqual(self.ask(SHOW, "back")[0], 409, "it is still on its way in")

    def test_not_while_it_is_being_deleted(self):
        folder = self.in_the_trash()
        self.up = False
        self.yes(folder, "now")
        self.assertEqual(self.ask(folder, "back")[0], 202, "nothing was begun yet")
        self.mover.ends("refused", "no")
        self.trash.tick()
        self.yes(folder, "now")
        self.trash.removing = folder
        self.assertEqual(self.ask(folder, "back")[0], 409)


class Told(Base):
    """What Activity shows of it: the title first, then plain words, and never a path."""

    def told(self):
        got = [e["message"] for e in reversed(self.store.events()) if e["kind"] == "trash"]
        self.assertEqual([m for m in got if "/" in m], [])
        return got

    def test_in_until_a_day_and_then_deleted_for_good(self):
        self.in_the_trash()
        self.assertEqual(self.told(), ["Quiet Harbor: in the Trash until 5 May 2027"], "the owner's day: in UTC it is the 6th")
        self.runs(DAYS * DAY)
        self.trash.tick()
        self.assertEqual(self.told()[1:], ["Quiet Harbor: deleted for good"])
        for path in (SHOW, f"{BIN}/Quiet Harbor (2019) #1"):
            self.assertIn(path, " ".join(self.said), "the log keeps the paths")

    def test_put_back(self):
        self.ask(self.in_the_trash(), "back")
        self.assertEqual(len(self.told()), 1, "not before it is home")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(self.told()[1:], ["Quiet Harbor: put back"])

    def test_what_goes_wrong_says_why(self):
        self.yes()
        self.mover.ends("failed", f"OSError: [Errno 13] Permission denied: '{SHOW}/Season 01/a.mkv'")
        self.trash.tick()
        self.assertEqual(self.told(), ["Quiet Harbor: OSError: [Errno 13] Permission denied: a.mkv"])
        self.assertIn(f"'{SHOW}/Season 01/a.mkv'", " ".join(self.said), "the log says all of it")
        self.assertEqual(self.trash.view()["items"][0]["why"], "OSError: [Errno 13] Permission denied: a.mkv")
        folder = self.in_the_trash()
        self.put(f"{folder}/Season 01/new.mkv")
        self.yes(folder, "now")
        os.remove(self.disk(f"{folder}/Season 01/new.mkv"))
        self.put(f"{folder}/Season 01/other.mkv")
        self.trash.tick()
        self.assertEqual(self.told()[2:], ["Quiet Harbor: other.mkv is in the folder and not on the list"])
        self.assertEqual((self.trash.view()["items"][0]["why"], self.attention()),
                         ("other.mkv is in the folder and not on the list", "Quiet Harbor (2019) stays in the Trash other.mkv is in the folder and not on the list"))
        self.ask(folder, "back")
        self.mover.ends("refused", "a folder of that name is there again")
        self.trash.tick()
        self.assertEqual(self.told()[3:], ["Quiet Harbor: it could not be put back: a folder of that name is there again"])

    def test_a_file_that_came_on_the_way_is_named_without_its_folder(self):
        self.yes()
        self.put(f"{SHOW}/Season 01/Quiet Harbor - S01E03.mkv")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(self.told(), ["Quiet Harbor: Quiet Harbor - S01E03.mkv is not as it was when it left for the Trash"])

    def test_one_of_two_copies_that_is_refused(self):
        twin, enqueue = f"{AUTO}/Quiet Harbor (2019)", self.mover.enqueue
        self.put(f"{twin}/Season 02/Quiet Harbor - S02E01.mkv")

        def picky(path, *a, **k):
            if path == twin:
                raise Refused("not this one")
            return enqueue(path, *a, **k)
        self.mover.enqueue = picky
        self.yes()
        self.assertEqual(self.told(), ["Quiet Harbor: not this one"])

    def test_the_title_is_the_nfos_from_the_start_to_the_end(self):
        self.docs["Quiet Harbor (2019)"] = SimpleNamespace(title="Quiet Harbor: The Second Part", year=2019)
        self.in_the_trash()
        self.runs(DAYS * DAY)
        self.trash.tick()
        self.assertEqual(self.told(), ["Quiet Harbor: The Second Part: in the Trash until 5 May 2027",
                                       "Quiet Harbor: The Second Part: deleted for good"])

    def test_an_odd_nfo_and_an_item_from_before_have_the_folders_name(self):
        self.docs["Quiet Harbor (2019)"] = ValueError("no such document")
        self.in_the_trash()
        for i in self.trash._items:
            del i["name"], i["year"]
        self.trash._save()
        self.start()
        self.ask(f"{BIN}/Quiet Harbor (2019) #1", "back")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(self.told(), ["Quiet Harbor: in the Trash until 5 May 2027", "Quiet Harbor: put back"])


class Departed(Base):
    """What has left the NAS through the Trash: /v1/departed."""
    TWIN = f"{AUTO}/Quiet Harbor (2019)"

    def left(self):
        return [(e["title"], e["at"]) for e in self.trash.departed()["titles"]]

    def back(self, folder, state="moved", error=None):
        self.assertEqual(self.ask(folder, "back")[0], 202)
        self.mover.ends(state, error)
        self.trash.tick()

    def both(self):
        """Both of its folders in the Trash."""
        self.put(f"{self.TWIN}/Season 02/Quiet Harbor - S02E01.mkv")
        self.in_the_trash()
        return [i["folder"] for i in self.items()]

    def test_it_has_left_when_it_is_in_the_trash_and_still_when_it_is_deleted(self):
        self.yes()
        self.assertEqual(self.trash.departed(), {"titles": []}, "it is only on its way")
        size = self.trash.view()["items"][0]["bytes"]
        self.assertGreater(size, 0)
        self.now += 7200
        self.mover.ends()
        self.trash.tick()
        gone = {"titles": [{"title": "Quiet Harbor", "year": 2019, "kind": "show", "at": self.now, "by": "you", "why": "", "bytes": size}]}
        self.assertEqual(self.trash.departed(), gone)
        self.runs(DAYS * DAY)
        self.trash.tick()
        self.assertEqual((self.items(), self.trash.departed()), ([], gone))
        self.start()
        self.assertEqual(self.trash.departed(), gone, "over a restart too")

    def test_the_newest_first_and_who_let_it_go(self):
        self.in_the_trash()
        self.now += 60
        _, plan = self.ask(FILM)
        self.trash.put_in(FILM, plan["confirm"], by="week", why="It is long finished.")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual([(e["title"], e["kind"], e["by"], e["why"]) for e in self.trash.departed()["titles"]],
                         [("Quiet Bay", "movie", "week", "It is long finished."), ("Quiet Harbor", "show", "you", "")])

    def test_its_name_is_the_nfos_when_that_can_be_read(self):
        self.docs = {"Quiet Harbor (2019)": SimpleNamespace(title="Quiet Harbor: The Second Part", year=2020),
                     "Quiet Bay (2015)": ValueError("no such document")}
        self.put(f"{FILMS}/Third Show/a.mkv")
        for folder in (SHOW, FILM, f"{FILMS}/Third Show"):
            self.now += 1
            self.in_the_trash(folder)
        self.assertEqual([(e["title"], e["year"]) for e in self.trash.departed()["titles"]],
                         [("Third Show", None), ("Quiet Bay", 2015), ("Quiet Harbor: The Second Part", 2020)])

    def test_its_size_is_that_of_all_its_folders(self):
        self.both()
        sizes = [i["bytes"] for i in self.trash.view()["items"]]
        self.assertEqual((len(sizes), [e["bytes"] for e in self.trash.departed()["titles"]]), (2, [sum(sizes)]))

    def test_one_from_before_it_kept_the_size_has_none(self):
        self.in_the_trash()
        self.store.update("trash.departed", lambda had: [{k: v for k, v in e.items() if k != "bytes"} for e in had])
        self.start()
        self.assertEqual([e["bytes"] for e in self.trash.departed()["titles"]], [None])

    def test_put_back_takes_it_off_once_it_is_home(self):
        folder = self.in_the_trash()
        self.ask(folder, "back")
        self.trash.tick()
        self.assertEqual(len(self.left()), 1, "it is still on its way")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(self.left(), [])

    def test_one_that_cannot_go_back_has_left(self):
        folder = self.in_the_trash()
        self.put(f"{SHOW}/Season 01/a.mkv")
        self.back(folder, "refused", "a folder of that name is there again")
        self.assertEqual(len(self.left()), 1, "what is there again is another one")

    def test_only_the_last_time_is_undone(self):
        folder = self.in_the_trash()
        first = self.now
        self.yes(folder, "now")
        self.trash.tick()
        self.put(f"{SHOW}/Season 01/a.mkv")             # there again, and the owner lets it go once more
        self.runs(9 * DAY)
        folder = self.in_the_trash()
        self.assertEqual(self.left(), [("Quiet Harbor", self.now), ("Quiet Harbor", first)])
        self.back(folder)
        self.assertEqual(self.left(), [("Quiet Harbor", first)])

    def test_two_folders_are_one_title(self):
        show, twin = self.both()
        self.assertEqual(len(self.left()), 1)
        self.back(twin)
        self.assertEqual(self.left(), [], "one of them is home, so it has not left")
        self.runs(DAYS * DAY)
        self.trash.tick()
        self.assertEqual((self.left(), self.items(), self.there(self.TWIN)), ([], [], True), "and the other one's end changes nothing")

    def test_two_folders_that_both_go_back(self):
        for last in ("moved", "failed"):
            with self.subTest(last):
                show, twin = self.both()
                self.ask(show, "back")
                self.ask(twin, "back")
                other = self.mover.jobs[max(self.mover.jobs)]
                other["state"] = "running"
                self.mover.ends()
                self.trash.tick()
                self.assertEqual((len(self.left()), self.there(SHOW)), (1, True), "the other one is still on its way")
                other["state"] = "queued"
                self.mover.ends(last, "no")
                self.trash.tick()
                self.assertEqual(self.left(), [])

    def test_one_that_leaves_a_folder_behind_has_not_left(self):
        self.put(f"{self.TWIN}/Season 02/Quiet Harbor - S02E01.mkv")
        self.yes()
        self.mover.jobs[2].update(state="refused", error="not this one")
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(([i["state"] for i in self.items()], self.left()), (["in", "not moved"], []))
        self.in_the_trash(self.TWIN)
        self.assertEqual(len(self.left()), 1, "with its last folder it has")

    def test_one_that_comes_home_before_its_other_folder_has_left(self):
        self.put(f"{self.TWIN}/Season 02/Quiet Harbor - S02E01.mkv")
        self.yes()
        self.mover.jobs[2]["state"] = "running"
        self.mover.ends()
        self.trash.tick()
        self.back(f"{BIN}/Quiet Harbor (2019) #1")
        self.mover.jobs[2]["state"] = "queued"
        self.mover.ends()
        self.trash.tick()
        self.assertEqual(([i["from"] for i in self.items()], self.left()), ([self.TWIN], []))

    def test_a_film_and_a_show_of_one_name_are_two(self):
        self.put(f"{FILMS}/Quiet Harbor (2019)/a.mkv")
        self.in_the_trash()
        self.back(self.in_the_trash(f"{FILMS}/Quiet Harbor (2019)"))
        self.assertEqual([e["kind"] for e in self.trash.departed()["titles"]], ["show"])

    def test_what_was_in_it_before_there_was_a_list_is_on_it(self):
        self.in_the_trash()
        self.store._exec("DELETE FROM kv WHERE key='trash.departed'")
        at, self.now = self.now, self.now + DAY
        self.start()
        self.trash.tick()
        self.assertEqual(self.left(), [("Quiet Harbor", at)])
        self.back(f"{BIN}/Quiet Harbor (2019) #1")
        self.start()
        self.trash.tick()
        self.assertEqual(self.left(), [], "only once")

    def test_it_has_an_end(self):
        with mock.patch("automatic.trash.DEPARTED", 1):
            self.in_the_trash()
            self.in_the_trash(FILM)
        self.assertEqual([t for t, _ in self.left()], ["Quiet Bay"])


class Asked(Base):
    def test_what_it_does_not_know(self):
        self.assertEqual(self.ask(do="burn")[0], 400)
        self.assertEqual(self.trash.answer("POST", {"do": "in"})[0], 409)
        self.assertEqual(self.trash.answer("DELETE", {})[0], 404)

    def test_the_log_says_at_the_start_when_it_cannot_be_used(self):
        self.trash.check()
        self.assertEqual(self.said, [])
        self.plex = ["/queue/Disk2"]
        self.trash.check()
        self.assertIn("nothing can go into it", self.said[0])
        self.assertNotIn("Disk2", self.said[0])

    def test_a_bad_start_does_not_stop_it(self):
        folder = self.in_the_trash()
        self.runs(DAYS * DAY + 60)

        def roots():
            raise OSError("the categories are not known yet")

        class Enough(Exception):
            pass
        self.trash.roots = roots
        self.trash._wake.wait = mock.Mock(side_effect=Enough)
        self.assertRaises(Enough, self.trash.run)
        self.assertFalse(self.there(folder))
        self.assertIn("not known yet", " ".join(self.said))

    def test_the_folders_plex_reads(self):
        sections = [{"key": "1", "Location": [{"path": "/media/a/Movies"}, {"path": "/media/b/"}]}, {"key": "2"},
                    {"key": "3", "Location": [{"path": "/"}]}]
        self.assertEqual(PlexItems({"/library/sections": {"Directory": sections}}).folders(), ["/media/a/Movies", "/media/b/", "/"])
        self.assertRaises(OSError, PlexItems({}).folders)       # no answer is no "none"

    def test_its_route(self):
        gate = SimpleNamespace(qbit=SimpleNamespace(configured=True, blocked=False, last_error=""), known={})
        api = API(gate, None, self.store, "tok", ("/downloads/", "/seedbox/downloads/"), log=self.said.append)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def call(method, body=None, path="/v1/trash"):
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", method=method,
                                         data=json.dumps(body).encode() if body else None,
                                         headers={"Authorization": "Bearer tok", "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.loads(e.read())
        self.assertEqual((call("GET")[0], call("GET", path="/v1/departed")[0]), (404, 404), "off")
        api.trash = self.trash
        self.assertEqual(call("GET"), (200, {"days": 30, "off": "", "lists": True, "items": []}))
        self.assertEqual(call("POST", {"folder": SHOW, "do": "in"})[1]["title"], "Quiet Harbor (2019)")
        self.assertEqual(call("POST", {"folder": SHOW, "do": "back"})[0], 409)
        self.assertEqual(call("GET", path="/v1/departed"), (200, {"titles": []}))
        self.assertEqual(call("POST", {"folder": SHOW}, "/v1/departed")[0], 404)

    def test_no_timer_and_no_list_puts_a_title_in(self):
        self.now += 400 * DAY
        self.trash.tick()
        self.assertEqual((self.mover.asked, self.items()), ([], []))


if __name__ == "__main__":
    unittest.main()
