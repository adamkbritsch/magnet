"""The owner's own yes to a title the owner moved to Visiting themselves (made-up titles only)."""
import unittest

from automatic.decider.stays import MOVED
from test_decider_keep_lever import DAY, Lever


class OwnersYes(Lever):
    def moved(self):
        return [t["reason"] for t in self.store.tags() if t["reason"] == MOVED and not t["ended"]]

    def test_the_owners_own_yes_to_a_line_they_added_gets_past_it(self):
        self.stop()
        self.week.act({"do": "add", "folder": self.folder})
        self.now += 60
        self.week.tick()
        self.assertEqual((self.row()["state"], self.row()["by"], self.moved()), ("listed", "you", [MOVED]))
        self.runs(DAY + 60)
        self.week.tick()
        self.assertEqual((self.row()["state"], self.moved()), ("listed", [MOVED]), "adding it is no yes")
        self.assertEqual((self.yes()["state"], self.moved()), ("agreed", []))
        self.now += 60
        self.week.tick()
        self.assertEqual(self.row()["state"], "agreed")

    def test_moved_there_again_after_the_owners_yes_it_stays(self):
        self.stop()
        self.week.act({"do": "add", "folder": self.folder})
        self.yes()
        self.now += 60
        self.stop()
        self.week.tick()
        self.assertEqual((self.row()["state"], self.offload.jobs[self.folder]["state"]), ("off", "cancelled"))

    def test_without_a_yes_it_stays_when_the_week_is_over(self):
        self.stage = "auto"
        self.stop()
        self.week.act({"do": "add", "folder": self.folder})
        self.runs(8 * DAY)
        self.week.tick()
        self.assertEqual((self.row()["state"], self.moved()), ("off", [MOVED]))
        self.assertIn("you moved it here yourself", self.row()["said"])

    def test_the_ais_pick_never_does(self):
        self.put("Quiet Bay")
        self.stop()
        self.now += 60
        self.week.tick()
        self.assertEqual((self.row()["state"], self.moved()), ("off", [MOVED]))


if __name__ == "__main__":
    unittest.main()
