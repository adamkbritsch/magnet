"""Past Sundays on paper: what the page would have said, what the plain rule would have picked, and what was played afterwards (made-up
titles only)."""
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import unittest
from datetime import date, datetime, timezone

from automatic.decider import paper
from automatic.decider.around import Surroundings
from automatic.decider.facts import NotKnown
from automatic.decider.known import Known
from automatic.decider.service import Decider
from automatic.nfo.doc import Link, Version
from automatic.nfo.types import Check
from test_decider_facts import DAY, FILMS, GB, NOW, OWN_FILMS, Base, film_doc
from test_decider_known import Catalogue

SUNDAY = date(2027, 3, 14)                      # NOW is the 20th of April
THEN = datetime(2027, 3, 14, 4, 30, tzinfo=timezone.utc).timestamp()
SINCE = (NOW - THEN) / DAY                      # days


def checked(title, size=20):
    """Nothing about its links keeps it here."""
    return film_doc(Version(file=f"{title}.mkv", size=size * GB, redownload=97, covered_by="L1"),
                    links=[Link(id="L1", match="exact", checks=[Check("2027-04-19T00:00:00Z", 40, 0, 0, 3, "scrape", 1)])])


class Paper(Base):
    def setUp(self):
        super().setUp()
        self.data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.data)
        self.private, self.said = os.path.join(self.data, "decider"), []
        os.makedirs(self.private)
        self.film(90, "Kestrel", OWN_FILMS)                     # or the only film of the pool were the last drama here, and stayed

    def old(self, key, title, root=FILMS, size=20, **item):
        """A film that may leave: played once, long ago."""
        folder = self.film(key, title, root, doc=checked(title, size), size=size, **item)
        self.play(key, 300)
        return folder

    def decider(self, store=None):
        known = Known(Catalogue(**{i: (g, 7.0, 10) for i, g in self.genres.items()}))
        return Decider(store or self.store, None, None, self.clock, zone="", switches={}, libraries=self.libraries, private=self.private,
                       log=self.said.append, known=known)

    def fresh(self, pool=(), store=None):
        gatherer = self.gatherer()
        if pool:
            gatherer.__class__ = paper.GivenPool
            gatherer.pool = frozenset(pool)
        gatherer.store = store or self.store
        return Surroundings(gatherer, self.nobody, lambda folder: None, self.nobody, None, self.nobody)

    def nobody(self, *_):
        raise AssertionError("who watches, Sonarr and Visionary aren't asked on paper")

    def sunday(self, pool=(), need=500, day=SUNDAY, store=None):
        return paper.sunday(self.fresh(pool, store), self.decider(store), day, need * GB)

    def text(self, **kw):
        return self.sunday(**kw).text


class ThatNight(Paper):
    def test_a_past_sunday_uses_nothing_newer(self):
        self.old(11, "Example Film")
        self.old(12, "Quiet Orbit")
        self.play(12, SINCE - 3)                                # three days after that Sunday
        self.film(13, "Old Harbour", doc=checked("Old Harbour"), addedAt=THEN + DAY)
        page = self.text().split("## The page")[1]
        self.assertIn("Example Film", page)
        self.assertRegex(page, r"Quiet Orbit \| 2019 [^\n]+ \| 1x \| 8 months")
        self.assertNotIn("Old Harbour", page)
        self.assertIn("Sunday, 14 March 2027", page)

    def test_a_play_just_before_it_keeps_the_title(self):
        self.old(11, "Example Film")
        self.play(11, SINCE + 3)
        night = self.sunday()
        self.assertEqual((night.may_go, night.picks), (0, []))
        self.assertRegex(night.text, r"played_90 \| 1")

    def test_what_the_plain_rule_would_have_picked(self):
        self.old(11, "Example Film", size=30)
        self.old(12, "Quiet Orbit", size=300)
        night = self.sunday(need=250)
        self.assertEqual((night.pool, night.may_go, [r["title"] for r in night.picks]), (2, 2, ["Quiet Orbit"]))

    def test_what_was_played_in_the_four_weeks_after(self):
        for key, title in ((11, "Example Film"), (12, "Quiet Orbit"), (13, "Sky-Hook")):
            self.old(key, title)
        self.play(11, SINCE - 20)
        self.play(12, SINCE - 27, account="7", reached=0.5)
        self.play(13, SINCE - 29)                               # a day too late
        night = self.sunday()
        self.assertEqual((len(night.picks), night.missed), (3, 2))
        after = night.text.split("## Played in the 4 weeks after")[1].split("## ")[0]
        self.assertRegex(after, r"Example Film \| 2019 \| the owner \| yes \| picked")
        self.assertRegex(after, r"Quiet Orbit \| 2019 \| somebody else \| no \| picked")
        self.assertNotIn("Sky-Hook", after)

    def test_four_weeks_that_are_not_over_say_so(self):
        self.old(11, "Example Film")
        self.assertIn("only 9 days have passed", self.text(day=date(2027, 4, 11)))
        self.assertNotIn("have passed", self.text())

    def test_a_given_pool_stands_in_for_the_folders(self):
        folder = self.old(11, "Example Film", OWN_FILMS)
        self.old(12, "Quiet Bay", OWN_FILMS)
        self.old(13, "Quiet Orbit")                             # in an automated folder, but not on the list
        self.assertEqual(self.sunday().pool, 1)
        night = self.sunday(pool=[folder])
        self.assertEqual((night.pool, [r["title"] for r in night.picks]), (1, ["Example Film"]))
        self.assertIn("Quiet Bay", night.text.split("# Kept for good")[1])

    def test_a_report_about_a_given_pool_says_so(self):
        """Or its picks read as a list of what really leaves."""
        film, own = self.old(11, "Example Film", OWN_FILMS), f"{OWN_FILMS}/Kestrel (2019)"
        self.assertIn("As if every title were Visiting, so this is not what would leave.", self.text(pool=[film, own]))
        self.assertIn("As if 1 of the 2 titles were Visiting, so this is not what would leave.", self.text(pool=[film]))
        self.assertNotIn("Visiting", self.text().split("## The page")[0])

    def test_the_owners_own_words_only_as_far_as_they_were_said(self):
        self.old(11, "Example Film")
        with open(os.path.join(self.private, "words.md"), "w") as f:
            f.write("- 2027-03-01 Westerns stay.\n- 2027-04-01 Nothing long.\n- No date here.\n")
        text = self.text()
        self.assertIn("Westerns stay", text)
        self.assertNotIn("Nothing long", text)
        self.assertNotIn("No date here", text)

    def test_the_examples_are_left_out(self):
        self.old(11, "Example Film")
        with open(os.path.join(self.private, "examples.md"), "w") as f:
            f.write("## choose\nAn example without a date.\n")
        self.assertNotIn("An example without a date", self.text())

    def test_the_same_sunday_reads_the_same_twice(self):
        for n in range(6):
            self.old(20 + n, f"Example Film {n}")
        self.assertEqual(self.text(), self.text())


class Nothing(Paper):
    def sum(self, path):
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def test_it_changes_nothing(self):
        self.old(11, "Example Film")
        path = os.path.join(self.data, "automatic.db")
        copy = sqlite3.connect(path)
        self.store._db.backup(copy)
        copy.close()
        before = self.sum(path)
        store = paper.ReadOnly(path)
        self.assertEqual(self.sunday(store=store).may_go, 1)
        for write in (lambda: store.put("a", 1), lambda: store.tag_put("plex://movie/11", "no", "2027-01-01", "", "you")):
            with self.assertRaises(sqlite3.OperationalError):
                write()
        store._db.close()
        self.assertEqual(self.sum(path), before)

    def test_a_database_that_is_not_there_is_not_made(self):
        with self.assertRaises(sqlite3.OperationalError):
            paper.ReadOnly(os.path.join(self.data, "none.db"))
        self.assertEqual(os.listdir(self.data), ["decider"])

    def test_plex_answers_from_its_saved_copy_alone(self):
        self.old(11, "Example Film")
        path, night = os.path.join(self.data, "plex.json"), self.text()
        paper.save(self.fresh().gatherer, path)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)
        self.plex.asked.clear()
        fresh = self.fresh()
        fresh.gatherer.get = paper.Saved(path).get
        self.assertEqual(paper.sunday(fresh, self.decider(), SUNDAY, 500 * GB).text, night)
        self.assertEqual(self.plex.asked, [])

    def test_a_title_the_copy_says_too_little_about_stops_it(self):
        """Never a guess: the library's list names the show, and nothing was asked about its episodes."""
        self.old(11, "Example Film")
        path = os.path.join(self.data, "plex.json")
        paper.save(self.fresh().gatherer, path)
        self.show(21, "Example Show")
        with open(path) as f:
            saved = {k: self.plex.get(k) if "/all?" in k else v for k, v in json.load(f).items()}
        with open(path, "w") as f:
            json.dump(saved, f)
        fresh = self.fresh()
        fresh.gatherer.get = paper.Saved(path).get
        with self.assertRaises(NotKnown):
            paper.sunday(fresh, self.decider(), SUNDAY, 500 * GB)


class Reports(Paper):
    def run_it(self, *argv):
        return paper.run(paper.arguments(argv), self.fresh(), self.decider(), self.data, self.said.append)

    def test_the_report_stands_in_the_private_folder(self):
        self.old(11, "Example Film")
        self.assertEqual(self.run_it("2027-03-07", "2027-03-14"), 0)
        folder = os.path.join(self.private, "paper")
        self.assertEqual(sorted(os.listdir(folder)), ["2027-03-07.md", "2027-03-14.md"])
        self.assertEqual({stat.S_IMODE(os.stat(os.path.join(folder, n)).st_mode) for n in os.listdir(folder)}, {0o640})
        self.assertEqual(self.said, [f"{day}: 1 in the pool, 1 may go, 1 picked, 0 of them played in the 4 weeks after"
                                     for day in ("2027-03-07", "2027-03-14")])

    def test_only_past_sundays(self):
        for day, why in (("2027-03-15", "is no Sunday"), ("2027-04-25", "hasn't come yet"), ("soon", "is no date")):
            self.said.clear()
            self.assertEqual(self.run_it("2027-03-14", day), 2)
            self.assertEqual(len(self.said), 1)
            self.assertIn(why, self.said[0])
        self.assertFalse(os.path.exists(os.path.join(self.private, "paper")))

    def test_the_pool_is_a_file_with_a_folder_on_each_line(self):
        path = os.path.join(self.data, "pool.txt")
        with open(path, "w") as f:
            f.write("# what stands in\n/queue/Disk2/Movies/Example Film (2019)/\n\n")
        self.assertEqual(paper.pool_of(path), {"/queue/Disk2/Movies/Example Film (2019)"})


if __name__ == "__main__":
    unittest.main()
