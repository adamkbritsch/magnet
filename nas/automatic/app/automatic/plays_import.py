"""The one-time copy of the plays from before the play log, out of Tautulli (tools/nfo/tautulli_plays.py prints them):

    ... | docker exec -i magnet-automatic python -m automatic.plays_import [--dry-run]

It prints counts, never a title. A second run adds nothing. To undo it, delete the rows whose source is "tautulli" (by hand: the service never prunes)."""
import json
import os
import sys
import urllib.error

from .plays import imdb_of


class Shows:
    """A show as Plex has it now. Tautulli knows only its item number and its title."""

    def __init__(self, get):
        self.get, self.sections, self._known, self._titles, self._films = get, set(), {}, None, None        # sections: where a title is looked for

    def find(self, key, title, year):
        """The show's metadata, or None. year is an episode's: a show with this title that is younger is another one."""
        one = (key, title, year)
        if key and key in self._known:
            return self._known[key]
        if one not in self._known:
            found = self._item(key) if key else None
            if found:
                self._known[key] = found
            else:
                shows = {guid: k for k, guid, y in self._by_title().get(title.casefold(), ()) if not (y and year and y > year)}
                found = self._item(next(iter(shows.values()))) if len(shows) == 1 else None
            self._known[one] = found
        return self._known[one]

    def _item(self, key):
        try:
            found = (self.get(f"/library/metadata/{key}") or {}).get("Metadata") or []
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            return None
        return found[0] if found and found[0].get("type") == "show" and found[0].get("guid") else None

    def imdb(self, guid):
        """A film's IMDb id, or "" when Plex no longer has it."""
        if self._films is None:
            lists = [self.get(f"/library/sections/{d['key']}/all?includeGuids=1") for d in self.get("/library/sections").get("Directory") or []
                     if d.get("type") == "movie" and d["key"] in self.sections]
            self._films = {m.get("guid"): imdb_of(m) for one in lists for m in one.get("Metadata") or []}
        return self._films.get(guid, "")

    def _by_title(self):
        if self._titles is None:
            self._titles = {}
            for section in self.get("/library/sections").get("Directory") or []:
                if section.get("type") == "show" and section["key"] in self.sections:
                    for m in self.get(f"/library/sections/{section['key']}/all?type=2").get("Metadata") or []:
                        self._titles.setdefault(m["title"].casefold(), []).append((m["ratingKey"], m["guid"], m.get("year")))
        return self._titles


def _row(line, guid, owner):
    return {"at": line["at"], "session": f"tautulli:{line['ref']}", "source": "tautulli", "file": "",
            "account_id": owner if line["owner"] else f"t:{line['user']}", "guid": guid,
            **{k: line[k] for k in ("last", "watched_s", "reached_s", "duration_s", "section", "rating_key", "kind", "episode_guid",
                                    "season", "episode")}}


def copy(store, lines, shows, libraries, owner, preview, dry, out):
    """libraries: Libraries; a play from another one is left out. owner: the owner's account. preview(plays): Tags.preview. The exit code; nothing is written unless all of it could be read."""
    since = store.get("plays.detail_since")
    if since is None:
        print("the play log has not begun: nothing copied", file=out)
        return 1
    if not libraries.names:
        print("no library is named (DECIDER_LIBRARIES): nothing copied", file=out)
        return 1
    have, known = {p["session"] for p in store.plays()}, store.titles()
    plays, titles, read, there, new, lost, other = [], {}, 0, 0, 0, 0, 0
    try:
        shows.sections = libraries.numbers()
        for line in map(json.loads, lines):
            read += 1
            if line["section"] not in shows.sections:
                other += 1
            elif f"tautulli:{line['ref']}" in have:
                there += 1
            elif line["at"] >= since:
                new += 1
            else:
                show = shows.find(line["show_key"], line["title"], line["year"]) if line["kind"] == "episode" else None
                guid = show["guid"] if show else line["guid"]
                if not guid:
                    lost += 1
                    continue
                plays.append(_row(line, guid, owner))
                if show:
                    titles[guid] = ("show", show.get("title") or "", show.get("year"), imdb_of(show),
                                    round(show["duration"] / 60_000) if show.get("duration") else None)
                else:
                    titles[guid] = ("movie", line["title"], line["year"], shows.imdb(guid), round(line["duration_s"] / 60) if line["duration_s"] else None)
    except OSError as e:
        print(f"Plex does not answer ({type(e).__name__}): nothing copied", file=out)
        return 1
    if not dry:
        for p in plays:
            store.play_add(**p)
        for guid, title in titles.items():
            if guid not in known:
                store.title_put(guid, *title)
    print(f"read {read}, {'would add' if dry else 'added'} {len(plays)}, already there {there}, too new {new}, without a show {lost}, "
          f"from other libraries {other}", file=out)
    if dry:
        print("shows that would be kept: {}, of them without a folder: {}".format(*preview(plays)), file=out)
    return 0


def main(argv):
    if argv not in ([], ["--dry-run"]):
        print("usage: python -m automatic.plays_import [--dry-run]", file=sys.stderr)
        return 2
    from .__main__ import make_tags, named_libraries, plex_access
    from .nfo.dryrun import library
    from .seasons import Plex
    from .store import Store
    px = plex_access()
    if not px:
        raise SystemExit("no Plex: PLEX_URL and PLEX_PREFS are needed")
    data, plex = os.environ.get("DATA_DIR", "/data"), Plex(*px, timeout=20)
    store = Store(os.path.join(data, "automatic.db"))
    tags = make_tags(store, library(data), plex)
    return copy(store, sys.stdin, Shows(plex.get), named_libraries(plex), tags.owner, tags.preview, bool(argv), sys.stdout)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
