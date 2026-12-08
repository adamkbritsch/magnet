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
        loneIsTicked()
        return fresh
    }

    mutating func remove(_ hashes: Set<String>) {
        rows.removeAll { hashes.contains($0.hash) }
        selected.subtract(hashes)
        loneIsTicked()
    }

    /// One torrent left is the one the buttons act on, ticked or not before.
    private mutating func loneIsTicked() {
        if rows.count == 1 { selected = [rows[0].hash] }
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
        // Seeding is where the NAS puts torrents to wait out their superseeding, never a choice.
        return obj.keys.filter { !$0.isEmpty && $0 != QBSeeding.category }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }
}

/// Something on the NAS a new torrent takes the place of once it finishes.
struct NASReplacement: Equatable {
    let path: String
    let isDir: Bool
    var name: String { (path as NSString).lastPathComponent }
}

@MainActor
final class NewTorrents: ObservableObject {
    static let shared = NewTorrents()

    @Published private(set) var queue = NewTorrentQueue()
    @Published private(set) var categories: [String] = []
    @Published private(set) var working = false
    @Published private(set) var error: String?
    /// Torrents in Seeding, where the NAS moves them to wait out their superseeding.
    @Published private(set) var seeding: Set<String> = []
    /// What each waiting torrent replaces on the NAS, as the NAS accepted it. The NAS
    /// keeps the decision; this is only so the row can show it.
    @Published private(set) var replacing: [String: NASReplacement] = [:]
    /// The torrent whose NAS item is being picked, from its row's menu.
    @Published var picking: NewTorrentQueue.Row?

    /// Brings the qBittorrent pane into view when something new is waiting. Set by the window.
    var reveal: (() -> Void)?
    /// Every torrent qBittorrent has, after each look: the torrent history reads it. Set by the window.
    var onTorrents: (([String: [String: Any]]) -> Void)?
    /// Tells the NAS what a torrent replaces (nil: takes it back); answers why not, or nil.
    /// Set by the window, which has the NAS client.
    var tellNAS: ((String, String?) async -> String?)?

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
        onTorrents?(raw)
        let parked = Set(raw.filter { ($0.value["category"] as? String) == QBSeeding.category }.keys.map { $0.lowercased() })
        if parked != seeding { seeding = parked }
        let left = settled
        let present = left.intersection(raw.keys)
        if present.count != left.count { settled = present }     // forget removed torrents

        answered = answered.filter { (raw[$0]?["category"] as? String)?.isEmpty == true }
        var next = queue
        let fresh = next.update(NewTorrentQueue.waiting(raw, since: since, settled: present.union(answered)))
        if next.rows != queue.rows || next.selected != queue.selected { queue = next }
        let waiting = Set(queue.rows.map(\.hash))
        if replacing.keys.contains(where: { !waiting.contains($0) }) {
            replacing = replacing.filter { waiting.contains($0.key) }
        }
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

    /// Puts these torrents in `category` (one torrent's own choice, or every ticked one);
    /// qBittorrent's automatic management then moves each into the category's folder,
    /// and the NAS takes it from there.
    func apply(_ category: String, to hashes: Set<String>) {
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

    /// When `hash` finishes, it takes `target`'s place on the NAS (nil: it no longer
    /// does). Answers why the NAS said no, or nil.
    func replace(_ hash: String, with target: NASReplacement?) async -> String? {
        guard let tellNAS else { return "Magnet has no way to reach Automatic on the NAS" }
        if let why = await tellNAS(hash, target?.path) { return why }
        replacing[hash] = target
        return nil
    }

    /// The row's "Don't Replace" item.
    func keep(_ hash: String) {
        Task {
            error = nil
            if let why = await replace(hash, with: nil) { error = "Couldn't take it back: \(why)" }
        }
    }

    /// Takes the add back: these torrents (the selected ones unless named) are deleted
    /// from qBittorrent, with whatever they had downloaded so far.
    func cancel(_ which: Set<String>? = nil) {
        let hashes = which ?? queue.selected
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
/// Torrents added while it is open join the list.
///
/// Laid out like Magnet's other dialogs (Files' conflict and delete sheets): an icon and
/// title, a hairline-divided section on the chrome grey, and the buttons in a footer.
/// One control chooses a category everywhere: the pill menu Magnet's bar uses. Each
/// torrent has its own; the same menu on the "Select all" line, at the head of that
/// column, does every ticked torrent at once.
struct NewTorrentsCover: View {
    @ObservedObject var model: NewTorrents
    /// Picks what a torrent replaces on the NAS. Given by the window, which has the NAS's
    /// files; without it the rows offer no replace.
    var picker: ((NewTorrentQueue.Row) -> AnyView)? = nil

    var body: some View {
        if model.showing {
            ZStack {
                Color.black.opacity(0.35)
                    .contentShape(Rectangle())
                    .onTapGesture {}            // the pane underneath waits for the answer
                dialog
                    .padding(20)
            }
            .transition(.opacity)
            .sheet(item: $model.picking) { r in picker?(r) }
        }
    }

    private var rows: [NewTorrentQueue.Row] { model.queue.rows }
    private var none: Bool { model.queue.selected.isEmpty || model.working }

    private var dialog: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider().overlay(Theme.hairline)
            list
            Divider().overlay(Theme.hairline)
            footer
        }
        .frame(maxWidth: 480)
        .background(Theme.popup)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Theme.hairline))
        .shadow(color: .black.opacity(0.3), radius: 18, y: 6)
    }

    // MARK: - Header

    private var header: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "arrow.down.circle.fill")
                .font(.system(size: 26))
                .foregroundStyle(Theme.accent)
            VStack(alignment: .leading, spacing: 3) {
                Text(rows.count == 1 ? "New torrent" : "\(rows.count) new torrents")
                    .font(.system(size: 15, weight: .semibold))
                Text((rows.count == 1
                      ? "Added with no category. Choose one; it keeps downloading meanwhile."
                      : "Added with no category. Choose one for each, or tick several and choose one "
                        + "beside Select all for them all. They keep downloading meanwhile.")
                     + (picker == nil ? "" : " Right-click one to replace something on the NAS with it."))
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 18).padding(.vertical, 15)
    }

    // MARK: - The torrents

    private var list: some View {
        VStack(alignment: .leading, spacing: 0) {
            if rows.count > 1 {
                HStack(spacing: 8) {
                    Toggle("Select all", isOn: Binding(get: { model.queue.allSelected },
                                                       set: { model.selectAll($0) }))
                        .toggleStyle(.checkbox)
                        .font(.system(size: 11.5, weight: .medium))
                    Spacer(minLength: 0)
                    categoryMenu(for: model.queue.selected,
                                 help: "Gives every ticked torrent this category.")
                }
                .padding(.bottom, 9)
                Divider().overlay(Theme.hairline).padding(.bottom, 9)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 9) {
                    ForEach(rows) { row($0) }
                }
            }
            .frame(maxHeight: 240)
            .fixedSize(horizontal: false, vertical: true)
            if let error = model.error {
                Text(error).font(.system(size: 11)).foregroundStyle(Theme.red).padding(.top, 8)
            }
        }
        .padding(.horizontal, 18).padding(.vertical, 12)
        .background(Theme.chrome)
    }

    private func row(_ r: NewTorrentQueue.Row) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            torrent(r)
            if let rep = model.replacing[r.hash] {
                replaceLine(r, rep)
                    .padding(.leading, rows.count > 1 ? 20 : 0)
            }
        }
        // The whole row answers a right-click, the name included where it cannot be ticked.
        .contentShape(Rectangle())
        .contextMenu { rowMenu(r) }
    }

    /// The Files right-click actions that make sense before a torrent has arrived.
    @ViewBuilder
    private func rowMenu(_ r: NewTorrentQueue.Row) -> some View {
        if picker != nil {
            Button("Replace on the NAS\u{2026}") { model.picking = r }
            if let rep = model.replacing[r.hash] {
                Button("Don\u{2019}t Replace \u{201C}\(rep.name)\u{201D}") { model.keep(r.hash) }
            }
            Divider()
        }
        Menu("Category") {
            if model.categories.isEmpty { Text("qBittorrent has no categories yet") }
            ForEach(model.categories, id: \.self) { name in
                Button(name) { model.apply(name, to: [r.hash]) }
            }
        }
        .disabled(model.working)
        Divider()
        Button("Delete Torrent", role: .destructive) { model.cancel([r.hash]) }
            .disabled(model.working)
    }

    private func replaceLine(_ r: NewTorrentQueue.Row, _ rep: NASReplacement) -> some View {
        HStack(spacing: 5) {
            Image(systemName: "arrow.triangle.2.circlepath")
                .font(.system(size: 9.5, weight: .semibold))
            Text("Replaces \u{201C}\(rep.name)\u{201D} on the NAS when it finishes")
                .font(.system(size: 10.5, weight: .medium))
                .lineLimit(1).truncationMode(.middle)
            Button { model.keep(r.hash) } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 8.5, weight: .bold))
                    .frame(width: 14, height: 14)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Don\u{2019}t replace it: the torrent goes where its category says.")
        }
        .foregroundStyle(Theme.accent)
        .help((rep.path as NSString).deletingLastPathComponent)
    }

    private func torrent(_ r: NewTorrentQueue.Row) -> some View {
        let on = model.queue.selected.contains(r.hash)
        return HStack(alignment: .center, spacing: 8) {
            Button { model.toggle(r.hash) } label: {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    if rows.count > 1 {
                        Image(systemName: on ? "checkmark.square.fill" : "square")
                            .font(.system(size: 12))
                            .foregroundStyle(on ? Theme.accent : Color.secondary)
                    }
                    VStack(alignment: .leading, spacing: 1) {
                        Text(r.name)
                            .font(.system(size: 12))
                            .lineLimit(2).truncationMode(.middle)
                        Text(detail(r))
                            .font(.system(size: 10.5))
                            .foregroundStyle(.tertiary)
                    }
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            // Nothing to tick with one torrent; disabling it instead would grey its name.
            .allowsHitTesting(rows.count > 1)
            categoryMenu(for: [r.hash], help: "Gives this torrent alone a category.")
        }
    }

    private func detail(_ r: NewTorrentQueue.Row) -> String {
        if r.fetchingMetadata { return "Getting its details\u{2026}" }
        let size = ByteCountFormatter.string(fromByteCount: r.size, countStyle: .file)
        return r.progress >= 1 ? "\(size)  \u{00B7}  downloaded" : "\(size)  \u{00B7}  \(Int(r.progress * 100))% downloaded"
    }

    /// The one category control, in the pill Magnet's bar menus wear: a torrent's own,
    /// or every ticked one's.
    private func categoryMenu(for hashes: Set<String>, help: String) -> some View {
        Menu {
            if model.categories.isEmpty {
                Text("qBittorrent has no categories yet")
            }
            ForEach(model.categories, id: \.self) { name in
                Button(name) { model.apply(name, to: hashes) }
            }
        } label: {
            HStack(spacing: 4) {
                Text("Category")
                    .font(.system(size: 11.5, weight: .medium))
                Image(systemName: "chevron.down")
                    .font(.system(size: 8, weight: .semibold))
            }
            .foregroundStyle(hashes.isEmpty || model.working ? Theme.textDisabled : Color.primary.opacity(0.78))
            .padding(.horizontal, 9)
            .frame(height: 22)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Theme.pillFill))
            .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).stroke(Theme.border))
        }
        // A plain button menu draws the label as given; the borderless style swaps in
        // the system's own blue text and arrow.
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .disabled(hashes.isEmpty || model.working)
        .help(help)
    }

    // MARK: - Footer

    private var footer: some View {
        HStack(spacing: 10) {
            if model.working { ProgressView().controlSize(.small) }
            if rows.count > 1 {
                Text(model.queue.selected.isEmpty ? "Nothing ticked." : "\(model.queue.selected.count) of \(rows.count) ticked.")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }
            Spacer()
            Button(role: .destructive) { model.cancel() } label: {
                Text("Cancel").foregroundStyle(none ? Theme.textDisabled : Theme.red)
            }
            .disabled(none)
            .help("Deletes the ticked torrents from qBittorrent, with anything they have downloaded.")
            Button("No Category") { model.leaveUncategorized() }
                .disabled(none)
                .help("The ticked torrents stay in the seedbox's main folder and are not asked about again.")
        }
        .padding(.horizontal, 18).padding(.vertical, 14)
    }
}
