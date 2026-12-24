"""main() itself: that what it makes reaches what needs it. Nothing starts here, and nothing leaves the machine."""
import os
import tempfile
import unittest
from unittest import mock

from automatic import __main__ as start


class Served(Exception):
    """main() has put everything together and would answer requests now."""


class Main(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = os.path.join(tmp.name, "config.xml")
        with open(config, "w") as f:
            f.write("<ApiKey>made-up</ApiKey>")
        self.env = {"DATA_DIR": os.path.join(tmp.name, "data"), "QB_URL": "http://127.0.0.1:9", "SONARR_URL": "http://127.0.0.1:9",
                    "SONARR_CONFIG": config, "GATE_USER": "user", "GATE_PASS": "made-up", "API_TOKEN": "made-up",
                    "STREAM_GUARD_STATUS": "/nowhere",
                    "RELAY_URL": "http://127.0.0.1:9", "RELAY_TOKEN": "made-up", "RELAY_MAP": "/queue/Disk1=/downloads/Disk1"}

    def main(self, trash):
        """What it asked make_decider and start_choose for. trash: what start_nfo makes, or None."""
        def nfo(store, qbit, sorter, api, *rest):
            api.trash = trash
            self.begun = [t.kwargs.get("name") for t in start.threading.Thread.call_args_list]
            return mock.Mock()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.multiple(start, nfo_enabled=lambda: True, start_nfo=nfo, start_organize=mock.DEFAULT, start_titles=mock.DEFAULT,
                                    start_catalogue=lambda store, api, data: setattr(api, "catalogue", None), make_rows=mock.DEFAULT,
                                    make_fresh=mock.DEFAULT, make_keeping=mock.DEFAULT, make_tags=mock.DEFAULT, make_writing=mock.DEFAULT,
                                    start_choose=mock.DEFAULT, make_decider=mock.DEFAULT,
                                    plex_access=lambda: ("http://127.0.0.1:9", "made-up"), log=lambda *a: None) as made, \
                mock.patch.object(start.threading, "Thread") as thread, mock.patch.object(start.os, "umask"), \
                mock.patch.object(start.os.path, "isdir", return_value=True), \
                mock.patch.object(start.http.server, "ThreadingHTTPServer", side_effect=Served):
            self.assertRaises(Served, start.main)
        self.begins = [t.kwargs.get("name") for t in thread.call_args_list]
        return made

    def test_the_trash_reaches_the_stage_and_the_list(self):
        """Without it the owner's AI stays on paper, or a yes takes nothing anywhere, and nothing says why."""
        trash = mock.Mock(name="trash")
        made = self.main(trash)
        self.assertIs(trash, made["make_decider"].call_args.args[-1])
        self.assertIs(trash, made["start_choose"].call_args.args[-1])
        self.assertIs(trash, made["make_keeping"].call_args.args[-1])

    def test_a_move_that_waits_for_room_is_looked_at_once_the_trash_can_be_asked(self):
        """Before, the answer is no, and the move would have failed for good."""
        self.main(mock.Mock())
        self.assertEqual((self.begun.count("mover"), self.begins.count("mover")), (0, 1))

    def test_without_a_trash_they_are_told_so(self):
        made = self.main(None)
        self.assertIsNone(made["make_decider"].call_args.args[-1])
        self.assertIsNone(made["start_choose"].call_args.args[-1])


if __name__ == "__main__":
    unittest.main()
