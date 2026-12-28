"""Plex's "empty trash automatically", off while anything moves files: what the owner had set comes back when the last one lets go."""
import json
import os
import shutil
import tempfile
import unittest

from automatic.plex_items import AutoEmptyHold


class Plex:
    def __init__(self, on):
        self.on = on

    def get(self, path):
        return {"Setting": [{"id": "autoEmptyTrash", "value": self.on}]}

    def put(self, path):
        self.on = path.endswith("=1")


class Holds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def hold(self, plex, holder):
        return AutoEmptyHold(plex, self.tmp, holder, lambda: 0.0)

    def test_two_holders_leave_it_as_the_owner_had_it(self):
        """Whichever lets go first."""
        for on in (True, False):
            for first in (0, 1):
                with self.subTest(on=on, first=first):
                    plex = Plex(on)
                    holds = [self.hold(plex, "a mover"), self.hold(plex, "another tool")]
                    for h in holds:
                        h.take("a move")
                        self.assertFalse(plex.on)
                    holds[first].release()
                    self.assertFalse(plex.on, "one still holds it")
                    holds[1 - first].release()
                    self.assertEqual(plex.on, on)

    def test_another_hold_that_cant_be_read_counts_as_on(self):
        """As it does when it lets go: Plex's own setting is on unless the owner took it off."""
        for text in ("", "[]", json.dumps({"holder": "another tool"})):
            with self.subTest(text=text):
                with open(os.path.join(self.tmp, "another tool.hold"), "w") as f:
                    f.write(text)
                plex = Plex(False)
                mine = self.hold(plex, "a mover")
                mine.take("a move")
                os.remove(os.path.join(self.tmp, "another tool.hold"))
                mine.release()
                self.assertTrue(plex.on)


if __name__ == "__main__":
    unittest.main()
