"""What is known beside the titles when it is asked which may leave: who watches now, which seasons and days are ahead, what Visionary
works on, and how much the coming episodes will take."""
import os
from collections import Counter
from datetime import datetime

from ..plays import _play
from .clock import US_DAYS, next_days
from .facts import ASKED, NotKnown
from .goal import episodes_ahead
from .page import genres
from .stays import Around, season_ahead


class Surroundings:
    def __init__(self, gatherer, sessions, lists, followed, visionary, files, days=""):
        """gatherer: facts.Gatherer. sessions() -> Plex's. lists(folder) -> the show's EpisodeList or None. followed() -> the folders of the shows
        that get new episodes. visionary: nfo's Visionary, or None where there is none. files(folder) -> {name: when it changed}. days: today_line's."""
        self.gatherer, self.sessions, self.lists, self.followed = gatherer, sessions, lists, followed
        self.visionary, self.files, self.days, self.whole = visionary, files, days or US_DAYS, gatherer.whole

    def __call__(self, at=None):
        """(the Facts, what is Around them) now; NotKnown when Plex gives no whole answer. at: as they were at that moment. Who watched then,
        and what Visionary worked on, isn't known any more: it counts as nobody and nothing."""
        facts, clock = self.gatherer.gather(at), self.gatherer.clock
        today = clock.now().date() if at is None else datetime.fromtimestamp(at, clock.zone).date()
        playing, worked_on = (self._playing(), self._worked_on(facts)) if at is None else (frozenset(), frozenset())
        return facts, Around(facts.at, today, playing, visionary=worked_on, seasons=self._seasons(facts, today),
                             holidays=next_days(today, self.days), kinds=dict(Counter(words[0] for t in facts.titles.values() if (words := genres(t.genres)))),
                             zone=clock.zone)

    def _playing(self):
        try:
            return frozenset(_play(s)["guid"] for s in (self.sessions().get("MediaContainer") or {}).get("Metadata") or [] if s.get("type") in ("movie", "episode"))
        except ASKED as e:
            raise NotKnown(f"Plex doesn't say who watches ({type(e).__name__})") from e

    def _listed(self, facts):
        return ((t, found.episodes) for t in facts.titles.values() if t.kind == "show" and t.folder and (found := self.lists(t.folder)))

    def _seasons(self, facts, today):
        return {t.guid: ahead for t, episodes in self._listed(facts) if (ahead := season_ahead(episodes, today))}

    def _worked_on(self, facts):
        if not self.visionary:
            return frozenset()
        self.visionary.refresh()
        if not self.visionary.status()["saved_at"]:
            return None
        return frozenset(t.folder for t in facts.titles.values() if t.pool and self.visionary.busy(t.folder, self.files(t.folder)))

    def ahead(self, facts):
        """{volume: bytes} for the coming month's episodes of the shows that are followed. Unknown is nothing: no title leaves for a guess."""
        try:
            followed = self.followed()
        except Exception:                       # whatever Sonarr's client raises
            return {}
        shows = [(t.folder, [e.aired for e in episodes if e.kind == "regular"], self._sizes(t.folder)) for t, episodes in self._listed(facts) if t.folder in followed]
        return episodes_ahead(shows, self.gatherer.clock.now().date())

    def _sizes(self, folder):
        """Its episodes' sizes, the newest first."""
        try:
            doc = self.gatherer.read(folder)
        except ASKED:
            return []
        seasons = sorted((s for s in doc.seasons if s.number), key=lambda s: -s.number) if doc else []
        return [e.size for s in seasons for e in reversed(s.episodes) if e.on_nas and e.size]


def changed(files):
    """{a file's name: when it last changed} from library_move's listing."""
    out = {}
    for path, (_, at) in files.items():
        name = os.path.basename(path)
        out[name] = max(at, out.get(name, at))
    return out
