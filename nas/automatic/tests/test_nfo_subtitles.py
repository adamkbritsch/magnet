import os
import tempfile
import unittest

from automatic.nfo.subtitles import idx_trouble

TWO = b"id: en, index: 0\nid: fr, index: 1\n"
ONE = b"id: en, index: 0\n"


class IdxTrouble(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name

    def put(self, name, data):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_one_of_several_tracks_holds_its_folder(self):
        self.put("Quiet Bay.idx", ONE)
        self.put("Quiet Orbit.IDX", TWO)
        self.assertEqual(idx_trouble(self.folder), "Quiet Orbit.IDX holds several subtitle tracks")

    def test_one_that_cannot_be_read_holds_it_too(self):
        path = self.put("Quiet Bay.idx", ONE)
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        self.assertEqual(idx_trouble(self.folder),
                         "Quiet Bay.idx could not be read, so it may hold several subtitle tracks")

    def test_a_folder_of_that_name_and_a_hidden_file_are_passed_over(self):
        os.mkdir(os.path.join(self.folder, "Old.idx"))
        os.chmod(self.put("._Quiet Bay.idx", TWO), 0)
        self.assertEqual(idx_trouble(self.folder), "")

    def test_a_folder_that_cannot_be_listed_is_held(self):
        self.assertEqual(idx_trouble(os.path.join(self.folder, "gone")), "its folder could not be read")


if __name__ == "__main__":
    unittest.main()
