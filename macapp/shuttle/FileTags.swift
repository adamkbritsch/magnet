import Foundation
import SwiftUI

/// The Category column: what each row in Files is -- TV, Movies or a category of your
/// own -- and what can be done about it from there.
///
/// A category is a place, and a row's tag is decided by where it is, nothing else:
/// - Seedbox: the category's folder under qBittorrent's downloads folder. qBittorrent's
///   automatic management keeps each category's torrents there (Automatic's own in TV
///   with yours), so the folder and the torrent's category are one and the same.
/// - NAS: the category's folders (Settings > Categories).
/// A category folder's own children are tagged outright; anything deeper inherits the tag,
/// dimmed. Nothing outside a category folder is tagged, and this Mac has none.
///
/// The NAS's side of it (the categories, the shows Sonarr has, where each seedbox copy
/// stands) is fed in by the app; nothing here talks to the network by itself, so the
/// Files tests can drive all of it.
@MainActor
final class FileTags: ObservableObject {
    static let shared = FileTags()

    struct Category: Equatable, Hashable, Identifiable {
        let name: String
        /// "tv", "movies" or "custom".
        let kind: String
        /// NAS folders, as Files sees them ("/queue/<volume>/...").
        let folders: [String]
        let removeAfter: Bool
        /// Programs refused, and only the movie or episode files taken. Off: the whole
        /// download goes as it is, folder and all.
        var checkFiles = true
        /// Superseeds this long once downloaded (nil: it does not).
        var superseedSeconds: Int?
        /// movies-automated or tv-automated: its folders are where the deciding mechanism
        /// adds and removes, so no Visionary master goes there.
        var automated = false
        /// What to call it on screen ("Movies - Visiting"); nil: its name.
        var label: String?
        var shown: String { label ?? name }
        var id: String { name }
    }

    struct Show: Equatable {
        let id: Int
        let title: String
        let year: Int?
        /// Its folder, as Files sees it, when the NAS can see it.
        let folder: String?
        /// Monitored and still airing: what the Following tab lists.
        let following: Bool
        /// Nothing new will air, so there is nothing to follow.
        var ended = false
    }

    /// Where a seedbox torrent's copy to the NAS stands.
    struct Copy: Equatable {
        let status: String
        let why: String?
    }

    struct Library: Equatable {
        var categories: [Category]
        var shows: [Show]
        /// Automatic's qBittorrent category: TV, shared with yours (its own torrents are
        /// the ones on its list).
        var automatic: String
        /// Free bytes per NAS volume ("/queue/<volume>").
        var free: [String: Int64]
        /// The sorter's copies, by torrent hash.
        var copies: [String: Copy]
    }

    /// One of Automatic's own torrents on the seedbox.
    struct AutoRow: Equatable {
        let showID: Int?
        let status: String?
        /// The NAS gave up copying it, or never copies by itself: Bring to NAS helps.
        let canBring: Bool
    }

    /// A show a name might be, for the picker.
    struct Candidate: Equatable, Identifiable {
        let tvdbId: Int
        let title: String
        let year: Int?
        let network: String?
        let overview: String
        var id: Int { tvdbId }
    }

    /// The follow waiting on a choice between several shows.
    struct Picking: Identifiable {
        let id = UUID()
        let name: String
        let folder: String?
        let candidates: [Candidate]
    }


    struct Tag: Equatable {
        let label: String
        /// "tv", "movies" or "custom".
        let kind: String
        /// The category it is in, when it is one of the NAS's.
        let category: Category?
        /// The category folder it is in.
        let place: String
        /// Inside something tagged, rather than tagged itself: drawn dimmed.
        let inherited: Bool
        /// Automatic's own torrent: it is TV, and Automatic decides where it goes.
        let automatic: Bool
        /// The show in Sonarr this is, or is part of.
        let show: Show?
        /// The name to look the show up by, for TV.
        let showName: String?
        /// NAS only: the show's own folder, for Follow.
        let showFolder: String?
        /// Seedbox only: where its copy to the NAS stands.
        let status: String?
        /// Seedbox only: its torrent's hash.
        var torrent: String? = nil
        /// The category's own folder, tagged where it is listed: one level up.
        var folder = false
    }

    struct Actions {
        /// Shows a name might be, best first.
        var lookup: (String) async throws -> [Candidate]
        /// Follow a show (TVDB id), in this NAS folder when one is given; answers its title.
        var follow: (Int, String?) async throws -> String
        var unfollow: (Int) async throws -> Void
        /// Open the show's page beside Files.
        var openShow: (Int) -> Void
        /// Look at the NAS again.
        var refresh: () async -> Void
        /// Copy one of Automatic's episodes to the NAS now (its hash).
        var bringToNAS: (String) async throws -> Void = { _ in }
        /// Where a TV item's episodes go: (category, item name, its files, volume for a
        /// new show, only asking). The NAS picks the episodes and makes the folders.
        var place: (String, String, [Entry], String?, Bool) async throws -> Placement = { _, _, _, _, _ in
            throw Refusal(message: "the NAS service is not connected")
        }
    }

    /// The NAS's answer to `place`: the show's folder and each file's season folder.
    struct Placement: Decodable, Equatable {
        struct Place: Decodable, Equatable { let path: String; let dest: String }
        /// TV: the show's folder. Movies: the film's own Title (Year) folder; nil when the NAS
        /// leaves it loose in the Movies folder (a name with no year).
        let show: String?
        let places: [Place]
    }

    @Published private(set) var library: Library?
    @Published private(set) var automaticRows: [String: AutoRow] = [:]
    @Published var picking: Picking?
    @Published private(set) var busy: Set<String> = []
    var actions: Actions?
    /// Files' toast. Set by Files.
    var say: ((String, Bool) -> Void)?

    func setLibrary(_ library: Library?) { if self.library != library { self.library = library } }
    func setAutomaticRows(_ rows: [String: AutoRow]) { if automaticRows != rows { automaticRows = rows } }

    /// Whether Follow and the show page can be offered: the NAS service is there.
    var canFollow: Bool { actions != nil && library != nil }

    // MARK: - What a row is

    /// Where Files sees qBittorrent's downloads folder.
    static let seedboxRoot = "/seedbox/downloads"

    func tag(for entry: Entry, on kind: BackendKind) -> Tag? {
        guard entry.name != "..", let lib = library else { return nil }
        switch kind {
        case .seedbox: return seedboxTag(entry, lib)
        case .nas: return placeTag(entry, lib)
        case .mac: return nil
        }
    }

    private func seedboxTag(_ e: Entry, _ lib: Library) -> Tag? {
        let root = Self.seedboxRoot
        guard e.path.hasPrefix(root + "/") else { return nil }
        let rest = e.path.dropFirst(root.count + 1).split(separator: "/").map(String.init)
        if rest.count == 1 {
            // A category's own folder is tagged with it; anything loose there is not.
            return e.isDir ? Self.folderTag(rest[0], at: e.path, lib) : nil
        }
        guard rest.count >= 2 else { return nil }
        let place = root + "/" + rest[0]
        let inherited = rest.count > 2
        let t = SeedboxLink.shared.torrent(owning: e.path)
        let name = t?.name ?? rest[1]
        // Automatic's own: a torrent on its list. Its downloads share the TV folder with
        // yours, so the folder alone says so only when Automatic has one of its own.
        let row = t.flatMap { automaticRows[$0.hash] }
        let ownFolder = rest[0] == lib.automatic && !lib.categories.contains { $0.name == lib.automatic }
        if row != nil || ownFolder {
            let show = row?.showID.flatMap { id in lib.shows.first { $0.id == id } } ?? Self.show(named: name, in: lib)
            return Tag(label: Self.home(of: show, lib) ?? Self.tvName(lib), kind: "tv", category: nil,
                       place: place, inherited: inherited, automatic: true, show: show,
                       showName: Self.showTitle(name), showFolder: nil, status: inherited ? nil : row?.status,
                       torrent: t?.hash)
        }
        guard let c = lib.categories.first(where: { $0.name == rest[0] }) else { return nil }
        let tv = c.kind == "tv"
        return Tag(label: c.shown, kind: c.kind, category: c, place: place, inherited: inherited, automatic: false,
                   show: tv ? Self.show(named: name, in: lib) : nil, showName: tv ? Self.showTitle(name) : nil,
                   showFolder: nil, status: inherited ? nil : t.flatMap { lib.copies[$0.hash] }.map(Self.describe),
                   torrent: t?.hash)
    }

    /// A seedbox category folder's own tag: its category, Automatic's TV folder, or
    /// Seeding and Hidden (qBittorrent's, not the NAS's, so they have no category).
    private static func folderTag(_ name: String, at path: String, _ lib: Library) -> Tag? {
        if let c = lib.categories.first(where: { $0.name == name }) {
            return Tag(label: c.shown, kind: c.kind, category: c, place: path, inherited: false, automatic: false,
                       show: nil, showName: nil, showFolder: nil, status: nil, folder: true)
        }
        if name == lib.automatic {
            return Tag(label: Self.tvName(lib), kind: "tv", category: nil,
                       place: path, inherited: false, automatic: true, show: nil, showName: nil, showFolder: nil,
                       status: nil, folder: true)
        }
        if QBApart.categories.contains(name) {
            return Tag(label: name, kind: "apart", category: nil, place: path, inherited: false, automatic: false,
                       show: nil, showName: nil, showFolder: nil, status: nil, folder: true)
        }
        return nil
    }

    private func placeTag(_ e: Entry, _ lib: Library) -> Tag? {
        // A category's own folder, tagged where its volume (or parent) lists it.
        if let c = lib.categories.first(where: { $0.folders.contains(e.path) }) {
            return Tag(label: c.shown, kind: c.kind, category: c, place: e.path, inherited: false, automatic: false,
                       show: nil, showName: nil, showFolder: nil, status: nil, folder: true)
        }
        for c in lib.categories {
            for f in c.folders where e.path.hasPrefix(f + "/") {
                let rest = e.path.dropFirst(f.count + 1).split(separator: "/").map(String.init)
                guard let top = rest.first else { continue }
                let tv = c.kind == "tv"
                let folder = f + "/" + top
                let show = tv ? lib.shows.first { $0.folder == folder } : nil
                return Tag(label: c.shown, kind: c.kind, category: c, place: f, inherited: rest.count > 1,
                           automatic: false, show: show, showName: tv ? top : nil,
                           showFolder: tv ? folder : nil, status: nil)
            }
        }
        return nil
    }

    /// Whether the NAS is copying a seedbox torrent right now: moving it would pull the
    /// files out from under the copy.
    func copying(_ hash: String?) -> Bool {
        guard let hash else { return false }
        return library?.copies[hash]?.status == "copying" || automaticRows[hash]?.status == "Copying to the NAS"
    }

    static func show(named name: String, in lib: Library) -> Show? {
        let want = norm(showTitle(name))
        guard !want.isEmpty else { return nil }
        return lib.shows.first { norm($0.title) == want }
    }

    static func describe(_ c: Copy) -> String {
        let why = c.why.map { ": " + $0 } ?? ""
        switch c.status {
        case "new": return "Waiting to copy"
        case "waiting": return "Waiting" + why
        case "copying": return "Copying to the NAS"
        case "done", "removed": return "On the NAS"
        case "refused": return "Not copied" + why
        case "failed": return "Copy failed" + why
        default: return c.status
        }
    }

    // MARK: - Which show a name is (the NAS sorter's rules, sorter.py)

    private static func rx(_ p: String) -> NSRegularExpression {
        // swiftlint:disable:next force_try
        try! NSRegularExpression(pattern: p, options: [.caseInsensitive])
    }
    private static let episode = rx(#"(?:^|[^a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,3})(?:[^0-9]|$)|(?:^|[^0-9])(\d{1,2})x(\d{2,3})(?:[^0-9]|$)"#)
    private static let season = rx(#"(?:^|[^a-z0-9])(?:s(\d{1,2})(?![ ._-]?e\d)(?:[^a-z0-9]|$)|season[ ._-]?(\d{1,2})(?!\d))"#)

    private static func first(_ r: NSRegularExpression, _ s: String) -> NSTextCheckingResult? {
        r.firstMatch(in: s, range: NSRange(s.startIndex..., in: s))
    }

    /// The part of a release name before its episode or season marker, as words.
    static func showTitle(_ name: String) -> String {
        var cut = name.utf16.count
        for r in [episode, season] {
            if let m = first(r, name) { cut = min(cut, m.range.location) }
        }
        var t = (name as NSString).substring(to: cut)
        t = t.replacingOccurrences(of: #"[._]+"#, with: " ", options: .regularExpression)
        t = t.replacingOccurrences(of: #"\s*[\[(]?(?:19|20)\d{2}[\])]?\s*$"#, with: "", options: .regularExpression)
        t = t.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
        return t.trimmingCharacters(in: CharacterSet(charactersIn: " -"))
    }

    /// The year in a folder name like "Show (2019)", if any.
    static func year(in name: String) -> Int? {
        guard let m = first(rx(#"\(((?:19|20)\d{2})\)"#), name), let r = Range(m.range(at: 1), in: name) else {
            return nil
        }
        return Int(name[r])
    }

    /// For comparing a show's name with a folder's: no year, case, punctuation or "The".
    static func norm(_ title: String) -> String {
        var t = title.lowercased()
        t = t.replacingOccurrences(of: #"\((?:19|20)\d{2}\)"#, with: " ", options: .regularExpression)
        t = t.replacingOccurrences(of: "&", with: " and ").replacingOccurrences(of: "'", with: "")
        t = t.replacingOccurrences(of: #"[^a-z0-9]+"#, with: " ", options: .regularExpression)
        t = t.trimmingCharacters(in: .whitespaces)
        if t.hasPrefix("the ") { t.removeFirst(4) }
        return t.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespaces)
    }

    /// The one candidate a name surely means: same title, and the same year when the
    /// name gives one. Nil when it takes a person to choose.
    static func sure(_ candidates: [Candidate], for name: String) -> Candidate? {
        let want = norm(showTitle(name))
        let y = year(in: name)
        let same = candidates.filter { norm($0.title) == want && (y == nil || $0.year == y) }
        return same.count == 1 ? same[0] : nil
    }

    // MARK: - Doing things

    /// Follow the show a row is: straight away when the lookup is sure, else through the
    /// picker. From a NAS row, Sonarr is given that show's own folder.
    func follow(_ tag: Tag) {
        guard let actions, let name = tag.showName ?? tag.show?.title else { return }
        let key = tag.showFolder ?? name
        guard !busy.contains(key) else { return }
        busy.insert(key)
        Task {
            defer { busy.remove(key) }
            do {
                let term = Self.showTitle(name) + (Self.year(in: name).map { " \($0)" } ?? "")
                let found = try await actions.lookup(term.isEmpty ? name : term)
                if let one = Self.sure(found, for: name) {
                    await follow(one, folder: tag.showFolder)
                } else if found.isEmpty {
                    say?("No show called \u{201C}\(name)\u{201D} was found", true)
                } else {
                    picking = Picking(name: name, folder: tag.showFolder, candidates: Array(found.prefix(8)))
                }
            } catch {
                say?("Could not look up \u{201C}\(name)\u{201D}: \(error.localizedDescription)", true)
            }
        }
    }

    func follow(_ c: Candidate, folder: String?) async {
        guard let actions else { return }
        do {
            let title = try await actions.follow(c.tvdbId, folder)
            say?("Following \(title). New episodes download to the seedbox as they air.", false)
            await actions.refresh()
        } catch {
            say?("Could not follow \(c.title): \(error.localizedDescription)", true)
        }
    }

    /// Whether one of Automatic's episodes can be brought to the NAS by hand.
    func canBring(_ tag: Tag) -> Bool { tag.automatic && tag.torrent.flatMap { automaticRows[$0] }?.canBring == true }

    func bringToNAS(_ tag: Tag) {
        guard let actions, let h = tag.torrent else { return }
        Task {
            do {
                try await actions.bringToNAS(h)
                say?("Copying it to the NAS.", false)
                await actions.refresh()
            } catch {
                say?("Could not bring it to the NAS: \(error.localizedDescription)", true)
            }
        }
    }

    func unfollow(_ show: Show) {
        guard let actions else { return }
        Task {
            do {
                try await actions.unfollow(show.id)
                say?("Stopped following \(show.title). Nothing was deleted.", false)
                await actions.refresh()
            } catch {
                say?("Could not stop following \(show.title): \(error.localizedDescription)", true)
            }
        }
    }

    /// Whether a NAS path is one of the categories' folders, or holds one: such a folder
    /// is never offered a move into another category.
    func holdsCategoryFolder(_ path: String) -> Bool {
        library?.categories.contains { c in c.folders.contains { $0 == path || $0.hasPrefix(path + "/") } } ?? false
    }

    /// The category's folder on the volume with the most free space, as the sorter picks.
    func roomiest(_ c: Category) -> String? {
        let free = library?.free ?? [:]
        return c.folders.max { (free[Self.volume($0)] ?? 0) < (free[Self.volume($1)] ?? 0) }
    }

    /// The category's folder on the same NAS volume as `path`, if it has one there.
    static func sameVolume(_ c: Category, as path: String) -> String? {
        c.folders.first { volume($0) == volume(path) }
    }

    /// "/queue/Disk2/Movies" -> "/queue/Disk2".
    static func volume(_ path: String) -> String {
        "/" + path.split(separator: "/").prefix(2).joined(separator: "/")
    }

    /// "3 days" from 259200.
    static func span(_ secs: Int) -> String {
        for (unit, size) in [("week", 604_800), ("day", 86_400), ("hour", 3_600)] where secs >= size && secs % size == 0 {
            let n = secs / size
            return "\(n) \(unit)\(n == 1 ? "" : "s")"
        }
        return "\(secs / 3_600) hours"
    }

    /// "/queue/Disk2/Movies" -> "Disk2".
    static func volumeName(_ path: String) -> String {
        path.split(separator: "/").dropFirst().first.map(String.init) ?? path
    }

    // MARK: What a Movies category takes

    static let videoExtensions: Set<String> = ["mkv", "mp4", "m4v", "avi", "ts", "m2ts", "mov",
                                               "wmv", "webm", "mpg", "mpeg"]
    static let subtitleExtensions: Set<String> = ["srt", "ass", "ssa", "sub", "idx", "vtt", "sup"]
    private static let sample = rx(#"(?:^|[^a-z])sample(?:[^a-z]|$)"#)

    /// What Movies takes from a download, by the same rule as the NAS sorter: the movie
    /// itself (every video at least 40% the size of the biggest, so a film in two parts
    /// keeps both, and samples and extras stay behind) plus subtitles named after it.
    /// Never the folder, and never readmes, .nfo files, pictures or samples (`payload` moves
    /// a movie folder holding its movie.nfo whole). Empty when there is no movie in it.
    static func movieFiles(_ files: [Entry]) -> [Entry] {
        func ext(_ e: Entry) -> String { (e.name as NSString).pathExtension.lowercased() }
        let videos = files.filter {
            !$0.isDir && videoExtensions.contains(ext($0))
                && first(sample, $0.name.lowercased()) == nil
        }
        guard let biggest = videos.map({ $0.size ?? 0 }).max() else { return [] }
        let keep = videos.filter { Double($0.size ?? 0) >= Double(biggest) * 0.4 }
        let stems = keep.map { ($0.name as NSString).deletingPathExtension }
        let subs = files.filter { f in
            !f.isDir && subtitleExtensions.contains(ext(f)) && stems.contains { f.name.hasPrefix($0) }
        }
        return keep + subs
    }

    /// Every file in `path` and the folders under it, a few levels down; nil when a
    /// folder cannot be listed.
    static func files(under path: String, on backend: FileBackend, depth: Int = 4) async -> [Entry]? {
        guard case .listing(let l) = await backend.browse(path, limit: nil) else { return nil }
        var out: [Entry] = []
        for e in l.entries where e.name != "." && e.name != ".." {
            if !e.isDir {
                out.append(e)
            } else if depth > 0 {
                guard let more = await files(under: e.path, on: backend, depth: depth - 1) else { return nil }
                out += more
            }
        }
        return out
    }

    /// What giving an item a category puts on the NAS, and where each piece goes.
    struct Plan: Equatable {
        struct Move: Equatable { let entry: Entry; let dest: String }
        var moves: [Move]
        /// TV: the show's folder they go into. Movies: the film's own Title (Year) folder,
        /// when the NAS placed it.
        var show: String?
    }

    /// What giving `e` category `c` puts on the NAS. An automated category refuses a
    /// Visionary master, as the NAS does. Movies: only the movie file(s) in it,
    /// into the film's own Title (Year) folder as the NAS sorter makes them (on `volume` for
    /// a new one, when given); loose in `folder` when the NAS does not place movies. A movie
    /// folder that holds its movie.nfo goes whole. TV: only the episode files and their
    /// subtitles, each into its show's season folder, as the NAS works it out (on `volume`
    /// for a new show, when given). `dry` only asks where. Any other category: `e` itself,
    /// into `folder`.
    func payload(_ e: Entry, for c: Category, into folder: String, volume: String? = nil,
                 on backend: FileBackend, dry: Bool = false) async -> Result<Plan, Refusal> {
        // The automated folders never take a Visionary master, whatever the check says.
        if let no = await Self.refusal(giving: c, to: e, on: backend) { return .failure(no) }
        // A category of its own, or one with its check off, takes the item as it is.
        guard c.checkFiles, c.kind == "movies" || c.kind == "tv" else {
            return .success(Plan(moves: [.init(entry: e, dest: folder)]))
        }
        let all: [Entry]
        if e.isDir {
            guard let listed = await Self.files(under: e.path, on: backend) else {
                return .failure(Refusal(message: "Could not look inside \(e.name)"))
            }
            all = listed
        } else {
            all = [e]
        }
        if c.kind == "movies" {
            // Already a movie's folder, its movie.nfo inside: taking only the movie would
            // leave the .nfo behind, and loose in the Movies folder it clashes with the next.
            if e.isDir, all.contains(where: {
                // movie.nfo only: a tvshow.nfo says it is a show's folder, not a movie's.
                !$0.isDir && $0.name.lowercased() == "movie.nfo" && ($0.path as NSString).deletingLastPathComponent == e.path
            }) {
                return .success(Plan(moves: [.init(entry: e, dest: folder)]))
            }
            let picked = Self.movieFiles(all)
            guard !picked.isEmpty else { return .failure(Refusal(message: "There is no movie file in \(e.name)")) }
            let loose = Plan(moves: picked.map { .init(entry: $0, dest: folder) })
            // The NAS names the film's own folder, as its sorter does: the library's own on
            // any volume, else a new one. Without the NAS service, or on one from before
            // this, the movie goes loose into the Movies folder as it always has.
            guard let place = actions?.place else { return .success(loose) }
            do {
                let got = try await place(c.name, e.name, picked, volume, dry)
                let byPath = Dictionary(picked.map { ($0.path, $0) }, uniquingKeysWith: { a, _ in a })
                let moves = got.places.compactMap { p in byPath[p.path].map { Plan.Move(entry: $0, dest: p.dest) } }
                return .success(moves.isEmpty ? loose : Plan(moves: moves, show: got.show))
            } catch let error where error.localizedDescription.hasSuffix(Self.moviesNotPlaced) {
                return .success(loose)
            } catch {
                return .failure(Self.refusal(e, error))
            }
        }
        guard let place = actions?.place else {
            return .failure(Refusal(message: "Placing episodes needs the NAS service (Settings \u{2192} Automatic)"))
        }
        do {
            let got = try await place(c.name, e.name, all, volume, dry)
            let byPath = Dictionary(all.map { ($0.path, $0) }, uniquingKeysWith: { a, _ in a })
            let moves = got.places.compactMap { p in byPath[p.path].map { Plan.Move(entry: $0, dest: p.dest) } }
            return moves.isEmpty ? .failure(Refusal(message: "There is no episode in \(e.name)"))
                : .success(Plan(moves: moves, show: got.show))
        } catch {
            return .failure(Self.refusal(e, error))
        }
    }

    /// A Visionary master, by its name ("... HDR10 DV upscaled", "... SDR upscaled"), as
    /// the NAS service knows one (W1's `release.is_visionary_master`).
    static func isVisionaryMaster(_ name: String) -> Bool {
        name.range(of: #"hdr10[\s._-]+dv[\s._-]+upscaled|sdr[\s._-]+upscaled"#,
                   options: [.regularExpression, .caseInsensitive]) != nil
    }

    /// Whether `path` is, or is inside, an automated category's folder.
    func isAutomated(_ path: String) -> Bool {
        library?.categories.contains { c in
            c.automated && c.folders.contains { path == $0 || path.hasPrefix($0 + "/") }
        } ?? false
    }

    /// What Files' Category menu offers `e`: every category but the one it is in, and for a
    /// Visionary master none of the automated ones (upscales stay in the manual folders).
    static func offered(_ lib: Library, for e: Entry, current: Category?) -> [Category] {
        let master = isVisionaryMaster(e.name)
        return lib.categories.filter { $0 != current && !($0.automated && master) }
    }

    /// How a master is refused an automated folder, here and by the NAS's place.
    static let masterRefused = "is a Visionary master; masters stay in the manual folders"

    /// Why `items` may not go into `dest`, or nil: a Visionary master never goes into an
    /// automated folder. Folders are looked inside, only when `dest` is automated.
    func refusesMasters(_ items: [Entry], into dest: String, on backend: FileBackend) async -> Refusal? {
        guard isAutomated(dest) else { return nil }
        return await Self.master(in: items, on: backend)
    }

    /// The first Visionary master among `items` or inside them, as a refusal; one that
    /// cannot be looked inside is refused too, rather than risk it.
    static func master(in items: [Entry], on backend: FileBackend) async -> Refusal? {
        for e in items {
            if isVisionaryMaster(e.name) { return Refusal(message: "\(e.name) \(masterRefused)") }
            guard e.isDir else { continue }
            guard let inside = await files(under: e.path, on: backend) else {
                return Refusal(message: "Could not look inside \(e.name) for Visionary masters")
            }
            if let m = inside.first(where: { !$0.isDir && isVisionaryMaster($0.name) }) {
                return Refusal(message: "\(m.name) \(masterRefused)")
            }
        }
        return nil
    }

    /// Why `e` may not be given `c`, or nil: an automated category never takes a Visionary
    /// master, wherever the item is (the seedbox's menu asks this before qBittorrent moves it).
    static func refusal(giving c: Category, to e: Entry, on backend: FileBackend) async -> Refusal? {
        c.automated ? await master(in: [e], on: backend) : nil
    }

    /// The NAS's refusal, with the item's name in front unless it already says which.
    private static func refusal(_ e: Entry, _ error: Error) -> Refusal {
        let said = error.localizedDescription
        return Refusal(message: said.hasSuffix(masterRefused) ? said : "\(e.name): \(said)")
    }

    /// What the category is called whose folder this show is in: Automatic's download goes there.
    static func home(of show: Show?, _ lib: Library) -> String? {
        guard let folder = show?.folder else { return nil }
        return lib.categories.first { $0.folders.contains { folder.hasPrefix($0 + "/") } }?.shown
    }

    /// The manual TV category's own name, for Automatic's folder and for a torrent of a show not
    /// known here: whether that one stays or visits is not known either.
    static func tvName(_ lib: Library) -> String {
        lib.categories.first { $0.kind == "tv" && !$0.automated }?.name ?? "TV"
    }

    /// How a NAS service from before movie folders refuses to place a movie.
    static let moviesNotPlaced = "is not placed episode by episode"

    struct Refusal: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }
}

// MARK: - The cell

/// A row's mark: a square in its category's colour, and one thing in words: how its copy to the NAS is going, else the
/// category's name. A bell follows on a show that is followed. Right-click it for what can be done.
struct CategoryMark: View {
    let tag: FileTags.Tag
    /// How far a transfer of this row is, while one runs.
    var percent: Int?
    /// On a chosen row the ground is blue itself.
    @Environment(\.backgroundProminence) private var ground

    private static let square: CGFloat = 8, gap: CGFloat = 6, bell: CGFloat = 13

    static func text(_ tag: FileTags.Tag, percent: Int?) -> (words: String, needsOwner: Bool) {
        if let percent { return ("Copying \(percent)%", false) }
        guard let status = tag.status else { return (tag.label, false) }
        for (begins, words, needs) in [("Copying", "Copying", false), ("Waiting", "Waiting", false), ("Not copied", "Not copied", true),
                                       ("Copy failed", "Copy failed", true), ("Refused", "Refused", false)] where status.hasPrefix(begins) {
            return (words, needs)
        }
        return (status, false)
    }

    /// What the mark leaves out: the category's name, and why.
    static func whole(_ tag: FileTags.Tag) -> String { [tag.label, tag.status].compactMap { $0 }.joined(separator: ". ") }

    /// The column's least width: every word of these names whole, beside a followed show's bell.
    static func narrowest(_ categories: [FileTags.Category]) -> CGFloat {
        let font = NSFont.systemFont(ofSize: 11.5)
        func widest(_ words: String) -> CGFloat {
            // A name may also go on after a dash of its own ("movies-automated").
            words.replacingOccurrences(of: "-", with: "- ").split(separator: " ")
                .map { (String($0) as NSString).size(withAttributes: [.font: font]).width }.max() ?? 0
        }
        let names = categories.map { widest($0.shown) + ($0.kind == "tv" ? bell : 0) }
        return ceil(square + gap + (names + [widest("Copying copied")]).max()!) + 1
    }

    private var tint: Color {
        switch tag.kind {
        case "tv": return Color(hue: 0.58, saturation: 0.62, brightness: 0.78)
        case "movies": return Color(hue: 0.07, saturation: 0.70, brightness: 0.86)
        case "apart": return Color.secondary          // Seeding and Hidden: qBittorrent's, set aside
        default: return Color(hue: 0.78, saturation: 0.35, brightness: 0.70)
        }
    }

    var body: some View {
        let (words, needs) = Self.text(tag, percent: percent), following = tag.show?.following == true
        HStack(alignment: .firstTextBaseline, spacing: Self.gap) {
            Rectangle().fill(tint).frame(width: Self.square, height: Self.square)
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                // A name the column is too narrow for goes on in a second line (a table gives its cells one line
                // unless they say otherwise).
                Text(words).font(.system(size: 11.5)).monospacedDigit().lineLimit(2).fixedSize(horizontal: false, vertical: true)
                    .foregroundStyle(ground == .increased ? Color.primary : needs ? Theme.orange : Ink.dim)
                if following { Image(systemName: "bell.fill").font(.system(size: 8)).foregroundStyle(Ink.dim) }
            }
        }
        .opacity(tag.inherited ? 0.55 : 1)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(words == tag.label ? words : "\(words), \(tag.label)")
        .accessibilityValue(following ? "Following" : "")
    }
}

/// The picker for a name that could be several shows.
struct ShowPickerSheet: View {
    let picking: FileTags.Picking
    let onPick: (FileTags.Candidate) -> Void
    let onCancel: () -> Void
    @State private var chosen: Int?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Which show is \u{201C}\(picking.name)\u{201D}?").font(.system(size: 13, weight: .semibold))
            Text(picking.folder == nil
                 ? "New episodes of the one you choose download to the seedbox as they air."
                 : "New episodes of the one you choose go into this folder as they air.")
                .font(.system(size: 11)).foregroundStyle(.secondary)
            List(picking.candidates, selection: $chosen) { c in
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.year.map { "\(c.title) (\($0))" } ?? c.title).font(.system(size: 12.5, weight: .medium))
                    let sub = [c.network, c.overview.isEmpty ? nil : c.overview].compactMap { $0 }
                    if !sub.isEmpty {
                        Text(sub.joined(separator: " \u{00B7} ")).font(.system(size: 11)).foregroundStyle(.secondary)
                            .lineLimit(2)
                    }
                }
                .padding(.vertical, 2)
                .tag(c.tvdbId)
            }
            .frame(minHeight: 220)
            HStack {
                Spacer()
                Button("Cancel", action: onCancel).keyboardShortcut(.cancelAction)
                Button("Follow") {
                    if let c = picking.candidates.first(where: { $0.tvdbId == chosen }) { onPick(c) }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(chosen == nil)
            }
        }
        .padding(16)
        .frame(width: 460, height: 400)
    }
}
