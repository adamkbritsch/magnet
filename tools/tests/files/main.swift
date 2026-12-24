import AppKit
import Network
import SwiftUI

// Files (what was Shuttle) inside Magnet, and the window's qBittorrent look: the
// one-time copy of Shuttle's settings, and the palette read from qBittorrent's CSS.

var failures = 0
func check(_ name: String, _ cond: Bool, _ detail: @autoclosure () -> String = "") {
    if cond { print("  PASS  \(name)") } else { failures += 1; print("  FAIL  \(name)   \(detail())") }
}

// MARK: - Shuttle's settings, copied once

func scratch(_ tag: String) -> (UserDefaults, String) {
    let name = "magnet-tests-\(tag)-\(ProcessInfo.processInfo.processIdentifier)"
    return (UserDefaults(suiteName: name)!, name)
}

let (old, oldName) = scratch("shuttle")
let (new, newName) = scratch("magnet")
old.set("http://relay.example:8789", forKey: "relay.base")
old.set("/queue/Media/TV", forKey: "browse.path.dest")
old.set(Data([1, 2, 3]), forKey: "SplitLayout.main.rows")
old.set("left alone", forKey: "NSWindow Frame ShuttleMainWindow")
new.set("/already/here", forKey: "shuttle.browse.path.dest")

let copied = ShuttleMigration.runOnce(into: new, from: old)
check("copies what Shuttle had", copied == 2, "copied \(copied)")
check("under a shuttle. prefix", new.string(forKey: "shuttle.relay.base") == "http://relay.example:8789")
check("binary layouts come across intact", new.data(forKey: "shuttle.SplitLayout.main.rows") == Data([1, 2, 3]))
check("never overwrites a value Magnet already has",
      new.string(forKey: "shuttle.browse.path.dest") == "/already/here")
check("leaves Shuttle's own window frame behind",
      new.object(forKey: "shuttle.NSWindow Frame ShuttleMainWindow") == nil)
check("leaves the standalone app's settings untouched",
      old.string(forKey: "relay.base") == "http://relay.example:8789")
old.set("http://changed.example:8789", forKey: "relay.base")
check("runs once only", ShuttleMigration.runOnce(into: new, from: old) == 0
      && new.string(forKey: "shuttle.relay.base") == "http://relay.example:8789")
let (fresh, freshName) = scratch("fresh")
check("with nowhere to copy from, nothing is copied and nothing is marked done",
      ShuttleMigration.runOnce(into: fresh, from: nil) == 0 && !fresh.bool(forKey: ShuttleMigration.doneKey))
for n in [oldName, newName, freshName] { UserDefaults.standard.removePersistentDomain(forName: n) }

// MARK: - qBittorrent's palette

func rgb(_ c: NSColor) -> [Int] {
    let s = c.usingColorSpace(.sRGB)!
    return [s.redComponent, s.greenComponent, s.blueComponent].map { Int(($0 * 255).rounded()) }
}
check("hsl(210 65% 55%) is the WebUI's light accent, rgb(66,140,215)",
      rgb(Theme.hsl(210, 65, 55)) == [66, 140, 215], "\(rgb(Theme.hsl(210, 65, 55)))")
check("hsl(26 80% 60%) is its orange hover, rgb(235,142,71)",
      rgb(Theme.hsl(26, 80, 60)) == [235, 142, 71], "\(rgb(Theme.hsl(26, 80, 60)))")
check("hsl(0 0% 25%) is its dark chrome, rgb(64,64,64)", rgb(Theme.hsl(0, 0, 25)) == [64, 64, 64])
check("hsl(0 0% 7%) is its dark list background, rgb(18,18,18)", rgb(Theme.hsl(0, 0, 7)) == [18, 18, 18])

func resolved(_ ns: NSColor, _ look: NSAppearance.Name) -> [Int] {
    var out: [Int] = []
    NSAppearance(named: look)!.performAsCurrentDrawingAppearance { out = rgb(ns) }
    return out
}
check("chrome follows the appearance like the WebUI's .dark class",
      resolved(Theme.chromeNS, .aqua) == [240, 240, 240] && resolved(Theme.chromeNS, .darkAqua) == [64, 64, 64],
      "\(resolved(Theme.chromeNS, .aqua)) \(resolved(Theme.chromeNS, .darkAqua))")

// The WebUI's rule: orange under the pointer, blue once chosen, hover winning.
check("hover is orange", QBFill.background(hovering: true, selected: false) == Theme.hover)
check("selected is blue", QBFill.background(hovering: false, selected: true) == Theme.accent)
check("hover wins over selected, as on a selected row", QBFill.background(hovering: true, selected: true) == Theme.hover)
check("text goes white on either", QBFill.foreground(hovering: true, selected: false) == .white
      && QBFill.foreground(hovering: false, selected: true) == .white)
check("a disabled control ignores the pointer",
      QBFill.background(hovering: true, selected: false, enabled: false) == .clear)

// The relay's manifest, byte for byte as it answers: what every download to this
// Mac starts from. It once failed to decode for every file, so nothing came down.
let relayManifest = #"{"path": "/queue/_scratch/bulk", "is_dir": true, "files": [{"rel": "Ep 01.mkv", "size": 1}, {"rel": "Ep 02.mkv", "size": 1}], "bytes": 2}"#
let m = Manifest.from(Data(relayManifest.utf8))
check("the relay's manifest decodes", m != nil)
check("a folder's manifest lists its files", m?.isDir == true && m?.files.map(\.rel) == ["Ep 01.mkv", "Ep 02.mkv"] && m?.bytes == 2)
let oneFile = #"{"path": "/queue/Movies/A.mkv", "is_dir": false, "files": [{"rel": "A.mkv", "size": 88246893816}], "bytes": 88246893816}"#
check("a single big file's manifest decodes", Manifest.from(Data(oneFile.utf8))?.files.first?.size == 88246893816)

// Files following qBittorrent: what each change in qBittorrent's feed means for Files.
MainActor.assumeIsolated {
    let files: (String) -> String? = { QBWatcher.shared.filesPath($0) }
    check("qBittorrent's downloads are Files' seedbox downloads",
          files("/downloads/tv-sonarr/Show.S01E01") == "/seedbox/downloads/tv-sonarr/Show.S01E01")
    check("a path Files cannot see is left out", files("/somewhere/else/x") == nil)
    func t(_ state: String, _ p: Double, _ path: String = "/downloads/Show", size: Int64 = 100) -> QBTorrent {
        QBTorrent(name: "Show", state: state, progress: p, contentPath: path, size: size)
    }
    func diff(_ old: [String: QBTorrent], _ new: [String: QBTorrent]) -> [SeedboxLink.Change] {
        QBDiff.changes(old: old, new: new, files: files).changes
    }
    check("a torrent added appears", diff([:], ["a": t("downloading", 0)]) == [.appeared("/seedbox/downloads/Show")])
    check("a torrent removed is removed", diff(["a": t("uploading", 1)], [:]) == [.removed("/seedbox/downloads/Show")])
    check("downloading to seeding is finished",
          diff(["a": t("downloading", 0.99)], ["a": t("stalledUP", 1)]) == [.finished("/seedbox/downloads/Show")])
    check("renamed or moved is a move", diff(["a": t("uploading", 1)], ["a": t("uploading", 1, "/downloads/tv/Show")])
          == [.moved(from: "/seedbox/downloads/Show", to: "/seedbox/downloads/tv/Show")])
    check("its files arriving is a change", diff(["a": t("metaDL", 0, size: 0)], ["a": t("downloading", 0)])
          == [.changed("/seedbox/downloads/Show")])
    check("every 5% is a change", diff(["a": t("downloading", 0.12)], ["a": t("downloading", 0.16)])
          == [.changed("/seedbox/downloads/Show")])
    check("less than that is not", diff(["a": t("downloading", 0.11)], ["a": t("downloading", 0.13)]).isEmpty)
    check("a seeding torrent's state changes are not Files' news",
          diff(["a": t("uploading", 1)], ["a": t("stoppedUP", 1)]).isEmpty)
    let problem = QBDiff.changes(old: ["a": t("downloading", 0.5)], new: ["a": t("missingFiles", 0.5)], files: files)
    check("missing files is said", problem.messages.first?.text == "qBittorrent: Show is missing its files"
          && problem.messages.first?.isError == true)
    check("a progress change is not structural", !SeedboxLink.Change.changed("/x").structural)

    let link = SeedboxLink.shared
    link.publish([], torrents: [.init(hash: "h", name: "Show", path: "/seedbox/downloads/Show", finished: false)])
    check("a file inside a torrent belongs to it", link.torrent(owning: "/seedbox/downloads/Show/ep.mkv.!qB")?.hash == "h")
    check("only its own path is the torrent itself", link.torrent(at: "/seedbox/downloads/Show/ep.mkv") == nil
          && link.torrent(at: "/seedbox/downloads/Show")?.hash == "h")
    check("a neighbour with a longer name is not part of it", link.torrent(owning: "/seedbox/downloads/Show2") == nil)
    check("a pane showing the folder, its parent or inside it is touched",
          SeedboxLink.touches("/seedbox/downloads", "/seedbox/downloads/Show")
          && SeedboxLink.touches("/seedbox/downloads/Show", "/seedbox/downloads/Show")
          && SeedboxLink.touches("/seedbox/downloads/Show/Sub", "/seedbox/downloads/Show")
          && !SeedboxLink.touches("/seedbox/downloads/Other", "/seedbox/downloads/Show"))
    let before = link.batch.seq
    link.publish([], torrents: [])
    check("a quiet pass publishes nothing", link.batch.seq == before)
}

// The Category column: what a row is, on each side, and what Follow is sure of.
MainActor.assumeIsolated {
    check("a show's title comes before its marker",
          FileTags.showTitle("Its.Never.Quiet.in.Bramblewick.S18E10.1080p") == "Its Never Quiet in Bramblewick"
          && FileTags.showTitle("Captain.Why.2005.S14E01") == "Captain Why")
    check("names compare without year, punctuation or The",
          FileTags.norm("It's Never Quiet in Bramblewick (2005)") == FileTags.norm("Its Never Quiet in Bramblewick")
          && FileTags.norm("The Workshop (US)") == "workshop us")
    check("a folder's year is read", FileTags.year(in: "Captain Why (2005)") == 2005 && FileTags.year(in: "Captain Why") == nil)

    let who05 = FileTags.Candidate(tvdbId: 1, title: "Captain Why", year: 2005, network: nil, overview: "")
    let who63 = FileTags.Candidate(tvdbId: 2, title: "Captain Why", year: 1963, network: nil, overview: "")
    check("the year settles which show a folder is", FileTags.sure([who63, who05], for: "Captain Why (2005)")?.tvdbId == 1)
    check("without one, two shows of that name need a person", FileTags.sure([who63, who05], for: "Captain Why") == nil)
    check("a different title is never sure",
          FileTags.sure([FileTags.Candidate(tvdbId: 3, title: "Captain Meadow", year: 2024, network: nil, overview: "")],
                        for: "Captain Why") == nil)

    let tags = FileTags.shared
    let tv = FileTags.Category(name: "TV", kind: "tv", folders: ["/queue/Disk2/TV-Shows", "/queue/Disk3/TV-Shows"], removeAfter: true)
    let movies = FileTags.Category(name: "Movies", kind: "movies", folders: ["/queue/Disk3/Movies"], removeAfter: true)
    tags.setLibrary(.init(categories: [tv, movies],
                          shows: [.init(id: 7, title: "Gullwing", year: 2022, folder: "/queue/Disk2/TV-Shows/Gullwing (2022)", following: true)],
                          automatic: "tv-sonarr", free: ["/queue/Disk2": 10, "/queue/Disk3": 900], copies: ["h2": .init(status: "copying", why: nil)]))
    func e(_ path: String, dir: Bool = true) -> Entry {
        Entry(name: (path as NSString).lastPathComponent, path: path, isDir: dir, size: nil, mtime: nil)
    }
    let show = tags.tag(for: e("/queue/Disk2/TV-Shows/Gullwing (2022)"), on: .nas)
    check("a show's folder in TV is TV, solid, and knows its show",
          show?.label == "TV" && show?.inherited == false && show?.show?.id == 7 && show?.show?.following == true
          && show?.showFolder == "/queue/Disk2/TV-Shows/Gullwing (2022)")
    let ep = tags.tag(for: e("/queue/Disk2/TV-Shows/Gullwing (2022)/Season 2/S02E01.mkv", dir: false), on: .nas)
    check("an episode inside it inherits, dimmed, and follows the same folder",
          ep?.inherited == true && ep?.showFolder == "/queue/Disk2/TV-Shows/Gullwing (2022)" && ep?.show?.id == 7)
    check("a show Sonarr does not have is still TV, to follow by its folder's name",
          tags.tag(for: e("/queue/Disk3/TV-Shows/Kettlemaster"), on: .nas)?.show == nil
          && tags.tag(for: e("/queue/Disk3/TV-Shows/Kettlemaster"), on: .nas)?.showName == "Kettlemaster")
    let tvFolder = tags.tag(for: e("/queue/Disk2/TV-Shows"), on: .nas)
    check("a category's own folder is tagged with it where its volume lists it, as its own folder",
          tvFolder?.label == "TV" && tvFolder?.folder == true && tvFolder?.inherited == false && tvFolder?.showName == nil)
    check("a folder holding category folders, and anything outside one, is untagged",
          tags.tag(for: e("/queue/Disk2"), on: .nas) == nil
          && tags.tag(for: e("/queue/Disk2/Music/Some.Show.S01E01"), on: .nas) == nil)
    check("inside a category folder, an item is not taken for the folder itself",
          tags.tag(for: e("/queue/Disk2/TV-Shows/Gullwing (2022)"), on: .nas)?.folder == false)
    check("a NAS item moves only within its own volume",
          FileTags.sameVolume(movies, as: "/queue/Disk3/TV-Shows/X") == "/queue/Disk3/Movies"
          && FileTags.sameVolume(movies, as: "/queue/Disk2/TV-Shows/X") == nil)
    check("a Mac item is sent to the roomiest folder", tags.roomiest(tv) == "/queue/Disk3/TV-Shows")
    check("a category folder, or a volume holding one, is never moved into another",
          tags.holdsCategoryFolder("/queue/Disk2/TV-Shows") && tags.holdsCategoryFolder("/queue/Disk3")
          && !tags.holdsCategoryFolder("/queue/Disk2/TV-Shows/Gullwing (2022)") && !tags.holdsCategoryFolder("/queue/Disk2/TV"))
    check("this Mac has no category folders, so nothing there is tagged, whatever its name",
          tags.tag(for: e("/tmp/incoming/Gullwing.S02E01.1080p.mkv", dir: false), on: .mac) == nil)

    SeedboxLink.shared.publish([], torrents: [
        .init(hash: "h1", name: "Gullwing.S02E01.1080p", path: "/seedbox/downloads/tv-sonarr/Gullwing.S02E01.1080p", finished: true),
        .init(hash: "h2", name: "Winter.Lantern.2011.1080p.BluRay", path: "/seedbox/downloads/Movies/Winter.Lantern.2011.1080p.BluRay", finished: true),
        .init(hash: "h3", name: "Some.Film.2020.2160p.WEB", path: "/seedbox/downloads/Some.Film.2020.2160p.WEB", finished: false),
    ])
    tags.setAutomaticRows(["h1": .init(showID: 7, status: "Copying to the NAS", canBring: false)])
    let auto = tags.tag(for: e("/seedbox/downloads/tv-sonarr/Gullwing.S02E01.1080p"), on: .seedbox)
    check("Automatic's own folder is TV, followed, with no change offered",
          auto?.automatic == true && auto?.show?.id == 7 && auto?.status == "Copying to the NAS" && auto?.torrent == "h1")
    let film = tags.tag(for: e("/seedbox/downloads/Movies/Winter.Lantern.2011.1080p.BluRay"), on: .seedbox)
    check("a torrent in the Movies folder is Movies, with its copy's progress",
          film?.label == "Movies" && film?.inherited == false && film?.status == "Copying to the NAS" && tags.copying("h2"))
    let inside = tags.tag(for: e("/seedbox/downloads/Movies/Winter.Lantern.2011.1080p.BluRay/movie.mkv", dir: false), on: .seedbox)
    check("a file inside it inherits, without the progress", inside?.inherited == true && inside?.status == nil)
    check("loose in the downloads folder is untagged, however much its name says Movies",
          tags.tag(for: e("/seedbox/downloads/Some.Film.2020.2160p.WEB"), on: .seedbox) == nil)
    let moviesFolder = tags.tag(for: e("/seedbox/downloads/Movies"), on: .seedbox)
    check("a category's own folder on the seedbox is tagged with it",
          moviesFolder?.label == "Movies" && moviesFolder?.folder == true && moviesFolder?.torrent == nil)
    check("Automatic's folder is tagged TV, as Automatic's",
          tags.tag(for: e("/seedbox/downloads/tv-sonarr"), on: .seedbox)?.automatic == true
          && tags.tag(for: e("/seedbox/downloads/tv-sonarr"), on: .seedbox)?.folder == true)
    check("Seeding's and Hidden's folders are tagged with their names",
          tags.tag(for: e("/seedbox/downloads/Seeding"), on: .seedbox)?.label == "Seeding"
          && tags.tag(for: e("/seedbox/downloads/Hidden"), on: .seedbox)?.kind == "apart")
    check("a loose file at the top of the downloads folder is untagged, even named like a category",
          tags.tag(for: e("/seedbox/downloads/Movies", dir: false), on: .seedbox) == nil
          && tags.tag(for: e("/seedbox/downloads/Other"), on: .seedbox) == nil)
    check("a folder no category owns is untagged",
          tags.tag(for: e("/seedbox/downloads/Other/Show.S01E01"), on: .seedbox) == nil)
    // One TV folder for both: Automatic's are told apart by being on its list.
    let merged = FileTags.Library(categories: [tv, movies], shows: [], automatic: "TV", free: [:], copies: [:])
    tags.setLibrary(merged)
    SeedboxLink.shared.publish([], torrents: [
        .init(hash: "h4", name: "Gullwing.S02E02.1080p", path: "/seedbox/downloads/TV/Gullwing.S02E02.1080p", finished: true),
        .init(hash: "h5", name: "Some.Show.S01E01.720p", path: "/seedbox/downloads/TV/Some.Show.S01E01.720p", finished: true),
    ])
    tags.setAutomaticRows(["h4": .init(showID: nil, status: "Copying to the NAS", canBring: false)])
    let autoRow = tags.tag(for: e("/seedbox/downloads/TV/Gullwing.S02E02.1080p"), on: .seedbox)
    let mineRow = tags.tag(for: e("/seedbox/downloads/TV/Some.Show.S01E01.720p"), on: .seedbox)
    check("in one TV folder, Automatic's torrent is Automatic's and yours is the TV category's",
          autoRow?.automatic == true && mineRow?.automatic == false && mineRow?.category?.name == "TV",
          "\(String(describing: autoRow?.automatic)) \(String(describing: mineRow?.automatic))")
    tags.setLibrary(.init(categories: [tv, movies],
                          shows: [.init(id: 7, title: "Gullwing", year: 2022, folder: "/queue/Disk2/TV-Shows/Gullwing (2022)", following: true)],
                          automatic: "tv-sonarr", free: ["/queue/Disk2": 10, "/queue/Disk3": 900], copies: ["h2": .init(status: "copying", why: nil)]))
    SeedboxLink.shared.publish([], torrents: [
        .init(hash: "h1", name: "Gullwing.S02E01.1080p", path: "/seedbox/downloads/tv-sonarr/Gullwing.S02E01.1080p", finished: true),
        .init(hash: "h2", name: "Winter.Lantern.2011.1080p.BluRay", path: "/seedbox/downloads/Movies/Winter.Lantern.2011.1080p.BluRay", finished: true),
        .init(hash: "h3", name: "Some.Film.2020.2160p.WEB", path: "/seedbox/downloads/Some.Film.2020.2160p.WEB", finished: false),
    ])
    check("'..' is never tagged",
          tags.tag(for: Entry(name: "..", path: "/queue/Disk2/TV-Shows/Gullwing (2022)", isDir: true, size: nil, mtime: nil),
                   on: .nas) == nil)
    func f(_ name: String, _ size: Int64) -> Entry {
        Entry(name: (name as NSString).lastPathComponent, path: "/d/" + name, isDir: false, size: size, mtime: nil)
    }
    let picked = FileTags.movieFiles([
        f("Film.2020.1080p.mkv", 8_000), f("Film.2020.1080p.srt", 1), f("Film.2020.1080p.en.forced.srt", 1),
        f("Sample/film-sample.mkv", 50), f("Film.2020.1080p.sample.mkv", 3_000), f("Featurette.mkv", 900),
        f("README.txt", 1), f("Film.2020.1080p.nfo", 1), f("poster.jpg", 30), f("other.srt", 1),
    ]).map(\.name)
    check("Movies takes the movie and the subtitles named after it, nothing else",
          picked == ["Film.2020.1080p.mkv", "Film.2020.1080p.srt", "Film.2020.1080p.en.forced.srt"], "\(picked)")
    let parts = FileTags.movieFiles([f("Film.CD1.avi", 700), f("Film.CD2.avi", 690), f("Extras.avi", 100)]).map(\.name)
    check("a movie in two parts keeps both", parts == ["Film.CD1.avi", "Film.CD2.avi"], "\(parts)")
    check("no movie in it, nothing taken", FileTags.movieFiles([f("README.txt", 5), f("cover.jpg", 9)]).isEmpty)

    // The same rule on a real folder, through the Mac backend: the folder never goes.
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("movies-\(getpid())")
    try? FileManager.default.removeItem(at: dir)
    let filmDir = dir.appendingPathComponent("Film (2020) [1080p]")
    try! FileManager.default.createDirectory(at: filmDir.appendingPathComponent("Sample"), withIntermediateDirectories: true)
    for (name, size) in [("Film (2020).mkv", 4096), ("Film (2020).srt", 10), ("README.txt", 10),
                         ("Film (2020).nfo", 10), ("Sample/sample.mkv", 100)] {
        FileManager.default.createFile(atPath: filmDir.appendingPathComponent(name).path, contents: Data(count: size))
    }
    let folderEntry = Entry(name: filmDir.lastPathComponent, path: filmDir.path, isDir: true, size: nil, mtime: nil)
    final class Seen {
        var got: [String]?, dests: Set<String>?, refused: String?, notMovie: String?, custom: FileTags.Plan?
        var tv: FileTags.Plan?, tvAsked: [String]?, tvDry: Bool?, unchecked: FileTags.Plan?, done = false
    }
    let seen = Seen()
    let books = FileTags.Category(name: "Audiobooks", kind: "custom", folders: ["/queue/Disk3/In"], removeAfter: true)
    // TV asks the NAS; this stands in for it, putting every video it is offered in Season 01.
    tags.actions = FileTags.Actions(lookup: { _ in [] }, follow: { _, _ in "" }, unfollow: { _ in },
                                    openShow: { _ in }, refresh: {},
                                    place: { category, _, files, _, dry in
        // Movies here is an older NAS's answer, so Movies keeps today's loose behaviour.
        guard category == "TV" else { throw FileTags.Refusal(message: "\(category) is not placed episode by episode") }
        seen.tvAsked = files.map(\.name).sorted()
        seen.tvDry = dry
        return .init(show: "/queue/Disk2/TV-Shows/Film (2020)", places: files.filter { $0.name.hasSuffix(".mkv") && $0.size ?? 0 > 1000 }
                        .map { .init(path: $0.path, dest: "/queue/Disk2/TV-Shows/Film (2020)/Season 01") })
    })
    Task { @MainActor in
        let backend = LocalBackend()
        switch await tags.payload(folderEntry, for: movies, into: "/queue/Disk3/Movies", on: backend) {
        case .success(let plan):
            seen.got = plan.moves.map(\.entry.path).sorted()
            seen.dests = Set(plan.moves.map(\.dest))
        case .failure(let r): seen.refused = r.message
        }
        let readme = Entry(name: "README.txt", path: filmDir.appendingPathComponent("README.txt").path, isDir: false, size: 10, mtime: nil)
        if case .failure(let r) = await tags.payload(readme, for: movies, into: "/queue/Disk3/Movies", on: backend) {
            seen.notMovie = r.message
        }
        if case .success(let plan) = await tags.payload(folderEntry, for: books, into: "/queue/Disk3/In", on: backend) {
            seen.custom = plan
        }
        var open = movies
        open.checkFiles = false
        if case .success(let plan) = await tags.payload(folderEntry, for: open, into: "/queue/Disk3/Movies", on: backend) {
            seen.unchecked = plan
        }
        if case .success(let plan) = await tags.payload(folderEntry, for: tv, into: "/queue/Disk2/TV-Shows",
                                                        volume: "/queue/Disk2", on: backend, dry: true) {
            seen.tv = plan
        }
        seen.done = true
    }
    let deadline = Date().addingTimeInterval(10)
    while !seen.done && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    check("a folder given Movies hands over only the movie and its subtitles, into the Movies folder",
          // Names, not paths: the Mac reports the temporary folder as /private/var/..., not /var/....
          seen.got?.map { ($0 as NSString).lastPathComponent } == ["Film (2020).mkv", "Film (2020).srt"]
              && seen.got?.allSatisfy { $0.contains("/Film (2020) [1080p]/") } == true
              && seen.dests == ["/queue/Disk3/Movies"],
          "\(String(describing: seen.got)) \(seen.refused ?? "")")
    check("a readme on its own is refused for Movies", seen.notMovie == "There is no movie file in README.txt",
          seen.notMovie ?? "nil")
    check("a category of your own takes the item as it is",
          seen.custom == FileTags.Plan(moves: [.init(entry: folderEntry, dest: "/queue/Disk3/In")]))
    check("with its check off, Movies takes the whole folder as it is",
          seen.unchecked == FileTags.Plan(moves: [.init(entry: folderEntry, dest: "/queue/Disk3/Movies")]))
    check("TV offers the NAS every file in the folder, only asking, and takes back just the episodes it places",
          seen.tvAsked == ["Film (2020).mkv", "Film (2020).nfo", "Film (2020).srt", "README.txt", "sample.mkv"]
              && seen.tvDry == true && seen.tv?.show == "/queue/Disk2/TV-Shows/Film (2020)"
              && seen.tv?.moves.map(\.entry.name) == ["Film (2020).mkv"]
              && seen.tv?.moves.first?.dest == "/queue/Disk2/TV-Shows/Film (2020)/Season 01",
          "\(String(describing: seen.tvAsked)) \(String(describing: seen.tv))")
    tags.actions = nil
    try? FileManager.default.removeItem(at: dir)

    // Movies through the NAS's place, as its sorter does: the movie and its subtitles go
    // into the film's own Title (Year) folder. The real path, /private/var/..., so the
    // entries match what the Mac lists.
    let mdir = URL(fileURLWithPath: String(cString: realpath(FileManager.default.temporaryDirectory.path, nil)))
        .appendingPathComponent("movies-place-\(getpid())")
    try? FileManager.default.removeItem(at: mdir)
    let release = mdir.appendingPathComponent("Film (2020) [1080p]")
    let own = mdir.appendingPathComponent("Film (2021)")
    let showLike = mdir.appendingPathComponent("Odd (2019)")
    for d in [release, own, showLike] {
        try! FileManager.default.createDirectory(at: d.appendingPathComponent("Sample"), withIntermediateDirectories: true)
    }
    for (d, name, size) in [(release, "Film (2020).mkv", 4096), (release, "Film (2020).srt", 10),
                            (release, "README.txt", 10), (release, "Sample/sample.mkv", 100),
                            (own, "movie.nfo", 10), (own, "Film (2021).mkv", 4096), (own, "Sample/sample.mkv", 100),
                            (showLike, "tvshow.nfo", 10), (showLike, "Odd (2019).mkv", 4096)] {
        FileManager.default.createFile(atPath: d.appendingPathComponent(name).path, contents: Data(count: size))
    }
    let releaseEntry = Entry(name: release.lastPathComponent, path: release.path, isDir: true, size: nil, mtime: nil)
    let ownEntry = Entry(name: own.lastPathComponent, path: own.path, isDir: true, size: nil, mtime: nil)
    let showLikeEntry = Entry(name: showLike.lastPathComponent, path: showLike.path, isDir: true, size: nil, mtime: nil)
    struct Ask: Equatable { let category: String, name: String, files: [String], volume: String?, dry: Bool }
    final class Placed {
        var asks: [Ask] = [], answer = "placed", done = false, refused: String?
        var whole: FileTags.Plan?, placed: FileTags.Plan?, older: FileTags.Plan?, none: FileTags.Plan?, showLike: FileTags.Plan?
    }
    let pl = Placed()
    let filmFolder = "/queue/Disk2/Movies/Film (2020)"
    tags.actions = FileTags.Actions(lookup: { _ in [] }, follow: { _, _ in "" }, unfollow: { _ in },
                                    openShow: { _ in }, refresh: {},
                                    place: { category, name, files, volume, dry in
        pl.asks.append(Ask(category: category, name: name, files: files.map(\.name).sorted(), volume: volume, dry: dry))
        switch pl.answer {
        case "older": throw FileTags.Refusal(message: "\(category) is not placed episode by episode")
        case "full": throw FileTags.Refusal(message: "There is no room on Disk2")
        default: return .init(show: filmFolder, places: files.map { .init(path: $0.path, dest: filmFolder) })
        }
    })
    Task { @MainActor in
        let backend = LocalBackend()
        func ask(_ e: Entry) async -> FileTags.Plan? {
            guard case .success(let plan) = await tags.payload(e, for: movies, into: "/queue/Disk3/Movies",
                                                               volume: "/queue/Disk3", on: backend, dry: true)
            else { return nil }
            return plan
        }
        pl.whole = await ask(ownEntry)
        pl.showLike = await ask(showLikeEntry)
        pl.placed = await ask(releaseEntry)
        pl.answer = "older"
        pl.older = await ask(releaseEntry)
        pl.answer = "full"
        if case .failure(let r) = await tags.payload(releaseEntry, for: movies, into: "/queue/Disk3/Movies",
                                                     on: backend) {
            pl.refused = r.message
        }
        let kept = tags.actions
        tags.actions = nil
        pl.none = await ask(releaseEntry)
        tags.actions = kept
        pl.done = true
    }
    let mdeadline = Date().addingTimeInterval(10)
    while !pl.done && Date() < mdeadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    check("a movie folder with its movie.nfo moves whole",
          pl.whole == FileTags.Plan(moves: [.init(entry: ownEntry, dest: "/queue/Disk3/Movies")])
              && !pl.asks.contains { $0.name == ownEntry.name },
          "\(String(describing: pl.whole))")
    check("a folder with a tvshow.nfo given Movies still gives only the movie",
          pl.showLike?.moves.map(\.entry.name) == ["Odd (2019).mkv"], "\(String(describing: pl.showLike))")
    check("Movies offers the NAS only the movie and its subtitles, on this volume, only asking",
          pl.asks.first(where: { $0.name == releaseEntry.name }) == Ask(category: "Movies", name: releaseEntry.name, files: ["Film (2020).mkv", "Film (2020).srt"],
                               volume: "/queue/Disk3", dry: true),
          "\(pl.asks)")
    check("Movies puts them in the Title (Year) folder the NAS names",
          pl.placed?.show == filmFolder && pl.placed?.moves.map(\.entry.name) == ["Film (2020).mkv", "Film (2020).srt"]
              && pl.placed?.moves.allSatisfy { $0.dest == filmFolder } == true,
          "\(String(describing: pl.placed))")
    let loose: (FileTags.Plan?) -> Bool = { p in
        p?.show == nil && p?.moves.map(\.entry.name) == ["Film (2020).mkv", "Film (2020).srt"]
            && p?.moves.allSatisfy { $0.dest == "/queue/Disk3/Movies" } == true
    }
    check("an older NAS keeps Movies loose in the Movies folder", loose(pl.older), "\(String(describing: pl.older))")
    check("without the NAS service Movies stays loose, as before", loose(pl.none), "\(String(describing: pl.none))")
    check("a NAS refusal for Movies is shown with the item's name",
          pl.refused == "Film (2020) [1080p]: There is no room on Disk2", pl.refused ?? "nil")
    tags.actions = nil
    try? FileManager.default.removeItem(at: mdir)

    // The automated folders (movies-automated, tv-automated) are where the deciding
    // mechanism adds and removes, so a Visionary master never goes in: upscales stay in the
    // manual folders (the owner, 2026-12-21). Masters are known by name, as the NAS knows them.
    check("a Visionary master is known by its name",
          FileTags.isVisionaryMaster("Film (2020) HDR10 DV upscaled.mkv")
              && FileTags.isVisionaryMaster("Film (2020) sdr.upscaled.mkv")
              && FileTags.isVisionaryMaster("Show S01E01 HDR10_DV_Upscaled.mkv")
              && !FileTags.isVisionaryMaster("Film (2020).mkv")
              && !FileTags.isVisionaryMaster("Upscaled Dreams (2020).mkv")
              && !FileTags.isVisionaryMaster("Film (2020) [2160p HDR10 DV].mkv"))
    let keptLibrary = tags.library
    let autoTV = FileTags.Category(name: "tv-automated", kind: "tv", folders: ["/queue/Disk3/tv-automated"],
                                   removeAfter: true, automated: true)
    let autoMovies = FileTags.Category(name: "movies-automated", kind: "movies", folders: ["/queue/Disk3/movies-automated"],
                                       removeAfter: true, automated: true)
    let withAuto = FileTags.Library(categories: [autoTV, tv, movies, autoMovies], shows: [], automatic: "tv-sonarr",
                                    free: ["/queue/Disk3": 900], copies: [:])
    tags.setLibrary(withAuto)
    check("Automatic's own folder is labelled with the manual TV category, whatever the order",
          tags.tag(for: e("/seedbox/downloads/tv-sonarr"), on: .seedbox)?.label == "TV")
    var named = withAuto
    for (i, label) in ["TV - Visiting", "TV - Staying", "Movies - Staying", "Movies - Visiting"].enumerated() {
        named.categories[i].label = label
    }
    tags.setLibrary(named)
    let shownTag = tags.tag(for: e("/queue/Disk3/movies-automated/Film (2020)"), on: .nas)
    check("a tag says what its category is called, and keeps the category's own name",
          shownTag?.label == "Movies - Visiting" && shownTag?.category?.name == "movies-automated")
    check("so do a category's own folder, on both sides",
          tags.tag(for: e("/queue/Disk3/Movies"), on: .nas)?.label == "Movies - Staying"
              && tags.tag(for: e("/seedbox/downloads/tv-automated"), on: .seedbox)?.label == "TV - Visiting"
              && tags.tag(for: e("/seedbox/downloads/tv-automated/Show.S01"), on: .seedbox)?.label == "TV - Visiting")
    tags.setLibrary(withAuto)
    check("an automated folder is known, and what is inside it",
          tags.isAutomated("/queue/Disk3/movies-automated") && tags.isAutomated("/queue/Disk3/movies-automated/Film (2020)")
              && tags.isAutomated("/queue/Disk3/tv-automated/Show") && !tags.isAutomated("/queue/Disk3/Movies")
              && !tags.isAutomated("/queue/Disk3/movies-automated-old") && !tags.isAutomated("/queue/Disk3"))
    let masterFile = e("/queue/Disk2/In/Film (2020) HDR10 DV upscaled.mkv", dir: false)
    check("a master is not offered the automated categories",
          FileTags.offered(withAuto, for: masterFile, current: nil).map(\.name) == ["TV", "Movies"])
    check("anything else is offered them all, except the one it is in",
          FileTags.offered(withAuto, for: e("/queue/Disk2/In/Film (2020).mkv", dir: false), current: movies).map(\.name)
              == ["tv-automated", "TV", "movies-automated"])

    let adir = URL(fileURLWithPath: String(cString: realpath(FileManager.default.temporaryDirectory.path, nil)))
        .appendingPathComponent("automated-\(getpid())")
    try? FileManager.default.removeItem(at: adir)
    let masterDir = adir.appendingPathComponent("Film (2020)")
    let plainDir = adir.appendingPathComponent("Other (2021) [1080p]")
    for d in [masterDir, plainDir] { try! FileManager.default.createDirectory(at: d, withIntermediateDirectories: true) }
    for (d, name) in [(masterDir, "Film (2020) HDR10 DV upscaled.mkv"), (masterDir, "Film (2020).srt"),
                      (plainDir, "Other (2021).mkv")] {
        FileManager.default.createFile(atPath: d.appendingPathComponent(name).path, contents: Data(count: 64))
    }
    func local(_ u: URL, dir: Bool) -> Entry {
        Entry(name: u.lastPathComponent, path: u.path, isDir: dir, size: dir ? nil : 64, mtime: nil)
    }
    let masterDirEntry = local(masterDir, dir: true), plainDirEntry = local(plainDir, dir: true)
    let masterFileEntry = local(masterDir.appendingPathComponent("Film (2020) HDR10 DV upscaled.mkv"), dir: false)
    final class Auto {
        var asks: [String] = [], done = false, nasSaysMaster = false
        var file: String?, folder: String?, manual: FileTags.Plan?, plain: FileTags.Plan?, nas: String?
        var intoAuto: String?, intoAutoDir: String?, intoManual: String??, plainIntoAuto: String??
    }
    let au = Auto()
    tags.actions = FileTags.Actions(lookup: { _ in [] }, follow: { _, _ in "" }, unfollow: { _ in },
                                    openShow: { _ in }, refresh: {},
                                    place: { category, name, files, volume, dry in
        au.asks.append(category + ":" + name)
        if au.nasSaysMaster { throw FileTags.Refusal(message: "\(name) is a Visionary master; masters stay in the manual folders") }
        return .init(show: "/queue/Disk3/x/" + name, places: files.map { .init(path: $0.path, dest: "/queue/Disk3/x/" + name) })
    })
    Task { @MainActor in
        let backend = LocalBackend()
        func refused(_ r: Result<FileTags.Plan, FileTags.Refusal>) -> String? {
            if case .failure(let no) = r { return no.message } else { return nil }
        }
        func plan(_ r: Result<FileTags.Plan, FileTags.Refusal>) -> FileTags.Plan? {
            if case .success(let p) = r { return p } else { return nil }
        }
        au.file = refused(await tags.payload(masterFileEntry, for: autoMovies, into: "/queue/Disk3/movies-automated", on: backend))
        au.folder = refused(await tags.payload(masterDirEntry, for: autoMovies, into: "/queue/Disk3/movies-automated", on: backend))
        au.manual = plan(await tags.payload(masterDirEntry, for: movies, into: "/queue/Disk3/Movies", on: backend))
        au.plain = plan(await tags.payload(plainDirEntry, for: autoMovies, into: "/queue/Disk3/movies-automated", on: backend))
        au.nasSaysMaster = true
        au.nas = refused(await tags.payload(plainDirEntry, for: autoMovies, into: "/queue/Disk3/movies-automated", on: backend))
        au.intoAuto = await tags.refusesMasters([masterFileEntry], into: "/queue/Disk3/movies-automated", on: backend)?.message
        au.intoAutoDir = await tags.refusesMasters([plainDirEntry, masterDirEntry], into: "/queue/Disk3/movies-automated/In",
                                                   on: backend)?.message
        au.intoManual = .some(await tags.refusesMasters([masterDirEntry], into: "/queue/Disk3/Movies", on: backend)?.message)
        au.plainIntoAuto = .some(await tags.refusesMasters([plainDirEntry], into: "/queue/Disk3/movies-automated", on: backend)?.message)
        au.done = true
    }
    let adeadline = Date().addingTimeInterval(10)
    while !au.done && Date() < adeadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    let masterSays = "Film (2020) HDR10 DV upscaled.mkv is a Visionary master; masters stay in the manual folders"
    check("an automated category refuses a master, before asking the NAS",
          au.file == masterSays && au.folder == masterSays && !au.asks.contains { $0.hasPrefix("movies-automated:Film") },
          "\(String(describing: au.file)) / \(String(describing: au.folder)) / \(au.asks)")
    check("the manual Movies category takes a master as before",
          au.manual?.moves.map(\.entry.name) == ["Film (2020) HDR10 DV upscaled.mkv"],
          "\(String(describing: au.manual))")
    check("anything else goes into an automated category through the NAS's place",
          au.plain?.moves.map(\.entry.name) == ["Other (2021).mkv"] && au.asks.contains("movies-automated:Other (2021) [1080p]"),
          "\(String(describing: au.plain)) / \(au.asks)")
    check("the NAS's master refusal is shown as it says it",
          au.nas == "Other (2021) [1080p] is a Visionary master; masters stay in the manual folders", au.nas ?? "nil")
    check("moving or sending a master into an automated folder is refused",
          au.intoAuto == masterSays && au.intoAutoDir == masterSays,
          "\(String(describing: au.intoAuto)) / \(String(describing: au.intoAutoDir))")
    check("a master into a manual folder, or anything else into an automated one, is not",
          au.intoManual == .some(nil) && au.plainIntoAuto == .some(nil),
          "\(String(describing: au.intoManual)) / \(String(describing: au.plainIntoAuto))")
    tags.actions = nil
    tags.setLibrary(keptLibrary)
    try? FileManager.default.removeItem(at: adir)

    // One movies-automated and one tv-automated on each NAS media volume (the owner,
    // 2026-12-21), each listed by the NAS; movies-offloaded and tv-offloaded beside them are
    // plain folders, not in Plex and in no category.
    let autoMoviesEach = FileTags.Category(name: "movies-automated", kind: "movies",
                                           folders: ["/queue/Disk2/movies-automated", "/queue/Disk3/movies-automated"],
                                           removeAfter: true, automated: true)
    let autoTVEach = FileTags.Category(name: "tv-automated", kind: "tv",
                                       folders: ["/queue/Disk2/tv-automated", "/queue/Disk3/tv-automated"],
                                       removeAfter: true, automated: true)
    let keptLibrary2 = tags.library
    tags.setLibrary(.init(categories: [tv, movies, autoTVEach, autoMoviesEach], shows: [], automatic: "tv-sonarr",
                          free: ["/queue/Disk2": 10, "/queue/Disk3": 900], copies: [:]))
    check("every volume's automated folder is automated, and nothing in an offloaded one is",
          tags.isAutomated("/queue/Disk2/movies-automated/Film (2020)") && tags.isAutomated("/queue/Disk3/movies-automated")
              && tags.isAutomated("/queue/Disk2/tv-automated/Show") && tags.isAutomated("/queue/Disk3/tv-automated")
              && !tags.isAutomated("/queue/Disk2/movies-offloaded") && !tags.isAutomated("/queue/Disk2/movies-offloaded/Film (2020)")
              && !tags.isAutomated("/queue/Disk3/tv-offloaded/Show"))
    check("on the NAS an automated category is its folder on the item's own volume",
          FileTags.sameVolume(autoMoviesEach, as: "/queue/Disk2/In/Film (2020)") == "/queue/Disk2/movies-automated"
              && FileTags.sameVolume(autoTVEach, as: "/queue/Disk3/In/Show") == "/queue/Disk3/tv-automated")
    check("from the Mac it is the roomiest volume's", tags.roomiest(autoMoviesEach) == "/queue/Disk3/movies-automated")
    check("what is in any volume's automated folder is tagged with its category",
          tags.tag(for: e("/queue/Disk2/movies-automated/Film (2020)"), on: .nas)?.label == "movies-automated"
              && tags.tag(for: e("/queue/Disk3/tv-automated/Show"), on: .nas)?.label == "tv-automated")
    check("an offloaded folder is not tagged as automated",
          tags.tag(for: e("/queue/Disk2/movies-offloaded/Film (2020)"), on: .nas)?.category?.automated != true
              && tags.tag(for: e("/queue/Disk3/tv-offloaded/Show"), on: .nas)?.category?.automated != true)
    final class Each { var disk2: String?, offloaded: String??, giving: String?, manual: String??, done = false }
    let gdir = URL(fileURLWithPath: String(cString: realpath(FileManager.default.temporaryDirectory.path, nil)))
        .appendingPathComponent("giving-\(getpid())/Film (2020)")
    try? FileManager.default.createDirectory(at: gdir, withIntermediateDirectories: true)
    FileManager.default.createFile(atPath: gdir.appendingPathComponent("Film (2020) SDR upscaled.mkv").path, contents: Data(count: 8))
    let gEntry = Entry(name: "Film (2020)", path: gdir.path, isDir: true, size: nil, mtime: nil)
    let each = Each()
    let mfile = Entry(name: "Film (2020) HDR10 DV upscaled.mkv", path: "/queue/Disk2/In/Film (2020) HDR10 DV upscaled.mkv",
                      isDir: false, size: 64, mtime: nil)
    Task { @MainActor in
        let backend = LocalBackend()
        each.disk2 = await tags.refusesMasters([mfile], into: "/queue/Disk2/movies-automated", on: backend)?.message
        each.offloaded = .some(await tags.refusesMasters([mfile], into: "/queue/Disk2/movies-offloaded", on: backend)?.message)
        // The seedbox's Category menu sets the category in qBittorrent: the same question first.
        each.giving = await FileTags.refusal(giving: autoMoviesEach, to: gEntry, on: backend)?.message
        each.manual = .some(await FileTags.refusal(giving: movies, to: gEntry, on: backend)?.message)
        each.done = true
    }
    let edeadline = Date().addingTimeInterval(10)
    while !each.done && Date() < edeadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    check("a master is refused every volume's automated folder, and not an offloaded one",
          each.disk2 == "Film (2020) HDR10 DV upscaled.mkv is a Visionary master; masters stay in the manual folders"
              && each.offloaded == .some(nil),
          "\(String(describing: each.disk2)) / \(String(describing: each.offloaded))")
    check("giving a folder that holds a master an automated category is refused, a manual one is not",
          each.giving == "Film (2020) SDR upscaled.mkv is a Visionary master; masters stay in the manual folders"
              && each.manual == .some(nil),
          "\(String(describing: each.giving)) / \(String(describing: each.manual))")
    tags.setLibrary(keptLibrary2)
    try? FileManager.default.removeItem(at: gdir.deletingLastPathComponent())

    // What the Move question says of a movie's own folder.
    let rel = Entry(name: "Film (2020) [1080p]", path: "/queue/Disk2/In/Film (2020) [1080p]", isDir: true, size: nil, mtime: nil)
    let mkv = Entry(name: "Film (2020).mkv", path: rel.path + "/Film (2020).mkv", isDir: false, size: 4096, mtime: nil)
    let srt = Entry(name: "Film (2020).srt", path: rel.path + "/Film (2020).srt", isDir: false, size: 10, mtime: nil)
    let into = FileTags.Plan(moves: [.init(entry: mkv, dest: filmFolder), .init(entry: srt, dest: filmFolder)], show: filmFolder)
    @MainActor func said(_ e: Entry, _ p: FileTags.Plan, _ folder: String) -> String {
        RecategoryText.whatMoves(entry: e, plan: p, category: movies) + RecategoryText.after(plan: p, category: movies, folder: folder)
    }
    check("the Move question names the movie's own folder",
          said(rel, into, "/queue/Disk2/Movies")
              == "Only \u{201C}Film (2020).mkv\u{201D}, \u{201C}Film (2020).srt\u{201D} move, into Movies \u{203A} Film (2020). "
              + "The folder and everything else in it stay where they are. Plex finds them there on its next scan.",
          said(rel, into, "/queue/Disk2/Movies"))
    let far = Entry(name: rel.name, path: "/queue/Disk3/In/Film (2020) [1080p]", isDir: true, size: nil, mtime: nil)
    let farMkv = Entry(name: mkv.name, path: far.path + "/Film (2020).mkv", isDir: false, size: 4096, mtime: nil)
    let farPlan = FileTags.Plan(moves: [.init(entry: farMkv, dest: filmFolder)], show: filmFolder)
    check("a movie folder on another volume is said to be copied there",
          said(far, farPlan, "/queue/Disk3/Movies")
              == "Only \u{201C}Film (2020).mkv\u{201D} moves, into Movies \u{203A} Film (2020). Film (2020) is on Disk2, "
              + "so it is copied there and the original stays here. The folder and everything else in it stay where "
              + "they are. Plex finds it there on its next scan.",
          said(far, farPlan, "/queue/Disk3/Movies"))
    let file = Entry(name: mkv.name, path: "/queue/Disk2/In/Film (2020).mkv", isDir: false, size: 4096, mtime: nil)
    check("a movie file on its own goes into its folder",
          said(file, FileTags.Plan(moves: [.init(entry: file, dest: filmFolder)], show: filmFolder), "/queue/Disk2/Movies")
              == "It goes into Movies \u{203A} Film (2020). Plex finds it there on its next scan.")
    let farFile = Entry(name: mkv.name, path: "/queue/Disk3/In/Film (2020).mkv", isDir: false, size: 4096, mtime: nil)
    check("a movie file on its own, its folder on another volume, is said to be copied",
          said(farFile, FileTags.Plan(moves: [.init(entry: farFile, dest: filmFolder)], show: filmFolder), "/queue/Disk3/Movies")
              == "It goes into Movies \u{203A} Film (2020) on Disk2, copied there; the original stays here. "
              + "Plex finds it there on its next scan.")
    check("a loose movie is said as before",
          said(rel, FileTags.Plan(moves: [.init(entry: mkv, dest: "/queue/Disk2/Movies")]), "/queue/Disk2/Movies")
              == "Only \u{201C}Film (2020).mkv\u{201D} moves. The folder and everything else in it stay where they are. "
              + "It moves to Disk2\u{2019}s Movies folder, on the same volume, so nothing is copied. Plex finds it there "
              + "on its next scan.")

    tags.setLibrary(nil)
    check("without the NAS service nothing is tagged or followable",
          tags.tag(for: e("/queue/Disk2/TV-Shows/Gullwing (2022)"), on: .nas) == nil && !tags.canFollow)
}

// Moves across NAS volumes, and favorites that two panes share a filesystem's list of.
MainActor.assumeIsolated {
    let nas = RelayBackend(kind: .nas, api: RelayAPI(base: "http://relay.invalid:8789", token: "t"))
    check("until the NAS can copy across volumes, the move sheet stops at the volume",
          nas.moveParent(of: "/queue/Disk2/Movies") == "/queue/Disk2" && nas.moveParent(of: "/queue/Disk2") == nil)
    RelayBackend.copiesAcrossVolumes = true
    check("once it can, the move sheet climbs to the NAS's list of volumes",
          nas.moveParent(of: "/queue/Disk2/Movies") == "/queue/Disk2"
              && nas.moveParent(of: "/queue/Disk2") == "/queue" && nas.moveParent(of: "/queue") == nil)
    RelayBackend.copiesAcrossVolumes = false
    check("nothing is put in the list of volumes itself, only in a volume",
          !nas.isInsideRoot("/queue") && nas.isInsideRoot("/queue/Disk2"))
    let seedbox = RelayBackend(kind: .seedbox, api: RelayAPI(base: "http://relay.invalid:8789", token: "t"))
    check("the seedbox's move sheet still does not climb", seedbox.moveParent(of: "/seedbox/downloads/TV") == nil)
    check("another NAS volume is a crossing; the same volume, the seedbox or the Mac is not",
          BackendKind.nas.crossesVolumes("/queue/Disk2/Movies/A.mkv", into: "/queue/Disk3/Movies")
              && BackendKind.nas.crossesVolumes("/queue/Disk2/A.mkv", into: "/queue/Disk3")
              && !BackendKind.nas.crossesVolumes("/queue/Disk2/Movies/A.mkv", into: "/queue/Disk2/Old")
              && BackendKind.nas.crossesVolumes("/queue/Disk2/A.mkv", into: "/queue/Disk20/Movies")
              && !BackendKind.seedbox.crossesVolumes("/seedbox/downloads/A", into: "/seedbox/downloads/B")
              && !BackendKind.mac.crossesVolumes("/tmp/fav/A", into: "/Volumes/Other"))
    check("a move to another volume says it is a copy that deletes each original once it checks out",
          ShuttleView.movedMessage(moved: 0, copying: 2, into: "/queue/Disk3/Movies")
              == "Moving 2 items to Disk3: copying now, each original is deleted once the copy checks out"
              && ShuttleView.movedMessage(moved: 1, copying: 1, into: "/queue/Disk3/Movies")
              == "Moved 1 item; moving 1 item to Disk3: copying now, the original is deleted once the copy checks out"
              && ShuttleView.movedMessage(moved: 0, copying: 0, into: "/queue/Disk3") == nil)

    let key = "shuttle.favorites.mac"
    let before = UserDefaults.standard.data(forKey: key)
    UserDefaults.standard.removeObject(forKey: key)
    let a = FavoritesStore(backend: LocalBackend())
    let b = FavoritesStore(backend: LocalBackend())
    a.addPath("/tmp/fav/One")
    b.addPath("/tmp/fav/Two")          // b's copy predates a's add
    let c = FavoritesStore(backend: LocalBackend())
    check("a star saved by one list is never dropped by another list of the same filesystem",
          c.contains("/tmp/fav/One") && c.contains("/tmp/fav/Two"), "\(c.items.map(\.path))")
    a.remove("/tmp/fav/Two")
    check("and a removal starts from what is saved too", !FavoritesStore(backend: LocalBackend()).contains("/tmp/fav/Two")
              && FavoritesStore(backend: LocalBackend()).contains("/tmp/fav/One"))
    if let before { UserDefaults.standard.set(before, forKey: key) } else { UserDefaults.standard.removeObject(forKey: key) }
}

// Moves between NAS volumes, done by Automatic: its replies, their rows in Transfers, and
// the store sending a move there.
MainActor.assumeIsolated {
    let moveJSON = #"{"id": 7, "state": "running", "is_dir": true, "src": "/queue/Disk2/Show (2001)", "dest_dir": "/queue/Disk3/TV", "dest_name": "Show (2001)", "keep": false, "overwrite": false, "bytes_done": 500, "bytes_total": 1000, "percent": 50.0, "speed": 100.0, "eta": 5, "files_done": 1, "files_total": 2, "error": null, "note": "waiting for Plex to finish streaming", "created_at": 1.0, "updated_at": 2.0, "finished_at": null}"#
    let page = try? Wire.decoder.decode(NASMove.Page.self,
                                       from: Data(#"{"enabled": true, "volumes": [], "streaming_mbps": 20, "jobs": [\#(moveJSON)]}"#.utf8))
    check("Automatic's list of moves decodes", page?.enabled == true && page?.jobs.first?.destDir == "/queue/Disk3/TV"
              && page?.jobs.first?.isActive == true)
    if case .queued(let m)? = try? NASMove.reply(Data(#"{"job": \#(moveJSON)}"#.utf8)) {
        check("a queued move is a move", m.id == 7)
    } else { check("a queued move is a move", false) }
    let clashJSON = #"{"conflict": {"dest_name": "A.mkv", "truncated": false, "conflicts": [{"path": "/queue/Disk3/A.mkv", "src_size": 10, "src_mtime": 1.0, "dest_size": 20, "dest_mtime": 2.0}]}}"#
    if case .clash(let r)? = try? NASMove.reply(Data(clashJSON.utf8)) {
        check("a taken name comes back as the relay's own conflict report",
              r.destName == "A.mkv" && r.conflicts.first?.destSize == 20)
    } else { check("a taken name comes back as the relay's own conflict report", false) }

    if let m = page?.jobs.first {
        let row = Job(m)
        check("in Transfers a NAS move is neither a relay job nor a Mac transfer",
              row.isNASMove && !row.isRelay && !row.isLocal && row.nasMoveID == 7)
        check("its row says it is waiting for Plex", row.progressText.hasSuffix("waiting for Plex to finish streaming"))
    }
    let relayJob = try? Wire.decoder.decode(Job.self, from: Data(#"{"id": 1581, "state": "done", "is_dir": false, "src": "/seedbox/downloads/A.mkv", "dest_dir": "/queue/Disk3/Movies", "dest_name": "A.mkv", "bytes_done": 1, "bytes_total": 1, "percent": 100.0, "speed": 0.0, "eta": 0, "files_done": 1, "files_total": 1, "error": null, "dest_preexisted": false}"#.utf8))
    check("a relay job still decodes, and stays a relay job with its log and verify",
          relayJob?.isRelay == true && relayJob?.isNASMove == false && relayJob?.nasNote == nil
              && relayJob?.progressText.hasPrefix("Copied") == true)

    final class Asked { var enqueued: [(String, String, Bool)] = []; var listed = 0; var done = false
                        var moved: RelayStore.AcrossOutcome?; var copied: RelayStore.AcrossOutcome?
                        var clashed: RelayStore.AcrossOutcome?; var failed: RelayStore.AcrossOutcome? }
    let asked = Asked()
    let before = RelayStore.nasMoves
    let store = RelayStore()
    Task { @MainActor in
        RelayStore.nasMoves = nil
        asked.failed = await store.moveAcross(src: "/queue/Disk2/A.mkv", destDir: "/queue/Disk3")
        RelayStore.nasMoves = NASMoveService(
            list: { asked.listed += 1; return page ?? NASMove.Page(enabled: true, jobs: []) },
            enqueue: { src, dest, _, _, keep in
                asked.enqueued.append((src, dest, keep))
                if dest.hasSuffix("/Taken") { return try NASMove.reply(Data(clashJSON.utf8)) }
                return try NASMove.reply(Data(#"{"job": \#(moveJSON)}"#.utf8))
            },
            act: { _, _ in })
        RelayBackend.copiesAcrossVolumes = false
        asked.moved = await store.moveAcross(src: "/queue/Disk2/Show (2001)", destDir: "/queue/Disk3/TV")
        asked.copied = await store.copyAcross(src: "/queue/Disk2/E01.mkv", destDir: "/queue/Disk3/TV")
        asked.clashed = await store.moveAcross(src: "/queue/Disk2/A.mkv", destDir: "/queue/Disk3/Taken")
        asked.done = true
    }
    let deadline = Date().addingTimeInterval(10)
    while !asked.done && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    check("without Automatic a move across volumes says what it needs",
          asked.failed == .failed("Moving between volumes needs Automatic on the NAS (Settings \u{2192} Automatic)"))
    check("a move goes to Automatic, deleting the original; a TV copy keeps it",
          asked.enqueued.map(\.2) == [false, true, false] && asked.moved == .queued && asked.copied == .queued)
    if case .clash(let r)? = asked.clashed {
        check("a taken name there is asked about", r.destName == "A.mkv")
    } else { check("a taken name there is asked about", false) }
    check("once queued, the move shows in Transfers and the Move sheet may climb to the volumes",
          store.moves.map(\.id) == [7] && RelayBackend.copiesAcrossVolumes && asked.listed > 0)
    RelayBackend.copiesAcrossVolumes = false
    RelayStore.nasMoves = before
}

// MARK: - .nfo notes for the NAS service

MainActor.assumeIsolated {
    let p = "/queue/Media/Movies/Film (2020)"
    let h40 = String(repeating: "a", count: 40)
    func same(_ n: NfoNote, _ want: [String: Any]) -> Bool { (n.json as NSDictionary) == (want as NSDictionary) }
    check("a note's JSON is the I3 shape",
          same(.moved(from: p, to: p + " x", isDir: true, replaced: false),
               ["op": "moved", "from": p, "to": p + " x", "is_dir": true])
          && same(.arrived(path: p, isDir: false), ["op": "arrived", "path": p, "is_dir": false, "via": "mac"])
          && same(.removed(path: p), ["op": "removed", "path": p])
          && same(.expect(src: "/seedbox/downloads/Movies/F", destDir: "/queue/Media/Movies", destName: "F", hash: h40),
                  ["op": "expect", "src": "/seedbox/downloads/Movies/F", "dest_dir": "/queue/Media/Movies",
                   "dest_name": "F", "hash": h40]))
    check("moved says replaced only when it replaced something",
          NfoNote.moved(from: p, to: p, isDir: false, replaced: true).json["replaced"] as? Bool == true)
    let odd = "/queue/Disk2/Movies/Cat & Mouse <\"Cut\"> 'A' \u{00C4}\u{65E5} (2020)"
    let sent = try! JSONSerialization.data(withJSONObject: ["notes": [NfoNote.removed(path: odd).json]])
    let back = (try! JSONSerialization.jsonObject(with: sent) as! [String: Any])["notes"] as? [[String: Any]]
    check("names with & < > \" ' and unicode round-trip", back?.first?["path"] as? String == odd, "\(String(describing: back))")
    check("isMagnetNfo is the exact name in any case",
          NfoNotes.isMagnetNfo("Movie.NFO") && NfoNotes.isMagnetNfo("tvshow.nfo")
          && !NfoNotes.isMagnetNfo("Film (2020).nfo") && !NfoNotes.isMagnetNfo("movie.nfo.bak"))
}

MainActor.assumeIsolated {
    final class Calls { var sizes: [Int] = [] }
    struct Said: LocalizedError { let errorDescription: String? }
    final class Done { var yes = false }
    let one = Calls(), many = Calls(), older = Calls(), flaky = Calls(), quiet = Calls(), done = Done()
    let n = NfoNote.removed(path: "/queue/Media/x")
    let q1 = NfoNoteQueue(debounce: 0.05, retryAfter: 0.05) { one.sizes.append($0.count); return $0.count }
    let q2 = NfoNoteQueue(debounce: 0.05, retryAfter: 0.05) { many.sizes.append($0.count); return $0.count }
    let q3 = NfoNoteQueue(debounce: 0.05, retryAfter: 0.05) {
        older.sizes.append($0.count); throw Said(errorDescription: "no such endpoint")
    }
    let q4 = NfoNoteQueue(debounce: 0.05, retryAfter: 0.05) {
        flaky.sizes.append($0.count); throw Said(errorDescription: "The NAS did not answer in time.")
    }
    let q5 = NfoNoteQueue(debounce: 0.05, retryAfter: 0.05) { quiet.sizes.append($0.count); return nil }
    Task { @MainActor in
        for _ in 0..<20 { q1.add([n]) }
        q2.add(Array(repeating: n, count: 1200))
        q3.add([n]); q4.add([n]); q5.add([n])
        // Wait for what each queue should do, not a fixed time, so a slow machine can't
        // cut a retry short; then a moment more, to catch a call that should not come.
        func until(_ ready: () -> Bool) async {
            for _ in 0..<500 where !ready() { try? await Task.sleep(for: .milliseconds(10)) }
        }
        await until { one.sizes.count == 1 && many.sizes.count == 3 && older.sizes.count == 1
                      && flaky.sizes.count == 2 && quiet.sizes.count == 1 }
        q3.add([n]); q4.add([n]); q5.add([n])
        await until { flaky.sizes.count == 4 && quiet.sizes.count == 2 }
        try? await Task.sleep(for: .milliseconds(200))
        done.yes = true
    }
    let deadline = Date().addingTimeInterval(10)
    while !done.yes && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    check("twenty adds inside the debounce make one call", one.sizes == [20], "\(one.sizes)")
    check("1,200 notes go as three calls", many.sizes == [500, 500, 200], "\(many.sizes)")
    check("an older NAS turns notes off for the launch", older.sizes == [1] && q3.off, "\(older.sizes)")
    // Each batch: one call and one retry, then dropped; the second batch still goes.
    check("a failure is retried once, then dropped", flaky.sizes == [1, 1, 1, 1] && !q4.off, "\(flaky.sizes)")
    check("no hook drops notes without turning them off", quiet.sizes == [1, 1] && !q5.off, "\(quiet.sizes)")
}

do {
    let dir = "/queue/Media/Movies"
    check("a NAS rename notes the move",
          NfoNotes.forRename(kind: .nas, path: dir + "/Old (2020)", isDir: true, result: .renamed("New (2020)"))
          == [.moved(from: dir + "/Old (2020)", to: dir + "/New (2020)", isDir: true, replaced: false)])
    check("a deferred rename notes nothing",
          NfoNotes.forRename(kind: .nas, path: dir + "/Old (2020)", isDir: true,
                             result: .deferred("Will arrive as New")) == [])
    check("seedbox and Mac renames note nothing",
          NfoNotes.forRename(kind: .seedbox, path: "/seedbox/downloads/a", isDir: false, result: .renamed("b")) == []
          && NfoNotes.forRename(kind: .mac, path: "/tmp/a", isDir: false, result: .renamed("b")) == [])
    check("a refused rename notes nothing",
          NfoNotes.forRename(kind: .nas, path: dir + "/a", isDir: false, result: .refused("no")) == [])
    check("a move notes from and to, with the new name when given",
          NfoNotes.forMove(kind: .nas, path: "/queue/Media/In/Film.mkv", into: dir + "/Film (2020)", newName: nil,
                           overwrite: false, isDir: false, result: .moved(dir + "/Film (2020)"))
          == [.moved(from: "/queue/Media/In/Film.mkv", to: dir + "/Film (2020)/Film.mkv", isDir: false, replaced: false)]
          && NfoNotes.forMove(kind: .nas, path: "/queue/Media/In/Film.mkv", into: dir, newName: "Film (2020).mkv",
                              overwrite: false, isDir: false, result: .moved(dir))
          == [.moved(from: "/queue/Media/In/Film.mkv", to: dir + "/Film (2020).mkv", isDir: false, replaced: false)])
    check("a replacing move says so",
          NfoNotes.forMove(kind: .nas, path: "/queue/Media/In/a.mkv", into: dir, newName: nil, overwrite: true,
                           isDir: false, result: .moved(dir))
          == [.moved(from: "/queue/Media/In/a.mkv", to: dir + "/a.mkv", isDir: false, replaced: true)])
    check("a clash notes nothing",
          NfoNotes.forMove(kind: .nas, path: "/queue/Media/In/a.mkv", into: dir, newName: nil, overwrite: false,
                           isDir: false, result: .clash(name: "a.mkv", existing: dir + "/a.mkv")) == [])
    check("a NAS delete notes the removal",
          NfoNotes.forDelete(kind: .nas, path: dir + "/x", result: .ok("Deleted")) == [.removed(path: dir + "/x")]
          && NfoNotes.forDelete(kind: .nas, path: dir + "/x", result: .refused("no")) == []
          && NfoNotes.forDelete(kind: .seedbox, path: "/seedbox/downloads/x", result: .ok("Deleted")) == [])
    var spec = BulkRenameSpec()
    spec.find = "Old"
    spec.replace = "New"
    let plan = BulkRenamePlan.make(items: [Entry(name: "Old A", path: dir + "/Old A", isDir: true, size: nil, mtime: nil),
                                           Entry(name: "Old b.mkv", path: dir + "/Old b.mkv", isDir: false, size: 1, mtime: nil)],
                                   spec: spec, existingNames: [])
    check("bulk rename steps carry isDir", plan.steps.map(\.isDir) == [true, false], "\(plan.steps)")
}

do {
    let film = "/queue/Media/Movies/Film (2020)"
    check("a Mac upload to the NAS notes its arrival",
          NfoNotes.forUpload(dest: film, isDir: true) == [.arrived(path: film, isDir: true)])
    check("an upload to the seedbox notes nothing",
          NfoNotes.forUpload(dest: "/seedbox/downloads/Movies/F", isDir: false) == [])
    check("an existing movie.nfo is not uploaded over",
          NfoNotes.uploadSkips(name: "movie.nfo", dest: film + "/movie.nfo", remoteExists: true)
          && NfoNotes.uploadSkips(name: "TVSHOW.NFO", dest: "/queue/Media/TV/Show/tvshow.nfo", remoteExists: nil))
    check("a new movie.nfo, a scene .nfo and the seedbox are uploaded as usual",
          !NfoNotes.uploadSkips(name: "movie.nfo", dest: film + "/movie.nfo", remoteExists: false)
          && !NfoNotes.uploadSkips(name: "Film (2020).nfo", dest: film + "/Film (2020).nfo", remoteExists: true)
          && !NfoNotes.uploadSkips(name: "movie.nfo", dest: "/seedbox/downloads/Movies/movie.nfo", remoteExists: true))
}

do {
    let h = String(repeating: "ab", count: 20)
    check("a seedbox copy to the NAS names its torrent",
          NfoNotes.forExpect(src: "/seedbox/downloads/Movies/F.2020", destDir: "/queue/Media/Movies", destName: nil, hash: h)
          == [.expect(src: "/seedbox/downloads/Movies/F.2020", destDir: "/queue/Media/Movies", destName: "F.2020", hash: h)])
    check("the hash is sent lowercase",
          NfoNotes.forExpect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: "b", hash: h.uppercased())
          == [.expect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: "b", hash: h)])
    check("no torrent, a bad hash, or not seedbox-to-NAS: nothing",
          NfoNotes.forExpect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: nil, hash: nil) == []
          && NfoNotes.forExpect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: nil, hash: "abc") == []
          && NfoNotes.forExpect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: nil,
                                hash: String(repeating: "g", count: 40)) == []
          && NfoNotes.forExpect(src: "/queue/Media/a", destDir: "/queue/Disk2/x", destName: nil, hash: h) == []
          && NfoNotes.forExpect(src: "/seedbox/downloads/a", destDir: "/seedbox/downloads/b", destName: nil, hash: h) == [])
}

// MARK: - The organizer's review sheet (W7), against a stub of the NAS service

MainActor.assumeIsolated {
    func decode<T: Decodable>(_ json: String) -> T? {
        do { return try Wire.decoder.decode(T.self, from: Data(json.utf8)) } catch { print("        \(error)"); return nil }
    }
    func planJSON(_ id: String, root: String = "/queue/Disk2/Movies") -> String {
        """
        {"id": "\(id)", "root": "\(root)", "built_at": 1800000000.5,
         "visionary": {"on": true, "answered": true, "saved_at": null},
         "counts": {"films_to_move": 2, "files_to_move": 3, "held": 1},
         "left": {"film_folders": 1204, "collection_folders": 12, "listed": []},
         "entries": [
          {"id": "e1", "action": "move", "kind": "loose", "title": "Quiet Bay", "year": 2015, "named_from": "plex",
           "folder": "\(root)/Quiet Bay (2015)", "join": false, "master": true,
           "files": [{"src": "\(root)/Quiet Bay (2015).mkv", "dst": "\(root)/Quiet Bay (2015)/Quiet Bay (2015).mkv",
                      "role": "video", "size": 10, "mtime": 1.5},
                     {"src": "\(root)/Quiet Bay (2015).en.srt",
                      "dst": "\(root)/Quiet Bay (2015)/Quiet Bay (2015).en.srt",
                      "role": "sidecar", "size": 1, "mtime": 1.5}],
           "reason": null, "detail": "", "rating_keys": ["7"]},
          {"id": "e2", "action": "move", "kind": "several", "title": "Sky-Hook", "year": 2011, "named_from": "plex",
           "folder": "\(root)/Box Set/Sky-Hook (2011)", "join": true, "master": false,
           "files": [{"src": "\(root)/Box Set/Sky-Hook (2011).mkv",
                      "dst": "\(root)/Box Set/Sky-Hook (2011)/Sky-Hook (2011).mkv",
                      "role": "video", "size": 10, "mtime": 1.5}],
           "reason": null, "detail": "", "rating_keys": ["8"]},
          {"id": "e3", "action": "hold", "kind": "loose", "title": "VID_0001", "year": null, "named_from": "name",
           "folder": "", "join": false, "master": false,
           "files": [{"src": "\(root)/VID_0001.mkv", "dst": "", "role": "video", "size": 10, "mtime": 1.5}],
           "reason": "unidentified", "detail": "Plex does not know this film", "rating_keys": []}]}
        """
    }
    func run(_ state: String, id: String = "r1", moved: Int = 0, note: String? = nil, halt: String = "null",
             held: String = "[]", undo: String = "null", canUndo: Bool = false, unsettled: Bool = false,
             stopping: Bool = false) -> OrganizeRun {
        decode("""
        {"id": "\(id)", "plan": "p1", "root": "/queue/Disk2/Movies", "auto": false, "state": "\(state)",
         "note": \(note.map { "\"\($0)\"" } ?? "null"), "total": 120, "films_moved": \(moved), "batches": 3,
         "batches_done": 1, "held": \(held), "halt": \(halt), "undo": \(undo), "started_at": 1800000000.0,
         "finished_at": null, "can_undo": \(canUndo), "unsettled": \(unsettled), "stopping": \(stopping)}
        """)!
    }
    let plan: OrganizePlan? = decode(planJSON("p1"))
    check("organize plan decodes",
          plan?.id == "p1" && plan?.root == "/queue/Disk2/Movies" && plan?.counts.filmsToMove == 2
              && plan?.moves.map(\.id) == ["e1", "e2"] && plan?.held.map(\.id) == ["e3"]
              && plan?.entries.first?.files.map(\.role) == ["video", "sidecar"] && plan?.entries[1].join == true
              && plan?.held.first?.year == nil,
          "\(String(describing: plan))")
    guard let plan, let second: OrganizePlan = decode(planJSON("p2", root: "/queue/Disk3/movies-automated")) else { return }
    let overviewJSON = """
    {"auto": false, "run": null, "last": null, "runs": [],
     "libraries": [{"root": "/queue/Disk2/Movies", "state": "offered", "plan": "p1", "moves": 2, "held": 1},
                   {"root": "/queue/Media/Movies", "state": "organized", "plan": null, "moves": 0, "held": 0}]}
    """
    let overview: OrganizeOverview? = decode(overviewJSON)
    check("the overview decodes, with the plans it offers", overview?.offered == ["p1"], "\(String(describing: overview))")

    // The words.
    let halted = run("halted", moved: 50, halt: """
        {"film": "Quiet Bay (2015)", "reason": "lost", "detail": "Plex has no poster for it any more"}
        """)
    check("a run says where it is",
          OrganizeText.state(run("queued")) == "Starting"
              && OrganizeText.state(run("waiting", moved: 50, note: "Waiting while Plex is playing"))
                  == "Waiting while Plex is playing. 50 of 120 films moved."
              && OrganizeText.state(run("moving", moved: 50)) == "Moving films: 50 of 120 moved."
              && OrganizeText.state(run("checking", moved: 50)) == "Checking them in Plex: 50 of 120 moved."
              && OrganizeText.state(run("done", moved: 120)) == "Done. 120 films are in their own folders."
              && OrganizeText.state(run("done", moved: 1)) == "Done. 1 film is in its own folder."
              && OrganizeText.state(halted)
                  == "Stopped after 50 of 120 films. Quiet Bay (2015): Plex has no poster for it any more."
              && OrganizeText.state(run("halted", halt: #"{"film": "", "reason": "stopped", "detail": ""}"#))
                  == "Stopped after 0 of 120 films."
              && OrganizeText.state(run("halted", moved: 50, halt: #"{"film": "", "reason": "plex", "detail": "no answer"}"#,
                                        undo: #"{"put_back": 9, "left": [], "folders_removed": [], "folders_left": []}"#))
                  == "Undo stopped. No answer."
              && OrganizeText.state(run("moving", moved: 50, stopping: true))
                  == "Moving films: 50 of 120 moved. It stops after this batch."
              && OrganizeText.state(run("undoing", moved: 50, stopping: true))
                  == "Putting the films back. It stops after this batch."
              && OrganizeText.state(run("done")) == "Done. Nothing was moved."
              && OrganizeText.state(run("undoing", moved: 50)) == "Putting the films back."
              && OrganizeText.state(run("undone", moved: 50, undo: """
                  {"put_back": 50, "left": [], "folders_removed": [], "folders_left": []}
                  """)) == "Undone. The films are back where they were."
              && OrganizeText.state(run("undone", moved: 50, undo: """
                  {"put_back": 49, "left": [{"path": "/queue/Disk2/Movies/a.mkv", "why": "it is no longer there"}],
                   "folders_removed": [], "folders_left": []}
                  """)) == "Undone, except for what is listed here.",
          OrganizeText.state(halted))
    let tagged = FileTags.shared.library
    FileTags.shared.setLibrary(.init(categories: [
        .init(name: "Movies", kind: "movies", folders: ["/queue/Disk3/Movies", "/queue/Disk2/Movies"], removeAfter: false,
              label: "Movies - Staying"),
        .init(name: "movies-automated", kind: "movies", folders: ["/queue/Disk2/movies-automated"], removeAfter: false,
              automated: true)], shows: [], automatic: "tv-sonarr", free: [:], copies: [:]))
    check("a library is called what its category is, else by its folder",
          OrganizeText.library(plan) == "Movies - Staying on Disk2"
              && OrganizeText.library("/queue/Disk2/movies-automated") == "movies-automated on Disk2"
              && OrganizeText.library("/queue/Disk2/Films/Old") == "Films \u{203A} Old on Disk2"
              && OrganizeText.earlier(run("done", moved: 1)).hasPrefix("Movies - Staying on Disk2, 1 film, "),
          OrganizeText.library(plan) + " / " + OrganizeText.earlier(run("done", moved: 1)))
    FileTags.shared.setLibrary(tagged)
    check("what a run or its Undo left is listed with why",
          OrganizeText.left(run("done", held: """
              [{"entry": "e1", "title": "Quiet Bay (2015)", "reason": "changed", "detail": "it changed since the plan"}]
              """)) == ["Quiet Bay (2015): it changed since the plan"]
              && OrganizeText.left(run("undone", undo: """
                  {"put_back": 1, "left": [{"path": "/queue/Disk2/Movies/a.mkv", "why": "it is no longer there"}],
                   "folders_removed": [], "folders_left": [{"path": "/queue/Disk2/Movies/B (2001)", "why": "something else is in it"}]}
                  """)) == ["a.mkv: it is no longer there", "B (2001): something else is in it"])
    check("a film's row names its new folder, below its library",
          OrganizeText.folder(plan.entries[0], in: plan) == "Quiet Bay (2015)"
              && OrganizeText.folder(plan.entries[1], in: plan) == "Box Set \u{203A} Sky-Hook (2011)"
              && OrganizeText.library(plan) == "Movies on Disk2"
              && OrganizeText.name(plan.entries[2]) == "VID_0001")
    check("a master entry decodes and its row is marked",
          plan.entries[0].master && OrganizeText.mark(plan.entries[0]) == "Visionary master"
              && OrganizeText.mark(plan.entries[1]) == nil)
    check("the button counts the ticked films",
          OrganizeText.confirm(2) == "Organize 2 Films" && OrganizeText.confirm(1) == "Organize 1 Film"
              && OrganizeText.confirm(0) == "Leave Them All")
    let states = ["queued", "waiting", "moving", "checking", "done", "halted", "undoing", "undone"]
    check("a run that goes on can be stopped, once",
          states.filter { run($0).canStop } == ["queued", "waiting", "moving", "checking", "undoing"]
              && !run("moving", stopping: true).canStop)
    check("the NAS says which runs can be undone", run("undone", canUndo: true).canUndo && !run("done", moved: 9).canUndo)
    check("an earlier run is named by its library, its films and its day",
          OrganizeText.earlier(run("done", moved: 50))
              == "Movies on Disk2, 50 films, "
              + Date(timeIntervalSince1970: 1_800_000_000).formatted(date: .abbreviated, time: .shortened))
    check("Undo asks with the number of films, when there is one",
          OrganizeText.askUndo(run("done", moved: 50)) == "Put the 50 films of this run back where they were?"
              && OrganizeText.askUndo(run("done", moved: 1)) == "Put the film of this run back where it was?"
              && OrganizeText.askUndo(run("halted")) == "Put this run\u{2019}s films back where they were?")
    func library(_ held: Int) -> OrganizeOverview.Library {
        .init(root: "/queue/Disk2/Movies", state: "organized", plan: nil, moves: 0, held: held)
    }
    check("with nothing on offer, the sheet does not claim more than the NAS knows",
          OrganizeText.nothing([library(0)]) == "Every film has a folder of its own."
              && OrganizeText.nothing([library(0), library(3)])
                  == "Nothing to organize now. 3 films have no folder of their own and are left where they are."
              && OrganizeText.nothing([library(1)])
                  == "Nothing to organize now. 1 film has no folder of its own and is left where it is."
              && OrganizeText.nothing([]) == "The NAS has not looked at the Movies libraries yet.")

    // The review, step by step.
    final class Stub {
        var overviews: [OrganizeOverview] = [], plans: [String: OrganizePlan] = [:], runs: [OrganizeRun] = []
        var approved: [String] = [], excluded: [[String]] = [], undone: [String] = [], stopped: [String] = []
        var kept: [String] = []
        var answer: Result<String?, Error> = .success("r1"), down = false
    }
    struct Refusal: LocalizedError { let errorDescription: String? }
    func next<T>(_ list: inout [T]) -> T { list.count > 1 ? list.removeFirst() : list[0] }
    @MainActor func use(_ s: Stub) {
        OrganizeReview.service = OrganizeService(
            overview: {
                if s.down { throw Refusal(errorDescription: "Cannot reach the NAS") }
                return next(&s.overviews)
            },
            plan: { id in
                guard let p = s.plans[id] else { throw Refusal(errorDescription: "no such plan") }
                return p
            },
            approve: { id, exclude in
                s.approved.append(id)
                s.excluded.append(exclude)
                try? await Task.sleep(for: .milliseconds(10))
                return try s.answer.get()
            },
            run: { _ in next(&s.runs) },
            undo: { id in s.undone.append(id) },
            stop: { id in
                s.stopped.append(id)
                return next(&s.runs)
            },
            keep: { id in s.kept.append(id) })
    }
    func over(_ plans: [OrganizePlan], run: OrganizeRun? = nil, last: OrganizeRun? = nil,
              runs: [OrganizeRun] = []) -> OrganizeOverview {
        OrganizeOverview(libraries: plans.map { .init(root: $0.root, state: "offered", plan: $0.id, moves: 2, held: 1) },
                         run: run, last: last, runs: runs)
    }
    @MainActor func settle(_ r: OrganizeReview, _ until: () -> Bool) async {
        for _ in 0..<150 where !until() { try? await Task.sleep(for: .milliseconds(20)) }
    }
    var done = false
    Task { @MainActor in
        OrganizeReview.service = nil
        let none = OrganizeReview(every: 0.02)
        await none.open()
        check("no service: open does nothing", !none.showing && none.plans.isEmpty)

        let menu = Stub(), asked = OrganizeReview(every: 0.02)
        let items = [NSMenuItem.separator(), NSMenuItem(title: "Organize", action: nil, keyEquivalent: "")]
        func hidden() -> [Bool] { items.map(\.isHidden) }
        asked.showOnceOffered(items)
        check("the menu has no organizer before the NAS has answered", hidden() == [true, true])
        await asked.look()
        check("nor without Automatic", hidden() == [true, true])
        menu.overviews = [over([])]
        use(menu)
        await asked.look()
        check("it has one once the NAS answers, and the line above it", hidden() == [false, false])
        let left = Task { await asked.look() }
        menu.down = true
        left.cancel()
        await left.value
        check("a question that was called off changes nothing", hidden() == [false, false])
        await asked.look()
        check("it is gone again when the NAS no longer answers", hidden() == [true, true])

        let a = Stub()
        a.overviews = [over([plan, second]), over([second], last: run("done", moved: 1))]
        a.plans = ["p1": plan, "p2": second]
        a.runs = [run("moving", moved: 0), run("checking", moved: 1), run("done", moved: 1)]
        use(a)
        let ra = OrganizeReview(every: 0.02)
        await ra.open()
        check("the sheet shows every offered library, all ticked",
              ra.showing && ra.plans.map(\.id) == ["p1", "p2"] && ra.run == nil && ra.ticked(plan) == 2
                  && ra.isTicked(plan.entries[0], in: plan))
        ra.toggle(plan.entries[2], in: plan)
        check("held entries are listed and never tickable",
              plan.held.map(\.detail) == ["Plex does not know this film"] && !ra.isTicked(plan.entries[2], in: plan)
                  && ra.ticked(plan) == 2)
        ra.toggle(plan.entries[1], in: plan)
        ra.toggle(second.entries[0], in: second)
        ra.toggle(second.entries[0], in: second)
        check("a tick is one library's own", ra.ticked(plan) == 1 && ra.ticked(second) == 2)
        async let one: Void = ra.approve(plan)
        async let two: Void = ra.approve(plan)
        _ = await (one, two)
        check("unticked entries go as exclude, once", a.approved == ["p1"] && a.excluded == [["e2"]],
              "\(a.approved) \(a.excluded)")
        check("the run is followed, and nothing else can be approved meanwhile",
              ra.run?.going == true && ra.plans.isEmpty, "\(String(describing: ra.run))")
        await settle(ra) { ra.run?.state == "done" && !ra.plans.isEmpty }
        check("when it is done, the next library is offered", ra.run?.state == "done" && ra.plans.map(\.id) == ["p2"],
              "\(String(describing: ra.run)) \(ra.plans.map(\.id))")

        let b = Stub()
        b.overviews = [over([plan]), over([second])]
        b.plans = ["p1": plan, "p2": second]
        b.answer = .failure(Refusal(errorDescription: "there is a newer plan for that library"))
        use(b)
        let rb = OrganizeReview(every: 0.02)
        await rb.open()
        await rb.approve(plan)
        check("a refused approval says why and shows what is offered now",
              rb.error == "there is a newer plan for that library" && rb.plans.map(\.id) == ["p2"] && rb.run == nil,
              "\(rb.error ?? "nil") \(rb.plans.map(\.id))")

        let g = Stub()
        let newer: OrganizePlan = decode(planJSON("p9"))!
        g.overviews = [over([plan]), over([newer])]
        g.plans = ["p1": plan, "p9": newer]
        g.answer = .failure(Refusal(errorDescription: "there is a newer plan for that library"))
        use(g)
        let rg = OrganizeReview(every: 0.02)
        await rg.open()
        rg.toggle(plan.entries[1], in: plan)
        await rg.approve(plan)
        g.answer = .success(nil)
        await rg.approve(newer)
        check("a film that was unticked is still unticked in the library's newer plan",
              g.approved == ["p1", "p9"] && g.excluded == [["e2"], ["e2"]], "\(g.excluded)")
        await rg.open()
        check("opened again, all are ticked", rg.ticked(newer) == 2)

        let c = Stub()
        c.overviews = [over([plan]), over([])]
        c.plans = ["p1": plan]
        c.answer = .success(nil)
        use(c)
        let rc = OrganizeReview(every: 0.02)
        await rc.open()
        for e in plan.moves { rc.toggle(e, in: plan) }
        await rc.approve(plan)
        check("leaving them all sends every film as exclude and starts nothing",
              c.excluded == [["e1", "e2"]] && rc.run == nil && rc.plans.isEmpty && rc.error == nil)

        let d = Stub()
        let stopped = run("halted", moved: 50, canUndo: true)
        d.overviews = [over([plan], last: stopped, runs: [stopped]), over([plan], last: run("undone"))]
        d.plans = ["p1": plan]
        d.runs = [run("undoing"), run("undone")]
        use(d)
        let rd = OrganizeReview(every: 0.02)
        await rd.open()
        check("a run that stopped is shown above what is offered",
              rd.run == stopped && rd.plans.map(\.id) == ["p1"] && rd.earlier.isEmpty)
        await rd.undo(stopped)
        check("Undo is asked for once and followed", d.undone == ["r1"] && rd.run?.state == "undoing" && rd.plans.isEmpty)
        await rd.undo(rd.run!)
        await settle(rd) { rd.run?.state == "undone" && !rd.plans.isEmpty }
        check("an Undo is followed to its end", d.undone == ["r1"] && rd.run?.state == "undone",
              "\(String(describing: rd.run))")
        rd.showing = false
        await rd.open()
        check("an old Undo is not shown again", rd.run == nil && rd.plans.map(\.id) == ["p1"])

        let h = Stub()
        let lost = run("halted", id: "r2", moved: 50, canUndo: true, unsettled: true)
        let first = run("done", id: "r1", moved: 9, canUndo: true)
        h.overviews = [over([], last: lost, runs: [lost, first]), over([], last: lost, runs: [first]),
                       over([], run: run("undoing", id: "r1", moved: 9), last: lost)]
        h.runs = [run("undoing", id: "r1", moved: 9)]
        use(h)
        let rh = OrganizeReview(every: 0.02)
        await rh.open()
        check("earlier runs that can be undone are listed under the last one", rh.run == lost && rh.earlier == [first])
        await rh.keep(first)
        await rh.keep(lost)
        check("a loss can be kept, and nothing else", h.kept == ["r2"])
        await rh.undo(first)
        check("an earlier run can be undone, and is the one that is followed then",
              h.undone == ["r1"] && rh.run?.id == "r1" && rh.earlier.isEmpty)
        rh.close()

        let e = Stub()
        e.overviews = [over([], run: run("moving", moved: 3))]
        e.runs = [run("moving", moved: 3)]
        use(e)
        let re = OrganizeReview(every: 0.02)
        await re.open()
        check("a run that is going is shown when the sheet opens", re.run?.filmsMoved == 3 && re.following)
        e.runs = [run("moving", moved: 3, stopping: true)]
        await re.stop()
        await re.stop()
        check("Stop is asked for once, and the sheet says so", e.stopped == ["r1"] && re.run?.stopping == true && re.following)
        re.close()
        check("closing stops asking the NAS", !re.following && !re.showing)

        let f = Stub()
        f.down = true
        use(f)
        let rf = OrganizeReview(every: 0.02)
        await rf.open()
        check("a NAS that is away is said in the sheet", rf.showing && rf.error == "Cannot reach the NAS" && !rf.loading)
        OrganizeReview.service = nil
        done = true
    }
    let deadline = Date().addingTimeInterval(20)
    while !done && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    check("the review's steps all ran", done)
}

// The upload guard's question, "is the NAS's own .nfo there?": only the relay's 404 is
// "no"; an error is "can't tell", which keeps the NAS copy. The NAS's disks care about
// letter case, so a Movie.NFO from the Mac is also checked as movie.nfo.
check("only the relay's 404 means the .nfo is not there",
      RelayAPI.existence(code: 200) == true && RelayAPI.existence(code: 404) == false
          && [400, 401, 500, 0].allSatisfy { RelayAPI.existence(code: $0) == nil })
check("a Magnet .nfo in other letters is also checked by its own name",
      NfoNotes.nfoPaths("/queue/Disk2/Movies/F (2020)/Movie.NFO")
          == ["/queue/Disk2/Movies/F (2020)/Movie.NFO", "/queue/Disk2/Movies/F (2020)/movie.nfo"]
          && NfoNotes.nfoPaths("/queue/Disk2/Movies/F (2020)/movie.nfo") == ["/queue/Disk2/Movies/F (2020)/movie.nfo"])
check("the .nfo is there if either name is, and unsure if either can't tell",
      NfoNotes.anyExists([false, true]) == true && NfoNotes.anyExists([nil, true]) == true
          && NfoNotes.anyExists([false, nil]) == nil && NfoNotes.anyExists([false, false]) == false)

// The seedbox worker's own folder (I4) is hidden from Files, and nothing else is.
do {
    func row(_ p: String, _ dir: Bool = true) -> Entry {
        Entry(name: (p as NSString).lastPathComponent, path: p, isDir: dir, size: nil, mtime: nil)
    }
    let root = "/seedbox/downloads"
    let listed = Listing(path: root, parent: nil, entries: [row(root + "/.magnet-worker"), row(root + "/.other"),
                                                            row(root + "/Movies")],
                         total: 3, limit: 5000, truncated: false)
    if case .listing(let l) = RelayBackend.hidingWorker(.listing(listed)) {
        check("the seedbox worker's folder is hidden from Files", l.entries.map(\.name) == [".other", "Movies"] && l.total == 2,
              "\(l.entries.map(\.name)) \(l.total)")
    } else { check("the seedbox worker's folder is hidden from Files", false) }
    let nas = Listing(path: "/queue/Disk2", parent: "/queue", entries: [row("/queue/Disk2/.magnet-worker")],
                      total: 1, limit: 5000, truncated: false)
    if case .listing(let l) = RelayBackend.hidingWorker(.listing(nas)) {
        check("other dot-files and the NAS stay as they are", l == nas)
    } else { check("other dot-files and the NAS stay as they are", false) }
    let found = SearchResults(query: "job", entries: [row(root + "/.magnet-worker/jobs/job1.json", false),
                                                      row(root + "/.magnet-worker", true), row(root + "/Movies/job.mkv", false)],
                              total: 3, limit: 500, truncated: false, timedOut: false, elapsedMs: 4)
    if case .results(let r) = RelayBackend.hidingWorker(.results(found)) {
        check("search never shows the worker's folder or what is in it", r.entries.map(\.name) == ["job.mkv"] && r.total == 1,
              "\(r.entries.map(\.name))")
    } else { check("search never shows the worker's folder or what is in it", false) }
}

// The review's Important 2: a seedbox copy renamed while it runs lands under the new
// name, so the service must expect that name too, or the .nfo loses its magnet.
do {
    let h = String(repeating: "c", count: 40)
    check("a seedbox copy renamed while it runs expects its new name",
          NfoNotes.forRenameCopy(src: "/seedbox/downloads/Movies/F.2020", destDir: "/queue/Media/Movies",
                                 newName: "F (2020)", hash: h, result: .deferred("Will arrive as F (2020)"))
          == [.expect(src: "/seedbox/downloads/Movies/F.2020", destDir: "/queue/Media/Movies", destName: "F (2020)", hash: h)])
    check("a rename-copy that renamed at once, or failed, expects nothing more",
          NfoNotes.forRenameCopy(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", newName: "b", hash: h,
                                 result: .renamed("b")) == []
          && NfoNotes.forRenameCopy(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", newName: "b", hash: h,
                                    result: .refused("no")) == [])
}

// The review's Important 1: a stat query must carry the whole name, & and + included,
// or the movie.nfo guard asks about a path cut short and uploads over the NAS's copy.
check("a stat asks about the whole path, & + = ; # included",
      RelayAPI.statPath("/queue/Disk2/Movies/Cat & Mouse + Co = 1; #2 (2020)/movie.nfo")
          == "v1/stat?path=/queue/Disk2/Movies/Cat%20%26%20Mouse%20%2B%20Co%20%3D%201%3B%20%232%20%282020%29/movie.nfo",
      RelayAPI.statPath("/queue/Disk2/Movies/Cat & Mouse + Co = 1; #2 (2020)/movie.nfo"))

// MARK: - A category's name on its row

MainActor.assumeIsolated {
    func e(_ path: String) -> Entry {
        Entry(name: (path as NSString).lastPathComponent, path: path, isDir: true, size: 1, mtime: nil)
    }
    let staying = FileTags.Category(name: "TV", kind: "tv", folders: ["/queue/Disk2/TV-Shows"], removeAfter: false,
                                    label: "TV\u{00A0}- Staying")
    let visiting = FileTags.Category(name: "tv-automated", kind: "tv", folders: ["/queue/Disk2/tv-automated"],
                                     removeAfter: false, automated: true, label: "TV\u{00A0}- Visiting")
    let tags = FileTags.shared
    let kept = tags.library
    defer { tags.setLibrary(kept) }
    tags.setLibrary(.init(categories: [staying, visiting], shows: [
        .init(id: 7, title: "Quiet Bay", year: 2015, folder: "/queue/Disk2/tv-automated/Quiet Bay", following: true),
        .init(id: 8, title: "Glass Ferry", year: 2003, folder: "/queue/Disk2/TV-Shows/Glass Ferry", following: true)],
        automatic: "tv-sonarr", free: [:], copies: [:]))
    @MainActor func automatic(_ name: String) -> String? { tags.tag(for: e("/seedbox/downloads/tv-sonarr/" + name), on: .seedbox)?.label }
    check("Automatic's download is called after the folder its show is in",
          automatic("Quiet.Bay.S01E01.1080p") == visiting.shown && automatic("Glass.Ferry.S01E01.1080p") == staying.shown,
          "\(automatic("Quiet.Bay.S01E01.1080p") ?? "none"), \(automatic("Glass.Ferry.S01E01.1080p") ?? "none")")
    check("and says neither where its show is not known, nor does the folder they share",
          automatic("Sky.Hook.S01E01.1080p") == "TV" && tags.tag(for: e("/seedbox/downloads/tv-sonarr"), on: .seedbox)?.label == "TV",
          automatic("Sky.Hook.S01E01.1080p") ?? "none")

    // As a table draws them: its cells start at one line.
    @MainActor func pill(_ name: String) -> CategoryPill {
        CategoryPill(tag: .init(label: name, kind: "movies", category: nil, place: "", inherited: false, automatic: false,
                                show: nil, showName: nil, showFolder: nil, status: nil))
    }
    @MainActor func size(_ view: some View, _ width: CGFloat) -> CGSize {
        NSHostingController(rootView: view.lineLimit(1)).sizeThatFits(in: CGSize(width: width, height: 1000))
    }
    let long = "Movies\u{00A0}- Visiting"
    let line = size(pill(long), 400).height
    let two = size(pill(long), 76).height
    check("a name with room is one line, without room two", line == 16 && two > 20 && two < 34, "\(line) \(two)")
    @MainActor func cell(_ width: CGFloat) -> CGFloat { size(CategoryCell(status: "Copying to the NAS") { pill(long) }, width).height }
    check("a copy's status stands beside the name where both fit", cell(200) == line, "\(cell(200))")
    check("else under it, the name still on one line", cell(120) > line + 8 && cell(120) < two + 8, "\(cell(120))")
    check("and under both its lines in the narrowest column", cell(76) > two + 8, "\(cell(76)) \(two)")
    let word = "Documentaries"
    check("the narrowest column holds the longest word of any category whole",
          CategoryPill.narrowest([long, word]) >= size(pill(word), 400).width && CategoryPill.narrowest([long]) == 76
              && CategoryPill.narrowest(["movies-automated"]) < size(pill("movies-automated"), 400).width,
          "\(CategoryPill.narrowest([long, word])) \(size(pill(word), 400).width) \(CategoryPill.narrowest(["movies-automated"]))")
}

MainActor.assumeIsolated { testFilesWords() }

// MARK: - The relay gone and back

/// A relay on this Mac that can stop answering, and that says "nothing changed" (304) as the real one does.
final class FakeRelay {
    private let listener = try! NWListener(using: .tcp, on: .any)
    private let queue = DispatchQueue(label: "fake-relay")
    var away = false
    private(set) var answers: [String] = []
    var port: UInt16 { listener.port?.rawValue ?? 0 }

    init() {
        listener.newConnectionHandler = { [weak self] c in c.start(queue: self!.queue); self?.read(c, Data()) }
        listener.start(queue: queue)
        let deadline = Date().addingTimeInterval(5)
        while port == 0 && Date() < deadline { usleep(5000) }
    }

    private func read(_ c: NWConnection, _ soFar: Data) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, _ in
            guard let self else { return }
            let got = soFar + (data ?? Data())
            guard let ask = String(data: got, encoding: .utf8), ask.contains("\r\n\r\n") else {
                return done ? c.cancel() : self.read(c, got)
            }
            if self.away { self.answers.append("away"); return c.cancel() }
            let path = ask.split(separator: " ").dropFirst().first.map(String.init) ?? ""
            let known = ask.lowercased().contains("if-none-match: \"same\"")
            var code = "200 OK", body = ""
            switch path {
            case "/healthz": body = #"{"ok": true, "api": 1, "jobs_active": 0}"#
            case "/v1/jobs" where known: code = "304 Not Modified"
            case "/v1/jobs": body = #"{"active": [], "recent": [], "rev": "same"}"#
            case "/v1/targets":
                body = #"{"targets": [{"name": "Media", "path": "/queue/Media", "free_bytes": 5, "is_test_target": false, "exists": true}]}"#
            default: code = "404 Not Found"; body = "{}"
            }
            self.answers.append("\(path) \(code.prefix(3))")
            let head = "HTTP/1.1 \(code)\r\nETag: \"same\"\r\nContent-Type: application/json\r\n"
                + "Content-Length: \(body.utf8.count)\r\nConnection: close\r\n\r\n"
            c.send(content: Data((head + body).utf8), completion: .contentProcessed { _ in c.cancel() })
        }
    }
}

MainActor.assumeIsolated {
    func wait(_ work: @escaping @MainActor () async -> Void) {
        var done = false
        Task { @MainActor in await work(); done = true }
        let deadline = Date().addingTimeInterval(20)
        while !done && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    }
    let relay = FakeRelay()
    let store = RelayStore(api: RelayAPI(base: "http://127.0.0.1:\(relay.port)", token: "t"))
    // With an address of its own the store would publish it for the other tools on this Mac.
    precondition(store.baseURL.isEmpty, "this test must not touch the real relay address")
    @MainActor func live() -> Bool { if case .live = store.status { return true } else { return false } }
    @MainActor func offline() -> Bool { if case .offline = store.status { return true } else { return false } }

    wait { await store.refreshStatus(); await store.poll() }
    check("the relay answers", live(), "\(store.status)")
    relay.away = true
    wait { await store.poll() }
    check("the relay gone shows as offline", offline(), "\(store.status)")
    wait { await store.poll() }
    check("and stays so while it is away", offline() && store.targets.isEmpty)
    relay.away = false
    wait { await store.poll() }
    check("the next poll finds the relay back, even when it has nothing new to say",
          live() && relay.answers.contains("/v1/jobs 304"), "\(store.status) \(relay.answers.suffix(4))")
    check("and reads what Try Again reads", store.targets.map(\.name) == ["Media"], "\(store.targets)")
    let asked = relay.answers.count
    wait { await store.poll() }
    check("once it is back a poll is one question again", relay.answers.count == asked + 1,
          "\(relay.answers.suffix(relay.answers.count - asked))")
}

print(failures == 0 ? "\nfiles: all passed" : "\nfiles: \(failures) FAILED")
exit(failures == 0 ? 0 : 1)
