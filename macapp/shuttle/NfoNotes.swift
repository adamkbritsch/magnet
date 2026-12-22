import Foundation

/// What Files tells Magnet's NAS service about a change it cannot see for itself.
///
/// The service is the only writer of `movie.nfo` and `tvshow.nfo`, and it watches the
/// relay's finished jobs on its own, so a copy needs no note. What happens outside a
/// job does: a rename, a move or a delete on the NAS, a file pushed up from this Mac,
/// and which torrent a copy is coming from. The service then fixes the .nfo files.
enum NfoNote: Equatable {
    case moved(from: String, to: String, isDir: Bool, replaced: Bool)
    /// Always a push from this Mac: the relay's jobs cover every other arrival.
    case arrived(path: String, isDir: Bool)
    case removed(path: String)
    case expect(src: String, destDir: String, destName: String, hash: String)

    /// One entry of `POST /v1/nfo/notes {"notes": [...]}`, tagged by "op".
    var json: [String: Any] {
        switch self {
        case let .moved(from, to, isDir, replaced):
            var o: [String: Any] = ["op": "moved", "from": from, "to": to, "is_dir": isDir]
            if replaced { o["replaced"] = true }
            return o
        case let .arrived(path, isDir):
            return ["op": "arrived", "path": path, "is_dir": isDir, "via": "mac"]
        case let .removed(path):
            return ["op": "removed", "path": path]
        case let .expect(src, destDir, destName, hash):
            return ["op": "expect", "src": src, "dest_dir": destDir, "dest_name": destName, "hash": hash]
        }
    }
}

enum NfoNotes {
    /// The service's own .nfo files. A release's scene .nfo has some other name.
    static let names: Set<String> = ["movie.nfo", "tvshow.nfo"]

    static func isMagnetNfo(_ name: String) -> Bool { names.contains(name.lowercased()) }

    /// What a service from before the .nfo work answers, with a 404, for a route it does
    /// not have. Every version has said exactly this, so it is how Files knows to stop.
    static let olderNAS = "no such endpoint"

    // MARK: What each change tells the service. Only the NAS has .nfo files.

    /// A rename the relay has done. A deferred one (the copy still running) tells
    /// nothing yet: the relay gives the job its new name, and the service sees it land.
    static func forRename(kind: BackendKind, path: String, isDir: Bool, result: RenameResult) -> [NfoNote] {
        guard kind == .nas, case .renamed(let name) = result else { return [] }
        let to = ((path as NSString).deletingLastPathComponent as NSString).appendingPathComponent(name)
        return [.moved(from: path, to: to, isDir: isDir, replaced: false)]
    }

    /// A move inside one volume. One to another volume is Automatic's copy, which the
    /// service follows itself.
    static func forMove(kind: BackendKind, path: String, into destDir: String, newName: String?,
                        overwrite: Bool, isDir: Bool, result: MoveOutcome) -> [NfoNote] {
        guard kind == .nas, case .moved = result else { return [] }
        let to = (destDir as NSString).appendingPathComponent(newName ?? (path as NSString).lastPathComponent)
        return [.moved(from: path, to: to, isDir: isDir, replaced: overwrite)]
    }

    static func forDelete(kind: BackendKind, path: String, result: ActionResult) -> [NfoNote] {
        guard kind == .nas, case .ok = result else { return [] }
        return [.removed(path: path)]
    }

    /// A file or folder pushed up from this Mac, once all of it is there.
    static func forUpload(dest: String, isDir: Bool) -> [NfoNote] {
        dest.hasPrefix("/queue/") ? [.arrived(path: dest, isDir: isDir)] : []
    }

    /// Which torrent a copy from the seedbox to the NAS comes from, said when it is queued,
    /// so the service can link the .nfo to its magnet even if the torrent is gone by the
    /// time the copy lands. No magnet here: the service reads it from qBittorrent by hash.
    static func forExpect(src: String, destDir: String, destName: String?, hash: String?) -> [NfoNote] {
        guard src.hasPrefix("/seedbox/"), destDir.hasPrefix("/queue/"), let hash = hash?.lowercased(),
              hash.count == 40, hash.allSatisfy({ $0.isHexDigit }) else { return [] }
        return [.expect(src: src, destDir: destDir, destName: destName ?? (src as NSString).lastPathComponent,
                        hash: hash)]
    }

    /// Copy-and-rename from the seedbox: the copy was expected under its own name when it
    /// was queued, but a rename while it still runs (deferred) makes the relay land it
    /// under `newName`, so the service is told to expect that name too.
    static func forRenameCopy(src: String, destDir: String, newName: String, hash: String?,
                              result: RenameResult) -> [NfoNote] {
        guard case .deferred = result else { return [] }
        return forExpect(src: src, destDir: destDir, destName: newName, hash: hash)
    }

    /// Where the NAS's own .nfo for `path` may be: as named, and by its own lowercase name
    /// when that differs, since the NAS's disks tell Movie.NFO from movie.nfo.
    static func nfoPaths(_ path: String) -> [String] {
        let name = (path as NSString).lastPathComponent
        let own = ((path as NSString).deletingLastPathComponent as NSString).appendingPathComponent(name.lowercased())
        return own == path ? [path] : [path, own]
    }

    /// There if any answer says so; otherwise unsure if any could not tell.
    static func anyExists(_ answers: [Bool?]) -> Bool? {
        if answers.contains(true) { return true }
        return answers.contains(nil) ? nil : false
    }

    /// True when an upload must leave the NAS's own .nfo in place: a folder sent back up
    /// from this Mac may carry an older copy of the one the service has since rewritten.
    /// `remoteExists` nil means the NAS could not be asked; keep its copy then too.
    static func uploadSkips(name: String, dest: String, remoteExists: Bool?) -> Bool {
        isMagnetNfo(name) && dest.hasPrefix("/queue/") && remoteExists != false
    }
}

/// Gathers notes for a moment and sends them together: whatever arrives within a second
/// of the first goes in one call (500 at most), so a bulk rename, which renames one item
/// after another, makes about a call a second rather than one per item. Notes never hold
/// up or fail what they describe;
/// a batch the NAS cannot take is dropped, and the service's own sweep catches up.
@MainActor
final class NfoNoteQueue {
    static let shared = NfoNoteQueue()

    typealias Send = @MainActor ([NfoNote]) async throws -> Int?

    private let debounce: TimeInterval
    private let retryAfter: TimeInterval
    private let chunk: Int
    private let send: Send
    private var pending: [NfoNote] = []
    private var worker: Task<Void, Never>?
    /// True once the NAS has said it has no notes route: nothing more goes this launch.
    private(set) var off = false

    /// `send` answers nil when there is nothing to send to (no Automatic in this build).
    init(debounce: TimeInterval = 1.0, retryAfter: TimeInterval = 5.0, chunk: Int = 500,
         send: @escaping Send = { try await FilesHooks.nfoNotes?($0) }) {
        self.debounce = debounce
        self.retryAfter = retryAfter
        self.chunk = max(1, chunk)
        self.send = send
    }

    func add(_ notes: [NfoNote]) {
        guard !off, !notes.isEmpty else { return }
        pending += notes
        schedule()
    }

    /// One sender at a time, so notes reach the NAS in the order they happened: a rename
    /// of A to B and then of B to C must not arrive the other way round.
    private func schedule() {
        guard worker == nil, !pending.isEmpty, !off else { return }
        let wait = debounce
        worker = Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(wait))
            guard let self else { return }
            await self.flush()
            self.worker = nil
            self.schedule()
        }
    }

    private func flush() async {
        let batch = pending
        pending = []
        var start = 0
        while start < batch.count, !off {
            let end = min(start + chunk, batch.count)
            await deliver(Array(batch[start..<end]), retry: true)
            start = end
        }
    }

    private func deliver(_ part: [NfoNote], retry: Bool) async {
        do {
            _ = try await send(part)
        } catch let e where e.localizedDescription == NfoNotes.olderNAS {
            off = true
            pending = []
        } catch {
            guard retry else { return }
            try? await Task.sleep(for: .seconds(retryAfter))
            if !off { await deliver(part, retry: false) }
        }
    }
}
