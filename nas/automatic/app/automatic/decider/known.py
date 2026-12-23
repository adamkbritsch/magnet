"""What the pages say of a title beside what this service saw itself: from the catalogue, by the title's IMDb id. Plex has genres and
scores too, but mixed with another provider's data that may not reach an AI, so they are read from there nowhere."""
from dataclasses import replace

# The catalogue's genres come in the alphabet's order. A title's main one is the first of these: what says the most about it.
MAIN = ("documentary", "western", "war", "horror", "animation", "music", "science fiction", "fantasy", "history", "mystery", "crime",
        "romance", "comedy", "thriller", "action", "adventure", "family", "drama")


class Known:
    def __init__(self, catalogue=None):
        """catalogue: many(ids) -> {id: what it knows, with genres, score and votes}; None: nothing is known."""
        self.catalogue = catalogue

    def many(self, ids):
        """{id: what the catalogue knows, the main genre first}. An empty id, and one it doesn't know, isn't there."""
        ids = [i for i in dict.fromkeys(ids) if i]
        found = self.catalogue.many(ids) if self.catalogue and ids else {}
        return {i: _main_first(one) for i, one in found.items()}

    def played(self, titles):
        """Store.titles() with their genres."""
        found = self.many(t["imdb"] for t in titles.values())
        return {guid: {**t, "genres": found[t["imdb"]].genres if t["imdb"] in found else ()} for guid, t in titles.items()}


def _main_first(one):
    genres = tuple(sorted(one.genres, key=MAIN.index))
    return replace(one, genres=genres)
