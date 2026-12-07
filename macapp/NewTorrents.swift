import AppKit
import SwiftUI

/// Torrents added with no category, waiting for one. Every source counts -- a magnet or
/// .torrent from Magnet's browser, qBittorrent's own "Add" dialog, the MCP server -- so
/// this reads qBittorrent rather than Magnet's sends. Automatic's downloads and the
/// NAS's replacements always carry a category, so they are never asked about.
///
/// "New" is anything added since Magnet first looked (a torrent added while Magnet was
/// closed is asked about when it opens), less the ones left without a category on
/// purpose.
struct NewTorrentQueue {
    struct Row: Identifiable, Equatable {
        let hash: String
        var name: String
        var size: Int64
        var progress: Double
        var state: String
        let addedOn: Int
        var id: String { hash }

        var fetchingMetadata: Bool { state.lowercased().contains("metadl") || size <= 0 }
    }

    /// Oldest first, so the rows already on screen stay put as more arrive.
    private(set) var rows: [Row] = []
    var selected: Set<String> = []

    /// Takes the torrents now waiting; returns the ones that were not waiting before.
    /// A new one is selected when everything already was (so an untouched list stays
    /// "all of them"), and left unselected when you have picked some out by hand.
    @discardableResult
    mutating func update(_ incoming: [Row]) -> [String] {
        let everything = rows.allSatisfy { selected.contains($0.hash) }
        let before = Set(rows.map(\.hash))
        rows = incoming.sorted { ($0.addedOn, $0.hash) < ($1.addedOn, $1.hash) }
        let fresh = rows.map(\.hash).filter { !before.contains($0) }
        selected.formIntersection(rows.map(\.hash))
        if everything { selected.formUnion(fresh) }
        return fresh
    }

    mutating func remove(_ hashes: Set<String>) {
        rows.removeAll { hashes.contains($0.hash) }
        selected.subtract(hashes)
    }

    var allSelected: Bool { !rows.isEmpty && rows.allSatisfy { selected.contains($0.hash) } }

    /// The waiting ones among qBittorrent's torrents (sync/maindata's fields by hash).
    static func waiting(_ torrents: [String: [String: Any]], since: Int, settled: Set<String>) -> [Row] {
        torrents.compactMap { hash, f in
            let category = f["category"] as? String ?? ""
            let added = (f["added_on"] as? NSNumber)?.intValue ?? 0
            guard category.isEmpty, added >= since, !settled.contains(hash) else { return nil }
            return Row(hash: hash,
                       name: f["name"] as? String ?? hash,
                       size: (f["size"] as? NSNumber)?.int64Value ?? 0,
                       progress: (f["progress"] as? NSNumber)?.doubleValue ?? 0,
                       state: f["state"] as? String ?? "",
                       addedOn: added)
        }
    }

    /// qBittorrent's categories (torrents/categories), by name.
    static func categories(_ data: Data) -> [String] {
        guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return [] }
        return obj.keys.filter { !$0.isEmpty }.sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }
}

@MainActor
final class NewTorrents: ObservableObject {
    static let shared = NewTorrents()

    @Published private(set) var queue = NewTorrentQueue()
    @Published private(set) var categories: [String] = []
    @Published private(set) var working = false
    @Published private(set) var error: String?

    /// Brings the qBittorrent pane into view when something new is waiting. Set by the window.
    var reveal: (() -> Void)?

    private static let sinceKey = "newTorrents.since"
    private static let settledKey = "newTorrents.settled"

    private let sender = MagnetSender()
    private let defaults = UserDefaults.standard
    private var rid = 0
    private var raw: [String: [String: Any]] = [:]
    private var task: Task<Void, Never>?
    private var polling = false
    private var again = false
    /// Answered a moment ago (given a category, or deleted): kept off the list until
    /// qBittorrent's feed catches up.
    private var answered = Set<String>()

    /// Added on or after this (qBittorrent's clock, seconds) is new; set the first time
    /// Magnet looks, so what was already on the seedbox is never asked about.
    private var since: Int {
        if let v = defaults.object(forKey: Self.sinceKey) as? Int { return v }
        let now = Int(Date().timeIntervalSince1970)
        defaults.set(now, forKey: Self.sinceKey)
        return now
    }

    /// Left without a category on purpose: not asked about again.
    private var settled: Set<String> {
        get { Set(defaults.stringArray(forKey: Self.settledKey) ?? []) }
        set { defaults.set(Array(newValue).sorted(), forKey: Self.settledKey) }
    }

    var showing: Bool { !queue.rows.isEmpty }

    func start() {
        guard task == nil else { return }
        _ = since
        NotificationCenter.default.addObserver(forName: .torrentAdded, object: nil, queue: .main) { _ in
            Task { @MainActor in
                await NewTorrents.shared.poll()
                // A magnet can take a moment to show up in qBittorrent's list.
                try? await Task.sleep(for: .seconds(1.5))
                await NewTorrents.shared.poll()
            }
        }
        task = Task { [weak self] in
            while !Task.isCancelled {
                await self?.poll()
                try? await Task.sleep(for: .seconds(NSApp.isActive ? 3 : 15))
            }
        }
    }

    private func credentials() async -> QBCredentials? {
        await withCheckedContinuation { cont in QBCredentialStore.withCredentials { cont.resume(returning: $0) } }
    }

    func poll() async {
        if polling { again = true; return }
        polling = true
        defer { polling = false }
        repeat {
            again = false
            await look()
        } while again
    }

    private func look() async {
        guard let base = AppSettings.shared.qbBase, let creds = await credentials() else { return }
        guard let d = try? await sender.api("api/v2/sync/maindata",
                                            query: [URLQueryItem(name: "rid", value: String(rid))],
                                            base: base, credentials: creds),
              let j = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else { return }
        rid = (j["rid"] as? NSNumber)?.intValue ?? rid
        if (j["full_update"] as? Bool) == true { raw = [:] }
        for (h, fields) in (j["torrents"] as? [String: [String: Any]]) ?? [:] {
            raw[h, default: [:]].merge(fields) { $1 }
        }
        for h in (j["torrents_removed"] as? [String]) ?? [] { raw[h] = nil }
        let left = settled
        let present = left.intersection(raw.keys)
        if present.count != left.count { settled = present }     // forget removed torrents

        answered = answered.filter { (raw[$0]?["category"] as? String)?.isEmpty == true }
        var next = queue
        let fresh = next.update(NewTorrentQueue.waiting(raw, since: since, settled: present.union(answered)))
        if next.rows != queue.rows || next.selected != queue.selected { queue = next }
        if !fresh.isEmpty {
            await loadCategories(base: base, creds: creds)
            reveal?()
        }
    }

    private func loadCategories(base: URL, creds: QBCredentials) async {
        if let d = try? await sender.api("api/v2/torrents/categories", base: base, credentials: creds) {
            let names = NewTorrentQueue.categories(d)
            if !names.isEmpty { categories = names }
        }
    }

    func toggle(_ hash: String) {
        if queue.selected.contains(hash) { queue.selected.remove(hash) } else { queue.selected.insert(hash) }
    }

    func selectAll(_ on: Bool) {
        queue.selected = on ? Set(queue.rows.map(\.hash)) : []
    }

    /// Puts the selected torrents in `category`; qBittorrent's automatic management then
    /// moves each into the category's folder, and the NAS takes it from there.
    func apply(_ category: String) {
        let hashes = queue.selected
        guard !hashes.isEmpty, !working else { return }
        working = true
        error = nil
        Task {
            defer { working = false }
            guard let base = AppSettings.shared.qbBase, let creds = await credentials() else {
                error = "No qBittorrent sign-in saved"
                return
            }
            let joined = hashes.sorted().joined(separator: "|")
            do {
                _ = try await sender.api("api/v2/torrents/setCategory", form: ["hashes": joined, "category": category],
                                         base: base, credentials: creds)
                _ = try await sender.api("api/v2/torrents/setAutoManagement", form: ["hashes": joined, "enable": "true"],
                                         base: base, credentials: creds)
            } catch {
                self.error = "Couldn't set the category: \(error.localizedDescription)"
                return
            }
            answered.formUnion(hashes)
            queue.remove(hashes)
            await poll()
        }
    }

    /// Takes the add back: the selected torrents are deleted from qBittorrent, with
    /// whatever they had downloaded so far.
    func cancel() {
        let hashes = queue.selected
        guard !hashes.isEmpty, !working else { return }
        working = true
        error = nil
        Task {
            defer { working = false }
            guard let base = AppSettings.shared.qbBase, let creds = await credentials() else {
                error = "No qBittorrent sign-in saved"
                return
            }
            do {
                _ = try await sender.api("api/v2/torrents/delete",
                                         form: ["hashes": hashes.sorted().joined(separator: "|"), "deleteFiles": "true"],
                                         base: base, credentials: creds)
            } catch {
                self.error = "Couldn't delete: \(error.localizedDescription)"
                return
            }
            answered.formUnion(hashes)
            queue.remove(hashes)
            await poll()
        }
    }

    /// The selected ones stay where they are, with no category, and are not asked about again.
    func leaveUncategorized() {
        let hashes = queue.selected
        guard !hashes.isEmpty else { return }
        settled = settled.union(hashes)
        queue.remove(hashes)
        error = nil
    }
}

/// The question, over qBittorrent's pane only: which category each new torrent goes in.
/// Torrents added while it is open join the list; any number can be given one category.
struct NewTorrentsCover: View {
    @ObservedObject var model: NewTorrents

    var body: some View {
        if model.showing {
            ZStack {
                Color.black.opacity(0.35)
                    .contentShape(Rectangle())
                    .onTapGesture {}            // the pane underneath waits for the answer
                card
                    .padding(20)
            }
            .transition(.opacity)
        }
    }

    private var rows: [NewTorrentQueue.Row] { model.queue.rows }

    private var card: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text(rows.count == 1 ? "New torrent" : "\(rows.count) new torrents")
                    .font(.system(size: 15, weight: .semibold))
                Spacer()
                if rows.count > 1 {
                    Toggle("Select all", isOn: Binding(get: { model.queue.allSelected },
                                                       set: { model.selectAll($0) }))
                        .toggleStyle(.checkbox)
                        .font(.system(size: 12))
                }
            }
            Text("Which category should \(rows.count == 1 ? "it" : "the selected ones") go in?")
                .font(.system(size: 12)).foregroundStyle(.secondary)

            ScrollView {
                VStack(spacing: 6) {
                    ForEach(rows) { row($0) }
                }
            }
            .frame(maxHeight: 300)
            .fixedSize(horizontal: false, vertical: true)

            if let error = model.error {
                Text(error).font(.system(size: 11)).foregroundStyle(Theme.red)
            }

            LazyVGrid(columns: [GridItem(.adaptive(minimum: 104), spacing: 8)], alignment: .leading, spacing: 8) {
                ForEach(model.categories, id: \.self) { name in
                    Button { model.apply(name) } label: {
                        Text(name).lineLimit(1).frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                }
            }
            .disabled(model.queue.selected.isEmpty || model.working)

            HStack {
                Button("Cancel", role: .destructive) { model.cancel() }
                    .disabled(model.queue.selected.isEmpty || model.working)
                    .help("Deletes the selected torrents from qBittorrent, with anything they have downloaded.")
                if model.working { ProgressView().controlSize(.small) }
                Spacer()
                if model.categories.isEmpty {
                    Text("qBittorrent has no categories yet.").font(.system(size: 11)).foregroundStyle(.secondary)
                }
                Button("No Category") { model.leaveUncategorized() }
                    .disabled(model.queue.selected.isEmpty || model.working)
                    .help("The selected torrents stay in the seedbox's main folder and are not asked about again.")
            }
        }
        .padding(18)
        .frame(maxWidth: 520)
        .background(Theme.popup, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Theme.border))
        .shadow(color: .black.opacity(0.25), radius: 16, y: 4)
    }

    private func row(_ r: NewTorrentQueue.Row) -> some View {
        let on = model.queue.selected.contains(r.hash)
        return Button { model.toggle(r.hash) } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: on ? "checkmark.square.fill" : "square")
                    .font(.system(size: 15))
                    .foregroundStyle(on ? Theme.accent : Color.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(r.name).font(.system(size: 13, weight: .medium))
                        .lineLimit(2).truncationMode(.middle)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text(detail(r)).font(.system(size: 11)).foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 10).padding(.vertical, 8)
            .background(on ? Theme.accent.opacity(0.10) : Color.secondary.opacity(0.06),
                        in: RoundedRectangle(cornerRadius: 7))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func detail(_ r: NewTorrentQueue.Row) -> String {
        if r.fetchingMetadata { return "Getting its details\u{2026}" }
        let size = ByteCountFormatter.string(fromByteCount: r.size, countStyle: .file)
        return r.progress >= 1 ? "\(size) \u{00B7} downloaded" : "\(size) \u{00B7} \(Int(r.progress * 100))% downloaded"
    }
}
