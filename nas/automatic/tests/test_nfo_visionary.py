"""The shared Visionary check: what the upscaler on the owner's Mac has a hand in, read from its state page and
kept for when the Mac is away (made-up titles only)."""
import json
import os
import shutil
import tempfile
import unittest

from automatic.nfo.visionary import RECENT_S, Visionary
from automatic.store import Store

T = "/queue/Disk2/TV-Shows"
SHOW = f"{T}/Example Show (2016)"
EP = "Example Show - S01E01 - One (1080p BluRay x265 GRP).mkv"
MASTER = "Quiet Bay (2015) [2160p BluRay x265] HDR10 DV upscaled.mkv"
FILM = "Quiet Bay (2015) [1080p BluRay x264]-GRP.mkv"


def page(**more):
    """Visionary's state page with nothing in work."""
    out = {"orchestrator": {"current": None, "finishing": None, "finishing2": None},
           "movies": {"selected": {"items": []}}, "dv_convert": {"queue": []},
           "series": {"active": []}, "up_next": [], "keyed_folders": [], "renames": {"error": None}}
    for key, v in more.items():
        out[key] = {**out[key], **v} if isinstance(out.get(key), dict) else v
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.now, self.calls, self.answer = 1_800_000_000.0, [], page()
        self.key = os.path.join(self.tmp, "visionary-look")
        self.enter("k\n")
        self.v = self.make()

    def enter(self, text):
        """As Visionary writes it: a new file renamed over the old one."""
        with open(self.key + ".new", "w") as f:
            f.write(text)
        os.replace(self.key + ".new", self.key)

    def make(self, url="http://mac:1"):
        def fetch(address, headers):
            self.calls.append((address, headers))
            got = self.answer(address) if callable(self.answer) else self.answer
            if isinstance(got, Exception):
                raise got
            return got if isinstance(got, bytes) else json.dumps(got).encode()
        return Visionary(self.store, url, self.key, fetch=fetch, clock=lambda: self.now, log=lambda m: None, follows=True)

    def why(self, folder=SHOW, files=None, **state):
        self.answer = page(**state)
        self.assertTrue(self.v.refresh())
        return self.v.busy(folder, files or {EP: 0})


class Work(Base):
    def test_a_folder_with_nothing_in_work_is_free(self):
        self.assertEqual(self.why(), "")

    def test_a_show_is_busy_only_while_an_episode_is_uploaded_into_it(self):
        name = os.path.basename(SHOW)
        for key in ("finishing", "finishing2"):
            state = {"orchestrator": {key: {"ep": "S01E01", "series": name, "stage": "upload"}}}
            self.assertIn("Visionary", self.why(**state), key)
            self.assertIn("Visionary", self.why(folder=SHOW + "/", **state), key)
            self.assertEqual(self.why(folder=f"{T}/Other Show (2001)", **state), "", key)
            self.assertEqual(self.why(orchestrator={key: {"ep": "S01E01", "series": name, "stage": "remux"}}), "", key)
        for state in ({"series": {"active": [name]}}, {"up_next": [{"series": name}]},
                      {"orchestrator": {"current": {"kind": "episode", "series": name, "source_name": EP}}}):
            self.assertEqual(self.why(**state), "", "it looks the folder up again")

    def test_an_upload_that_names_no_show_holds_every_folder(self):
        self.assertIn("Visionary", self.why(orchestrator={"finishing": {"ep": "S09E09", "stage": "upload"}}))
        film = {"source": FILM, "movie": True, "stage": "upload"}
        self.assertEqual(self.why(orchestrator={"finishing": film}), "", "a film's says which film")

    def test_names_as_the_nas_sends_them_over_ftp_are_known(self):
        for sent in ("Br\u00a8\u00b9no", "Br\u00c3\u00bcno", "Br\u00fcno", "Bru\u0308no"):
            state = {"orchestrator": {"finishing": {"series": f"{sent} (2001)", "stage": "upload"}}}
            for real in ("Br\u00fcno (2001)", "Bru\u0308no (2001)"):
                self.assertIn("Visionary", self.why(folder=f"{T}/{real}", **state), (sent, real))
            state = {"movies": {"selected": {"items": [{"name": f"{sent}.mkv"}]}}}
            self.assertIn("Visionary", self.why(files={"Br\u00fcno.mkv": 0}, **state), sent)

    def test_a_file_in_work_makes_its_folder_busy(self):
        for state in ({"movies": {"selected": {"items": [{"name": FILM}]}}},
                      {"orchestrator": {"finishing": {"source": FILM, "movie": True, "stage": "upload"}}},
                      {"orchestrator": {"finishing2": {"source": FILM, "movie": True, "stage": "upload"}}},
                      {"dv_convert": {"queue": [{"name": FILM, "state": "fetching"}]}}):
            self.assertIn(FILM, self.why(files={FILM: 0}, **state), state)
            self.assertEqual(self.why(**state), "", state)

    def test_a_finished_conversion_is_not_in_work(self):
        self.assertEqual(self.why(files={FILM: 0}, dv_convert={"queue": [{"name": FILM, "state": "done"}]}), "")

    def test_while_it_revises_a_masters_sound_every_folder_with_a_master_is_busy(self):
        state = {"orchestrator": {"revising": {"title": "Quiet Bay"}}}
        self.assertTrue(self.why(files={MASTER: 0}, **state))
        self.assertEqual(self.why(files={FILM: 0}, **state), "")

    def test_a_file_changed_in_the_last_six_hours_keeps_its_folder_only_without_an_answer(self):
        self.assertEqual(RECENT_S, 6 * 3600)
        new, old = {EP: self.now - RECENT_S + 60}, {EP: self.now - RECENT_S - 60}
        self.assertEqual(self.why(files=new), "", "the page says what is uploaded now")
        self.answer = OSError("no route")
        self.v.refresh()
        self.assertIn("6 hours", self.v.busy(SHOW, new))
        self.assertEqual(self.v.busy(SHOW, old), "")


class Keyed(Base):
    def test_a_folder_its_records_are_keyed_on(self):
        self.why(keyed_folders=[SHOW, "/queue/Disk2/YouTube/A Channel"])
        self.assertTrue(self.v.keyed(SHOW))
        self.assertTrue(self.v.keyed(SHOW + "/"))
        self.assertTrue(self.v.keyed("/queue/Disk2/YouTube"), "it holds one")
        self.assertTrue(self.v.keyed(SHOW + "/Season 1"), "it is inside one")
        self.assertFalse(self.v.keyed(f"{T}/Example Show (2016) (2016)"))

    def test_it_goes_ahead_when_visionary_can_follow_the_rename(self):
        self.assertEqual(self.why(keyed_folders=[SHOW]), "")
        stuck = {"renames": {"error": "line 3: no such volume"}}
        self.assertIn("line 3", self.why(keyed_folders=[SHOW], **stuck))
        self.assertEqual(self.why(keyed_folders=[], **stuck), "", "nothing to follow")

    def test_without_a_record_it_can_read_the_folder_stays(self):
        self.why(keyed_folders=[SHOW])
        self.v.follows = False
        self.assertIn("RENAMES_COPY", self.v.busy(SHOW, {EP: 0}))
        self.assertEqual(self.v.busy(f"{T}/Other Show (2001)", {EP: 0}), "")

    def test_an_accent_written_the_macs_way_is_the_same_name(self):
        self.why(keyed_folders=[f"{T}/Cafe\u0301 (2001)"])
        self.assertTrue(self.v.keyed(f"{T}/Caf\u00e9 (2001)"))


class Answers(Base):
    def test_the_last_answer_is_used_while_the_mac_is_away(self):
        self.why(keyed_folders=[SHOW], orchestrator={"finishing": {"source": FILM, "movie": True, "stage": "upload"}})
        saved = self.now
        self.now += 90000
        self.answer = OSError("no route")
        again = self.make()
        self.assertFalse(again.refresh())
        self.assertTrue(again.keyed(SHOW) and again.busy("/queue/Disk2/Movies/Quiet Bay (2015)", {FILM: 0}))
        self.assertEqual(again.status(), {"on": True, "answered": False, "saved_at": saved})

    def test_an_old_answer_no_longer_holds_every_folder(self):
        unnamed = {"orchestrator": {"finishing": {"ep": "S09E09", "stage": "upload"}}}
        stuck = {"keyed_folders": [SHOW], "renames": {"error": "line 3: no such volume"}}
        for state in (unnamed, stuck):
            self.now = 1_800_000_000.0
            self.assertTrue(self.why(**state))
            self.answer = OSError("no route")
            self.now += RECENT_S - 60
            self.v.refresh()
            self.assertTrue(self.v.busy(SHOW, {EP: 0}), state)
            self.now += 120
            self.v.refresh()
            self.assertEqual(self.v.busy(SHOW, {EP: 0}), "", state)
            self.assertTrue(self.why(**state), "it says so again")

    def test_an_old_answer_still_holds_the_files_and_shows_it_names(self):
        name = os.path.basename(SHOW)
        self.why(movies={"selected": {"items": [{"name": FILM}]}}, orchestrator={"finishing": {"series": name, "stage": "upload"}})
        self.answer = OSError("no route")
        self.now += 30 * 86400
        self.v.refresh()
        self.assertTrue(self.v.busy(SHOW, {EP: 0}) and self.v.busy("/queue/Disk2/Movies/Quiet Bay (2015)", {FILM: 0}))

    def test_a_page_that_lacks_what_is_read_here_counts_as_no_answer(self):
        self.why(keyed_folders=[SHOW])
        bad = [b"<html>", b"[]", b"null"]
        for key in ("orchestrator", "movies", "dv_convert", "keyed_folders", "renames"):
            bad.append({k: v for k, v in page().items() if k != key})
        bad += [page(movies={"selected": None}), page(dv_convert={"queue": None}), page(orchestrator={"finishing": "x"}),
                page(dv_convert={"queue": ["x"]}), page(keyed_folders=[None]),
                {**page(), "renames": None}]
        for answer in bad:
            self.answer = answer
            self.assertFalse(self.v.refresh(), answer)
            self.assertTrue(self.v.keyed(SHOW), "the saved answer stands")

    def test_never_answered_leaves_only_the_rule_of_six_hours(self):
        self.answer = OSError("refused")
        self.assertFalse(self.v.refresh())
        self.assertEqual(self.v.status(), {"on": True, "answered": False, "saved_at": None})
        self.assertFalse(self.v.keyed(SHOW))
        self.assertEqual(self.v.busy(SHOW, {EP: 0}), "")
        self.assertTrue(self.v.busy(SHOW, {EP: self.now}))

    def test_without_an_address_nothing_is_asked_and_nothing_saved_is_used(self):
        self.why(keyed_folders=[SHOW])
        self.calls.clear()
        off = self.make(url="")
        self.assertFalse(off.refresh())
        self.assertEqual((self.calls, off.keyed(SHOW)), ([], False))
        self.assertEqual(off.status(), {"on": False, "answered": False, "saved_at": None})
        self.assertTrue(off.busy(SHOW, {EP: self.now}))

    def test_one_read_a_time_with_its_key_from_the_first_address_that_answers(self):
        self.answer = lambda address: OSError("away") if "mac-a" in address else page(keyed_folders=[SHOW])
        v = self.make(url="http://mac-a:1/, http://mac-b:1")
        self.assertTrue(v.refresh())
        self.assertEqual([c[0] for c in self.calls], ["http://mac-a:1/api/state", "http://mac-b:1/api/state"])
        self.assertEqual(self.calls[0][1], {"Authorization": "Bearer k"})
        v.keyed(SHOW), v.busy(SHOW, {EP: 0})
        self.assertEqual(len(self.calls), 2)
        self.answer = page()
        self.assertTrue(v.refresh())
        self.assertEqual(len(self.calls), 3, "the first one answered, so the second is not asked")

    def test_a_new_key_counts_at_the_next_check(self):
        self.v.refresh()
        self.enter("k2\n")
        self.v.refresh()
        self.assertEqual([c[1] for c in self.calls], [{"Authorization": "Bearer k"}, {"Authorization": "Bearer k2"}])

    def test_without_a_key_nothing_is_asked_and_the_saved_answer_stands(self):
        self.why(keyed_folders=[SHOW])
        self.calls.clear()
        said = []
        self.v.log = said.append
        for text in ("", " \n", "two words\n", "two\nlines\n", "k\u00e9y"):
            self.enter(text)
            self.assertFalse(self.v.refresh(), text)
        os.remove(self.key)
        self.assertFalse(self.v.refresh())
        self.assertEqual((self.calls, self.v.keyed(SHOW), len(said)), ([], True, 1))
        self.enter("k\n")
        self.assertTrue(self.v.refresh())

    def test_the_key_is_never_logged(self):
        said = []
        self.enter("secret-key\n")
        self.answer = OSError("refused")
        self.v.log = said.append
        self.v.refresh()
        self.assertTrue(said and not any("secret-key" in m for m in said), said)

    def test_a_mac_that_stays_away_is_logged_once(self):
        said = []
        self.v.log = said.append
        self.answer = OSError("no route")
        self.v.refresh(), self.v.refresh()
        self.assertEqual(len(said), 1)
        self.answer = page()
        self.v.refresh()
        self.answer = OSError("no route")
        self.v.refresh()
        self.assertEqual(len(said), 2)


if __name__ == "__main__":
    unittest.main()
