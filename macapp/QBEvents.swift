import Foundation

/// One torrent as qBittorrent's change feed describes it.
struct QBTorrent: Equatable {
    let name: String
    let state: String
    let progress: Double
    let contentPath: String
    let size: Int64

    init?(_ f: [String: Any]) {
        guard let path = f["content_path"] as? String, !path.isEmpty else { return nil }
        name = f["name"] as? String ?? ""
        state = f["state"] as? String ?? ""
        progress = (f["progress"] as? NSNumber)?.doubleValue ?? 0
        contentPath = path
        size = (f["size"] as? NSNumber)?.int64Value ?? 0
    }

    init(name: String, state: String, progress: Double, contentPath: String, size: Int64) {
        self.name = name; self.state = state; self.progress = progress
        self.contentPath = contentPath; self.size = size
    }

    static let seeding: Set<String> = ["uploading", "stalledUP", "pausedUP", "stoppedUP", "queuedUP",
                                       "forcedUP", "checkingUP"]
    var finished: Bool { progress >= 1 || Self.seeding.contains(state) }
    var fetchingMetadata: Bool { state.lowercased().contains("metadl") }
    var problem: String? {
        switch state {
        case "error": return "has an error"
        case "missingFiles": return "is missing its files"
        default: return nil
        }
    }
}

/// What changed between two looks at qBittorrent, as Files sees it.
enum QBDiff {
    /// `files` maps a qBittorrent content path to a Files path, or nil when Files cannot see it.
    static func changes(old: [String: QBTorrent], new: [String: QBTorrent],
                        files: (String) -> String?) -> (changes: [SeedboxLink.Change], messages: [SeedboxLink.Message]) {
        var out: [SeedboxLink.Change] = []
        var messages: [SeedboxLink.Message] = []
        for (h, n) in new.sorted(by: { $0.key < $1.key }) {
            guard let np = files(n.contentPath) else { continue }
            guard let o = old[h] else {
                out.append(.appeared(np))
                continue
            }
            if let op = files(o.contentPath), op != np {
                out.append(.moved(from: op, to: np))
            } else if !o.finished && n.finished {
                out.append(.finished(np))
            } else if (o.fetchingMetadata && !n.fetchingMetadata) || (o.size == 0 && n.size > 0) {
                out.append(.changed(np))
            } else if !n.finished && Int(n.progress * 20) != Int(o.progress * 20) {
                out.append(.changed(np))            // every 5%
            }
            if let p = n.problem, o.problem == nil {
                messages.append(.init(text: "qBittorrent: \(n.name) \(p)", isError: true))
            }
        }
        for (h, o) in old.sorted(by: { $0.key < $1.key }) where new[h] == nil {
            if let op = files(o.contentPath) { out.append(.removed(op)) }
        }
        return (out, messages)
    }
}

/// Follows qBittorrent's own change feed (sync/maindata: only what changed since the
/// last look) while Files is on screen, and tells Files through SeedboxLink. Also does
/// what Files asks of qBittorrent.
@MainActor
final class QBWatcher {
    static let shared = QBWatcher()
    /// Where Files sees qBittorrent's default save folder.
    static let filesRoot = "/seedbox/downloads"

    /// Opens the qBittorrent pane filtered to a torrent's name. Set by the window.
    var showInPane: ((String) -> Void)?

    private let sender = MagnetSender()
    private var rid = 0
    private var raw: [String: [String: Any]] = [:]
    private var snapshot: [String: QBTorrent]?
    private var savePath: String?
    private var task: Task<Void, Never>?

    func start() {
        guard task == nil else { return }
        SeedboxLink.shared.actions = actions()
        task = Task { [weak self] in
            while !Task.isCancelled {
                let visible = ShuttlePresence.shared.visible
                if visible { await self?.poll() }
                try? await Task.sleep(for: .seconds(visible ? 2 : 5))
            }
        }
    }

    func filesPath(_ content: String) -> String? {
        var root = savePath ?? "/downloads"
        while root.count > 1 && root.hasSuffix("/") { root.removeLast() }
        if content == root { return Self.filesRoot }
        guard content.hasPrefix(root + "/") else { return nil }
        return Self.filesRoot + content.dropFirst(root.count)
    }

    private func credentials() async -> QBCredentials? {
        await withCheckedContinuation { cont in QBCredentialStore.withCredentials { cont.resume(returning: $0) } }
    }

    func poll() async {
        guard let base = AppSettings.shared.qbBase, let creds = await credentials() else { return }
        do {
            if savePath == nil {
                let d = try await sender.api("api/v2/app/preferences", base: base, credentials: creds)
                savePath = ((try? JSONSerialization.jsonObject(with: d)) as? [String: Any])?["save_path"] as? String
            }
            let d = try await sender.api("api/v2/sync/maindata", query: [URLQueryItem(name: "rid", value: String(rid))],
                                         base: base, credentials: creds)
            guard let j = try JSONSerialization.jsonObject(with: d) as? [String: Any] else { return }
            rid = (j["rid"] as? NSNumber)?.intValue ?? rid
            if (j["full_update"] as? Bool) == true { raw = [:] }
            for (h, fields) in (j["torrents"] as? [String: [String: Any]]) ?? [:] {
                raw[h, default: [:]].merge(fields) { $1 }
            }
            for h in (j["torrents_removed"] as? [String]) ?? [] { raw[h] = nil }
            let next = raw.compactMapValues(QBTorrent.init)
            // The first look is a baseline, not news.
            let found: (changes: [SeedboxLink.Change], messages: [SeedboxLink.Message]) =
                snapshot.map { QBDiff.changes(old: $0, new: next, files: filesPath) } ?? ([], [])
            snapshot = next
            let torrents = next.compactMap { h, t in
                filesPath(t.contentPath).map { SeedboxLink.Torrent(hash: h, name: t.name, path: $0, finished: t.finished) }
            }
            SeedboxLink.shared.publish(found.changes, torrents: torrents, messages: found.messages)
        } catch {
            // qBittorrent not answering: its own pane says so; look again next time.
        }
    }

    private func actions() -> SeedboxLink.Actions {
        SeedboxLink.Actions(
            remove: { [weak self] h in
                await self?.send("api/v2/torrents/delete", ["hashes": h, "deleteFiles": "false"]) ?? false
            },
            prioritize: { [weak self] h in
                guard let self else { return false }
                _ = await self.send("api/v2/torrents/topPrio", ["hashes": h])   // refused when queueing is off
                if await self.send("api/v2/torrents/start", ["hashes": h]) { return true }
                return await self.send("api/v2/torrents/resume", ["hashes": h])   // before qBittorrent 5
            },
            tag: { [weak self] h, tag in
                guard let self else { return }
                _ = await self.send("api/v2/torrents/createTags", ["tags": tag])
                _ = await self.send("api/v2/torrents/addTags", ["hashes": h, "tags": tag])
            },
            show: { [weak self] name in self?.showInPane?(name) },
            setCategory: { [weak self] h, category in
                guard let self else { return false }
                // The category has to exist on the seedbox before a torrent can have it.
                _ = await self.send("api/v2/torrents/createCategory", ["category": category])
                guard await self.send("api/v2/torrents/setCategory", ["hashes": h, "category": category]) else {
                    return false
                }
                // A category is a place: automatic management moves the torrent into its folder.
                _ = await self.send("api/v2/torrents/setAutoManagement", ["hashes": h, "enable": "true"])
                await self.poll()
                return true
            })
    }

    private func send(_ path: String, _ form: [String: String]) async -> Bool {
        guard let base = AppSettings.shared.qbBase, let creds = await credentials() else { return false }
        return (try? await sender.api(path, form: form, base: base, credentials: creds)) != nil
    }
}
