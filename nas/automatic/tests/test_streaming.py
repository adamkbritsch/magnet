import json
import os
import shutil
import tempfile
import unittest

from automatic.api import counts_as_streaming, is_streaming, stream_guard_state

NOW = 1_800_000_000.0


def sessions(*metadata):
    return {"MediaContainer": {"size": len(metadata), "Metadata": list(metadata)}}


def video(state="playing", key="1", kind="episode"):
    return {"type": kind, "sessionKey": key, "Player": {"state": state}}


class Rule(unittest.TestCase):
    """stream_guard.py's own rule (the hub, 12-22), for when its status file is stale or missing."""

    def test_any_video_counts(self):
        for kind in ("movie", "episode", "clip"):
            self.assertTrue(counts_as_streaming(sessions(video(kind=kind)), {}, NOW), kind)

    def test_music_counts_only_while_transcoding(self):
        self.assertFalse(counts_as_streaming(sessions({"type": "track", "sessionKey": "9"}), {}, NOW))
        self.assertTrue(counts_as_streaming(sessions({"type": "track", "TranscodeSession": {"key": "x"}}), {}, NOW))

    def test_a_paused_video_counts_for_20_minutes(self):
        paused = {}
        self.assertTrue(counts_as_streaming(sessions(video("paused")), paused, NOW))
        self.assertTrue(counts_as_streaming(sessions(video("paused")), paused, NOW + 20 * 60))
        self.assertFalse(counts_as_streaming(sessions(video("paused")), paused, NOW + 20 * 60 + 1))
        self.assertTrue(counts_as_streaming(sessions(video("playing")), paused, NOW + 30 * 60), "playing again")
        self.assertEqual(paused, {}, "a session that plays again starts its paused clock afresh")

    def test_nothing_playing_or_a_photo_does_not_count(self):
        self.assertFalse(counts_as_streaming(sessions(), {}, NOW))
        self.assertFalse(counts_as_streaming(sessions({"type": "photo"}), {}, NOW))
        self.assertFalse(counts_as_streaming({"MediaContainer": {"size": 0}}, {}, NOW))


class StreamGuardFirst(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "status.json")
        self.addCleanup(shutil.rmtree, self.dir)

    def status(self, mode, updated):
        with open(self.path, "w") as f:
            json.dump({"mode": mode, "paused": [], "since": updated - 600, "updated": updated}, f)

    def test_a_fresh_status_file_is_the_answer(self):
        self.status("stream", NOW - 179)
        self.assertIs(stream_guard_state(self.path, NOW), True)
        self.status("idle", NOW - 10)
        self.assertIs(stream_guard_state(self.path, NOW), False)

    def test_a_stale_missing_or_unreadable_file_says_nothing(self):
        self.status("stream", NOW - 181)
        self.assertIsNone(stream_guard_state(self.path, NOW))
        self.assertIsNone(stream_guard_state(os.path.join(self.dir, "none.json"), NOW))
        self.assertIsNone(stream_guard_state("", NOW))
        with open(self.path, "w") as f:
            f.write("{not json")
        self.assertIsNone(stream_guard_state(self.path, NOW))

    def test_the_fallback_rule_runs_only_without_a_fresh_file(self):
        asked = []
        fetch = lambda: asked.append(1) or sessions(video())
        self.status("idle", NOW - 5)
        self.assertFalse(is_streaming(self.path, fetch, {}, NOW))
        self.assertEqual(asked, [], "stream-guard's word: Plex is not asked")
        self.status("idle", NOW - 600)
        self.assertTrue(is_streaming(self.path, fetch, {}, NOW))
        self.assertTrue(is_streaming("", lambda: sessions({"type": "track"}), {}, NOW) is False)


if __name__ == "__main__":
    unittest.main()
