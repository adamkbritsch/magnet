"""What the pages say of a title beside what this service saw: from the catalogue, by its IMDb id (made-up titles only)."""
import unittest
from dataclasses import dataclass

from automatic.decider.known import MAIN, Known
from automatic.decider.page import WORDS
from automatic.plays import imdb_of


@dataclass(frozen=True)
class Found:
    id: str
    kind: str
    genres: tuple
    score: float | None
    votes: int


class Catalogue:
    """many() as the real one has it: only what it knows, genres by the alphabet."""

    def __init__(self, **titles):
        self.titles, self.asked = {}, []
        self.put(**titles)

    def put(self, **titles):
        self.titles.update({id: Found(id, "film", *facts) for id, facts in titles.items()})

    def many(self, ids):
        self.asked.append(list(ids))
        return {id: self.titles[id] for id in ids if id in self.titles}


class TheIds(unittest.TestCase):
    def test_the_imdb_id_of_a_plex_item(self):
        self.assertEqual(imdb_of({"Guid": [{"id": "tmdb://603"}, {"id": "imdb://tt0011"}, {"id": "tvdb://5"}]}), "tt0011")
        for item in ({}, {"Guid": None}, {"Guid": []}, {"Guid": [{"id": "tmdb://603"}]}, {"Guid": [{}]}):
            self.assertEqual(imdb_of(item), "")


class Genres(unittest.TestCase):
    def test_every_word_of_the_form_has_its_place(self):
        self.assertEqual(sorted(MAIN), sorted(set(WORDS) - {"none", "holiday"}))

    def test_what_says_the_most_about_a_title_stands_first(self):
        known = Known(Catalogue(tt1=(("action", "adventure", "science fiction"), 7.1, 5000), tt2=(("comedy", "drama", "romance"), 6.0, 900),
                                tt3=(("drama", "history", "war"), 8.0, 10), tt4=(("adventure", "animation", "comedy"), 8.0, 10), tt5=((), None, 0)))
        got = known.many(["tt1", "tt2", "tt3", "tt4", "tt5"])
        self.assertEqual({id: found.genres for id, found in got.items()},
                         {"tt1": ("science fiction", "action", "adventure"), "tt2": ("romance", "comedy", "drama"), "tt3": ("war", "history", "drama"),
                          "tt4": ("animation", "comedy", "adventure"), "tt5": ()})
        self.assertEqual((got["tt1"].score, got["tt1"].votes, got["tt5"].score), (7.1, 5000, None))

    def test_a_word_the_form_does_not_have_is_left_out(self):
        self.assertEqual(Known(Catalogue(tt1=(("drama", "curling", "crime"), 7.0, 10))).many(["tt1"])["tt1"].genres, ("crime", "drama"))

    def test_a_title_without_an_id_is_not_asked_for(self):
        catalogue = Catalogue(tt1=(("drama",), 7.0, 10))
        self.assertEqual(list(Known(catalogue).many(["", "tt1", "", "tt9", "tt1"])), ["tt1"])
        self.assertEqual(catalogue.asked, [["tt1", "tt9"]], "each once")

    def test_without_a_catalogue_nothing_is_known(self):
        self.assertEqual(Known().many(["tt1"]), {})

    def test_the_played_titles_with_their_genres(self):
        known = Known(Catalogue(tt1=(("comedy", "crime"), 7.0, 10)))
        rows = {"plex://a": {"title": "Quiet Orbit", "imdb": "tt1"}, "plex://b": {"title": "Old Film", "imdb": ""}}
        self.assertEqual(known.played(rows), {"plex://a": {"title": "Quiet Orbit", "imdb": "tt1", "genres": ("crime", "comedy")},
                                              "plex://b": {"title": "Old Film", "imdb": "", "genres": ()}})
