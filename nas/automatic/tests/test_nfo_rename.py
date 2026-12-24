"""Which new films get a name, and what a name may say (made-up titles only)."""
import os
import shutil
import tempfile
import unittest

from automatic.nfo.constants import AUTOMATIC, OWNER, RENAME_GUARD_MAX
from automatic.nfo.paths import Paths
from automatic.nfo.rename import HALTED_KEY, RENAME_KEY, Renamer, header_words, off, proven_name
from automatic.store import Store
from test_nfo_probe import matroska, video

FOLDER = "/queue/Disk2/Movies/Quiet Bay (2015)"
PLAIN = "Quiet Bay (2015) [2160p UHD BluRay REMUX HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv"
FULL = "Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv"
HDR = "Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv"
PLUS = "Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10+ HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv"
DV = "Quiet Bay (2015) [2160p UHD BluRay REMUX DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv"
SCENE = "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HEVC.TrueHD.7.1.Atmos-GRP.mkv"
PQ, SDR = {"transfer": "smpte2084"}, {"transfer": "bt709", "dv_profile": "none"}
P8 = {"transfer": "smpte2084", "dv_profile": "8", "dv_compat": "1"}


class Words(unittest.TestCase):
    def test_what_a_header_shows(self):
        for attrs, words in ((P8, ("HDR10", True)), (SDR, ("none", False)), (PQ, ("HDR10", None)), ({}, ("", None)),
                             ({"transfer": "arib-std-b67", "dv_profile": "none"}, ("HDR", False)),
                             ({"transfer": "smpte2084", "dv_profile": "5", "dv_compat": "0"}, ("", True)),
                             ({"dv_profile": "7", "dv_compat": "6", "transfer": "smpte2084"}, ("HDR10", True))):
            self.assertEqual(header_words(attrs), words, attrs)

    def test_a_name_gains_only_what_the_header_proves(self):
        for new, attrs, name in ((FULL, P8, FULL), (FULL, {**PQ, "dv_profile": "none"}, HDR), (FULL, {}, PLAIN),
                                 (PLUS, PQ, PLUS), (PLUS, {}, PLAIN), (HDR, SDR, PLAIN),
                                 (FULL, {"transfer": "smpte2084", "dv_profile": "5", "dv_compat": "0"}, DV)):
            self.assertEqual(proven_name(SCENE, new, attrs), (name, ""), (new, attrs))

    def test_a_word_the_name_has_needs_no_proof_and_is_never_lost(self):
        self.assertEqual(proven_name("Quiet.Bay.2015.2160p.REMUX.HDR10.DV.HEVC-GRP.mkv", FULL, {}), (FULL, ""))
        self.assertEqual(proven_name(FULL, FULL, {}), (FULL, ""))

    def test_a_word_the_header_contradicts_keeps_the_name_as_it_is(self):
        name, why = proven_name("Quiet.Bay.2015.2160p.HDR10.HEVC-GRP.mkv", HDR, SDR)
        self.assertEqual((name, why), (None, "its name says HDR10, and its video is not HDR"))
        name, why = proven_name("Quiet.Bay.2015.2160p.DV.HDR10.HEVC-GRP.mkv", FULL, {**PQ, "dv_profile": "none"})
        self.assertEqual((name, why), (None, "its name says Dolby Vision, and its video has none"))


class FakeMover:
    def __init__(self):
        self.asked, self.jobs, self.clock = [], [], lambda: 5.0

    def enqueue_names(self, folder, names, by=""):
        self.asked.append((folder, names, by))
        return {"id": len(self.asked)}

    def names(self, folder=None):
        return [j for j in self.jobs if folder in (None, j["src"])]


class Offers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store, self.mover = Store(os.path.join(self.tmp, "s.db")), FakeMover()
        self.addCleanup(self.store.close)
        self.store.put(RENAME_KEY, True)
        self.r = Renamer(self.store, Paths({"/queue/Disk2": self.tmp}, {}), self.mover, log=lambda m: None)
        os.makedirs(os.path.join(self.tmp, "Movies", "Quiet Bay (2015)"))

    def put(self, name, data):
        with open(os.path.join(self.tmp, "Movies", "Quiet Bay (2015)", name), "wb") as f:
            f.write(data)

    def attention(self):
        return list((self.store.get("attention.posted") or {}).values())

    def test_a_new_film_gets_its_name(self):
        self.r.offer(FOLDER, SCENE, PLAIN, AUTOMATIC)
        self.assertEqual(self.mover.asked, [(FOLDER, {SCENE: PLAIN}, AUTOMATIC)])

    def test_off_or_stopped_a_new_film_keeps_its_name_and_the_owners_question_goes_on(self):
        for key, value in ((RENAME_KEY, False), (HALTED_KEY, {"reason": "one went wrong", "at": 1})):
            self.store.put(RENAME_KEY, True)
            self.store.put(key, value)
            self.r.offer(FOLDER, SCENE, PLAIN, AUTOMATIC)
            self.assertEqual(self.mover.asked, [], key)
        self.assertIn("one went wrong", off(self.store))
        self.r.offer(FOLDER, SCENE, PLAIN, OWNER)
        self.assertEqual(len(self.mover.asked), 1)

    def test_the_words_come_from_the_file_itself(self):
        self.put(SCENE, matroska(video(dv=(8, 1), transfer=16)))
        self.r.offer(FOLDER, SCENE, FULL, AUTOMATIC)
        self.put(SCENE, b"not matroska")
        self.r.offer(FOLDER, SCENE, FULL, AUTOMATIC)
        self.assertEqual([n[SCENE] for _, n, _ in self.mover.asked], [FULL, PLAIN])

    def test_a_contradiction_is_reported_and_taken_back(self):
        old = "Quiet.Bay.2015.2160p.UHD.BluRay.HDR10.HEVC-GRP.mkv"
        self.put(old, matroska(video(transfer=1)))
        self.r.offer(FOLDER, old, HDR, AUTOMATIC)
        self.assertEqual(self.mover.asked, [])
        self.assertIn("its video is not hdr", self.attention()[0]["detail"].lower())
        self.put(old, matroska(video(transfer=16)))
        self.r.offer(FOLDER, old, HDR, AUTOMATIC)
        self.assertEqual((len(self.mover.asked), self.attention()), (1, []))

    def test_a_name_without_its_unproven_words_can_be_the_one_it_has(self):
        self.put(PLAIN, b"not matroska")
        self.r.offer(FOLDER, PLAIN, FULL, OWNER)
        self.assertEqual(self.mover.asked, [])
        self.assertIn("has its name", self.store.events()[0]["message"])

    def test_the_owner_hears_why_a_file_keeps_its_name(self):
        self.r.offer(FOLDER, "Quiet Bay (2015) - Part 1.mkv", None, OWNER, "stack")
        self.assertIn("stack", self.store.events()[0]["message"])

    def test_more_than_fifty_at_once_renames_none(self):
        self.mover.jobs = [{"id": n, "state": "queued", "src": f"/{n}", "by": AUTOMATIC} for n in range(RENAME_GUARD_MAX)]
        self.r.offer(FOLDER, SCENE, PLAIN, AUTOMATIC)
        self.assertEqual(self.mover.asked, [])
        self.assertIn("50", off(self.store))            # the mover drops those that wait (test_library_move)
        self.assertEqual([a["key"] for a in self.attention()], ["nfo-rename-guard"])
        self.assertEqual(self.store.events()[0]["kind"], "nfo_rename_guard")

    def test_the_owners_and_the_finished_do_not_count(self):
        self.mover.jobs = [{"id": n, "state": ("moved", "queued")[n % 2], "src": f"/{n}",
                            "by": (AUTOMATIC, OWNER)[n % 2]} for n in range(200)]
        self.r.offer(FOLDER, SCENE, PLAIN, AUTOMATIC)
        self.assertEqual(len(self.mover.asked), 1)

    def test_undo_turns_the_last_rename_that_stayed_around(self):
        self.mover.jobs = [{"id": 3, "state": "rolled_back", "src": FOLDER, "by": AUTOMATIC, "name": {"c": "d"}},
                           {"id": 2, "state": "moved", "src": FOLDER, "by": AUTOMATIC, "name": {SCENE: PLAIN}},
                           {"id": 1, "state": "moved", "src": FOLDER, "by": AUTOMATIC, "name": {"a": "b"}}]
        self.r.undo(FOLDER + "/")
        self.assertEqual(self.mover.asked, [(FOLDER, {PLAIN: SCENE}, OWNER)])
        with self.assertRaises(ValueError):
            self.r.undo("/queue/Disk2/Movies/Another Film (2001)")

    def test_undo_takes_one_video_too_whatever_was_renamed_beside_it_since(self):
        self.mover.jobs = [{"id": 3, "state": "moved", "src": FOLDER, "by": OWNER, "name": {"c.mkv": "d.mkv"}},
                           {"id": 2, "state": "failed", "src": FOLDER, "by": OWNER, "name": {"x.mkv": PLAIN}},
                           {"id": 1, "state": "moved", "src": FOLDER, "by": OWNER, "name": {SCENE: PLAIN, "a.mkv": "b.mkv"}}]
        self.r.undo(f"{FOLDER}/{PLAIN}")
        self.assertEqual(self.mover.asked, [(FOLDER, {PLAIN: SCENE}, OWNER)])
        with self.assertRaises(ValueError):
            self.r.undo(f"{FOLDER}/{SCENE}")                # no rename gave a file this name


if __name__ == "__main__":
    unittest.main()
