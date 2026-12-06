import Foundation

/// What Files hears from qBittorrent, and what it asks of it, without depending on the
/// rest of Magnet. The app feeds it from qBittorrent's own change feed (QBWatcher) and
/// supplies the actions; Files reacts to `batch` and calls `actions`.
@MainActor
final class SeedboxLink: ObservableObject {
    static let shared = SeedboxLink()

    /// A change on the seedbox, at a Files path ("/seedbox/downloads/...").
    enum Change: Equatable {
        /// A torrent was added: its folder or file is new.
        case appeared(String)
        /// It moved on: its files arrived (metadata) or grew.
        case changed(String)
        /// It finished: its unfinished ".!qB" names are now its real ones.
        case finished(String)
        /// It was removed from qBittorrent.
        case removed(String)
        /// It was renamed or moved elsewhere (Set Location, a category with its own folder).
        case moved(from: String, to: String)

        var path: String {
            switch self {
            case .appeared(let p), .changed(let p), .finished(let p), .removed(let p): return p
            case .moved(_, let to): return to
            }
        }

        /// Whether the listing's shape changes, not just a size.
        var structural: Bool {
            if case .changed = self { return false }
            return true
        }
    }

    struct Message: Equatable {
        let text: String
        let isError: Bool
    }

    /// One pass's worth. `seq` makes each batch distinct for `.onChange`.
    struct Batch: Equatable {
        var seq = 0
        var changes: [Change] = []
        var messages: [Message] = []
    }

    struct Torrent: Equatable {
        let hash: String
        let name: String
        /// Where Files sees its content: its folder, or its single file.
        let path: String
        let finished: Bool
    }

    /// What Files may ask of qBittorrent. Set by the app; nil while it is not connected.
    struct Actions {
        /// Remove a torrent from qBittorrent, leaving files alone (Files already deleted them).
        var remove: (String) async -> Bool
        /// Put an unfinished torrent first in qBittorrent's queue, and start it.
        var prioritize: (String) async -> Bool
        /// Tag a torrent in qBittorrent.
        var tag: (String, String) async -> Void
        /// Show qBittorrent's pane, filtered to this torrent.
        var show: (String) -> Void
        /// Give a torrent a qBittorrent category, which moves it into that category's
        /// folder (hash, category).
        var setCategory: (String, String) async -> Bool = { _, _ in false }
    }

    @Published private(set) var batch = Batch()
    private(set) var torrents: [Torrent] = []
    var actions: Actions?

    func publish(_ changes: [Change], torrents: [Torrent], messages: [Message] = []) {
        self.torrents = torrents
        guard !changes.isEmpty || !messages.isEmpty else { return }
        batch = Batch(seq: batch.seq &+ 1, changes: changes, messages: messages)
    }

    /// The torrent whose content is exactly this path.
    func torrent(at path: String) -> Torrent? {
        let p = Self.finishedName(path)
        return torrents.first { $0.path == p }
    }

    /// The torrent this path is part of: its content, or anything inside it.
    func torrent(owning path: String) -> Torrent? {
        let p = Self.finishedName(path)
        return torrents.first { p == $0.path || p.hasPrefix($0.path + "/") }
    }

    /// qBittorrent names a file it has not finished "<name>.!qB".
    nonisolated static func finishedName(_ path: String) -> String {
        path.lowercased().hasSuffix(".!qb") ? String(path.dropLast(4)) : path
    }

    /// Whether a change at `path` alters what a pane showing `here` lists: the item is
    /// one of its rows, it is the folder shown, or the pane is inside it.
    nonisolated static func touches(_ here: String, _ path: String) -> Bool {
        (path as NSString).deletingLastPathComponent == here || here == path || here.hasPrefix(path + "/")
    }
}
