"""The organizer's run: batches, gates, the rollback file, the Plex check and Undo, on a made-up library with a Plex
that scans it."""
import errno
import fcntl
import contextlib
import json
import os
import unittest
from unittest import mock

from automatic.nfo import constants
from automatic.nfo.organize_locks import NasLock, PipelineLock
from automatic.nfo.organize_run import Runner
from automatic.nfo.plexinfo import PatientPlex, PlexLibrary
from automatic.nfo.writer import SKIP_KEY, attention_post
from organize_base import BAY, FERRY, HOOK, LONG_AGO, ONE_TRACK, ROOT, SIGNAL, OrganizeBase, free


class Notes:
    """What the .nfo writer is told."""

    def __init__(self):
        self.told = []

    def moved(self, src, dest, is_dir):
        self.told.append((src, dest, is_dir))

    def removed(self, folder):
        self.told.append(("gone", folder))


class RunBase(OrganizeBase):
    def setUp(self):
        super().setUp()
        self.watching, self.copying, self.recorded, self.slept = False, "", [], 0
        self.nas = os.path.join(self.tmp, "nas-lock.json")
        self.pipeline = os.path.join(self.tmp, "maintenance.lock")
        self.created = os.path.join(self.tmp, "nfo-created.jsonl")
        self.hooks, self.renamed = Notes(), []
        self.runner = self.make_runner()

    def sleep(self, s):
        self.now += s
        self.slept += s

    def make_runner(self, **kw):
        plex = PatientPlex(self.plex, sleep=self.sleep, clock=lambda: self.now)
        self.planner = self.make_planner()
        self.planner.plex = PlexLibrary(plex, self.paths, clock=lambda: self.now)
        options = dict(streaming=lambda: self.watching, copying=lambda paths: self.copying,
                       record=lambda old, new: self.recorded.append((old, new)),
                       data_dir=os.path.join(self.tmp, "organize"), holds_dir=os.path.join(self.tmp, "holds"),
                       created_log=self.created, nas_lock=NasLock(self.nas, clock=lambda: self.now),
                       pipeline_lock=PipelineLock(self.pipeline), log=lambda m: None, clock=lambda: self.now,
                       sleep=self.sleep, rename=self.rename)
        return Runner(self.store, self.paths, plex, self.hooks, self.planner, **{**options, **kw})

    def rename(self, a, b):
        self.renamed.append((os.path.basename(a), os.path.relpath(b, self.disk)))
        os.rename(a, b)

    def start(self, exclude=(), auto=False):
        self.plan = self.planner.scan(ROOT)
        self.run = self.runner.start(self.plan, frozenset(exclude), auto)
        return self.run

    def go(self, steps=20):
        """The organizer's minutes, until the run has ended."""
        for _ in range(steps):
            self.runner.step(self.run.id)
            if self.run.state in ("done", "halted", "undone"):
                break
            self.now += 60
        return self.run

    def organized(self, *films):
        """A run of these loose films, done."""
        for i, f in enumerate(films):
            self.loose(20 + i, f)
        self.start()
        self.assertEqual(self.go().state, "done", self.run.halt)
        return self.run

    def attention(self):
        return {k: v["detail"] for k, v in (self.store.get("attention.posted") or {}).items()}

    def rollback(self):
        with open(os.path.join(self.tmp, "organize", f"{self.run.id}.rollback.jsonl")) as f:
            return [json.loads(line) for line in f]

    def lock_state(self):
        with open(self.nas) as f:
            return json.load(f)

    def assertLetGo(self):
        """Nothing is left on hold, or lying about, once a run has ended well."""
        self.assertTrue(self.plex.auto)
        self.assertEqual(os.listdir(os.path.join(self.tmp, "holds")), [])
        self.assertEqual(self.store.get(SKIP_KEY) or [], [])
        self.assertEqual(self.lock_state(), {})
        self.assertEqual(self.copies(), [])

    def copies(self):
        """The folders with copies of Plex's pictures."""
        return [n for n in os.listdir(os.path.join(self.tmp, "organize")) if n.endswith("-pictures")]


class Batches(RunBase):
    def test_organize_constants(self):
        self.assertEqual((constants.ORGANIZE_BATCH_MAX, constants.ORGANIZE_CHECK_WAIT_S, constants.ORGANIZE_CHECK_POLL_S),
                         (50, 1800, 30))

    def test_each_film_goes_into_its_folder_and_plex_follows(self):
        self.loose(7, BAY)
        self.put(f"{BAY}.en.srt")
        self.loose(8, HOOK)
        self.start()
        run = self.go()
        self.assertEqual((run.state, run.total, run.films_moved, run.batches_done, run.held), ("done", 2, 2, 1, []))
        self.assertEqual(self.tree(), [f"{BAY}/{BAY}.en.srt", f"{BAY}/{BAY}.mkv", f"{HOOK}/{HOOK}.mkv"])
        self.assertIn(f"/media/Movies/{BAY}/{BAY}.mkv", self.plex.items["7"]["files"])
        self.assertLetGo()
        self.assertEqual(self.attention(), {})

    def test_batches_hold_at_most_fifty_films(self):
        for i in range(120):
            self.put(f"Film {i} (2001).mkv")
        self.start()
        sizes = []
        while self.run.state != "done":
            before = self.run.films_moved
            self.runner.step(self.run.id)
            sizes.append(self.run.films_moved - before)
        self.assertEqual([s for s in sizes if s], [50, 50, 20])
        self.assertEqual((self.run.batches, self.run.batches_done), (3, 3))

    def test_the_films_left_out_stay(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        out = next(e.id for e in self.planner.scan(ROOT).entries if e.title == "Sky-Hook")
        self.start(exclude=[out])
        self.assertEqual(self.go().total, 1)
        self.assertEqual(self.tree(), [f"{BAY}/{BAY}.mkv", f"{HOOK}.mkv"])

    def test_rollback_line_is_on_disk_before_each_mkdir_and_rename(self):
        self.loose(7, BAY)
        seen = []

        def last():
            return self.rollback()[-1]

        def mkdir(path):
            seen.append((last()["op"], last()["path"] == f"{ROOT}/{os.path.basename(path)}"))
            os.mkdir(path)

        def rename(a, b):
            seen.append((last()["op"], last()["dst"] == f"{ROOT}/{BAY}/{os.path.basename(b)}"))
            os.rename(a, b)
        self.runner = self.make_runner(mkdir=mkdir, rename=rename)
        self.start()
        self.go()
        self.assertEqual(seen, [("mkdir", True), ("mv", True)])

    def test_renames_never_copy(self):
        self.loose(7, BAY)
        self.put(f"{BAY}.en.srt")

        def rename(a, b):
            if a.endswith(".srt"):
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            os.rename(a, b)
        self.runner = self.make_runner(rename=rename)
        self.start()
        run = self.go()
        self.assertEqual((run.state, run.halt["reason"], run.halt["film"]), ("halted", "move failed", "Quiet Bay"))
        self.assertEqual((self.tree(), self.folders()), ([f"{BAY}.en.srt", f"{BAY}.mkv"], []), "put back whole")
        self.assertIn("organize-halted", self.attention())

    def test_nothing_is_ever_written_over(self):
        self.loose(7, BAY)
        self.start()
        real = self.planner.recheck

        def recheck(entry):
            got = real(entry)
            self.put(f"Movies/{BAY}/{BAY}.mkv", b"someone else's")     # after the last look
            return got
        self.planner.recheck = recheck
        self.go()
        with open(os.path.join(self.disk, "Movies", BAY, f"{BAY}.mkv"), "rb") as f:
            self.assertEqual(f.read(), b"someone else's")
        self.assertIn(f"{BAY}.mkv", self.tree())

    def test_sidecars_move_only_after_their_video(self):
        self.loose(7, BAY)
        self.put(f"{BAY}.en.srt")
        self.start()
        self.go()
        self.assertEqual([a for a, _ in self.renamed], [f"{BAY}.mkv", f"{BAY}.en.srt"])

    def test_a_failing_mkdir_holds_the_film_not_the_run(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)

        def mkdir(path):
            if path.endswith(BAY):
                raise OSError(errno.EACCES, "Permission denied")
            os.mkdir(path)
        self.runner = self.make_runner(mkdir=mkdir)
        self.start()
        run = self.go()
        self.assertEqual((run.state, [h["reason"] for h in run.held]), ("done", ["mkdir-failed"]))
        self.assertEqual(self.tree(), [f"{BAY}.mkv", f"{HOOK}/{HOOK}.mkv"])

    def test_entry_changed_since_the_plan_is_held_not_moved(self):
        for rk, f in ((7, BAY), (8, HOOK), (9, FERRY)):
            self.loose(rk, f)
        self.start()
        self.put(f"{BAY}.mkv", b"another size")
        os.makedirs(os.path.join(self.disk, "Movies", HOOK))
        os.rename(os.path.join(self.disk, "Movies", f"{HOOK}.mkv"), os.path.join(self.disk, "Movies", HOOK, f"{HOOK}.mkv"))
        run = self.go()
        self.assertEqual({h["title"]: h["reason"] for h in run.held}, {"Quiet Bay": "changed", "Sky-Hook": "gone"})
        self.assertEqual((run.state, run.films_moved), ("done", 1))

    def test_a_file_that_changes_in_the_middle_of_its_batch_stays(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)

        def rename(a, b):
            os.rename(a, b)
            if a.endswith(f"{BAY}.mkv"):
                self.put(f"{HOOK}.mkv", b"another size")
        self.runner = self.make_runner(rename=rename)
        self.start()
        run = self.go()
        self.assertEqual((run.state, [h["reason"] for h in run.held]), ("done", ["changed"]))
        self.assertEqual((self.tree(), self.folders()), ([f"{BAY}/{BAY}.mkv", f"{HOOK}.mkv"], [BAY]))

    def test_what_moved_before_a_failed_rename_is_still_checked_and_kept(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        self.loose(9, SIGNAL)

        def rename(a, b):
            if a.endswith(f"{BAY}.mkv"):
                raise OSError(errno.EACCES, "Permission denied")
            os.rename(a, b)
        self.runner = self.make_runner(rename=rename)
        self.start()
        run = self.go()
        self.assertEqual((run.halt["reason"], run.films_moved, len(run.todo)), ("move failed", 1, 1))
        self.assertEqual([t[0] for t in self.hooks.told], [f"{ROOT}/{SIGNAL}.mkv"])
        self.assertLetGo()

    def test_something_nobody_foresaw_stops_the_run_after_three_tries(self):
        self.loose(7, BAY)
        self.start()
        self.runner._check = lambda run, films: {}["no such key"]
        for _ in range(2):
            with self.assertRaises(KeyError):
                self.runner.step(self.run.id)
        self.runner.step(self.run.id)
        self.assertEqual((self.run.state, self.run.halt["reason"]), ("halted", "error"))
        self.assertEqual(self.lock_state(), {})

    def test_each_move_is_in_the_rename_record(self):
        self.loose(7, BAY)
        self.put(f"{BAY}.en.srt")
        self.start()
        self.go()
        self.assertEqual(self.recorded, [(f"{ROOT}/{n}", f"{ROOT}/{BAY}/{n}") for n in (f"{BAY}.mkv", f"{BAY}.en.srt")])

    def test_a_move_that_cannot_be_recorded_is_not_made(self):
        self.loose(7, BAY)

        def record(old, new):
            raise OSError(errno.ENOSPC, "No space left on device")
        self.runner = self.make_runner(record=record)
        self.start()
        self.assertEqual((self.go().state, self.run.halt["reason"], self.tree()), ("halted", "move failed", [f"{BAY}.mkv"]))

    def test_refreshes_only_the_changed_folders(self):
        self.loose(7, BAY)
        self.put(f"Movies/Bay Set/{SIGNAL}/{SIGNAL}.mkv")
        self.put(f"Movies/Bay Set/{HOOK}.mkv")
        self.start()
        self.go()
        scans = [p for kind, p in self.plex.calls if kind == "scan"]
        self.assertEqual(set(scans), {f"/media/Movies/{BAY}", f"/media/Movies/Bay Set/{HOOK}", "/media/Movies/Bay Set",
                                      "/media/Movies"})
        self.assertLess(scans.index(f"/media/Movies/{BAY}"), scans.index("/media/Movies"),
                        "the new place before the old, so that Plex keeps the item")


class Gates(RunBase):
    def setUp(self):
        super().setUp()
        self.loose(7, BAY)

    def assertWaits(self, says):
        self.runner.step(self.run.id)
        self.assertEqual(self.run.state, "waiting")
        self.assertIn(says, self.run.note)
        self.assertEqual(self.renamed, [])

    def test_waits_while_plex_plays_and_moves_nothing(self):
        self.start()
        self.watching = True
        self.assertWaits("Plex")
        self.watching = False
        self.assertEqual(self.go().state, "done")

    def test_a_stream_that_starts_mid_batch_stops_it_after_the_film_being_moved(self):
        self.loose(8, HOOK)

        def rename(a, b):
            os.rename(a, b)
            self.watching = True
        self.runner = self.make_runner(rename=rename)
        self.start()
        self.runner.step(self.run.id)
        self.assertEqual((self.run.films_moved, self.run.state), (1, "waiting"))
        self.watching = False
        self.assertEqual((self.go().state, self.run.films_moved), ("done", 2))

    def test_waits_while_a_copy_is_on_its_way_and_while_plex_scans(self):
        self.start()
        self.copying = "a copy into it or out of it is on its way"
        self.assertWaits("copy")
        self.copying, self.plex.activity = "", ["library.update.section"]
        self.assertWaits("scanning")

    def test_waits_for_the_maintenance_lock_and_holds_it_through_the_check(self):
        other = PipelineLock(self.pipeline)
        other.try_take()
        self.start()
        self.assertWaits("maintenance")
        self.assertEqual(self.lock_state(), {}, "and lets go of the NAS lock meanwhile")
        other.release()
        held = []
        self.plex.on_scan = lambda plex, path: held.append(other.try_take())
        self.assertEqual(self.go().state, "done")
        self.assertEqual(set(held), {False})
        self.assertTrue(other.try_take())
        other.release()

    def test_a_lock_that_cannot_be_used_is_waited_for(self):
        self.runner = self.make_runner(pipeline_lock=PipelineLock(os.path.join(self.tmp, "gone", "x.lock")))
        self.start()
        self.assertWaits("maintenance lock")
        self.assertEqual(self.lock_state(), {})
        self.runner = self.make_runner(nas_lock=NasLock(os.path.join(self.tmp, "gone", "nas-lock.json")))
        self.start()
        self.assertWaits("NAS lock")

    def test_takes_the_nas_lock_around_every_batch(self):
        self.start()
        seen = []
        self.plex.on_scan = lambda plex, path: seen.append(self.lock_state())
        self.go()
        self.assertEqual({s["holder"] for s in seen}, {f"Magnet: Automatic: organizer batch 1 of run {self.run.id}"})
        self.assertTrue(all(s["chat"] == "Magnet: Automatic" and s["expires"] for s in seen))
        self.assertEqual(self.lock_state(), {})

    def test_waits_while_another_chat_holds_the_nas_lock(self):
        held = {"holder": "Magnet: Files: a move", "since": 1}
        with open(self.nas, "w") as f:
            json.dump(held, f)
        self.start()
        self.assertWaits("Magnet: Files: a move")
        self.assertEqual(self.lock_state(), held)

    def test_the_nas_lock_is_renewed_and_nothing_moves_once_it_is_lost(self):
        self.loose(8, HOOK)

        def rename(a, b):
            os.rename(a, b)
            self.now += 700
            with open(self.nas, "w") as f:
                json.dump({"holder": "Magnet: Files: a move", "since": 1}, f)
        self.runner = self.make_runner(rename=rename)
        self.start()
        self.runner.step(self.run.id)
        self.assertEqual(self.run.films_moved, 1)
        self.assertEqual(self.lock_state()["holder"], "Magnet: Files: a move")

    def test_what_is_on_its_way_is_asked_again_once_the_batch_can_be_seen(self):
        self.start()
        seen = []

        def copying(paths):
            seen.append(bool(self.runner.has_in_hand(self.run, [f"{ROOT}/{BAY}"])))
            return "a library move of it is not finished" if len(seen) == 2 else ""
        self.runner.copying = copying
        self.assertWaits("library move")
        self.assertEqual((seen, self.run.todo, self.run.batch), ([False, True], [self.plan.entries[0].id], None),
                         "of two that start at once, one sees the other")
        self.assertEqual(self.lock_state(), {})
        self.assertEqual(self.go().state, "done")

    def test_open_poster_guard_item_refuses_the_next_batch(self):
        attention_post(self.store, "poster-guard-1", "Posters", "3 posters changed")
        self.start()
        self.assertEqual((self.go().state, self.run.halt["reason"], self.renamed), ("halted", "poster-guard", []))

    def test_a_poster_plex_cannot_show_refuses_nothing(self):
        """No move causes that, and its notice stays until the owner picks another picture."""
        attention_post(self.store, "poster-missing-1", "Poster missing", "Example Film (2019)")
        self.start()
        self.assertEqual(self.go().state, "done")

    def test_stop_halts_before_the_next_batch(self):
        self.start()
        self.runner.stop(self.run.id)
        self.assertEqual((self.go().state, self.run.halt["reason"], self.renamed), ("halted", "stopped", []))

    def test_visionary_is_asked_again_before_each_batch(self):
        self.start()
        self.page = free(movies={"selected": {"items": [{"name": f"{BAY}.mkv"}]}})
        self.assertEqual([h["reason"] for h in self.go().held], ["visionary-busy"])

    def queue(self, library="Movies"):
        """What the pipeline's watcher leaves when it finds its lock taken."""
        open(f"{self.pipeline}.pending.{library}", "w").close()

    def free(self):
        """Whether the pipeline and the other chats could take their locks now."""
        with open(self.pipeline, "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return False
        return not NasLock(self.nas, clock=lambda: self.now).holder()

    def test_maintenance_that_queued_goes_before_the_next_batch(self):
        self.queue()
        self.start()
        self.go(steps=5)
        self.assertEqual((self.renamed, self.run.state, self.free()), ([], "waiting", True))
        self.assertIn("maintenance", self.run.note)
        os.remove(self.pipeline + ".pending.Movies")            # its run has the lock now, and gives it back
        self.assertEqual((self.go().state, len(self.renamed)), ("done", 1))
        self.assertNotIn("organize-pipeline-pending", self.attention())

    def test_after_ten_minutes_that_nobody_used_it_goes_on_and_says_so(self):
        self.queue()
        self.start()
        at = self.now
        self.assertEqual(self.go().state, "done")
        self.assertGreaterEqual(self.now - at, 600)
        self.assertIn("organize-pipeline-pending", self.attention())
        self.runner.queued_over()
        self.assertIn("organize-pipeline-pending", self.attention(), "it still waits")
        os.remove(self.pipeline + ".pending.Movies")
        self.runner.queued_over()
        self.assertNotIn("organize-pipeline-pending", self.attention())

    def test_a_folder_that_cannot_be_listed_leaves_no_lock_held(self):
        self.start()
        with mock.patch.object(PipelineLock, "pending", side_effect=PermissionError("not yours")):
            self.go(steps=1)
        self.assertEqual((self.run.state, self.free(), "not yours" in self.run.note), ("waiting", True, True))

    def test_the_notice_names_the_libraries_and_the_way_out(self):
        self.queue()
        self.queue("TV_Shows")
        self.start()
        self.go()
        self.assertEqual(self.attention()["organize-pipeline-pending"],
                         "It did not start by itself for Movies and TV Shows. Start it by hand in OliveTin.")

    def test_a_request_that_comes_later_gets_ten_minutes_of_its_own(self):
        self.queue()
        self.start()
        self.go(steps=9)
        self.queue("TV_Shows")
        self.go(steps=9)
        self.assertEqual((self.renamed, self.run.state), ([], "waiting"))
        self.assertEqual((self.go().state, len(self.renamed)), ("done", 1))

    def test_only_minutes_with_the_lock_free_count(self):
        self.queue()
        self.start()
        self.go(steps=5)
        other = PipelineLock(self.pipeline)
        self.assertTrue(other.try_take())
        self.now += 3 * 3600                                    # another long run came first; the queued one still waits
        self.go(steps=2)
        other.release()
        self.go(steps=5)
        self.assertEqual((self.renamed, self.run.state), ([], "waiting"))
        self.assertNotIn("organize-pipeline-pending", self.attention())


class Check(RunBase):
    """What Plex must still have after a batch."""

    def setUp(self):
        super().setUp()
        self.loose(7, BAY, labels=["Keep"], views=2)

    def after(self, path, change):
        """Once Plex has scanned this folder, `change` it."""
        def on_scan(plex, scanned):
            if scanned == f"/media/Movies/{path}".rstrip("/"):
                change(plex.items)
        self.plex.on_scan = on_scan

    def assertHalted(self, reason, says):
        self.start()
        run = self.go()
        self.assertEqual((run.state, (run.halt or {}).get("reason")), ("halted", reason), run.halt)
        self.assertIn(says, run.halt["detail"])
        self.assertIn(says, self.attention()["organize-halted"])
        self.assertIn("Undo", self.attention()["organize-halted"])
        self.assertEqual(self.lock_state(), {})
        self.assertFalse(self.plex.auto, "Plex's trash is not emptied while the loss can still be undone")
        self.assertEqual(self.hooks.told, [])

    def test_check_passes_and_notes_go_to_the_nfo_writer(self):
        self.put(f"{BAY}.en.srt")
        self.start()
        self.plex.on_scan = lambda plex, path: self.assertEqual(
            (self.hooks.told, self.store.get(SKIP_KEY)), ([], [f"{ROOT}/{BAY}"]), "the writer waits for the check")
        self.go()
        self.assertEqual(self.hooks.told, [(f"{ROOT}/{BAY}.mkv", f"{ROOT}/{BAY}/{BAY}.mkv", False)])

    def test_recreated_item_halts_after_its_batch_with_an_attention_item(self):
        self.plex.new_film_items = True
        for i in range(50):
            self.put(f"Sky Film {i} (2001).mkv")
        self.assertHalted("recreated", "Quiet Bay became a new item")
        self.assertEqual((self.run.batches_done, len(self.run.todo)), (0, 1), "the second batch never starts")
        self.assertLess(self.slept, 600, "a new item stays new: no use waiting")

    def test_lost_label_and_watch_state_halt(self):
        self.after(BAY, lambda items: items["7"].update(views=0))
        self.assertHalted("changed", "watched")

    def test_not_scanned_after_the_wait_halts(self):
        self.plex.scans = False
        self.assertHalted("not scanned", "not listed")
        self.assertGreaterEqual(self.slept, 1800)

    def test_the_wait_for_plex_does_not_run_while_someone_watches(self):
        self.plex.scans = False
        self.start()
        began = self.now

        def streaming():
            moved = os.path.isdir(os.path.join(self.disk, "Movies", BAY))
            return moved and self.now < began + 7200
        self.runner.streaming = streaming
        self.go()
        self.assertGreaterEqual(self.now - began, 7200 + 1700)

    def test_a_picture_plex_changed_is_put_back_and_the_run_goes_on(self):
        def swap(items):
            items["7"]["images"].update(posters="metadata://posters/new", arts="")
            items["7"]["offered"].update(posters=["metadata://posters/new", "metadata://posters/7"],
                                         arts=["metadata://art/7"])
            self.plex.on_scan = None
        self.after(BAY, swap)
        self.start()
        self.assertEqual(self.go().state, "done", self.run.halt)
        self.assertEqual(self.plex.items["7"]["images"], {"posters": "metadata://posters/7", "arts": "metadata://art/7"})

    def test_a_picture_swapped_by_the_scan_of_the_old_folder_is_put_back_too(self):
        def swap(items):
            items["7"]["images"].update(arts="")
            items["7"]["offered"].update(arts=["metadata://art/7"])
            self.plex.on_scan = None
        self.after("", swap)
        self.start()
        self.go()
        self.assertEqual(self.plex.items["7"]["images"]["arts"], "metadata://art/7")

    def no_longer_offered(self, item):
        """Plex shows another poster by itself, and has forgotten the one that was there."""
        item["images"]["posters"] = "metadata://posters/new"
        item["offered"]["posters"] = ["metadata://posters/new"]

    def test_a_picture_plex_no_longer_offers_comes_back_from_its_copy(self):
        for ref in ("upload://posters/mine", "metadata://posters/7"):
            with self.subTest(ref):
                self.setUp()
                self.plex.items["7"]["images"]["posters"] = ref
                self.after(BAY, lambda items: self.no_longer_offered(items["7"]))
                self.start()
                self.assertEqual(self.go().state, "done", self.run.halt)
                self.assertEqual(self.plex.fetch("/library/metadata/7/thumb"), ref.encode())
                self.assertIn("thumb", self.plex.items["7"]["locks"])
                self.assertLetGo()

    def test_a_film_that_goes_just_before_the_pictures_is_a_loss(self):
        """Its Undo is then measured against what was there before, and Plex's trash is left alone."""
        for new in (False, True):
            with self.subTest(new=new):
                self.setUp()
                self.loose(8, HOOK)
                self.plex.items["7"].update(labels=["Mine"], views=3)
                self.start()
                put_back, once = self.runner.pictures.put_back, [1]

                def first(*args):
                    if once and once.pop():
                        it = self.plex.items.pop("7")
                        if new:
                            self.plex.items["99"] = {**it, "rk": "99", "labels": [], "views": 0}
                    return put_back(*args)
                self.runner.pictures.put_back = first
                for _ in range(200):
                    with contextlib.suppress(OSError):
                        self.runner.step(self.run.id)
                    if self.run.state in ("done", "halted"):
                        break
                    self.now += 60
                self.assertEqual((self.run.state, self.run.halt["reason"]), ("halted", "recreated" if new else "not scanned"))
                self.assertEqual((self.run.lost, self.plex.auto, len(self.runner.unsettled())), (self.run.lost or "a batch", False, 1))

    def test_a_picture_that_cannot_be_put_back_stops_the_run_after_its_batch(self):
        self.after(BAY, lambda items: self.no_longer_offered(items["7"]))
        self.plex.deaf = True
        self.start()
        run = self.go()
        self.assertEqual((run.state, run.halt["reason"], run.halt["film"], run.batches_done), ("halted", "picture", "", 1))
        self.assertIn("poster", self.attention()["organize-halted"])
        self.assertEqual((self.plex.auto, self.runner.unsettled()), (True, []), "no film was lost")
        self.assertTrue(self.copies(), "to put it back by hand")
        self.assertIn("could not be put back. Copies of the pictures from before are kept", self.attention()["organize-halted"])

    def test_a_picture_lock_plex_does_not_take_back_is_told_as_that(self):
        self.plex.items["7"]["locks"] = ["thumb"]
        self.after(BAY, lambda items: items["7"].update(locks=[]))
        put = self.plex.put
        self.plex.put = lambda path: None if "thumb.locked" in path else put(path)
        self.start()
        self.assertEqual((self.go().halt or {}).get("reason"), "picture")
        self.assertIn("its poster is no longer locked. Copies of the pictures from before are kept", self.attention()["organize-halted"])

    def test_the_undo_of_a_loss_puts_back_the_pictures_from_before_it(self):
        def lose(items):
            items["7"].update(views=0)
            self.no_longer_offered(items["7"])
        self.plex.items["7"].update(views=2)
        self.after(BAY, lose)
        self.start()
        self.assertEqual(self.go().state, "halted")
        self.assertTrue(self.copies())
        self.plex.on_scan = None
        self.plex.items["7"]["views"] = 2
        self.runner.undo(self.run.id)
        self.assertEqual(self.go().state, "undone", self.run.halt)
        self.assertEqual(self.plex.fetch("/library/metadata/7/thumb"), b"metadata://posters/7")
        self.assertLetGo()

    def test_the_film_already_in_a_joined_folder_is_checked_too(self):
        self.put(f"Movies/{HOOK}/{HOOK} [720p].mkv")
        self.plex.film(8, "Sky-Hook", 2011, f"Movies/{HOOK}/{HOOK} [720p].mkv", f"Movies/{HOOK} [1080p].mkv", views=1)
        self.put(f"{HOOK} [1080p].mkv")
        self.after(HOOK, lambda items: items["8"].update(views=0))
        self.assertHalted("changed", "Sky-Hook")

    def test_a_subtitle_beside_the_film_is_looked_for_again(self):
        self.put(f"{BAY}.idx", ONE_TRACK)
        self.put(f"{BAY}.sub")
        self.loose(8, HOOK)
        self.start()
        self.go()
        alone = [p for kind, p in self.plex.calls if p in (f"/library/metadata/{n}?checkFiles=1" for n in (7, 8))]
        self.assertEqual(alone, ["/library/metadata/7?checkFiles=1"], "once, and only for the film that has one")

    def test_an_extra_that_moved_is_shown_to_plex_with_the_pictures_locked(self):
        self.put(f"{BAY}-trailer.mkv")
        self.start()
        self.assertEqual(self.go().state, "done")
        puts = [p for kind, p in self.plex.calls if kind == "put" and "prefs" not in p]
        self.assertEqual([("locked" in p, "refresh" in p) for p in puts], [(True, False), (False, True)])

    def test_a_film_plex_never_had_has_nothing_to_lose(self):
        self.put(f"{HOOK}.mkv")
        self.plex.scans = True
        self.start()
        self.assertEqual((self.go().state, self.run.films_moved), ("done", 2))

    def test_other_films_in_plexs_trash_keep_it_from_being_emptied(self):
        self.after("", lambda items: self.plex.trashed.append("99"))
        self.start()
        self.assertEqual(self.go().state, "done")
        self.assertFalse(self.plex.auto)
        self.assertIn("1 other", self.attention()["organize-trash"])
        self.plex.on_scan = None
        self.loose(8, HOOK)
        self.start()
        self.go()
        self.assertLetGo()
        self.assertEqual(self.attention(), {})

    def test_plex_going_down_as_its_trash_is_let_go_is_said_and_ends_nothing(self):
        self.start()
        put = self.plex.put

        def down(path):
            if "autoEmptyTrash=1" in path:
                raise OSError("refused")
            put(path)
        self.plex.put = down
        self.assertEqual(self.go().state, "done")
        self.assertIn("organize-trash", self.attention())
        self.assertEqual(self.lock_state(), {})

    def test_plex_down_before_anything_moved_leaves_nothing_on_hold(self):
        self.start()
        real = self.plex.get
        self.plex.get = lambda path: (_ for _ in ()).throw(OSError("refused")) if "type=1" in path else real(path)
        self.assertEqual((self.go().halt["reason"], self.renamed, self.plex.auto), ("plex", [], True))
        self.assertNotIn("Undo", self.attention()["organize-plex"])

    def test_plex_down_halts_with_organize_plex(self):
        self.start()
        real = self.plex.refresh

        def refresh(section, path):
            self.plex.get = lambda path: (_ for _ in ()).throw(OSError("refused"))
            real(section, path)
        self.plex.refresh = refresh
        run = self.go()
        self.assertEqual((run.state, run.halt["reason"]), ("halted", "plex"))
        self.assertIn("organize-plex", self.attention())

    def test_the_before_file_has_what_plex_had(self):
        self.start()
        self.go()
        with open(os.path.join(self.tmp, "organize", f"{self.run.id}-b1-before.json")) as f:
            before = json.load(f)
        self.assertEqual([(i["rk"], i["images"]["posters"]) for i in before["items"]], [("7", "metadata://posters/7")])


    def test_a_loss_keeps_plexs_trash_whatever_else_runs_until_someone_answers(self):
        first = self.organized(HOOK)
        self.loose(9, SIGNAL, views=1)
        self.plex.new_film_items = True
        self.start()
        lost = self.go()
        self.assertEqual((lost.halt["reason"], self.plex.auto, self.runner.unsettled()), ("recreated", False, [lost.id]))
        self.plex.new_film_items = False
        self.runner.undo(first.id)
        self.run = first
        self.assertEqual(self.go().state, "undone", first.halt)
        self.assertFalse(self.plex.auto, "the old item, with its watch history, is still in Plex's trash")
        self.assertIn("organize-halted", self.attention())
        with self.assertRaises(ValueError):
            self.runner.keep(first.id)
        self.runner.keep(lost.id)
        self.runner.settle()
        self.assertEqual((self.runner.unsettled(), self.attention()), ([], {}))
        self.assertLetGo()

    def test_the_undo_of_a_loss_lets_plexs_trash_go_at_its_end(self):
        self.loose(8, HOOK)
        self.after(BAY, lambda items: items["7"].update(views=0))
        self.start()
        self.assertEqual(self.go().state, "halted")
        self.plex.on_scan = None
        self.plex.items["7"]["views"] = 2
        self.runner.undo(self.run.id)
        self.assertEqual((self.go().state, self.runner.unsettled()), ("undone", []))
        self.assertLetGo()


class Crash(Exception):
    pass


class Restart(RunBase):
    def crash_at(self, n):
        """A runner whose process dies at the n-th rename."""
        def rename(a, b):
            if len(self.renamed) == n:
                raise Crash()
            self.rename(a, b)
        return self.make_runner(rename=rename)

    def again(self):
        """The service starts again: everything it knew is on disk."""
        self.runner.pipeline_lock.release()
        self.runner = self.make_runner()
        self.run = self.runner.load(self.run.id)
        return self.go()

    def test_restart_mid_batch_puts_back_the_cut_off_film_and_checks_the_batch(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        self.put(f"{HOOK}.en.srt")
        self.loose(9, SIGNAL)
        self.runner = self.crash_at(3)          # films in name order: the third is Sky-Hook, its .srt never moves
        self.start()
        with self.assertRaises(Crash):
            self.runner.step(self.run.id)
        self.assertIn(f"{HOOK}/{HOOK}.mkv", self.tree())
        run = self.again()
        self.assertEqual((run.state, run.films_moved, [h["reason"] for h in run.held]), ("done", 2, ["interrupted"]))
        self.assertEqual(self.tree(), [f"{SIGNAL}/{SIGNAL}.mkv", f"{BAY}/{BAY}.mkv", f"{HOOK}.en.srt", f"{HOOK}.mkv"])
        self.assertNotIn(HOOK, self.folders())
        self.assertLetGo()

    def test_a_film_not_yet_started_goes_in_the_next_batch(self):
        for i in range(3):
            self.loose(7 + i, (BAY, HOOK, SIGNAL)[i])
        self.runner = self.crash_at(1)
        self.start()
        with self.assertRaises(Crash):
            self.runner.step(self.run.id)
        run = self.again()
        self.assertEqual((run.state, run.films_moved, run.held), ("done", 3, []))

    def test_a_restart_in_the_check_checks_again(self):
        self.loose(7, BAY)
        self.start()
        self.runner.sleep = lambda s: (_ for _ in ()).throw(Crash())
        self.plex.scans = False
        with self.assertRaises(Crash):
            self.runner.step(self.run.id)
        self.plex.scans = True
        self.assertEqual((self.again().state, self.run.films_moved), ("done", 1))
        self.assertLetGo()

    def test_the_move_made_just_before_it_is_in_the_record_once(self):
        self.loose(7, BAY)

        def record(old, new):
            raise Crash()
        self.runner = self.make_runner(record=record)
        self.start()
        with self.assertRaises(Crash):
            self.runner.step(self.run.id)
        self.again()
        self.assertEqual(self.recorded, [(f"{ROOT}/{BAY}.mkv", f"{ROOT}/{BAY}/{BAY}.mkv")])


    def cut_off(self):
        """Killed when Quiet Bay has moved and Sky-Hook's subtitle has not; Plex is not there yet when it starts again."""
        self.loose(7, BAY)
        self.loose(8, HOOK)
        self.put(f"{HOOK}.en.srt")
        self.runner = self.crash_at(2)
        self.start()
        with self.assertRaises(Crash):
            self.runner.step(self.run.id)
        real, self.plex.get = self.plex.get, self.refused
        self.runner.pipeline_lock.release()
        self.runner = self.make_runner()
        self.run = self.runner.load(self.run.id)
        return real

    def refused(self, *a):
        raise OSError("refused")

    def test_a_restart_while_plex_still_starts_puts_the_film_back_and_waits(self):
        real = self.cut_off()
        for _ in range(2):
            self.runner.step(self.run.id)
            self.assertEqual(self.tree(), [f"{BAY}/{BAY}.mkv", f"{HOOK}.en.srt", f"{HOOK}.mkv"])
            self.assertEqual((self.run.state, self.run.films_moved), ("waiting", 1), self.run.halt)
            self.assertIn("Plex", self.run.note)
            self.assertEqual(self.lock_state(), {}, "others may use the NAS meanwhile")
        self.plex.get = real
        self.assertEqual((self.go().state, [h["reason"] for h in self.run.held]), ("done", ["interrupted"]))
        self.assertEqual(len(self.recorded), len(set(self.recorded)) , "each change once")
        self.assertLetGo()

    def test_plex_away_for_long_after_a_restart_halts_and_undo_is_offered(self):
        real = self.cut_off()
        run = self.go(60)
        self.assertEqual((run.state, run.halt["reason"], run.films_moved), ("halted", "plex", 1))
        self.assertIn("Undo", self.attention()["organize-plex"])
        self.assertTrue(self.runner.can_undo(run))
        self.plex.get = real
        self.runner.undo(run.id)
        self.assertEqual((self.go().state, self.folders()), ("undone", []))

    def test_plex_away_before_a_batch_is_waited_for(self):
        self.loose(7, BAY)
        self.start()
        real, self.plex.get = self.plex.get, self.refused
        self.runner.step(self.run.id)
        self.assertEqual((self.run.state, self.renamed), ("waiting", []), self.run.halt)
        self.assertIn("Plex", self.run.note)
        self.plex.get = real
        self.assertEqual(self.go().state, "done")

    def test_a_rollback_line_cut_short_does_not_spoil_the_next(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        self.start()
        path, real, asked = os.path.join(self.tmp, "organize", f"{self.run.id}.rollback.jsonl"), self.runner._line, []

        def line(run, **what):
            asked.append(what)
            if len(asked) == 3:                     # the second film's first
                with open(path, "a") as f:
                    f.write('{"op": "mkdir", "path": "/que')
                raise OSError(errno.ENOSPC, "No space left on device")
            real(run, **what)
        self.runner._line = line
        with self.assertRaises(OSError):
            self.runner.step(self.run.id)
        self.assertEqual((self.go().state, self.run.films_moved), ("done", 2))
        self.runner.undo(self.run.id)
        self.assertEqual((self.go().state, self.tree()), ("undone", [f"{BAY}.mkv", f"{HOOK}.mkv"]))


class Undo(RunBase):
    def undo(self, steps=20):
        self.runner.undo(self.run.id)
        return self.go(steps)

    def folder(self, name):
        return os.path.join(self.disk, "Movies", name)

    def test_undo_puts_every_file_back_newest_first(self):
        self.put(f"{BAY}.en.srt")
        run = self.organized(BAY, HOOK)
        del self.renamed[:]
        self.assertEqual(self.undo().state, "undone", run.halt)
        self.assertEqual(self.renamed, [(n, f"Movies/{n}") for n in (f"{HOOK}.mkv", f"{BAY}.en.srt", f"{BAY}.mkv")])
        self.assertEqual((self.tree(), self.folders()), ([f"{BAY}.en.srt", f"{BAY}.mkv", f"{HOOK}.mkv"], []))
        self.assertEqual((run.films_moved, run.undo["put_back"], run.undo["left"], run.undo["folders_left"]), (0, 3, [], []))
        self.assertEqual(sorted(run.undo["folders_removed"]), [f"{ROOT}/{BAY}", f"{ROOT}/{HOOK}"])
        self.assertLetGo()

    def test_undo_never_overwrites(self):
        self.put(f"{BAY}.en.srt")
        run = self.organized(BAY, HOOK)
        self.put(f"{BAY}.mkv", b"a new download")
        self.undo()
        self.assertEqual(run.state, "undone")
        self.assertEqual(self.tree(), [f"{BAY}.mkv", f"{BAY}/{BAY}.en.srt", f"{BAY}/{BAY}.mkv", f"{HOOK}.mkv"],
                         "a film goes back whole or not at all")
        self.assertEqual({(x["path"], x["why"]) for x in run.undo["left"]},
                         {(f"{ROOT}/{BAY}/{n}", f"{BAY}.mkv is in its old place again") for n in (f"{BAY}.mkv", f"{BAY}.en.srt")})

    def test_a_file_that_is_gone_is_listed_and_the_rest_goes_back(self):
        self.put(f"{BAY}.en.srt")
        run = self.organized(BAY)
        os.rename(self.folder(f"{BAY}/{BAY}.en.srt"), os.path.join(self.tmp, "elsewhere"))
        self.undo()
        self.assertEqual(self.tree(), [f"{BAY}.mkv"])
        self.assertEqual(run.undo["left"], [{"path": f"{ROOT}/{BAY}/{BAY}.en.srt", "why": "it is no longer there"}])

    def test_undo_removes_only_folders_it_made_and_only_when_empty(self):
        self.put(f"Movies/{FERRY}/poster.jpg")
        run = self.organized(BAY, HOOK, SIGNAL, FERRY)
        self.assertTrue(os.path.exists(self.folder(f"{FERRY}/{FERRY}.mkv")), "joined")
        os.rename(self.folder(f"{FERRY}/poster.jpg"), os.path.join(self.tmp, "poster.jpg"))
        os.mkdir(self.folder(f"{HOOK}/@eaDir"))
        self.put(f"Movies/{SIGNAL}/notes.txt")
        self.undo()
        self.assertEqual(self.folders(), [FERRY, SIGNAL, HOOK, f"{HOOK}/@eaDir"])
        self.assertEqual({x["path"] for x in run.undo["folders_left"]}, {f"{ROOT}/{HOOK}", f"{ROOT}/{SIGNAL}"})
        self.assertIn(f"{SIGNAL}/notes.txt", self.tree())

    def test_the_nfo_magnet_wrote_goes_with_its_folder_and_is_kept_beside_the_run(self):
        run = self.organized(BAY, HOOK)
        for f in (BAY, HOOK):
            self.put(f"Movies/{f}/movie.nfo", f.encode())
        with open(self.created, "w") as f:
            f.write(json.dumps({"at": "x", "path": f"{ROOT}/{BAY}/movie.nfo"}) + "\n")
        self.undo()
        self.assertEqual(self.folders(), [HOOK], "someone else's .nfo keeps its folder")
        kept = os.path.join(self.tmp, "organize", f"{run.id}-nfo")
        self.assertEqual(len(os.listdir(kept)), 1)
        with open(os.path.join(kept, os.listdir(kept)[0]), "rb") as f:
            self.assertEqual(f.read(), BAY.encode())

    def test_undo_waits_while_plex_plays(self):
        run = self.organized(BAY)
        self.watching = True
        self.undo(2)
        self.assertEqual((run.state, self.tree()), ("undoing", [f"{BAY}/{BAY}.mkv"]))
        self.assertIn("Plex", run.note)
        self.watching = False
        self.assertEqual(self.go().state, "undone")

    def test_undo_tells_the_nfo_writer_and_clears_the_halt(self):
        self.loose(7, BAY, views=1)
        self.plex.on_scan = lambda plex, path: plex.items["7"].update(views=0)
        self.start()
        self.assertEqual(self.go().state, "halted")
        self.assertIn("organize-halted", self.attention())
        self.plex.on_scan = None
        self.plex.items["7"]["views"] = 1
        self.assertEqual(self.undo().state, "undone", self.run.halt)
        self.assertEqual(self.hooks.told, [(f"{ROOT}/{BAY}/{BAY}.mkv", f"{ROOT}/{BAY}.mkv", False), ("gone", f"{ROOT}/{BAY}")])
        self.assertEqual((self.attention(), self.run.halt), ({}, None))
        self.assertLetGo()

    def test_undo_after_a_new_item_gives_the_old_one_its_file_back(self):
        self.loose(7, BAY, views=2, labels=["Keep"])
        self.plex.new_film_items = True
        self.start()
        self.assertEqual(self.go().halt["reason"], "recreated")
        self.plex.new_film_items = False
        new = next(rk for rk in self.plex.items if rk != "7")
        self.plex.on_scan = lambda plex, path: plex.trashed.append(new)       # its file went back
        self.assertEqual(self.undo().state, "undone", self.run.halt)
        self.assertEqual((self.plex.items["7"]["views"], self.tree()), (2, [f"{BAY}.mkv"]))
        self.assertLetGo()

    def test_undo_of_a_running_run_is_refused(self):
        self.loose(7, BAY)
        self.start()
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.runner.undo(self.run.id)
            self.watching = True
            self.runner.step(self.run.id)
        self.watching = False
        self.go()
        self.undo()
        with self.assertRaises(ValueError):
            self.runner.undo(self.run.id)

    def test_undo_puts_backs_are_in_the_rename_record(self):
        self.put(f"{BAY}.en.srt")
        self.organized(BAY)
        del self.recorded[:]
        self.undo()
        self.assertEqual(self.recorded, [(f"{ROOT}/{BAY}/{n}", f"{ROOT}/{n}") for n in (f"{BAY}.en.srt", f"{BAY}.mkv")])

    def test_undo_takes_the_nas_lock_around_every_slice(self):
        run = self.organized(BAY)
        seen = []
        self.plex.on_scan = lambda plex, path: seen.append(self.lock_state().get("holder"))
        self.undo()
        self.assertEqual(set(seen), {f"Magnet: Automatic: organizer undo 1 of run {run.id}"})
        self.assertEqual(self.lock_state(), {})

    def test_undo_leaves_a_film_visionary_is_using_or_that_just_changed(self):
        self.put(f"{BAY}.en.srt")
        run = self.organized(BAY, HOOK, SIGNAL)
        self.page = free(movies={"selected": {"items": [{"name": f"{BAY}.mkv"}]}})
        self.put(f"Movies/{HOOK}/{HOOK}.mkv", at=self.now)
        self.undo()
        self.assertEqual(self.tree(), [f"{SIGNAL}.mkv", f"{BAY}/{BAY}.en.srt", f"{BAY}/{BAY}.mkv", f"{HOOK}/{HOOK}.mkv"])
        why = {x["path"].rsplit("/", 1)[1]: x["why"] for x in run.undo["left"]}
        self.assertIn("in work", why[f"{BAY}.mkv"])
        self.assertIn("15 minutes", why[f"{HOOK}.mkv"])

    def test_undo_checks_plex_after_each_slice_and_halts_on_a_loss(self):
        self.organized(*(f"Film {i:02} (2001)" for i in range(51)))
        self.plex.items["70"].update(labels=["Keep"])                         # the newest, so in the first slice
        self.plex.on_scan = lambda plex, path: plex.items["70"].update(labels=[])
        run = self.undo()
        self.assertEqual((run.state, run.halt["reason"], run.films_moved), ("halted", "changed", 1))
        self.assertIn("Undo carries on", self.attention()["organize-halted"])
        self.plex.on_scan = None
        self.assertEqual(self.undo().state, "undone", "and the rest goes back when asked again")
        self.assertEqual(self.folders(), [])

    def test_undone_films_are_remembered_as_declined(self):
        self.organized(BAY)
        self.undo()
        self.assertEqual(self.store.get("organize.declined"), {f"{ROOT}/{BAY}.mkv": [10, LONG_AGO]})

    def test_what_undo_could_not_put_back_is_an_attention_item(self):
        run = self.organized(BAY)
        self.put(f"{BAY}.mkv", b"a new download")
        self.undo()
        said = self.attention()["organize-undo-left"]
        self.assertIn("1 file", said)
        self.assertIn(f"{BAY}.mkv", said)
        os.rename(os.path.join(self.disk, "Movies", f"{BAY}.mkv"), os.path.join(self.tmp, "elsewhere"))
        self.organized(HOOK)
        self.undo()
        self.assertEqual(self.attention(), {})
        self.assertEqual(run.state, "undone")

    def test_a_restart_in_the_middle_of_an_undo_carries_on(self):
        run = self.organized(BAY, HOOK)
        count = []

        def rename(a, b):
            if count:
                raise Crash()
            count.append(a)
            os.rename(a, b)
        self.runner.rename = rename
        self.runner.undo(run.id)
        with self.assertRaises(Crash):
            self.runner.step(run.id)
        self.runner.pipeline_lock.release()
        self.runner = self.make_runner()
        self.run = self.runner.load(run.id)
        self.assertEqual((self.go().state, self.tree()), ("undone", [f"{BAY}.mkv", f"{HOOK}.mkv"]))
        self.assertEqual((self.folders(), self.run.undo["put_back"]), ([], 2))
        self.assertLetGo()

    def test_an_undo_that_left_films_for_now_can_be_asked_for_again(self):
        run = self.organized(BAY, HOOK)
        self.page = free(orchestrator={"current": None, "finishing": {"stage": "upload"}, "finishing2": None})
        self.assertEqual((self.undo().state, len(run.undo["left"])), ("undone", 2))
        self.assertTrue(self.runner.can_undo(run))
        self.page = free()
        self.assertEqual((self.undo().state, run.undo["left"], run.undo["put_back"]), ("undone", [], 2))
        self.assertEqual((self.folders(), self.attention(), self.runner.can_undo(run)), ([], {}, False))

    def test_undo_is_offered_as_long_as_it_has_something_to_do(self):
        self.loose(7, BAY)
        self.start()
        self.assertFalse(self.runner.can_undo(self.run), "it has not ended")
        self.assertTrue(self.runner.can_undo(self.go()))
        gone = os.path.join(self.tmp, "elsewhere")
        os.rename(self.folder(f"{BAY}/{BAY}.mkv"), gone)
        self.assertFalse(self.runner.can_undo(self.run))
        os.rename(gone, self.folder(f"{BAY}/{BAY}.mkv"))
        self.undo()
        self.assertFalse(self.runner.can_undo(self.run))

    def test_an_undo_cut_off_after_one_that_halted_puts_its_own_films_back(self):
        self.organized(*(f"Film {i:02} (2001)" for i in range(60)))
        self.plex.items["79"].update(labels=["Keep"])
        self.plex.on_scan = lambda plex, path: plex.items["79"].update(labels=[])
        self.assertEqual(self.undo().state, "halted")
        self.plex.on_scan = None
        self.plex.items["79"].update(labels=["Keep"])
        self.runner.undo(self.run.id)
        self.runner._prepare = lambda *a: (_ for _ in ()).throw(Crash())
        with self.assertRaises(Crash):
            self.runner.step(self.run.id)
        self.runner.pipeline_lock.release()
        self.runner = self.make_runner()
        self.run = self.runner.load(self.run.id)
        self.assertEqual((self.go().state, self.folders(), self.run.undo["left"]), ("undone", [], []))

    def test_an_undo_can_be_stopped_and_goes_on_when_asked_again(self):
        run = self.organized(*(f"Film {i:02} (2001)" for i in range(51)))
        self.runner.undo(run.id)
        self.runner.step(run.id)
        self.runner.stop(run.id)
        self.assertEqual((self.go().state, run.halt["reason"], run.films_moved), ("halted", "stopped", 1))
        self.assertEqual((self.undo().state, self.folders()), ("undone", []))

    def test_undo_leaves_the_subtitle_beside_a_better_copy(self):
        self.put(f"{BAY}.en.srt")
        run = self.organized(BAY)
        os.remove(self.folder(f"{BAY}/{BAY}.mkv"))
        self.put(f"Movies/{BAY}/{BAY} [2160p].mkv")
        self.undo()
        self.assertEqual(self.tree(), [f"{BAY}/{BAY} [2160p].mkv", f"{BAY}/{BAY}.en.srt"])
        self.assertIn("its video", {x["path"]: x["why"] for x in run.undo["left"]}[f"{ROOT}/{BAY}/{BAY}.en.srt"])
        self.assertFalse(self.runner.can_undo(run), "asking again would change nothing")

    def test_undo_by_hand_is_refused_while_the_service_moves_films(self):
        run = self.organized(BAY)
        self.loose(30, HOOK)
        said = []

        def rename(a, b):
            os.rename(a, b)
            by_hand = self.make_runner(nas_lock=NasLock(""), pipeline_lock=PipelineLock(""))
            with self.assertRaises(ValueError) as e:
                by_hand.undo_offline(run.id)
            said.append(str(e.exception))
        self.runner = self.make_runner(rename=rename, nas_lock=NasLock(""), pipeline_lock=PipelineLock(""))
        self.start()
        self.assertEqual(self.go().state, "done")
        self.assertIn("moving", said[0])

    def test_undo_by_hand_takes_a_run_that_never_ended_only_when_no_service_has_it(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)

        def rename(a, b):
            if self.renamed:
                raise Crash()
            self.rename(a, b)
        service = self.runner = self.make_runner(rename=rename)
        self.assertTrue(service.serve())
        self.start()
        with self.assertRaises(Crash):
            service.step(self.run.id)
        service.pipeline_lock.release()
        by_hand = self.make_runner()
        with self.assertRaises(ValueError):
            by_hand.undo_offline(self.run.id)
        service.serving.release()                   # it is not there any more
        run = by_hand.undo_offline(self.run.id)
        self.assertEqual((run.state, self.tree(), self.folders()), ("undone", [f"{BAY}.mkv", f"{HOOK}.mkv"], []))
        self.assertEqual(self.store.get(SKIP_KEY) or [], [], "the .nfo writer has the folders back")
        self.assertLetGo()

    def test_undo_by_hand_waits_for_nobody(self):
        run = self.organized(BAY)
        self.copying, self.watching = "a copy into it is on its way", True
        self.assertEqual((self.runner.undo_offline(run.id).state, self.tree()), ("undone", [f"{BAY}.mkv"]))

    def test_plex_away_as_a_loss_is_undone_lets_its_trash_go_once_it_is_back(self):
        self.loose(9, SIGNAL, views=1)
        self.plex.new_film_items = True
        self.start()
        lost = self.go()
        real, self.plex.get, self.plex.put = (self.plex.get, self.plex.put), self.refused, self.refused
        self.assertEqual(self.runner.undo_offline(lost.id).state, "undone")
        self.assertIn("organize-trash", self.attention())
        self.runner.settle()
        self.assertFalse(self.plex.auto)
        self.plex.get, self.plex.put = real
        self.runner.settle()
        self.assertEqual(self.attention(), {})
        self.assertLetGo()

    def refused(self, *a):
        raise OSError("refused")

    def test_undo_by_hand_keeps_plexs_trash_while_the_films_move(self):
        run = self.organized(BAY)
        seen = []

        def rename(a, b):
            seen.append(self.plex.auto)
            os.rename(a, b)
        self.runner.rename = rename
        del self.plex.calls[:]
        self.runner.undo_offline(run.id)
        self.assertEqual(seen, [False])
        self.assertEqual([p for kind, p in self.plex.calls if kind == "scan"], ["/media/Movies", f"/media/Movies/{BAY}"],
                         "and is told where they are now")
        self.assertLetGo()

    def test_undo_without_plex_or_the_service(self):
        run = self.organized(BAY, HOOK)
        self.plex.get = self.plex.refresh = self.plex.put = lambda *a: (_ for _ in ()).throw(OSError("refused"))
        self.put(f"{BAY}.mkv", b"a new download")
        self.runner.undo_offline(run.id)
        self.assertEqual((run.state, run.undo["put_back"], len(run.undo["left"])), ("undone", 1, 1))
        self.assertEqual(self.lock_state(), {})


if __name__ == "__main__":
    unittest.main()
