"""A film whose match was changed in Plex, while its .nfo keeps the number it had."""
import os
import shutil
import tempfile
import unittest

from automatic.nfo.numbers import NOTICE, other_films
from automatic.store import Store

ROOT = "/queue/Disk1/Movies/"


class OtherFilms(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        self.store, self.at = Store(os.path.join(tmp, "s.db")), 100.0
        self.addCleanup(self.store.close)
        self.store.nfo_ids_set(ROOT + "Example Film (2019)", ["imdb://tt11", "tmdb://5"])

    def told(self, *films):
        """What the owner reads, or None."""
        other_films(self.store, [(ROOT + folder, name, ids) for folder, name, ids in films], lambda: self.at)
        return (self.store.get("attention.posted") or {}).get(NOTICE)

    def test_another_film_in_plex_is_told(self):
        got = self.told(("Example Film (2019)", "Quiet Bay (2001)", ["imdb://tt22", "tmdb://6"]))
        self.assertEqual(got["title"], "Plex and a film's .nfo don't agree")
        self.assertEqual(got["detail"], "Example Film (2019): Plex says Quiet Bay (2001), imdb tt22, and its .nfo says imdb tt11. Magnet "
                                        "keeps the .nfo's number and its links. If Plex is right, the .nfo needs Plex's number; if the .nfo is right, "
                                        "fix the match in Plex.")

    def test_it_goes_when_they_agree_again(self):
        self.told(("Example Film (2019)", "Quiet Bay (2001)", ["imdb://tt22"]))
        self.assertIsNone(self.told(("Example Film (2019)", "Example Film (2019)", ["imdb://tt11"])))

    def test_the_same_word_isnt_put_up_twice(self):
        film = ("Example Film (2019)", "Quiet Bay (2001)", ["imdb://tt22"])
        self.told(film)
        self.at = 200.0
        self.assertEqual(self.told(film)["at"], 100.0)

    def test_only_the_first_kind_of_number_both_have_counts(self):
        """TMDB and TVDB join and split their entries more often than IMDb does."""
        self.assertIsNone(self.told(("Example Film (2019)", "Example Film (2019)", ["tmdb://6", "imdb://tt11"])))
        self.assertIn("tmdb 6, and its .nfo says tmdb 5", self.told(("Example Film (2019)", "Example Film (2019)", ["tmdb://6"]))["detail"])

    def test_any_number_of_its_kind_in_the_nfo_agrees(self):
        """Two cuts in one folder, each with an entry of its own."""
        self.store.nfo_ids_set(ROOT + "Example Film (2019)", ["imdb://tt11", "imdb://tt12"])
        for number in ("tt11", "tt12"):
            self.assertIsNone(self.told(("Example Film (2019)", "Example Film (2019)", ["imdb://" + number])))
        self.assertIn("imdb tt22, and its .nfo says imdb tt11, tt12.", self.told(("Example Film (2019)", "Quiet Bay (2001)", ["imdb://tt22"]))["detail"])

    def test_without_a_number_on_both_sides_nothing_is_said(self):
        self.assertIsNone(self.told(("Example Film (2019)", "Example Film (2019)", []), ("Quiet Bay (2001)", "Quiet Bay (2001)", ["imdb://tt22"]),
                                    ("Example Film (2019)", "Example Film (2019)", ["tvdb://7", "local"])))

    def test_of_many_the_first_three_are_named(self):
        films = [(f"Example Film {n} (2019)", f"Quiet Bay {n} (2001)", ["imdb://tt22"]) for n in range(5)]
        for folder, _, _ in films:
            self.store.nfo_ids_set(ROOT + folder, ["imdb://tt11"])
        got = self.told(*films[::-1])
        self.assertEqual(got["title"], "Plex and 5 films' .nfo files don't agree")
        self.assertEqual([f"Example Film {n} (2019): " in got["detail"] for n in range(5)], [True, True, True, False, False])
        self.assertIn("And 2 more. Magnet keeps", got["detail"])


if __name__ == "__main__":
    unittest.main()
