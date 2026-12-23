"""The one classifier: a film's folder, several films, a collection folder or nothing (made-up titles only)."""
import os
import shutil
import tempfile
import unittest

from automatic.nfo.classify import classify, film_groups, film_key, film_state


class Classify(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def put(self, *files):
        for f in files:
            path = os.path.join(self.dir, f)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "w").close()

    def names(self, folder):
        return [tuple(os.path.basename(p) for p in g) for g in folder.groups]

    def keys(self, **by_name):
        return lambda path: next((k for n, k in by_name.items() if os.path.basename(path).startswith(n)), None)

    def test_film_state_answers_as_the_writer_did(self):
        self.put("one/Quiet Bay (2015).mkv", "two/Quiet Bay (2015).mkv", "two/Sky-Hook (2011).mkv",
                 "three/Quiet Bay (2015)/Quiet Bay (2015).mkv", "four/notes.txt")
        self.assertEqual([film_state(os.path.join(self.dir, d)) for d in ("one", "two", "three", "four", "absent")],
                         ["film", "several", "collection", "empty", "empty"])

    def test_versions_editions_and_stack_parts_are_one_film(self):
        self.put("Quiet Bay (2015) [1080p].mkv", "Quiet Bay (2015) {edition-Extended} [2160p].mkv",
                 "Quiet Bay (2015) - cd1.mkv", "Quiet Bay (2015) - cd2.mkv")
        got = classify(self.dir)
        self.assertEqual((got.kind, len(got.groups), len(got.groups[0])), ("film", 1, 4))

    def test_two_titles_are_several_films(self):
        self.put("Quiet Bay (2015).mkv", "Sky-Hook (2011).mkv")
        got = classify(self.dir)
        self.assertEqual((got.kind, self.names(got)),
                         ("several", [("Quiet Bay (2015).mkv",), ("Sky-Hook (2011).mkv",)]))

    def test_a_name_without_a_year_joins_its_only_namesake_and_no_other(self):
        self.put("Quiet Bay (2015).mkv", "Quiet Bay.mkv")
        self.assertEqual(classify(self.dir).kind, "film")
        self.put("Quiet Bay (1998).mkv")
        self.assertEqual(len(classify(self.dir).groups), 3, "which of the two it is can't be told")

    def test_same_plex_film_with_different_names_is_one_film(self):
        self.put("Quiet Bay (2015).mkv", "QB Directors Cut.mkv")
        self.assertEqual(classify(self.dir).kind, "several")
        self.assertEqual(classify(self.dir, lambda p: "plex://movie/a").kind, "film")

    def test_same_name_different_plex_films_are_two_groups(self):
        self.put("Quiet Bay (2015) [1080p].mkv", "Quiet Bay (2015) [720p].mkv")
        got = classify(self.dir, lambda p: "plex://movie/a" if "1080p" in p else "plex://movie/b")
        self.assertEqual((got.kind, len(got.groups)), ("several", 2))

    def test_a_file_plex_does_not_know_joins_the_one_plex_film_of_its_name(self):
        self.put("Quiet Bay (2015) [1080p].mkv", "Quiet Bay (2015) [720p].mkv", "Sky-Hook (2011).mkv")
        got = classify(self.dir, self.keys(**{"Quiet Bay (2015) [1080p]": "plex://movie/a"}))
        self.assertEqual(self.names(got), [("Quiet Bay (2015) [1080p].mkv", "Quiet Bay (2015) [720p].mkv"),
                                           ("Sky-Hook (2011).mkv",)])

    def test_folder_with_only_folders_is_a_collection(self):
        self.put("Quiet Bay (2015)/Quiet Bay (2015).mkv", "Sky-Hook (2011)/Sky-Hook (2011).mkv")
        got = classify(self.dir)
        self.assertEqual((got.kind, got.groups), ("collection", ()))
        self.assertEqual([os.path.basename(p) for p in got.subfolders], ["Quiet Bay (2015)", "Sky-Hook (2011)"])

    def test_loose_videos_beside_film_folders_are_a_collection_with_groups(self):
        self.put("Quiet Bay (2015)/Quiet Bay (2015).mkv", "Sky-Hook (2011).mkv")
        got = classify(self.dir)
        self.assertEqual((got.kind, self.names(got)), ("collection", [("Sky-Hook (2011).mkv",)]))

    def test_extras_folders_do_not_make_a_collection(self):
        self.put("Quiet Bay (2015).mkv", "Featurettes/x.mkv", ".hidden/y.mkv")
        self.assertEqual((classify(self.dir).kind, classify(self.dir).subfolders), ("film", ()))

    def test_sample_folder_does_not_make_a_collection(self):
        self.put("Quiet Bay (2015).mkv", "Sample/quiet.bay.sample.mkv")
        self.assertEqual((classify(self.dir).kind, film_state(self.dir)), ("film", "film"))

    def test_extras_samples_and_a_macs_twins_are_no_films(self):
        self.put("Quiet Bay (2015).mkv", "Quiet Bay (2015)-trailer.mkv", "._Sky-Hook (2011).mkv", "sample.mkv")
        self.assertEqual(self.names(classify(self.dir)), [("Quiet Bay (2015).mkv",)])

    def test_film_key_is_the_names_title_and_year(self):
        self.assertEqual(film_key("Quiet.Bay.2015.1080p.BluRay-GRP.mkv"), ("quiet bay", 2015))
        self.assertEqual(len(film_groups(["/a/Quiet.Bay.2015.1080p.BluRay-GRP.mkv", "/a/Quiet Bay (2015).mkv"])), 1)


if __name__ == "__main__":
    unittest.main()
