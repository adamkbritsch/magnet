import AppKit
import SwiftUI

// Every question Files asks, as it stands while it is answered.

@MainActor func drawQuestions() {
    let film = Entry(name: "Example.Movie.2018.2160p.WEB-DL.DV.H265.mkv", path: "/queue/Media/Movies/Example.Movie.2018.2160p.WEB-DL.DV.H265.mkv", isDir: false, size: 18_400_000_000, mtime: 1_760_000_000)
    let new = Entry(name: "Example.Movie.2018.2160p.BluRay.HEVC.mkv", path: "/seedbox/downloads/Movies/Example.Movie.2018.2160p.BluRay.HEVC.mkv", isDir: false, size: 61_300_000_000, mtime: 1_766_000_000)
    func dir(_ name: String, _ parent: String = "/queue/Media/Movies") -> Entry { Entry(name: name, path: parent + "/" + name, isDir: true, size: nil, mtime: nil) }
    let show = dir("Sample Show", "/queue/Media/TV-Shows"), seasons = (1...12).map { dir("Example Movie \($0) (20\($0 + 10))") }
    func stat(_ files: Int, _ bytes: Int64, dir: Bool = true) -> StatResult { .init(path: "/x", isDir: dir, files: files, bytes: bytes) }
    RelayBackend.copiesAcrossVolumes = true
    defer { RelayBackend.copiesAcrossVolumes = false }
    let nas = RelayBackend(kind: .nas, api: RelayAPI(base: "http://relay.invalid:8789", token: "t"))
    let clash = Conflict(path: film.name, srcSize: 61_300_000_000, srcMtime: 1_766_000_000, destSize: 18_400_000_000, destMtime: 1_760_000_000)
    let job = try! Wire.decoder.decode(Job.self, from: JSONSerialization.data(withJSONObject: FakeRelay.job(41, "done", "Example.Movie.2018.2160p.WEB-DL.DV.H265.mkv")))
    func side(_ path: String, _ files: Int?, _ bytes: Int64?) -> VerifyResult.Side { .init(path: path, files: files, bytes: bytes, exists: true) }
    func verified(_ files: Int) -> VerifyResult {
        .init(id: 41, state: "done", src: side("/seedbox/downloads/TV/Sample", 12, 22_400_000_000), dest: side("/queue/Media/TV-Shows/Sample", files, files == 12 ? 22_400_000_000 : 20_500_000_000),
              filesMatch: files == 12, bytesMatch: files == 12)
    }
    var replaced = BulkRenameSpec(); (replaced.find, replaced.replace) = ("Example", "Sample")
    var numbered = BulkRenameSpec(); (numbered.op, numbered.pattern) = (.number, "Sample")
    var ended = BulkRenameSpec(); (ended.op, ended.suffix) = (.affix, " (Extended)")
    func rename(_ spec: BulkRenameSpec, taken: Set<String> = [], cut: Bool = false) -> BulkRenameSheet {
        BulkRenameSheet(items: seasons, existingNames: Set(seasons.map(\.name)).union(taken), listingTruncated: cut, spec: spec, onCancel: {}, onApply: { _ in })
    }
    func move(_ path: String, _ folders: [Entry], name: String = "", chosen: String? = nil, item: Entry? = nil) -> MoveToFolderSheet {
        MoveToFolderSheet(items: [item ?? film], backend: nas, path: path, folders: folders, loading: false, origin: item.map { ($0.path as NSString).deletingLastPathComponent } ?? "/queue/Media/Movies", newName: .constant(name), chosen: .constant(chosen),
                          onNavigate: { _ in }, onCancel: {}, onConfirm: {})
    }
    // A film's own folder, whose other home is the NAS's to give.
    let guest = dir("Example Movie (2018)", "/queue/Media/movies-automated")
    let homes = [FileTags.Category(name: "Movies", kind: "movies", folders: ["/queue/Media/Movies"], removeAfter: false),
                 FileTags.Category(name: "movies-automated", kind: "movies", folders: ["/queue/Media/movies-automated"], removeAfter: false, automated: true)]
    FileTags.shared.setLibrary(.init(categories: homes, shows: [], automatic: "", free: [:], copies: [:]))
    FilesHooks.nasTitle = { $0 == guest.path ? .init(id: guest.path, film: true, stays: false, made: false, split: false) : nil }
    FilesHooks.canMoveNasTitle = { _ in "" }
    defer { (FilesHooks.nasTitle, FilesHooks.canMoveNasTitle) = (nil, nil) }
    let long = String(repeating: "Example.Movie.With.A.Very.Long.Name.", count: 6).prefix(196) + ".mkv"
    let questions: [(String, any View)] = [
        ("delete", DeleteSheet(items: [show], stat: stat(47, 22_400_000_000), place: "Media / TV-Shows", onCancel: {}, onConfirm: {})),
        ("delete-counting", DeleteSheet(items: [show], stat: nil, place: "Media / TV-Shows", onCancel: {}, onConfirm: {})),
        ("delete-torrent", DeleteSheet(items: [film, show], stat: stat(48, 40_800_000_000), place: "downloads / Movies", onCancel: {}, onConfirm: {}, note: "2 torrents are removed from qBittorrent too.")),
        ("delete-long", DeleteSheet(items: [Entry(name: String(long), path: "/queue/Media/Movies/" + long, isDir: false, size: 1, mtime: nil)], stat: stat(1, 18_400_000_000, dir: false), place: "Media / Movies", onCancel: {}, onConfirm: {})),
        ("new-folder", NewFolderSheet(place: "Media / Movies", name: .constant("Example Movie (2018)"), onCancel: {}, onConfirm: { _ in })),
        ("rename", RenameSheet(entry: film, name: .constant("Example Movie (2018).mkv"), onCancel: {}, onConfirm: { _ in })),
        ("rename-sent", RenameSheet(entry: new, name: .constant("Example Movie (2018).mkv"), arriving: "Media / Movies", onCancel: {}, onConfirm: { _ in })),
        ("rename-several", rename(replaced)),
        ("rename-several-taken", rename(ended, taken: ["Example Movie 2 (2012) (Extended)"], cut: true)),
        ("rename-several-number", rename(numbered)),
        ("move", move("/queue/Media", ["Archive", "Movies", "TV-Shows"].map { dir($0, "/queue/Media") }, chosen: "/queue/Media/Archive")),
        ("move-home", move("/queue/Media", ["Archive", "Movies", "TV-Shows"].map { dir($0, "/queue/Media") }, chosen: "/queue/Media/Movies", item: guest)),
        ("move-new", move("/queue/Second", seasons, name: "Example Movie (2018)")),
        ("move-already", move("/queue/Media/Movies", seasons)),
        ("move-volumes", move("/queue", ["Media", "Second"].map { dir($0, "/queue") })),
        ("move-taken", MoveClashSheet(name: film.name, place: "Media / Archive", rename: .constant("Example.Movie.2018 (2).mkv"), onCancel: {}, onOverwrite: {}, onRename: {})),
        ("move-taken-first", MoveClashSheet(name: film.name, place: "Media / Archive", rename: .constant(film.name), onCancel: {}, onOverwrite: {}, onRename: {})),
        ("already-there-one", ConflictSheet(report: .init(destName: show.name, conflicts: [Conflict(path: "Season 1/Sample.Show.S01E01.mkv", srcSize: 3_100_000_000, srcMtime: 1_766_000_000, destSize: 2_400_000_000, destMtime: 1_760_000_000)], truncated: false), place: "Media / TV-Shows", onCancel: {}, onConfirm: { _, _, _ in })),
        ("already-there-mac", ConflictSheet(report: .init(destName: show.name, conflicts: [clash], truncated: false, folder: true), place: "this Mac", onCancel: {}, onConfirm: { _, _, _ in })),
        ("already-there", ConflictSheet(report: .init(destName: film.name, conflicts: [clash], truncated: false), place: "Media / Movies", onCancel: {}, onConfirm: { _, _, _ in })),
        ("already-there-many", ConflictSheet(report: .init(destName: show.name, conflicts: Array(repeating: clash, count: 500), truncated: true), place: "Media / TV-Shows", onCancel: {}, onConfirm: { _, _, _ in })),
        ("replace", ReplaceSheet(target: film, source: new, targetStat: stat(1, 18_400_000_000, dir: false), sourceStat: stat(1, 61_300_000_000, dir: false), onCancel: {}, onConfirm: {})),
        ("replace-folder", ReplaceSheet(target: show, source: show, targetStat: stat(47, 22_400_000_000), sourceStat: stat(48, 31_300_000_000), onCancel: {}, onConfirm: {})),
        ("category-stays", CategorySheet(title: "Move \u{201C}Example Movie (2018)\u{201D} into Movies - Staying?",
                                         text: RecategoryText.text(entry: guest, plan: .init(moves: [.init(entry: guest, dest: "/queue/Media/Movies")], show: nil),
                                                                   category: homes[0], folder: "/queue/Media/Movies", keeps: true), onCancel: {}, onConfirm: {})),
        ("category-visits", CategorySheet(title: "Move \u{201C}Example Movie (2018)\u{201D} into Movies - Visiting?",
                                          text: RecategoryText.text(entry: guest, plan: .init(moves: [.init(entry: guest, dest: "/queue/Media/movies-automated")], show: nil),
                                                                    category: homes[1], folder: "/queue/Media/movies-automated", keeps: false), onCancel: {}, onConfirm: {})),
        ("category", CategorySheet(title: "Move \u{201C}Sample Show\u{201D} into TV?", text: "It goes into TV-Shows \u{203A} Sample Show. Plex finds them there on its next scan.", onCancel: {}, onConfirm: {})),
        ("verify", VerifySheet(job: job, result: verified(12), busy: false, close: {})),
        ("verify-differs", VerifySheet(job: job, result: verified(11), busy: false, close: {})),
        ("verify-counting", VerifySheet(job: job, result: nil, busy: true, close: {})),
        ("log", LogSheet(job: job, text: (1...40).map { "2026/01/02 10:00:\(String(format: "%02d", $0)) INFO  : Example.Movie.2018.2160p.WEB-DL.DV.H265.mkv: copied \($0 * 2)%" }.joined(separator: "\n"), close: {})),
        ("which-show", ShowPickerSheet(picking: .init(name: "Sample Show", folder: nil, candidates: [
            .init(tvdbId: 1, title: "Sample Show", year: 2011, network: "A Network", overview: "A family runs a small hotel by the sea, and every guest brings a story that turns out to be about them."),
            .init(tvdbId: 2, title: "Sample Show", year: 2024, network: nil, overview: "")]), chosen: 1, onPick: { _ in }, onCancel: {}))]
    for (name, view) in questions where only.isEmpty || "ask-\(name)".contains(only) {
        for dark in [false, true] {
            let file = "ask-\(name)-\(dark ? "dark" : "light").png"
            try! Question(view, dark: dark).picture().representation(using: .png, properties: [:])!.write(to: folder.appendingPathComponent(file))
            print(file)
        }
    }
}
