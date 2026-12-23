"""The folder organizer's service: what it offers, what it does by itself, its routes and its command line
(made-up titles only)."""
import contextlib
import http.server
import io
import json
import os
import shutil
import threading
import types
import urllib.error
import urllib.request
from unittest import mock

from automatic import __main__ as service
from automatic.api import API, make_handler
from automatic.nfo import organize
from automatic.nfo.organize import Organizer
from organize_base import AUTO, BAY, FERRY, HOOK, MASTER, Q, ROOT, SIGNAL, TWO_TRACKS, free
from test_nfo_organize_run import RunBase

HOUR = 3600
OLD = "Old Film (1990)/Old Film (1990).mkv"


class Base(RunBase):
    def setUp(self):
        super().setUp()
        self.organizer = self.make()
        gate = types.SimpleNamespace(qbit=types.SimpleNamespace(configured=True, blocked=False, last_error=""), known={})
        self.api = API(gate, None, self.store, "tok", ("/downloads/", "/seedbox/downloads/"), log=lambda m: None)
        self.api.organize = self.organizer
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.api))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def make(self, auto=False):
        return Organizer(self.runner, [Q], lambda: self.roots().tv, auto=auto)

    def call(self, method, path, body=None):
        r = urllib.request.Request(self.url + path, method=method, headers={"Authorization": "Bearer tok"},
                                   data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.load(e)

    def get(self, path):
        status, doc = self.call("GET", path)
        self.assertEqual(status, 200, doc)
        return doc

    def ticks(self, n=1):
        for _ in range(n):
            self.organizer.tick()
            self.now += 60

    def library(self, root=ROOT):
        return next(x for x in self.get("/v1/organize")["libraries"] if x["root"] == root)

    def approve(self, exclude=(), root=ROOT):
        plan = self.library(root)["plan"]
        return self.call("POST", "/v1/organize/approve", {"plan": plan, "exclude": list(exclude)})

    def ids(self):
        plan = self.get(f"/v1/organize/plan?id={self.library()['plan']}")
        return {e["title"]: e["id"] for e in plan["entries"]}

    def organized_before(self):
        """The library has been through its first organize: its films have their folders."""
        self.put(f"Movies/{OLD}")
        self.ticks()
        self.assertEqual(self.library()["state"], "organized")


class Offers(Base):
    def test_a_new_library_is_scanned_and_offered_for_review(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        self.put("VID_0001.mkv")
        self.ticks()
        lib = self.library()
        self.assertEqual((lib["state"], lib["moves"], lib["held"]), ("offered", 2, 1))
        self.assertEqual(self.attention(), {"organize-review": f"2 films in {ROOT}. Nothing moves until you approve the "
                                                               "plan in Files."})
        plan = self.get(f"/v1/organize/plan?id={lib['plan']}")
        self.assertEqual((plan["root"], plan["counts"]), (ROOT, {"films_to_move": 2, "files_to_move": 2, "held": 1}))
        self.assertEqual(set(plan["entries"][0]), {
            "id", "action", "kind", "title", "year", "named_from", "folder", "join", "master", "files", "reason", "detail",
            "rating_keys"})

    def test_an_organized_library_offers_nothing(self):
        self.put(f"Movies/{BAY}/{BAY}.mkv")
        self.ticks()
        lib = self.library()
        self.assertEqual((lib["state"], lib["plan"], self.attention()), ("organized", None, {}))

    def test_nothing_moves_without_approve(self):
        self.loose(7, BAY)
        self.ticks(10)
        self.now += 7 * HOUR
        self.ticks(3)
        self.assertEqual((self.renamed, self.folders()), ([], []))

    def test_a_scan_that_finds_the_same_films_keeps_the_plan(self):
        self.loose(7, BAY)
        self.ticks()
        first = self.library()["plan"]
        self.now += 7 * HOUR
        self.ticks()
        self.assertEqual(self.library()["plan"], first, "the sheet may be open on it")
        self.loose(8, HOOK)
        self.now += 7 * HOUR
        self.ticks()
        self.assertNotEqual(self.library()["plan"], first)
        self.assertEqual(self.call("GET", f"/v1/organize/plan?id={first}")[0], 404)

    def test_approve_starts_a_run_with_the_excluded_entries_left(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        self.ticks()
        status, got = self.approve([self.ids()["Sky-Hook"]])
        self.assertEqual(status, 200, got)
        self.assertEqual((self.library()["state"], self.attention()), ("organized", {}))
        self.assertEqual(self.get("/v1/organize")["run"]["id"], got["run"])
        self.ticks(3)
        self.assertEqual(self.tree(), [f"{BAY}/{BAY}.mkv", f"{HOOK}.mkv"])
        doc = self.get("/v1/organize")
        self.assertEqual((doc["run"], doc["last"]["state"], doc["last"]["films_moved"]), (None, "done", 1))
        self.assertEqual(self.get(f"/v1/organize/run?id={got['run']}"), doc["last"])
        self.assertEqual(set(doc["last"]), {
            "id", "plan", "root", "auto", "state", "note", "total", "batches", "batches_done", "films_moved", "held", "halt",
            "undo", "started_at", "finished_at", "stopping", "can_undo", "unsettled"})

    def test_approve_refuses_a_stale_plan_or_a_second_run(self):
        self.loose(7, BAY)
        self.loose(9, SIGNAL, f"{SIGNAL}.mkv")
        self.put(f"movies-automated/{HOOK}.mkv")
        self.ticks()
        old = self.library()["plan"]
        self.loose(8, FERRY)
        self.now += 7 * HOUR
        self.ticks()
        self.assertEqual(self.call("POST", "/v1/organize/approve", {"plan": old, "exclude": []})[0], 409)
        self.assertEqual(self.approve()[0], 200)
        status, got = self.approve(root=AUTO)
        self.assertEqual((status, "running" in got["error"]), (409, True))
        self.assertEqual(self.call("POST", "/v1/organize/approve", {})[0], 400)

    def test_excluded_entries_are_not_offered_again_until_they_change(self):
        self.loose(7, BAY)
        self.ticks()
        self.assertEqual(self.approve([self.ids()["Quiet Bay"]]), (200, {"run": None, "declined": 1}))
        self.now += 7 * HOUR
        self.ticks()
        self.assertEqual((self.library()["state"], self.attention()), ("organized", {}))
        self.put(f"{BAY}.mkv", b"a better copy")
        self.now += 7 * HOUR
        self.ticks()
        self.assertEqual(self.library()["moves"], 1)

    def test_undone_films_are_not_offered_again_until_a_file_changes(self):
        self.loose(7, BAY)
        self.ticks()
        run = self.approve()[1]["run"]
        self.ticks(3)
        self.call("POST", "/v1/organize/undo", {"run": run})
        self.ticks(3)
        self.now += 7 * HOUR
        self.ticks()
        self.assertEqual((self.tree(), self.library()["state"]), ([f"{BAY}.mkv"], "organized"))

    def test_later_loose_films_get_the_same_offer(self):
        self.organized_before()
        self.loose(7, BAY)
        self.ticks()
        self.assertEqual(self.library()["state"], "organized", "it looks again every six hours")
        self.now += 6 * HOUR
        self.ticks()
        self.assertEqual((self.library()["state"], self.library()["moves"]), ("offered", 1))

    def test_scan_waits_while_plex_plays(self):
        self.loose(7, BAY)
        self.watching = True
        self.ticks(2)
        self.assertEqual(self.get("/v1/organize")["libraries"], [])
        self.watching = False
        self.ticks()
        self.assertEqual(self.library()["state"], "offered")

    def test_plex_away_at_a_scan_is_tried_again_later(self):
        self.loose(7, BAY)
        real, self.plex.get = self.plex.get, lambda path: (_ for _ in ()).throw(OSError("refused"))
        self.ticks()
        asked = len(self.plex.calls)
        self.plex.get = real
        self.ticks()
        self.assertEqual(len(self.plex.calls), asked, "not every minute")
        self.now += 600
        self.ticks()
        self.assertEqual(self.library()["state"], "offered")

    def test_a_plan_approved_during_a_scan_is_not_lost(self):
        self.loose(7, BAY)
        self.ticks()
        plan, scan, runs = self.library()["plan"], self.planner.scan, []

        def approved_meanwhile(root):
            found = scan(root)
            if not runs:
                runs.append(self.organizer.approve({"plan": plan})["run"])
            return found
        self.now += 6 * HOUR
        with mock.patch.object(self.planner, "scan", approved_meanwhile):
            self.ticks()
        doc = self.get("/v1/organize")
        self.assertEqual((doc["run"]["id"], self.library()["state"], self.attention()), (runs[0], "organized", {}),
                         "what the scan saw is out of date")
        self.ticks(3)
        self.assertEqual((self.tree(), self.library()["state"]), ([f"{BAY}/{BAY}.mkv"], "organized"))

    def test_a_scan_can_be_asked_for(self):
        self.organized_before()
        self.loose(7, BAY)
        self.assertEqual(self.call("POST", "/v1/organize/scan", {"root": ROOT}), (200, {"queued": True}))
        self.ticks()
        self.assertEqual(self.library()["state"], "offered")
        self.assertEqual(self.call("POST", "/v1/organize/scan", {"root": "/queue/Disk2/TV-Shows"})[0], 404)
        self.loose(8, HOOK)
        self.call("POST", "/v1/organize/scan", {"root": ROOT})
        real, self.plex.get = self.plex.get, lambda path: (_ for _ in ()).throw(OSError("refused"))
        self.ticks()
        self.plex.get = real
        self.now += 600
        self.ticks()
        self.assertEqual(self.library()["moves"], 2, "asked for while Plex was away: still owed")
        self.assertEqual(self.call("POST", "/v1/organize/scan", {})[0], 200)


    def test_one_library_that_cannot_be_looked_at_holds_up_no_other(self):
        self.loose(7, BAY)
        self.put(f"movies-automated/{HOOK}.mkv")
        os.chmod(os.path.join(self.disk, "Movies"), 0)
        self.addCleanup(os.chmod, os.path.join(self.disk, "Movies"), 0o755)
        self.ticks()
        self.assertEqual([x["root"] for x in self.get("/v1/organize")["libraries"]], [AUTO])
        self.assertIn(ROOT, self.attention()["organize-look"])
        asked = len(self.plex.calls)
        self.ticks(5)
        self.assertEqual(len(self.plex.calls), asked, "not every minute")
        os.chmod(os.path.join(self.disk, "Movies"), 0o755)
        self.now += 600
        self.ticks()
        self.assertEqual((self.library()["state"], "organize-look" in self.attention()), ("offered", False))

    def test_a_look_asked_for_by_hand_does_not_wait_after_one_that_failed(self):
        self.loose(7, BAY)
        movies = os.path.join(self.disk, "Movies")
        os.chmod(movies, 0)
        self.ticks()
        os.chmod(movies, 0o755)
        self.assertEqual(self.call("POST", "/v1/organize/scan", {"root": ROOT})[0], 200)
        self.ticks()
        self.assertEqual((self.library()["state"], self.attention().get("organize-look")), ("offered", None))

    def test_a_library_that_could_not_be_read_keeps_what_was_said_about_it(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        self.ticks()
        self.approve([self.ids()["Quiet Bay"], self.ids()["Sky-Hook"]])
        movies = os.path.join(self.disk, "Movies")
        os.chmod(movies, 0)
        self.now += 6 * HOUR
        self.ticks()
        os.chmod(movies, 0o755)
        os.rename(movies, movies + ".away")             # a drive that is not mounted: an empty folder
        os.mkdir(movies)
        self.now += 6 * HOUR
        self.ticks()
        os.rmdir(movies)
        os.rename(movies + ".away", movies)
        self.now += 6 * HOUR
        self.ticks()
        self.assertEqual((self.library()["state"], self.attention()), ("organized", {}))

    def test_a_plan_for_a_library_that_is_not_there_now_starts_nothing(self):
        self.loose(7, BAY)
        self.ticks()
        plan = self.library()["plan"]
        movies = os.path.join(self.disk, "Movies")
        os.rename(movies, movies + ".away")
        self.assertEqual(self.call("POST", "/v1/organize/approve", {"plan": plan, "exclude": []})[0], 409)
        os.rename(movies + ".away", movies)
        self.assertEqual(self.approve()[0], 200)

    def test_films_that_wait_for_a_subtitle_file_are_said_with_its_name(self):
        for i in range(3):
            self.loose(100 + i, f"Film {i} (2001)")
        idx = self.put("Film 1 (2001).idx", TWO_TRACKS)
        self.ticks()
        self.assertEqual((self.library()["state"], self.library()["held"]), ("organized", 3))
        said = self.attention()["organize-idx"]
        self.assertIn("3 films", said)
        self.assertIn("Film 1 (2001).idx", said)
        os.remove(idx)
        self.now += 6 * HOUR
        self.ticks()
        self.assertEqual((self.library()["state"], "organize-idx" in self.attention()), ("offered", False))


class ByItself(Base):
    """The automatic setting."""

    def setUp(self):
        super().setUp()
        self.organizer = self.api.organize = self.make(auto=True)

    def later(self):
        self.now += 6 * HOUR
        self.ticks(3)

    def test_auto_mode_runs_later_drops_without_review(self):
        self.organized_before()
        self.loose(7, BAY)
        self.later()
        self.assertEqual((self.tree(), self.attention()), ([OLD, f"{BAY}/{BAY}.mkv"], {}))
        last = self.get("/v1/organize")["last"]
        self.assertEqual((last["auto"], last["state"]), (True, "done"))

    def test_auto_mode_never_runs_a_first_organize(self):
        self.loose(7, BAY)
        self.ticks()
        self.later()
        self.assertEqual((self.renamed, self.library()["state"]), ([], "offered"))
        self.approve()
        self.ticks(3)
        self.loose(8, HOOK)
        self.later()
        self.assertIn(f"{HOOK}/{HOOK}.mkv", self.tree())

    def test_a_library_nobody_was_asked_about_is_still_a_first_organize(self):
        self.loose(7, BAY)
        self.put(f"{BAY}.mkv", at=self.now - 60)        # held as just copied
        self.ticks()
        self.assertEqual((self.library()["state"], self.library()["held"]), ("organized", 1))
        self.later()
        self.assertEqual((self.renamed, self.library()["state"]), ([], "offered"))

    def test_an_empty_library_is_still_a_first_organize(self):
        self.ticks()
        self.loose(7, BAY)
        self.later()
        self.assertEqual((self.renamed, self.library()["state"]), ([], "offered"))

    def test_auto_mode_offers_review_for_more_than_fifty_or_name_only_films(self):
        self.organized_before()
        self.loose(7, BAY)
        self.put(f"{HOOK}.mkv")                                 # Plex does not know it
        self.later()
        self.assertEqual((self.renamed, self.library()["moves"]), ([], 2))
        self.approve()
        self.ticks(3)
        for i in range(51):
            self.loose(100 + i, f"Film {i} (2001)")
        del self.renamed[:]
        self.later()
        self.assertEqual((self.renamed, self.library()["moves"]), ([], 51))

    def test_auto_mode_never_makes_a_collection_folder(self):
        self.organized_before()
        for rk, f in ((7, BAY), (8, HOOK)):
            self.put(f"Movies/Box Set/{f}.mkv")
            self.plex.film(rk, f[:-7], int(f[-5:-1]), f"Movies/Box Set/{f}.mkv")
        self.put(f"Movies/Bay Set/{FERRY}/{FERRY}.mkv")
        self.put(f"Movies/Bay Set/{SIGNAL}.mkv")
        self.plex.film(9, "Orchard Signal", 1998, f"Movies/Bay Set/{SIGNAL}.mkv")
        self.later()
        self.assertEqual([to for _, to in self.renamed], [f"Movies/Bay Set/{SIGNAL}/{SIGNAL}.mkv"])
        self.assertEqual((self.library()["state"], self.library()["moves"]), ("offered", 2))

    def test_auto_mode_leaves_masters_for_review(self):
        self.organized_before()
        self.loose(7, BAY, MASTER)
        self.loose(8, HOOK)
        self.later()
        self.assertEqual([a for a, _ in self.renamed], [f"{HOOK}.mkv"])
        plan = self.get(f"/v1/organize/plan?id={self.library()['plan']}")
        self.assertEqual([(e["title"], e["master"]) for e in plan["entries"]], [("Quiet Bay", True)])
        self.approve()
        self.ticks(3)
        self.assertIn(f"{BAY}/{MASTER}", self.tree())

    def test_auto_mode_waits_for_a_person_after_a_run_that_stopped(self):
        self.organized_before()
        self.loose(7, BAY, views=1)
        self.plex.on_scan = lambda plex, path: plex.items["7"].update(views=0)
        self.later()
        self.assertEqual(self.get("/v1/organize")["last"]["state"], "halted")
        self.plex.on_scan = None
        self.loose(8, HOOK)
        self.later()
        self.assertEqual((self.library()["state"], self.tree()), ("offered", [OLD, f"{BAY}/{BAY}.mkv", f"{HOOK}.mkv"]))


class Routes(Base):
    def test_undo_and_stop_routes(self):
        self.loose(7, BAY)
        self.ticks()
        run = self.approve()[1]["run"]
        self.assertEqual(self.call("POST", "/v1/organize/undo", {"run": run})[0], 409)
        self.ticks(3)
        self.assertEqual(self.call("POST", "/v1/organize/undo", {"run": run}), (200, {"undo": run}))
        self.assertEqual(self.get("/v1/organize")["run"]["state"], "undoing")
        self.ticks(3)
        self.assertEqual(self.tree(), [f"{BAY}.mkv"])
        self.assertEqual(self.call("POST", "/v1/organize/undo", {"run": run})[0], 409)
        self.loose(8, HOOK)
        self.call("POST", "/v1/organize/scan", {})
        self.ticks()
        run = self.approve()[1]["run"]
        self.assertEqual(self.call("POST", "/v1/organize/stop", {"run": run})[1]["id"], run)
        self.ticks()
        self.assertEqual(self.get("/v1/organize")["last"]["halt"]["reason"], "stopped")

    def lose(self):
        """A run after which Plex had made a new item."""
        self.loose(7, BAY, views=2)
        self.put(f"movies-automated/{HOOK}.mkv")
        self.ticks()
        self.plex.new_film_items = True
        run = self.approve()[1]["run"]
        self.ticks(3)
        self.plex.new_film_items = False
        self.assertEqual(self.get("/v1/organize")["last"]["halt"]["reason"], "recreated")
        return run

    def test_nothing_else_starts_until_a_loss_is_undone_or_kept(self):
        run = self.lose()
        self.assertTrue(self.get("/v1/organize")["last"]["unsettled"])
        status, got = self.approve(root=AUTO)
        self.assertEqual((status, "Plex" in got["error"]), (409, True), got)
        self.assertFalse(self.plex.auto, "the promise was: until Undo")
        self.assertEqual(self.call("POST", "/v1/organize/undo", {"run": run})[0], 200)
        self.ticks(3)
        self.assertEqual((self.get("/v1/organize")["last"]["unsettled"], self.approve(root=AUTO)[0]), (False, 200))

    def test_a_loss_can_be_kept(self):
        run = self.lose()
        self.assertEqual(self.call("POST", "/v1/organize/keep", {"run": run}), (200, {"kept": run}))
        self.assertEqual(self.call("POST", "/v1/organize/keep", {"run": run})[0], 409)
        self.ticks()
        self.assertTrue(self.plex.auto)
        self.assertNotIn("organize-halted", self.attention())
        self.assertIn(f"{BAY}/{BAY}.mkv", self.tree())
        self.assertEqual(self.approve(root=AUTO)[0], 200)

    def test_a_loss_with_nothing_left_to_undo_still_waits_for_its_answer(self):
        run = self.lose()
        shutil.rmtree(os.path.join(self.disk, "Movies", BAY))
        self.assertEqual([(r["id"], r["can_undo"], r["unsettled"]) for r in self.get("/v1/organize")["runs"]],
                         [(run, False, True)])

    def test_the_next_run_clears_what_an_undo_before_it_left(self):
        self.loose(7, BAY)
        self.put(f"movies-automated/{HOOK}.mkv")
        self.ticks()
        run = self.approve()[1]["run"]
        self.ticks(3)
        self.put(f"Movies/{BAY}.mkv")
        self.call("POST", "/v1/organize/undo", {"run": run})
        self.ticks(3)
        self.assertIn("organize-undo-left", self.attention())
        self.approve(root=AUTO)
        self.assertNotIn("organize-undo-left", self.attention())

    def test_an_earlier_run_can_still_be_undone(self):
        self.loose(7, BAY)
        self.put(f"movies-automated/{HOOK}.mkv")
        self.ticks()
        first = self.approve()[1]["run"]
        self.ticks(3)
        second = self.approve(root=AUTO)[1]["run"]
        self.ticks(3)
        doc = self.get("/v1/organize")
        self.assertEqual((doc["last"]["id"], [r["id"] for r in doc["runs"]]), (second, [second, first]))
        self.assertTrue(all(r["can_undo"] for r in doc["runs"]))
        self.call("POST", "/v1/organize/undo", {"run": first})
        self.ticks(3)
        self.assertEqual([r["id"] for r in self.get("/v1/organize")["runs"]], [second], "nothing left to undo in the first")

    def test_an_undo_the_service_was_killed_at_goes_on(self):
        self.loose(7, BAY)
        self.ticks()
        run = self.approve()[1]["run"]
        self.ticks(3)

        class Killed(BaseException):
            pass
        for writes in (1, 2):
            left, real = [writes], self.store.put

            def put(key, value):
                left[0] -= 1
                if not left[0]:
                    raise Killed()
                real(key, value)
            with mock.patch.object(self.store, "put", put), contextlib.suppress(Killed):
                self.organizer.undo({"run": run})
            self.runner.serving.release()
            self.runner = self.make_runner()
            self.organizer = self.api.organize = self.make()
            self.ticks(3)
            if self.tree() != [f"{BAY}.mkv"]:
                self.assertEqual(self.call("POST", "/v1/organize/undo", {"run": run})[0], 200)
                self.ticks(3)
            self.assertEqual(self.tree(), [f"{BAY}.mkv"])

    def test_settings_default_from_env_and_put_persists(self):
        self.assertEqual(self.get("/v1/organize/settings"), {"auto": False})
        self.api.organize = self.make(auto=True)
        self.assertEqual(self.get("/v1/organize/settings"), {"auto": True})
        self.assertEqual(self.call("PUT", "/v1/organize/settings", {"auto": False}), (200, {"auto": False}))
        self.api.organize = self.make(auto=True)
        self.assertEqual(self.get("/v1/organize"), {"auto": False, "libraries": [], "run": None, "last": None, "runs": []})
        self.assertEqual(self.call("PUT", "/v1/organize/settings", {"auto": "yes"})[0], 400)

    def test_what_is_not_there_is_a_404(self):
        for method, path, body in (("GET", "/v1/organize/plan?id=../../x", None), ("GET", "/v1/organize/run?id=x", None),
                                   ("POST", "/v1/organize/undo", {"run": "x"}), ("POST", "/v1/organize/stop", {"run": "x"}),
                                   ("POST", "/v1/organize/approve", {"plan": "x"}), ("GET", "/v1/organize/other", None)):
            self.assertEqual(self.call(method, path, body)[0], 404, path)

    def test_routes_are_404_when_the_organizer_is_off(self):
        self.api.organize = None
        for method, path in (("GET", "/v1/organize"), ("GET", "/v1/organize/plan?id=x"), ("POST", "/v1/organize/approve")):
            self.assertEqual(self.call(method, path, {} if method == "POST" else None), (404, {"error": "no such endpoint"}))

    def test_a_restart_carries_the_run_on(self):
        self.loose(7, BAY)
        self.ticks()
        self.approve()
        self.runner.pipeline_lock.release()
        self.runner.serving.release()
        self.runner = self.make_runner()
        self.organizer = self.api.organize = self.make()
        self.ticks(3)
        self.assertEqual((self.tree(), self.get("/v1/organize")["last"]["state"]), ([f"{BAY}/{BAY}.mkv"], "done"))

    def test_the_library_move_keeps_off_films_that_are_moving(self):
        self.loose(7, BAY)
        self.ticks()
        self.approve()
        seen = []
        self.plex.on_scan = lambda plex, path: seen.append(
            [bool(self.organizer.busy([p])) for p in (f"{ROOT}/{BAY}", f"{ROOT}/{HOOK}")])
        self.ticks()
        self.assertEqual((seen[0], self.organizer.busy([f"{ROOT}/{BAY}"])), ([True, False], ""))


class Startup(Base):
    sorter = None

    def start(self, **env):
        relay = types.SimpleNamespace(call=lambda *a, **k: {"active": []})
        ctx = types.SimpleNamespace(store=self.store, relay=relay, paths=self.paths, roots=self.roots, sorter=self.sorter)
        api = types.SimpleNamespace(organize=None, streaming=lambda: True, mover=None, nfo=self.hooks, library_move=None)
        base = {"DATA_DIR": self.tmp, "PLEX_URL": "", "PLEX_PREFS": ""}
        with mock.patch.dict(os.environ, {**base, **env}):
            return service.start_organize(ctx, api), api.organize

    def plex_env(self):
        prefs = os.path.join(self.tmp, "Preferences.xml")
        with open(prefs, "w") as f:
            f.write('<Preferences PlexOnlineToken="made-up"/>')
        return {"PLEX_URL": "http://127.0.0.1:9", "PLEX_PREFS": prefs}

    def test_a_film_waits_for_the_download_that_will_replace_it(self):
        film, why = f"{ROOT}/{BAY}.mkv", "a download is on its way to replace something in it"
        self.sorter = types.SimpleNamespace(will_replace=lambda paths: why if film in paths else "")
        copying = self.start(ORGANIZE="true", **self.plex_env())[0].runner.copying
        self.assertEqual((copying([film, f"{ROOT}/{BAY}"]), copying([f"{ROOT}/{HOOK}.mkv"])), (why, ""))

    def test_it_needs_its_switch_and_plex(self):
        plex = self.plex_env()
        self.assertEqual(self.start(ORGANIZE="true"), (None, None))
        self.assertEqual(self.start(**plex), (None, None), "off unless it is switched on")
        got, on_api = self.start(ORGANIZE="true", ORGANIZE_AUTO="1", ORGANIZE_LOCK="/srv/a/x.lock",
                                 NAS_LOCK_STATE="/srv/b/nas-lock.json", VISIONARY_URL="http://mac:1",
                                 VISIONARY_KEY="/keys/visionary-look", **plex)
        self.assertIs(got, on_api)
        self.assertEqual((got.settings(), got.runner.pipeline_lock.path, got.runner.nas_lock.path),
                         ({"auto": True}, "/srv/a/x.lock", "/srv/b/nas-lock.json"))
        self.assertEqual((got.planner.visionary.urls, got.planner.visionary.key_file), (["http://mac:1"], "/keys/visionary-look"))


class CommandLine(Base):
    def run_main(self, *argv):
        out = io.StringIO()
        with mock.patch.object(organize, "_from_env", lambda: self.organizer), contextlib.redirect_stdout(out):
            code = organize.main(list(argv))
        return code, json.loads(out.getvalue())

    def test_plan_command_counts_and_moves_nothing(self):
        self.loose(7, BAY)
        self.put("VID_0001.mkv")
        self.put(f"Movies/{HOOK}/{HOOK}.mkv")
        self.assertEqual(self.run_main("plan"), (0, {
            "libraries": 2, "films_to_move": 1, "files_to_move": 1, "held": {"unidentified": 1},
            "left": {"film_folders": 1, "collection_folders": 0}, "masters": 0, "visionary_answered": True}))
        self.assertEqual((self.renamed, self.store.get("organize.libraries"), self.attention()), ([], None, {}))
        self.assertEqual(self.run_main("plan", "--root", AUTO)[1]["films_to_move"], 0)

    def test_rename_check_counts_a_folder_that_would_change_a_name(self):
        self.loose(7, BAY)
        self.loose(8, HOOK)
        named = lambda file, folder, streams, kind: types.SimpleNamespace(
            planned_name=f"{folder}.mkv" if file.startswith("Sky") else file)
        with mock.patch.object(organize, "describe", named), \
                mock.patch.object(self.planner.plex, "find", lambda file, kind: object()):
            self.assertEqual(self.run_main("plan", "--rename-check")[1]["rename_risk"], 1)

    def test_undo_command_exits_nonzero_when_something_is_left(self):
        run = self.organized(BAY, HOOK)
        self.put(f"{BAY}.mkv", b"a new download")
        code, got = self.run_main("undo", run.id)
        self.assertEqual((code, got["put_back"], len(got["left"])), (1, 1, 1))

    def test_an_unknown_command_says_how(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(organize.main([]), 2)
        self.assertIn("plan", err.getvalue())
