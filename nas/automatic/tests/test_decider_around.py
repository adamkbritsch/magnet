"""What is known beside the titles: who watches, what comes out soon, the days ahead, and what Visionary works on (made-up titles only)."""
import unittest
from datetime import date, timedelta

from automatic.decider.around import Surroundings
from automatic.decider.facts import NotKnown
from automatic.nfo.episodes import EpisodeList, Listed
from test_decider_facts import DAY, GB, NOW, OWN_FILMS, OWN_SHOWS, Base

TODAY = date.fromtimestamp(NOW)


def listed(season, number, days, kind="regular"):
    """An episode that airs so many days from now."""
    return Listed(f"S{season:02d}E{number:02d}", season, number, None, "x", (TODAY + timedelta(days=days)).isoformat(), 30, kind, True)


class Visionary:
    def __init__(self, busy=(), saved=1.0):
        self.folders, self.saved, self.refreshed, self.asked = busy, saved, 0, {}

    def refresh(self):
        self.refreshed += 1
        return True

    def status(self):
        return {"on": True, "answered": True, "saved_at": self.saved}

    def busy(self, folder, files):
        self.asked[folder] = files
        return "it has it in work" if folder in self.folders else ""


class Here(Base):
    def setUp(self):
        super().setUp()
        self.sessions, self.lists, self.followed, self.visionary, self.days = [], {}, set(), None, ""

    def surroundings(self):
        return Surroundings(self.gatherer(), lambda: {"MediaContainer": {"Metadata": self.sessions}}, self.lists.get, lambda: self.followed,
                            self.visionary, lambda folder: {"a.mkv": 5}, self.days)

    def around(self):
        return self.surroundings()()[1]


class What(Here):
    def test_the_moment_and_the_owners_day(self):
        self.film(11, "Example Film")
        facts, around = self.surroundings()()
        self.assertEqual((len(facts.titles), around.at, around.today, around.zone), (1, NOW, self.clock.now().date(), self.clock.zone))

    def test_what_somebody_watches_now(self):
        self.sessions = [{"type": "episode", "guid": "plex://episode/1", "grandparentGuid": "plex://show/21"}, {"type": "movie", "guid": "plex://movie/11"},
                         {"type": "track", "guid": "plex://track/9"}]
        self.assertEqual(self.around().playing, {"plex://show/21", "plex://movie/11"})

    def test_a_past_moment(self):
        """Who watched then, and what Visionary worked on, isn't known any more: nobody is asked."""
        folder = self.show(21, "Example Show")
        self.lists = {folder: EpisodeList("sonarr", "x", 30, (listed(1, 1, -900), listed(2, 1, -20)))}
        self.film(11, "Example Film", addedAt=NOW - 10 * DAY)
        self.sessions, self.visionary = None, Visionary(busy=[folder])
        facts, around = self.surroundings()(NOW - 40 * DAY)
        self.assertEqual((set(facts.titles), around.at, around.today), ({"plex://show/21"}, NOW - 40 * DAY, TODAY - timedelta(days=40)))
        self.assertEqual((around.playing, around.visionary, self.visionary.refreshed), (frozenset(), frozenset(), 0))
        self.assertEqual(around.seasons, {"plex://show/21": (2, TODAY - timedelta(days=20))})
        self.assertEqual(next(iter(around.holidays)), "Easter")

    def test_sessions_that_do_not_answer_are_not_known(self):
        def none():
            raise OSError("no answer")
        with self.assertRaises(NotKnown):
            Surroundings(self.gatherer(), none, self.lists.get, set, None, dict)()

    def test_a_season_that_comes(self):
        folder, other = self.show(21, "Example Show"), self.show(22, "Third Show", OWN_SHOWS)
        self.show(23, "Quiet Orbit")                                    # no list of its episodes yet
        self.lists = {folder: EpisodeList("sonarr", "x", 30, (listed(1, 1, -900), listed(2, 1, 30))), other: EpisodeList("sonarr", "x", 30, (listed(1, 1, -900),))}
        self.assertEqual(self.around().seasons, {"plex://show/21": (2, TODAY + timedelta(days=30))})

    def test_the_days_ahead_the_nearest_first(self):
        self.days = f"Late={TODAY + timedelta(days=40):%m-%d}|Soon={TODAY + timedelta(days=4):%m-%d}"
        self.assertEqual(list(self.around().holidays.items()), [("Soon", TODAY + timedelta(days=4)), ("Late", TODAY + timedelta(days=40))])
        self.days = ""
        self.assertIn("Christmas", self.around().holidays)

    def test_how_many_there_are_of_each_main_genre(self):
        self.film(11, "Example Film", genres=("western", "drama"))
        self.film(12, "Quiet Orbit", OWN_FILMS, genres=("western",))
        self.film(13, "Quiet Bay", genres=())
        self.assertEqual(self.around().kinds, {"western": 2})

    def test_what_visionary_works_on(self):
        folder, own = self.film(11, "Example Film"), self.film(12, "Quiet Orbit", OWN_FILMS)
        self.assertEqual(self.around().visionary, frozenset(), "there is none")
        self.visionary = Visionary([folder, own])
        self.assertEqual(self.around().visionary, {folder}, "only what may ever leave is asked about")
        self.assertEqual((self.visionary.refreshed, self.visionary.asked), (1, {folder: {"a.mkv": 5}}))
        self.visionary = Visionary(saved=None)
        self.assertIsNone(self.around().visionary, "its list was never read")


class Ahead(Here):
    def ahead(self):
        s = self.surroundings()
        return s.ahead(s()[0])

    def test_the_coming_episodes_of_the_followed_shows(self):
        a, b = self.show(21, "Example Show"), self.show(22, "Third Show", OWN_SHOWS)
        self.lists = {f: EpisodeList("sonarr", "x", 30, (listed(3, 1, 3), listed(3, 2, 10), listed(3, 3, 60), listed(0, 1, 5, "special"))) for f in (a, b)}
        self.assertEqual(self.ahead(), {}, "nobody follows them")
        self.followed = {a, b}
        self.assertEqual(self.ahead(), {"/queue/Disk1": 2 * 3 * GB, "/queue/Disk2": 2 * 3 * GB}, "two each, as big as the newest three: 4, 3 and 2 GB")

    def test_nothing_is_counted_while_sonarr_does_not_answer(self):
        self.lists = {self.show(21, "Example Show"): EpisodeList("sonarr", "x", 30, (listed(3, 1, 3),))}

        def frozen():
            raise OSError("no answer")
        s = Surroundings(self.gatherer(), lambda: {}, self.lists.get, frozen, None, dict)
        self.assertEqual(s.ahead(s()[0]), {})


if __name__ == "__main__":
    unittest.main()
