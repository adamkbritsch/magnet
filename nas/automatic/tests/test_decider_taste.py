"""What the page says about the viewer, counted from the play log (made-up titles only)."""
import os
import shutil
import tempfile
import unittest

from automatic.decider.taste import by_genre, counted, lately, mine, never
from automatic.store import Store

NOW = 1_800_000_000
DAY = 86400


class Taste(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "s.db"))
        self.addCleanup(self.store.close)
        self.genres = {}

    def play(self, title, days=3, reached=1.0, section="2", account="1", season=None, episode=None, year=2019, genres=("Science Fiction",),
             minutes=100, kind=None):
        guid = "plex://" + title
        if guid not in self.genres:
            self.genres[guid] = genres
            self.store.title_put(guid, "show" if season else "movie", title, year, "", minutes)
        length = minutes * 60
        self.store.play_add(NOW - days * DAY, kind=kind or ("episode" if season else "movie"), guid=guid, section=section, account_id=account,
                            account="viewer-one", file="/data/disk2/Movies/secret-name.mkv", episode_guid=f"{guid}/{season}/{episode}" if season else "",
                            season=season, episode=episode, duration_s=length, reached_s=length * reached, watched_s=length * reached,
                            last=NOW - days * DAY)

    def titles(self):
        return {guid: {**row, "genres": self.genres[guid]} for guid, row in self.store.titles().items()}

    def rows(self, sections=("2", "4")):
        return mine(self.store, "1", sections, NOW - 365 * DAY, NOW)

    def lines(self):
        return counted(self.rows(), self.titles(), NOW)

    def line(self, start):
        return next((x for x in self.lines() if x.startswith(start)), None)

    def recent(self):
        return lately(self.rows(), self.titles(), NOW)

    def test_a_play_from_another_library_never_counts(self):
        self.play("Holiday 2019 at the lake", section="15")
        self.play("Quiet Orbit", section="2")
        self.assertEqual([t["title"] for t in self.recent()], ["Quiet Orbit"])

    def test_a_past_day_knows_nothing_newer(self):
        self.play("Quiet Orbit", days=12)
        self.play("Old Film", days=9)
        then = NOW - 10 * DAY
        rows = mine(self.store, "1", ("2",), then - 365 * DAY, then)
        self.assertEqual([t["title"] for t in lately(rows, self.titles(), then)], ["Quiet Orbit"])

    def test_a_film_that_was_running_then_was_not_finished_yet(self):
        self.play("Quiet Orbit", days=10)
        self.store.play_update(1, 6000, 6000, NOW - 10 * DAY + 6000)
        seen = {}
        for minutes in (3, 50, 100):
            then = NOW - 10 * DAY + minutes * 60
            rows = mine(self.store, "1", ("2",), then - 365 * DAY, then)
            seen[minutes] = [t["what they did"] for t in lately(rows, self.titles(), then)]
        self.assertEqual(seen, {3: [], 50: ["watching"], 100: ["finished"]})

    def test_somebody_elses_play_is_not_the_viewers_taste(self):
        self.play("Quiet Orbit", account="7")
        self.play("Old Row", account="")
        self.play("A trailer", kind="other")
        self.assertEqual((self.rows(), self.recent(), self.lines()), ([], [], []))

    def test_the_last_two_weeks(self):
        self.play("Quiet Orbit", days=2)
        self.play("Signal from Ostra", days=1, reached=0.4, genres=("science fiction", "fantasy", "drama"), year=None)
        self.play("Old Film", days=15)
        self.play("Kestrel Nine", days=5, season=3, episode=1, year=2014, genres=("Crime",), section="4")
        self.play("Kestrel Nine", days=4, season=3, episode=2, section="4")
        self.assertEqual(self.recent(), [
            {"title": "Signal from Ostra", "year": "?", "genres": "science fiction, fantasy, drama", "what they did": "watching"},
            {"title": "Quiet Orbit", "year": "2019", "genres": "science fiction", "what they did": "finished"},
            {"title": "Kestrel Nine", "year": "2014", "genres": "crime", "what they did": "watching"}])

    def test_a_film_finished_after_a_break_is_finished_once(self):
        self.play("Quiet Orbit", days=3, reached=0.5)
        self.play("Quiet Orbit", days=2, reached=0.9)
        self.assertEqual([t["what they did"] for t in self.recent()], ["finished"])

    def test_a_look_of_a_minute_is_no_start(self):
        self.play("Quiet Orbit", reached=0.01)
        self.assertEqual(self.recent(), [])

    def year(self):
        """A year like the one in the hub's pages."""
        for week in range(3, 13):
            self.play(f"Adventure {week}", days=week * 7 + 1, genres=("Adventure",), year=1990 + week // 10, minutes=110)
            self.play(f"Crime {week}", days=week * 7 + 2, genres=("Crime",), year=1975, minutes=160, reached=1.0 if week < 6 else 0.5)
            for episode in range(5):
                self.play(f"Show {week // 2}", days=week * 7 + 3, season=1 + week % 2, episode=episode, genres=("Comedy",), minutes=30, year=2014, section="4")

    def test_the_counted_lines(self):
        self.year()
        self.play("Adventure 4", days=300, genres=("Adventure",))
        self.play("Adventure 5", days=300, genres=("Adventure",))
        for n in range(3):
            self.play(f"Horror {n}", days=100, reached=0.2, genres=("Horror",), minutes=95, year=1981)
        self.play("Quiet Orbit", days=2)
        self.play("Kestrel Nine", days=4, season=3, episode=2, genres=("Crime",), section="4")
        self.assertEqual(self.lines(), [
            "In a normal week: 1 film and 5 episodes. In the last two weeks: 1 film and 1 episode.",
            "Films by genre, finished of started: adventure 10 of 10, crime 3 of 10, horror 0 of 3.",
            "Shows by genre, more than 3 episodes of started: comedy 6 of 6.",
            "Decades: 1990s 50%, 2010s 35%, 1970s 15%.",
            "Length: finishes 11 of 14 films under 2 hours, 3 of 10 over 2 hours 30.",
            "Pace with a show: usually 5 episodes a week, and 6 of 7 shows reach a second season.",
            "Plays again: 1 film in 7, mostly adventure.",
            "Two weeks ago to now: Quiet Orbit (science fiction, 2019), season 3 of Kestrel Nine."])

    def test_a_genre_they_never_finish(self):
        for n in range(3):
            self.play(f"Dark {n}", reached=0.3, genres=("Horror", "Thriller"))
            self.play(f"Show {n}", season=1, episode=1, genres=("Crime",))
        self.play("Quiet Orbit", genres=("Thriller",))
        tried = by_genre(self.rows(), self.titles())
        self.assertEqual(tried, {"films": {"horror": (0, 3), "thriller": (1, 4)}, "shows": {"crime": (0, 3)}})
        for words, given_up in ((["horror"], True), (["horror", "thriller"], False), (["horror", "drama"], True), (["drama"], False), ([], False)):
            self.assertEqual(never(words, tried["films"]), given_up, words)
        self.assertFalse(never(["horror"], {"horror": (0, 2)}), "two are too few to say")

    def test_none_from_four_titles(self):
        for n in range(4):
            self.play(f"Quiet Bay {n}", days=n + 1)
            self.play(f"Quiet Bay {n}", days=n + 40)
        self.assertEqual(self.lines(), [])
        self.play("Quiet Bay 5", days=30)
        self.assertTrue(self.line("Films by genre"))
        self.assertIsNone(self.line("Shows by genre"))
        self.assertIsNone(self.line("Pace"))
        self.assertEqual(self.line("Two weeks ago").count("Quiet Bay"), 4, "a list, not a count")

    def test_a_title_plex_has_no_name_for_is_left_out(self):
        self.play("Quiet Orbit")
        self.store._exec("DELETE FROM titles")
        self.assertEqual((self.recent(), self.lines()), ([], []))

    def test_no_path_file_or_person(self):
        self.year()
        self.play("Quiet\n| Orbit")
        text = "\n".join(self.lines()) + str(self.recent())
        for word in ("secret-name", "/data", "viewer-one", "\n|", "plex://"):
            self.assertNotIn(word, text.replace("\\n", "\n"))
        self.assertIn("Quiet / Orbit", text)


if __name__ == "__main__":
    unittest.main()
