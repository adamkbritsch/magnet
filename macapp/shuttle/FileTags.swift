import Foundation
import SwiftUI

/// The Category column: what each row in Files is -- TV, Movies or a category of your
/// own -- and what can be done about it from there.
///
/// Where a row's category comes from depends on the side it is on:
/// - Seedbox: its torrent's qBittorrent category, which is what the NAS sorts by. A
///   torrent with none shows what its name suggests, outlined, until it is given one.
/// - NAS: where it is. A category folder's own children are tagged outright; anything
///   deeper inherits the tag, dimmed. Nothing outside a category folder is tagged.
/// - This Mac: what its name suggests (the NAS sorter's own rules), outlined.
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
        var id: String { name }
    }

    struct Show: Equatable {
        let id: Int
        let title: String
        let year: Int?
        /// Its folder, as Files sees it, when the NAS can see it.
        let folder: String?
        let following: Bool
    }

    /// Where a seedbox torrent's copy to the NAS stands.
    struct Copy: Equatable {
        let status: String
        let why: String?
    }

    struct Library: Equatable {
        var categories: [Category]
        var shows: [Show]
        /// Automatic's own qBittorrent category ("tv-sonarr").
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

    enum Origin: Equatable {
        /// The torrent's own category on the seedbox.
        case torrent(String)
        /// Where it is on the NAS: inside this category folder.
        case place(String)
        /// Only what the name suggests.
        case name
    }

    struct Tag: Equatable {
        let label: String
        /// "tv", "movies" or "custom".
        let kind: String
        /// The category it is in, when it is one of the NAS's.
        let category: Category?
        let origin: Origin
        /// Inside something tagged, rather than tagged itself: drawn dimmed.
        let inherited: Bool
        /// Not set anywhere, only suggested by the name: drawn outlined.
        let guessed: Bool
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
    }

    @Published private(set) var library: Library?
    /// qBittorrent's category for each torrent, by hash. Set by the app's watcher.
    @Published private(set) var seedboxCategories: [String: String] = [:]
    @Published private(set) var automaticRows: [String: AutoRow] = [:]
    @Published var picking: Picking?
    @Published private(set) var busy: Set<String> = []
    var actions: Actions?
    /// Files' toast. Set by Files.
    var say: ((String, Bool) -> Void)?

    func setLibrary(_ library: Library?) { if self.library != library { self.library = library } }
    func setSeedboxCategories(_ map: [String: String]) { if seedboxCategories != map { seedboxCategories = map } }
    func setAutomaticRows(_ rows: [String: AutoRow]) { if automaticRows != rows { automaticRows = rows } }

    /// Whether Follow and the show page can be offered: the NAS service is there.
    var canFollow: Bool { actions != nil && library != nil }

    // MARK: - What a row is

    func tag(for entry: Entry, on kind: BackendKind) -> Tag? {
        guard entry.name != "..", let lib = library else { return nil }
        switch kind {
        case .seedbox: return seedboxTag(entry, lib)
        case .nas: return placeTag(entry, lib)
        case .mac: return guess(entry.name, lib, inherited: false)
        }
    }

    private func seedboxTag(_ e: Entry, _ lib: Library) -> Tag? {
        guard let t = SeedboxLink.shared.torrent(owning: e.path) else {
            return guess(e.name, lib, inherited: false)
        }
        let inherited = SeedboxLink.finishedName(e.path) != t.path
        let cat = seedboxCategories[t.hash] ?? ""
        if cat == lib.automatic {
            let row = automaticRows[t.hash]
            let show = row?.showID.flatMap { id in lib.shows.first { $0.id == id } }
                ?? Self.show(named: t.name, in: lib)
            return Tag(label: lib.categories.first { $0.kind == "tv" }?.name ?? "TV", kind: "tv", category: nil,
                       origin: .torrent(cat), inherited: inherited, guessed: false, automatic: true,
                       show: show, showName: Self.showTitle(t.name), showFolder: nil,
                       status: inherited ? nil : row?.status, torrent: t.hash)
        }
        let status = inherited ? nil : lib.copies[t.hash].map(Self.describe)
        if let c = lib.categories.first(where: { $0.name == cat }) {
            let tv = c.kind == "tv"
            return Tag(label: c.name, kind: c.kind, category: c, origin: .torrent(cat), inherited: inherited,
                       guessed: false, automatic: false, show: tv ? Self.show(named: t.name, in: lib) : nil,
                       showName: tv ? Self.showTitle(t.name) : nil, showFolder: nil, status: status,
                       torrent: t.hash)
        }
        if !cat.isEmpty {
            // A qBittorrent category the NAS does not sort: shown as it is.
            return Tag(label: cat, kind: "custom", category: nil, origin: .torrent(cat), inherited: inherited,
                       guessed: false, automatic: false, show: nil, showName: nil, showFolder: nil, status: nil,
                       torrent: t.hash)
        }
        var tag = guess(t.name, lib, inherited: inherited)
        tag?.torrent = t.hash
        return tag
    }

    private func placeTag(_ e: Entry, _ lib: Library) -> Tag? {
        for c in lib.categories {
            for f in c.folders where e.path.hasPrefix(f + "/") {
                let rest = e.path.dropFirst(f.count + 1).split(separator: "/").map(String.init)
                guard let top = rest.first else { continue }
                let tv = c.kind == "tv"
                let folder = f + "/" + top
                let show = tv ? lib.shows.first { $0.folder == folder } : nil
                return Tag(label: c.name, kind: c.kind, category: c, origin: .place(f), inherited: rest.count > 1,
                           guessed: false, automatic: false, show: show, showName: tv ? top : nil,
                           showFolder: tv ? folder : nil, status: nil)
            }
        }
        return nil
    }

    private func guess(_ name: String, _ lib: Library, inherited: Bool) -> Tag? {
        guard let kind = Self.classify(name),
              let c = lib.categories.first(where: { $0.kind == kind }) else { return nil }
        let tv = kind == "tv"
        return Tag(label: c.name, kind: kind, category: c, origin: .name, inherited: inherited, guessed: true,
                   automatic: false, show: tv ? Self.show(named: name, in: lib) : nil,
                   showName: tv ? Self.showTitle(name) : nil, showFolder: nil, status: nil)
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

    // MARK: - What a name says (the NAS sorter's rules, sorter.py)

    private static func rx(_ p: String) -> NSRegularExpression {
        // swiftlint:disable:next force_try
        try! NSRegularExpression(pattern: p, options: [.caseInsensitive])
    }
    private static let episode = rx(#"(?:^|[^a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,3})(?:[^0-9]|$)|(?:^|[^0-9])(\d{1,2})x(\d{2,3})(?:[^0-9]|$)"#)
    private static let season = rx(#"(?:^|[^a-z0-9])(?:s(\d{1,2})(?![ ._-]?e\d)(?:[^a-z0-9]|$)|season[ ._-]?(\d{1,2})(?!\d))"#)
    private static let complete = rx(#"complete[ ._-]series"#)
    private static let year = rx(#"(?:^|[^0-9])((?:19|20)\d{2})(?:[^0-9]|$)"#)
    private static let quality = rx(#"\b(?:480p|576p|720p|1080p|2160p|4k|uhd|blu-?ray|bdrip|brrip|web-?dl|webrip|web|hdrip|dvdrip|remux|hdr|x264|x265|h\.?264|h\.?265|hevc)\b"#)

    private static func first(_ r: NSRegularExpression, _ s: String) -> NSTextCheckingResult? {
        r.firstMatch(in: s, range: NSRange(s.startIndex..., in: s))
    }

    /// "tv", "movies" or nil, from a name.
    static func classify(_ name: String) -> String? {
        if first(episode, name) != nil || first(season, name) != nil || first(complete, name) != nil { return "tv" }
        if first(year, name) != nil && first(quality, name) != nil { return "movies" }
        return nil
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

    /// "/queue/Disk2/Movies" -> "Disk2".
    static func volumeName(_ path: String) -> String {
        path.split(separator: "/").dropFirst().first.map(String.init) ?? path
    }
}

// MARK: - The cell

/// The Category column's pill: tinted by kind, dimmed when inherited, outlined when
/// only the name suggests it, with a bell on a followed show. Click or right-click it
/// for what can be done.
struct CategoryPill: View {
    let tag: FileTags.Tag

    private var tint: Color {
        switch tag.kind {
        case "tv": return Color(hue: 0.58, saturation: 0.62, brightness: 0.78)
        case "movies": return Color(hue: 0.07, saturation: 0.70, brightness: 0.86)
        default: return Color(hue: 0.78, saturation: 0.35, brightness: 0.70)
        }
    }

    var body: some View {
        HStack(spacing: 3) {
            if tag.show?.following == true {
                Image(systemName: "bell.fill").font(.system(size: 7.5, weight: .semibold))
            }
            Text(tag.label).font(.system(size: 10.5, weight: .semibold)).lineLimit(1)
        }
        .foregroundStyle(tint)
        .padding(.horizontal, 6)
        .frame(height: 16)
        .background {
            if tag.guessed {
                RoundedRectangle(cornerRadius: 4, style: .continuous)
                    .strokeBorder(tint.opacity(0.7), style: StrokeStyle(lineWidth: 1, dash: [2.5, 2]))
            } else {
                RoundedRectangle(cornerRadius: 4, style: .continuous).fill(tint.opacity(0.16))
            }
        }
        .opacity(tag.inherited ? 0.45 : 1)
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
