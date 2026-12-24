"""The file that keeps the week's list to practising: while it is there nothing the AI picks can leave, whatever the setting and the owner's
switch say. The real list, Trash, mover and stage on temporary folders, with the tests' fake Plex (made-up titles)."""
import os
import unittest
from unittest import mock

import test_decider_called_off as real      # as a module: its tests aren't run again here
from automatic.decider import service
from automatic.decider.service import Conflict, Decider
from automatic.decider.week import WEEK_S

GUID = real.GUID


class Practising(real.Base):
    def setUp(self):
        super().setUp()
        self.private = os.path.join(self.tmp, "decider")
        os.makedirs(self.private)
        self.file = os.path.join(self.private, "practice-only")
        self.decider = Decider(self.store, mock.Mock(**{"id.return_value": ""}), mock.Mock(), self.week.clock, zone="", switches={"choose": True},
                               libraries=mock.Mock(), private=self.private, log=self.log.append, limit="auto")
        self.week.stage = self.decider.stage
        with open(self.file, "w"):
            pass
        self.set("paper")

    def set(self, stage):
        return self.decider.set_stage({"stage": stage})

    def shown(self):
        choose = self.decider.status()["choose"]
        return choose["stage"], choose["limit"], self.week.view()["stage"]

    def yes(self):
        row = self.row()
        return self.week.act({"do": "yes", "id": row["id"], "files": self.week.view()["leaving"][-1]["files"]})

    def test_while_the_file_is_there_nothing_leaves(self):
        for stage in ("ask", "auto"):
            self.store.put("decider.stage", stage)
            self.assertEqual(self.shown(), ("paper", "paper", "paper"), "the app says that it practises")
            self.listed()
            with self.assertRaisesRegex(Conflict, "only tries things out"):
                self.yes()
            self.runs(2 * WEEK_S)
            for _ in range(3):
                self.minute()
            self.assertEqual((self.items(), self.trash.departed()["titles"], self.there(self.home)), ([], [], True))

    def test_without_it_a_title_leaves_with_the_owners_yes(self):
        """No restart comes between: whoever takes the file away needs nothing else."""
        self.listed()
        os.remove(self.file)
        self.assertEqual(self.shown(), ("ask", "auto", "ask"))
        self.minute()
        self.runs(WEEK_S - 3600)
        self.minute()
        self.assertEqual((self.items(), self.there(self.home)), ([], True), "it waits for the yes")
        self.yes()
        for _ in range(3):
            self.minute()
        self.assertEqual((self.row()["state"], self.items(), self.there(self.home)), ("gone", ["in"], False))
        self.assertEqual([(e["title"], e["by"]) for e in self.trash.departed()["titles"]], [("Example Show", "you")])

    def test_without_it_and_without_asking_first_a_title_leaves_after_its_week(self):
        self.listed()
        os.remove(self.file)
        self.set("auto")
        self.runs(WEEK_S - 3600)
        self.minute()
        self.assertEqual(self.items(), [])
        self.runs(WEEK_S)
        for _ in range(4):
            self.minute()
        self.assertEqual([(e["title"], e["by"]) for e in self.trash.departed()["titles"]], [("Example Show", "week")])

    def test_one_that_stays_never_leaves_by_itself(self):
        os.remove(self.file)
        self.set("auto")
        self.listed()
        self.store.tag_put(GUID, "keeping", "2027-01-01", "", "viewer")
        self.runs(2 * WEEK_S)
        for _ in range(4):
            self.minute()
        self.assertEqual((self.row()["state"], self.items(), self.there(self.home)), ("off", [], True))

    def test_put_back_it_stops_what_nobody_has_agreed_to(self):
        os.remove(self.file)
        self.set("auto")
        self.sent()
        with open(self.file, "w"):
            pass
        self.stream_ends()
        self.assertEqual((self.row()["state"], self.items(), self.there(self.home)), ("off", [], True))

    def test_switching_it_on_while_it_practises_means_asking_first(self):
        """The app knows only the limit it is told, so it sends paper."""
        self.assertEqual((self.set("paper")["choose"]["stage"], self.store.get("decider.stage")), ("paper", "ask"))
        for stage in ("ask", "auto"):
            with self.assertRaisesRegex(Conflict, "can't go further than paper"):
                self.set(stage)
        self.set("off")
        os.remove(self.file)
        self.assertEqual(self.shown()[0], "off", "the owner's no to all of it stays one")
        self.set("paper")
        self.assertEqual((self.shown()[0], self.store.get("decider.stage")), ("paper", "paper"), "without the file it means what it says")

    def test_the_setting_is_still_the_most(self):
        for limit in ("off", "paper", "ask"):
            self.decider.limit = limit
            self.store.put("decider.stage", "auto")
            self.assertEqual(self.shown()[:2], ("off", "off") if limit == "off" else ("paper", "paper"))
            if limit == "paper":
                self.set("paper")
                self.assertEqual(self.store.get("decider.stage"), "paper")

    def test_one_that_cant_be_looked_for_counts_as_there(self):
        os.remove(self.file)
        with mock.patch.object(service.os, "lstat", side_effect=PermissionError("no")):
            self.assertEqual(self.shown(), ("paper", "paper", "paper"))


if __name__ == "__main__":
    unittest.main()
