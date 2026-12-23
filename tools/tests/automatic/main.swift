import Foundation

// Automatic mode: what the NAS sends must decode however sparse it is, and the bar's
// sites must reach the NAS as one entry per site carrying every domain it goes by.

var failures = 0
func check(_ name: String, _ cond: Bool, _ detail: @autoclosure () -> String = "") {
    if cond { print("  PASS  \(name)") } else { failures += 1; print("  FAIL  \(name)   \(detail())") }
}

// The shape the NAS really returns: nulls where Sonarr is frozen, Prowlarr optional.
let overviewJSON = """
{"version": "1.0.0", "following": [
  {"id": 7, "tvdbId": 426606, "title": "Example Show", "year": 2026, "status": "continuing",
   "network": "Example Network", "monitored": true, "nextAiring": "2026-10-29T01:00:00Z",
   "previousAiring": null, "poster": null, "overview": "", "path": "/tv/Example Show (2026)",
   "magnetProfile": true}],
 "upcoming": [{"seriesId": 7, "series": "Example Show", "season": 1, "episode": 5, "title": "Five",
   "airDateUtc": "2026-10-29T01:00:00Z", "hasFile": false, "monitored": true}],
 "seedbox": {"torrents": [{"hash": "aa", "name": "Example.Show.S01E04.2160p.WEB-DL.DV.mkv", "state": "stoppedUP",
   "progress": 1.0, "size": 4649254842, "dlspeed": 0, "eta": 8640000, "addedOn": "2026-10-21T09:00:00Z",
   "completedOn": "2026-10-21T09:54:00Z", "verdict": "approved", "reason": "", "series": "Example Show",
   "season": 1, "episode": 4, "episodeTitle": "Four", "transferring": false, "onNAS": false,
   "score": 13575, "formats": ["DV Boost", "HDR", "2160p", "DD+ ATMOS", "WEB Tier 01"], "betterUntil": "2026-10-28T09:00:00Z"},
   {"hash": "bb", "name": "x", "state": "metaDL", "progress": 0, "size": null, "dlspeed": 0, "eta": null,
   "addedOn": null, "completedOn": null, "verdict": "held", "reason": "waiting for the file list",
   "series": null, "season": null, "episode": null, "episodeTitle": null, "transferring": false, "onNAS": false}],
   "freeBytes": 3100000000000, "minFreeBytes": 107374182400},
 "blocked": [{"hash": "cc", "name": "Fake.S01E05", "reason": "contains an executable (.scr)",
   "files": ["Fake/0000.scr"], "at": "2026-10-21T10:00:00Z", "blocklisted": false, "telling": true}],
 "transfers": [{"id": 1, "hash": "aa", "name": "x", "status": "failed", "command_id": 3, "message": "nope",
   "created": 1761040000.5, "updated": 1761040100.25}],
 "health": {"seedboxLogin": false, "seedboxBlocked": false, "seedboxError": "", "streaming": true,
   "lastPoll": null, "sonarr": false, "sonarrError": "Sonarr is paused while Plex is streaming", "freeBytes": null},
 "sources": {"sites": [{"name": "EZTV", "domains": ["eztvx.to"]}],
   "coverage": [{"site": "EZTV", "domains": ["eztvx.to"], "status": "searching", "detail": "already in Prowlarr",
                 "indexer": "EZTV"},
                {"site": "YTS", "domains": ["yts.mx"], "status": "no-tv", "detail": "this site has no TV to search",
                 "indexer": "YTS"}],
   "appliedAt": "2026-10-21T18:00:00Z", "pending": false, "error": ""}}
"""

print("Test 1 - the overview decodes, sparse fields and all")
do {
    let o = try JSONDecoder().decode(AutoOverview.self, from: Data(overviewJSON.utf8))
    check("one followed show", o.following.count == 1 && o.following[0].magnetProfile == true)
    check("next airing parses", o.following[0].nextDate != nil)
    check("episode code", o.upcoming[0].code == "S01E05", o.upcoming[0].code)
    check("a finished, approved download can come to the NAS", o.seedbox.torrents[0].canBringToNAS)
    check("a held one cannot", !o.seedbox.torrents[1].canBringToNAS)
    check("badges say what makes the copy good, Dolby Vision first",
          o.seedbox.torrents[0].badges.map(\.text) == ["Dolby Vision", "4K", "Atmos", "Top web group"],
          String(describing: o.seedbox.torrents[0].badges.map(\.text)))
    check("the better-copy window is read", o.seedbox.torrents[0].lookingUntil != nil)
    check("an older NAS without scores still decodes", o.seedbox.torrents[1].score == nil && o.seedbox.torrents[1].badges.isEmpty)
    check("blocked row keeps its reason and files", o.blocked[0].reason.contains(".scr") && o.blocked[0].files.count == 1)
    check("Sonarr frozen is reported, not fatal", o.health.sonarr == false && o.health.streaming == true)
    check("coverage explains itself",
          o.sources?.coverage[0].explanation == "Searched for new episodes (EZTV)"
          && o.sources?.coverage[1].explanation == "No TV on this site",
          String(describing: o.sources?.coverage.map(\.explanation)))
} catch {
    check("overview decodes", false, "\(error)")
}

print("Test 1b - a NAS that copies by itself shows the button only once it has given up")
do {
    func torrent(_ copy: String) -> String {
        overviewJSON.replacingOccurrences(of: #""episodeTitle": "Four", "transferring": false, "onNAS": false,"#,
                                          with: #""episodeTitle": "Four", "transferring": false, "onNAS": false, "copyStatus": "#
                                            + copy + #", "copyMessage": "","#)
            .replacingOccurrences(of: #""minFreeBytes": 107374182400}"#, with: #""minFreeBytes": 107374182400, "autoCopy": true}"#)
    }
    for (copy, button) in [("\"waiting\"", false), ("\"running\"", false), ("\"skipped\"", false),
                           ("\"done\"", false), ("\"failed\"", true)] {
        let o = try JSONDecoder().decode(AutoOverview.self, from: Data(torrent(copy).utf8))
        check("copy \(copy): Bring to NAS \(button ? "shown" : "hidden")",
              o.seedbox.torrents[0].canBringToNAS == button && o.seedbox.autoCopy == true,
              "copyStatus \(String(describing: o.seedbox.torrents[0].copyStatus))")
    }
    let removing = try JSONDecoder().decode(AutoOverview.self, from: Data(torrent("null").replacingOccurrences(
        of: #""autoCopy": true}"#, with: #""autoCopy": true, "removeAfterCopy": true}"#).utf8))
    check("whether copies leave the seedbox is read", removing.seedbox.removeAfterCopy == true)
    let old = try JSONDecoder().decode(AutoOverview.self, from: Data(overviewJSON.utf8))
    check("an older NAS does not say", old.seedbox.removeAfterCopy == nil)
    check("a NAS that never copies by itself keeps the button", old.seedbox.autoCopy == nil
          && old.seedbox.torrents[0].copyStatus == nil && old.seedbox.torrents[0].canBringToNAS)
} catch {
    check("auto-copy overview decodes", false, "\(error)")
}

print("Test 1c - activity, a show's page, pause")
do {
    let feed = """
    {"events": [
      {"id": 3, "at": "2026-10-28T03:39:50Z", "kind": "transferred", "hash": "aa", "message": "X: on the NAS",
       "detail": "on the NAS", "subject": "X", "seriesId": 7, "series": "Example Show", "season": 1, "episode": 5,
       "episodeTitle": "Five", "formats": ["2160p", "DV Boost"], "upgrade": true},
      {"id": 2, "at": "2026-10-28T03:00:00Z", "kind": "rejected", "hash": "bb", "message": "Y: rejected -- contains an executable (.exe)",
       "detail": "rejected -- contains an executable (.exe)", "subject": "Y", "seriesId": 7, "series": "Example Show",
       "season": 1, "episode": 6, "episodeTitle": null, "formats": [], "upgrade": false},
      {"id": 1, "at": "2026-10-27T03:00:00Z", "kind": "quality", "hash": null, "message": "Example Show: only Dolby Vision",
       "detail": "only Dolby Vision", "subject": "Example Show", "seriesId": null, "series": null, "season": null,
       "episode": null, "episodeTitle": null, "formats": [], "upgrade": false}],
     "latest": 3, "attention": [{"key": "copy-aa", "title": "Could not copy X to the NAS", "detail": "nope"}]}
    """
    let f = try JSONDecoder().decode(AutoActivityFeed.self, from: Data(feed.utf8))
    check("an upgrade reads as one", f.events[0].text == "Upgraded in the library" && f.events[0].category == .library,
          f.events[0].text)
    check("its quality is badged, Dolby Vision first", f.events[0].badges.map(\.text) == ["Dolby Vision", "4K"])
    check("a refusal gives its reason", f.events[1].text == "Refused: contains an executable (.exe)"
          && f.events[1].category == .refused, f.events[1].text)
    check("a show's level change is a control", f.events[2].category == .control
          && f.events[2].text == "New episodes: only Dolby Vision", f.events[2].text)
    check("attention decodes", f.attention.first?.id == "copy-aa")

    let show = """
    {"show": {"id": 7, "tvdbId": 1, "title": "Example Show", "year": 2026, "status": "continuing", "network": null,
      "monitored": true, "nextAiring": null, "previousAiring": null, "poster": null, "overview": "", "path": "/tv/x",
      "magnetProfile": true, "quality": "dv"},
     "profile": "Magnet Dolby Vision", "levels": [{"id": "first", "title": "a"}, {"id": "4k", "title": "b"}, {"id": "dv", "title": "c"}],
     "seasons": [{"season": 1, "episodes": [
       {"id": 105, "season": 1, "episode": 5, "title": "Five", "airDateUtc": "2026-10-28T01:00:00Z", "monitored": true,
        "hasFile": true, "file": {"quality": "WEBDL-2160p", "formats": ["2160p", "DV Boost"], "score": 15025,
        "size": 4352377707, "path": "Season 01/x.mkv"}, "betterUntil": null},
       {"id": 106, "season": 1, "episode": 6, "title": "Six", "airDateUtc": "2099-01-01T00:00:00Z", "monitored": true,
        "hasFile": false, "file": null, "betterUntil": null}]}],
     "seedbox": [], "activity": [], "paused": false}
    """
    let d = try JSONDecoder().decode(AutoShowDetail.self, from: Data(show.utf8))
    check("a show's page decodes with its level", d.show.quality == "dv" && d.levels.count == 3)
    check("an episode in the library carries its quality",
          d.seasons[0].episodes[0].file?.badges.first?.text == "Dolby Vision" && d.seasons[0].episodes[0].aired)
    check("an episode still to air is not aired", !d.seasons[0].episodes[1].aired && d.seasons[0].title == "Season 1")

    let paused = overviewJSON.replacingOccurrences(of: #"{"version": "1.0.0","#, with: #"{"version": "1.2.0", "paused": true,"#)
    let o = try JSONDecoder().decode(AutoOverview.self, from: Data(paused.utf8))
    check("paused is read", o.paused == true)
    let withID = overviewJSON.replacingOccurrences(of: #""upcoming": [{"seriesId": 7,"#, with: #""upcoming": [{"id": 105, "seriesId": 7,"#)
    let o2 = try JSONDecoder().decode(AutoOverview.self, from: Data(withID.utf8))
    check("an upcoming episode carries its id for Search Now", o2.upcoming[0].episodeId == 105
          && o2.upcoming[0].id == "7-1-5")
    let old = try JSONDecoder().decode(AutoOverview.self, from: Data(overviewJSON.utf8))
    check("an older NAS says nothing of pause or ids", old.paused == nil && old.upcoming[0].episodeId == nil)
} catch {
    check("activity and show pages decode", false, "\(error)")
}

print("Test 1d - a season's formats, and matching it")
do {
    let season = """
    {"season": 18, "match": {"target": "WEB 1080p H.264", "groups": [
       {"label": "WEB 1080p H.264", "episodes": [1, 2], "size": 1150000000},
       {"label": "HDTV 1080p H.265", "episodes": [10], "size": 390000000}]},
     "episodes": [
       {"id": 1, "season": 18, "episode": 1, "title": "a", "airDateUtc": "2025-01-01T00:00:00Z", "monitored": true,
        "hasFile": true, "file": null, "betterUntil": null, "format": "WEB 1080p H.264", "formatState": "match", "matching": false},
       {"id": 2, "season": 18, "episode": 2, "title": "b", "airDateUtc": "2025-01-01T00:00:00Z", "monitored": true,
        "hasFile": true, "file": null, "betterUntil": null, "format": "WEB 1080p H.264", "formatState": "match", "matching": false},
       {"id": 10, "season": 18, "episode": 10, "title": "c", "airDateUtc": "2025-01-01T00:00:00Z", "monitored": true,
        "hasFile": true, "file": null, "betterUntil": null, "format": "HDTV 1080p H.265", "formatState": "off", "matching": false},
       {"id": 11, "season": 18, "episode": 11, "title": "d", "airDateUtc": "2025-01-01T00:00:00Z", "monitored": false,
        "hasFile": false, "file": null, "betterUntil": null, "format": null, "formatState": "missing", "matching": false}]}
    """
    let s = try JSONDecoder().decode(AutoSeason.self, from: Data(season.utf8))
    let cats = try JSONDecoder().decode([AutoCategory].self, from: Data("""
        [{"name": "movies-automated", "label": "Movies - Visiting", "kind": "movies", "folders": [], "remove_after": true,
          "automated": true}, {"name": "TV", "kind": "tv", "folders": [], "remove_after": true}]
        """.utf8))
    check("a category's label is read, and a NAS that sends none is fine",
          cats.map(\.label) == ["Movies - Visiting", nil] && cats.map(\.name) == ["movies-automated", "TV"])
    check("a season's formats decode, biggest first", s.match?.target == "WEB 1080p H.264"
          && s.match?.groups.map(\.numbers) == [[1, 2], [10]])
    check("only the odd episode in the library is to replace, not the missing one",
          s.notIn("WEB 1080p H.264").map(\.id) == [10])
    check("matching to the other format would replace the rest", s.notIn("HDTV 1080p H.265").map(\.id) == [1, 2])
    let ordered = season.replacingOccurrences(of: #""formatState": "off", "matching": false"#,
                                              with: #""formatState": "off", "matching": true"#)
    let s2 = try JSONDecoder().decode(AutoSeason.self, from: Data(ordered.utf8))
    check("an episode on its way is not asked for again", s2.notIn("WEB 1080p H.264").isEmpty
          && s2.beingMatched.map(\.id) == [10])
    let older = #"{"season": 1, "episodes": [{"id": 1, "season": 1, "episode": 1, "title": "a", "airDateUtc": null, "monitored": true, "hasFile": true, "file": null, "betterUntil": null}]}"#
    let s3 = try JSONDecoder().decode(AutoSeason.self, from: Data(older.utf8))
    check("an older NAS says nothing of formats", s3.match == nil && s3.notIn("x").isEmpty)
    let event = """
    {"id": 9, "at": null, "kind": "match", "hash": null,
     "message": "episode 10: taking Show S18E10 1080p WEB H264-CAKES to match the season (WEB 1080p H.264)",
     "detail": "taking Show S18E10 1080p WEB H264-CAKES to match the season (WEB 1080p H.264)", "subject": "episode 10",
     "seriesId": 7, "series": "Show", "season": 18, "episode": 10, "episodeTitle": null, "formats": [], "upgrade": false}
    """
    let e = try JSONDecoder().decode(AutoActivity.self, from: Data(event.utf8))
    check("a match reads without the release name", e.text == "Taking a WEB 1080p H.264 copy to match the season"
          && e.category == .downloading, e.text)
} catch {
    check("a season's formats decode", false, "\(error)")
}

print("Test 1e - categories")
do {
    let body = #"{"categories": [{"name": "TV", "kind": "tv", "folders": ["/queue/Media/TV-Shows"], "remove_after": true}, {"name": "Audiobooks", "kind": "custom", "folders": [], "remove_after": false}], "free": {"/queue/Media": 1243191480320}, "floor": 53687091200, "torrents": {}}"#
    let c = try JSONDecoder().decode(AutoCategories.self, from: Data(body.utf8))
    check("categories decode with their folders and choices", c.categories.map(\.name) == ["TV", "Audiobooks"]
          && c.categories[0].removeAfter && !c.categories[1].removeAfter && c.categories[0].folders.count == 1)
    check("free space by volume decodes", c.free["/queue/Media"] == 1243191480320 && c.floor == 53687091200)
    let auto = #"{"categories": [{"name": "movies-automated", "kind": "movies", "automated": true, "folders": [], "remove_after": true}], "free": {}, "floor": 0, "torrents": {}}"#
    let a = try JSONDecoder().decode(AutoCategories.self, from: Data(auto.utf8))
    check("an automated category says so; the others are not automated",
          a.categories[0].automated == true && c.categories[0].automated == nil)
} catch {
    check("categories decode", false, "\(error)")
}

print("Test 2 - an older NAS without the sources field still decodes")
do {
    let older = overviewJSON.replacingOccurrences(of: #""sources": {"sites""#, with: #""ignored": {"sites""#)
    let o = try JSONDecoder().decode(AutoOverview.self, from: Data(older.utf8))
    check("sources is optional", o.sources == nil)
} catch {
    check("older overview decodes", false, "\(error)")
}

MainActor.assumeIsolated {
    AppSettings.shared.resetAll()

    print("Test 3 - the bar's sites become sources")
    let bar = [Bookmark(title: "EZTV - TV Torrents", url: URL(string: "https://eztvx.to/")!),
               Bookmark(title: "YTS", url: URL(string: "https://yts.mx/browse-movies")!),
               Bookmark(title: "EZTV again", url: URL(string: "https://www.eztvx.to/shows")!),
               Bookmark(title: "Router", url: URL(string: "http://192.168.1.1/")!)]
    let home = URL(string: "https://1337x.example/home/")!
    let mirrors: (URL) -> [String] = { url in
        url.host == "1337x.example" ? ["1337x.example", "x1337x.example", "1337x.mirror.example"] : []
    }
    let sites = AutoSources.sites(from: bar, home: home, alsoKnownAs: mirrors)
    check("home leads, the router is not a site, the duplicate EZTV collapses",
          sites.map(\.name).count == 3, sites.map(\.name).joined(separator: ", "))
    check("home carries its mirrors",
          sites.first?.domains == ["1337x.example", "x1337x.example", "1337x.mirror.example"],
          String(describing: sites.first?.domains))
    check("a site's own host comes first", sites.dropFirst().first?.domains.first == "eztvx.to")
    let withChip = AutoSources.sites(from: [Bookmark(title: "1337x", url: home)] + bar, home: home, alsoKnownAs: mirrors)
    check("home is not added twice when a chip already points at it",
          withChip.filter { $0.domains.contains("1337x.example") }.count == 1)
    check("an empty bar and no home is an empty list", AutoSources.sites(from: [], home: nil, alsoKnownAs: mirrors).isEmpty)

    print("Test 4 - the signature ignores order")
    let a = [AutoSite(name: "A", domains: ["a.example", "b.example"]), AutoSite(name: "C", domains: ["c.example"])]
    let b = [AutoSite(name: "C", domains: ["c.example"]), AutoSite(name: "A", domains: ["b.example", "a.example"])]
    check("pinning or reordering chips does not resend", AutoSources.signature(a) == AutoSources.signature(b))
    check("a new site does", AutoSources.signature(a) != AutoSources.signature(a + [AutoSite(name: "D", domains: ["d.example"])]))

    print("Test 5 - settings")
    let s = AppSettings.shared
    check("no NAS service by default", s.automaticBase == nil && Config.automaticBase == nil)
    s.automaticServer = "not a url"
    check("a bare word is not an address", s.automaticBase == nil)
    s.automaticServer = "http://nas.example:8790"
    check("a real address is kept", s.automaticBase?.host == "nas.example" && Config.automaticBase?.port == 8790)
    s.resetAll()
    check("resetAll clears the new keys",
          UserDefaults.standard.string(forKey: "automatic.server") == nil)
}

print("Test 6 - .nfo notes")
do {
    check("nfo notes reply decodes",
          try JSONDecoder().decode(AutoNfoQueued.self, from: Data(#"{"queued":3}"#.utf8)).queued == 3)
} catch {
    check("nfo notes reply decodes", false, "\(error)")
}

print("Test 7 - .nfo settings")
do {
    check("test_nfo_settings_decodes",
          try JSONDecoder().decode(NfoSettings.self, from: Data(#"{"rename":true}"#.utf8)) == NfoSettings(rename: true)
          && JSONDecoder().decode(NfoSettings.self, from: Data(#"{"rename":false}"#.utf8)) == NfoSettings(rename: false))
} catch {
    check("test_nfo_settings_decodes", false, "\(error)")
}
check("nfo settings without rename do not decode",
      (try? JSONDecoder().decode(NfoSettings.self, from: Data("{}".utf8))) == nil)
do {
    let off = NfoSettings(rename: false), on = NfoSettings(rename: true)
    let lost = AutoClientError(message: "The NAS did not answer in time.")
    let saved = NfoRenameSave.settled(before: off, reply: .success(on), reread: nil)
    check("a saved rename box shows the NAS's reply", saved.shown == on && saved.error == nil)
    let landed = NfoRenameSave.settled(before: off, reply: .failure(lost), reread: on)
    check("a save whose reply was lost shows what the NAS now holds",
          landed.shown == on && landed.error == "The NAS did not answer in time.")
    let refused = NfoRenameSave.settled(before: off, reply: .failure(lost), reread: nil)
    check("a save the NAS cannot confirm puts the box back", refused.shown == off && refused.error != nil)
}

print("Test 8 - the folder organizer")
do {
    let body = AutoClient.organizeApproveBody(plan: "p1", exclude: ["a"])
    check("organize approve body carries plan and exclude",
          NSDictionary(dictionary: body) == NSDictionary(dictionary: ["plan": "p1", "exclude": ["a"]]))
    check("organize paths",
          AutoClient.url(URL(string: "http://nas:1")!, "v1/organize/plan", query: [URLQueryItem(name: "id", value: "a b&c")])
              .absoluteString == "http://nas:1/v1/organize/plan?id=a%20b%26c"
              && AutoClient.url(URL(string: "http://nas:1")!, "v1/organize", query: []).absoluteString
                  == "http://nas:1/v1/organize")
    let all = ["organize-review", "organize-halted", "organize-plex", "organize-trash", "organize-pipeline-pending",
               "organize-undo-left", "copy-1", "nfo-held", "reorganize-x"]
        .map { AutoAttention(key: $0, title: "t", detail: "d") }
    check("organizer notes are banners", all.filter(\.isOrganizer).map(\.key) == Array(all.prefix(6)).map(\.key))
    check("review, a stopped run and an Undo that left something open the sheet",
          all.filter(\.opensOrganizer).map(\.key)
              == ["organize-review", "organize-halted", "organize-plex", "organize-undo-left"])
    check("a stopped run's note is a red one, whatever stopped it",
          all.filter(\.isOrganizerStop).map(\.key) == ["organize-halted", "organize-plex"])
}

print(failures == 0 ? "\nALL PASS" : "\n\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
