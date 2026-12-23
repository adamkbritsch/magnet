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
    /// Rows asking whether they replace something on the NAS. Never ticked: they show no
    /// tick, so Cancel (which deletes the ticked torrents) and No Category must not reach them.
    private(set) var questions: Set<String> = []

    /// Takes the torrents now waiting; returns the ones that were not waiting before.
    /// A new one is selected when everything already was (so an untouched list stays
    /// "all of them"), and left unselected when you have picked some out by hand.
    @discardableResult
    mutating func update(_ incoming: [Row], asking: Set<String> = []) -> [String] {
        questions = asking
        let everything = rows.filter { !questions.contains($0.hash) }.allSatisfy { selected.contains($0.hash) }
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

    /// One torrent left is the one the buttons act on, ticked or not before -- unless it
    /// is asking about the NAS, which the buttons never act on.
    private mutating func loneIsTicked() {
        if rows.count == 1 { selected = [rows[0].hash] }
        selected.subtract(questions)
    }

    var allSelected: Bool { !rows.isEmpty && rows.allSatisfy { selected.contains($0.hash) } }

    /// The waiting ones among qBittorrent's torrents (sync/maindata's fields by hash).
    /// `asking`: given a category, and now asked whether they replace something already
    /// on the NAS -- still waiting, category and all.
    static func waiting(_ torrents: [String: [String: Any]], since: Int, settled: Set<String>,
                        asking: Set<String> = []) -> [Row] {
        torrents.compactMap { hash, f in
            let category = f["category"] as? String ?? ""
            let added = (f["added_on"] as? NSNumber)?.intValue ?? 0
            guard asking.contains(hash) || (category.isEmpty && added >= since && !settled.contains(hash)) else { return nil }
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
        // Seeding is where the NAS puts torrents to wait out their superseeding, never a
        // choice; Hidden is for one that already has a category.
        return obj.keys.filter { !$0.isEmpty && !QBApart.categories.contains($0) }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }
}

/// Something on the NAS a new torrent takes the place of once it finishes.
struct NASReplacement: Equatable {
    let path: String
    let isDir: Bool
    /// How far the NAS has got: the sorter's own word ("waiting" until the torrent is done).
    var status = "waiting"
    /// "replace", or "beside": both kept, pooled in `together`.
    var mode = "replace"
    var together: String?
    var name: String { (path as NSString).lastPathComponent }
    var beside: Bool { mode == "beside" }
    /// The pool's folder name ("Old Film (2011)").
    var pool: String { ((together ?? (path as NSString).deletingLastPathComponent) as NSString).lastPathComponent }

    /// Until its copy starts, the decision can be taken back.
    var canTakeBack: Bool { ["waiting", "new", "held"].contains(status) }

    /// The row's line.
    var summary: String {
        if beside {
            switch status {
            case "copying": return "Copying into \u{201C}\(pool)\u{201D} beside \u{201C}\(name)\u{201D} now"
            case "done", "removed": return "In \u{201C}\(pool)\u{201D} on the NAS, beside \u{201C}\(name)\u{201D}"
            case "failed": return "The copy into \u{201C}\(pool)\u{201D} failed; it will be tried again"
            case "refused": return "Can\u{2019}t keep both in \u{201C}\(pool)\u{201D}: the NAS refused the copy"
            default:
                return together == path
                    ? "Goes into \u{201C}\(pool)\u{201D} with what\u{2019}s there when it finishes"
                    : "Goes with \u{201C}\(name)\u{201D} in \u{201C}\(pool)\u{201D} when it finishes"
            }
        }
        switch status {
        case "copying": return "Replacing \u{201C}\(name)\u{201D} on the NAS now"
        case "done", "removed": return "Replaced \u{201C}\(name)\u{201D} on the NAS"
        case "failed": return "The copy to replace \u{201C}\(name)\u{201D} failed; it will be tried again"
        case "refused": return "Can\u{2019}t replace \u{201C}\(name)\u{201D}: the NAS refused the copy"
        default: return "Replaces \u{201C}\(name)\u{201D} on the NAS when it finishes"
        }
    }
}

/// Something already in a category's NAS folders that looks like an older copy of a new
/// torrent (the same film, episode or season), as the NAS found it.
struct NASLookalike: Equatable, Identifiable {
    let path: String
    let name: String
    let isDir: Bool
    let files: Int
    let bytes: Int64
    /// Where Keep Both puts the two: this folder itself, the file's own folder (an episode's
    /// season), or a new folder named for the title, which a loose file moves into.
    var together: String? = nil
    var id: String { path }
    var folder: String { (path as NSString).deletingLastPathComponent }

    /// What Keep Both does, in a sentence.
    var keepBoth: String {
        let pool = together.map { ($0 as NSString).lastPathComponent } ?? ""
        switch together {
        case nil: return "Keep Both copies this to its category\u{2019}s folder as usual, beside it."
        case path: return "Keep Both adds this to \u{201C}\(pool)\u{201D}, beside what\u{2019}s in it."
        case folder: return "Keep Both puts this beside it in \u{201C}\(pool)\u{201D}."
        default: return "Keep Both moves \u{201C}\(name)\u{201D} and this into a folder of their own, "
            + "\u{201C}\(pool)\u{201D}, as two versions of it."
        }
    }
}

/// A torrent given a category whose lookalike is on the NAS: replace it, pick another, or keep both.
struct LookalikeQuestion: Equatable {
    let category: String
    let found: [NASLookalike]
    var chosen = 0
    var pick: NASLookalike { found[min(chosen, found.count - 1)] }
}

/// What the NAS holds about replacing: decisions made, and questions still open.
struct NASReplaceState {
    var decisions: [String: NASReplacement] = [:]
    var questions: [String: LookalikeQuestion] = [:]
}

@MainActor
final class NewTorrents: ObservableObject {
    static let shared = NewTorrents()

    @Published private(set) var queue = NewTorrentQueue()
    @Published private(set) var categories: [String] = []
    @Published private(set) var working = false
    @Published private(set) var error: String?
    /// Torrents in Seeding (where the NAS moves them to wait out their superseeding) and in
    /// Hidden (out of sight), by category.
    @Published private(set) var apart: [String: Set<String>] = [:]
    /// What each waiting torrent replaces on the NAS, as the NAS accepted it. The NAS
    /// keeps the decision; this is only so the row can show it.
    @Published private(set) var replacing: [String: NASReplacement] = [:]
    /// The torrent whose NAS item is being picked, from its row's "Pick Another".
    @Published var picking: NewTorrentQueue.Row?
    /// Torrents given a category whose lookalike is already on the NAS, by hash.
    @Published private(set) var asking: [String: LookalikeQuestion] = [:]

    /// Brings the qBittorrent pane into view when something new is waiting. Set by the window.
    var reveal: (() -> Void)?
    /// Every torrent qBittorrent has, after each look: the torrent history reads it. Set by the window.
    var onTorrents: (([String: [String: Any]]) -> Void)?
    /// Tells the NAS what a torrent replaces (nil: takes it back); answers why not, or nil.
    /// Set by the window, which has the NAS client.
    var tellNAS: ((String, String?, String) async -> String?)?
    /// Every replace decision and open question the NAS holds, whatever made it (Magnet,
    /// the MCP server, another Mac), or nil when it can't be asked. Set by the window.
    var askNAS: (() async -> NASReplaceState?)?
    /// What in a category's NAS folders looks like this torrent (hash, category); the NAS
    /// holds the torrent's own copy while it is asked about. nil when it can't be asked.
    /// Set by the window.
    var findOnNAS: ((String, String) async -> [NASLookalike]?)?
    var findsOnNAS: Bool { findOnNAS != nil }
    private var askedAt = Date.distantPast
    /// Bumped by each change made here, so an answer the NAS gave before it is not taken over it.
    private var changes = 0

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
        var groups: [String: Set<String>] = [:]
        for name in QBApart.categories {
            groups[name] = Set(raw.filter { ($0.value["category"] as? String) == name }.keys.map { $0.lowercased() })
        }
        if groups != apart { apart = groups }
        let left = settled
        let present = left.intersection(raw.keys)
        if present.count != left.count { settled = present }     // forget removed torrents

        answered = answered.filter { (raw[$0]?["category"] as? String)?.isEmpty == true }
        var next = queue
        if asking.keys.contains(where: { raw[$0] == nil }) {
            asking = asking.filter { raw[$0.key] != nil }             // deleted meanwhile
        }
        let fresh = next.update(NewTorrentQueue.waiting(raw, since: since, settled: present.union(answered),
                                                        asking: Set(asking.keys)),
                                asking: Set(asking.keys))
        if next.rows != queue.rows || next.selected != queue.selected { queue = next }
        let waiting = Set(queue.rows.map(\.hash))
        if replacing.keys.contains(where: { !waiting.contains($0) }) {
            replacing = replacing.filter { waiting.contains($0.key) }
        }
        // Often while the question is up; now and then otherwise, for a question the NAS
        // opened for a torrent given its category elsewhere.
        if !fresh.isEmpty || Date().timeIntervalSince(askedAt) > (waiting.isEmpty ? 30 : 8) {
            await askReplacing()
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
            // With its category set, the NAS looks in that category's folders for an older
            // copy; one that has some stays to be asked about, the rest are done.
            var questions: [String: LookalikeQuestion] = [:]
            if let findOnNAS {
                for h in hashes.sorted() {
                    if let found = await findOnNAS(h, category), !found.isEmpty {
                        questions[h] = LookalikeQuestion(category: category, found: found)
                    }
                }
            }
            let done = hashes.subtracting(questions.keys)
            changes += 1
            answered.formUnion(done)
            queue.remove(done)
            asking.merge(questions) { $1 }
            queue.update(queue.rows, asking: Set(asking.keys))      // asked about: never ticked
            await poll()
        }
    }

    func choose(_ hash: String, _ index: Int) {
        asking[hash]?.chosen = index
    }

    /// "Replace X": when it finishes, it takes that item's place instead of going to its
    /// category's folder.
    func replaceLookalike(_ hash: String) {
        guard let q = asking[hash], !working else { return }
        working = true
        error = nil
        Task {
            defer { working = false }
            if let why = await replace(hash, with: NASReplacement(path: q.pick.path, isDir: q.pick.isDir)) {
                error = "Couldn't replace it: \(why)"
            }
        }
    }

    /// "Keep Both": it and the lookalike are pooled in a folder of their own when it
    /// finishes (a NAS that predates pooling just copies it to its category's folder).
    func keepBoth(_ hash: String) {
        guard let q = asking[hash], !working else { return }
        working = true
        error = nil
        Task {
            defer { working = false }
            let pick = q.pick
            let both = NASReplacement(path: pick.path, isDir: pick.isDir, mode: "beside", together: pick.together)
            if let why = await replace(hash, with: pick.together == nil ? nil : both) {
                error = "Couldn't tell the NAS: \(why)"
                return
            }
            if asking[hash] != nil { finish(hash) }
        }
    }

    /// An asked-about torrent answered: off the list.
    private func finish(_ hash: String) {
        changes += 1
        asking[hash] = nil
        answered.insert(hash)
        queue.remove([hash])
    }

    /// When `hash` finishes, it takes `target`'s place on the NAS (nil: it no longer
    /// does). Answers why the NAS said no, or nil.
    func replace(_ hash: String, with target: NASReplacement?) async -> String? {
        guard let tellNAS else { return "Magnet has no way to reach Automatic on the NAS" }
        if let why = await tellNAS(hash, target?.path, target?.mode ?? "replace") { return why }
        changes += 1
        replacing[hash] = target
        if target != nil, asking[hash] != nil { finish(hash) }
        return nil
    }

    /// What the NAS has decided for the waiting torrents, so a row shows a replace however
    /// it was chosen.
    func askReplacing() async {
        guard let askNAS else { return }
        askedAt = Date()
        let before = changes
        guard let nas = await askNAS(), before == changes else { return }
        let waiting = Set(queue.rows.map(\.hash))
        let next = nas.decisions.filter { waiting.contains($0.key) }
        if next != replacing { replacing = next }
        var open = nas.questions.filter { raw[$0.key] != nil && !answered.contains($0.key) }
        for (h, q) in asking where open[h] != nil { open[h]?.chosen = q.chosen }     // keep your pick
        if open != asking {
            asking = open
            queue.update(queue.rows, asking: Set(open.keys))     // and never ticked
            if open.keys.contains(where: { !waiting.contains($0) }) { again = true }   // its row, at once
        }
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
            for h in hashes { asking[h] = nil }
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
    @ObservedObject private var names = CategoryNames.shared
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
                     + (model.findsOnNAS ? " If its category already has the same thing on the NAS, you\u{2019}re asked "
                                           + "whether this replaces it." : ""))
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
            if let q = model.asking[r.hash] {
                question(r, q)
            } else {
                torrent(r)
                if let rep = model.replacing[r.hash] {
                    replaceLine(r, rep)
                        .padding(.leading, rows.count > 1 ? 20 : 0)
                }
            }
        }
        // The whole row answers a right-click, the name included where it cannot be ticked.
        .contentShape(Rectangle())
        .contextMenu { rowMenu(r) }
    }

    /// Files' right-click actions that make sense before a torrent has arrived; once it has
    /// a category and a lookalike on the NAS, the question's answers.
    @ViewBuilder
    private func rowMenu(_ r: NewTorrentQueue.Row) -> some View {
        if let q = model.asking[r.hash] {
            Button("Replace \u{201C}\(q.pick.name)\u{201D}") { model.replaceLookalike(r.hash) }
            if picker != nil {
                Button("Pick Another\u{2026}") { model.picking = r }
            }
            Button("Keep Both") { model.keepBoth(r.hash) }
        } else {
            if let rep = model.replacing[r.hash], rep.canTakeBack {
                Button("Don\u{2019}t Replace \u{201C}\(rep.name)\u{201D}") { model.keep(r.hash) }
                Divider()
            }
            Menu("Category") {
                if model.categories.isEmpty { Text("qBittorrent has no categories yet") }
                ForEach(model.categories, id: \.self) { name in
                    Button(names.shown(name)) { model.apply(name, to: [r.hash]) }
                }
            }
        }
        Divider()
        Button("Delete Torrent", role: .destructive) { model.cancel([r.hash]) }
    }

    /// Given a category whose NAS folders already have something like it: replace that,
    /// pick another, or keep both. It is not copied anywhere until this is answered.
    private func question(_ r: NewTorrentQueue.Row, _ q: LookalikeQuestion) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(r.name)
                        .font(.system(size: 12))
                        .lineLimit(2).truncationMode(.middle)
                    Text(detail(r))
                        .font(.system(size: 10.5))
                        .foregroundStyle(.tertiary)
                }
                Spacer(minLength: 0)
                HStack(spacing: 4) {
                    Image(systemName: "checkmark")
                        .font(.system(size: 8.5, weight: .bold))
                    Text(names.shown(q.category))
                        .font(.system(size: 11.5, weight: .medium))
                        .fixedSize(horizontal: false, vertical: true)
                }
                .foregroundStyle(Color.primary.opacity(0.78))
                .padding(.horizontal, 9).padding(.vertical, 3)
                .frame(minHeight: 22)
                .layoutPriority(1)
                .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Theme.pillFill))
                .help("Its category. It isn\u{2019}t copied anywhere until you answer.")
            }
            VStack(alignment: .leading, spacing: 7) {
                HStack(spacing: 5) {
                    Image(systemName: "arrow.triangle.2.circlepath")
                        .font(.system(size: 10, weight: .semibold))
                    Text(q.found.count == 1
                         ? "Already on the NAS in \(names.shown(q.category)). Replace it with this?"
                         : "\(q.found.count) like it already on the NAS in \(names.shown(q.category)). Replace one with this?")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .foregroundStyle(Theme.accent)
                ForEach(Array(q.found.enumerated()), id: \.element.id) { i, item in
                    lookalike(r.hash, i, item, chosen: i == q.chosen, several: q.found.count > 1)
                }
                Text("Replace copies this into the same folder when it finishes. \u{201C}\(q.pick.name)\u{201D} is deleted "
                     + "only once that copy has landed and been checked; if the copy fails, both are kept. "
                     + q.pick.keepBoth)
                    .font(.system(size: 10.5))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 8) {
                    if model.working { ProgressView().controlSize(.small) }
                    Spacer(minLength: 0)
                    Button("Keep Both") { model.keepBoth(r.hash) }
                        .help(q.pick.keepBoth)
                    if picker != nil {
                        Button("Pick Another\u{2026}") { model.picking = r }
                            .help("Browse or search the NAS for what it replaces.")
                    }
                    Button { model.replaceLookalike(r.hash) } label: {
                        Text("Replace \u{201C}\(q.pick.name)\u{201D}")
                            .lineLimit(1).truncationMode(.middle)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(Theme.red)
                    .frame(maxWidth: 210)
                }
                .disabled(model.working)
            }
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(Theme.accent.opacity(0.08)))
        }
    }

    private func lookalike(_ hash: String, _ i: Int, _ item: NASLookalike, chosen: Bool, several: Bool) -> some View {
        Button { model.choose(hash, i) } label: {
            HStack(alignment: .top, spacing: 7) {
                if several {
                    Image(systemName: chosen ? "largecircle.fill.circle" : "circle")
                        .font(.system(size: 11))
                        .foregroundStyle(chosen ? Theme.accent : Color.secondary)
                }
                Image(systemName: item.isDir ? "folder.fill" : "doc.fill")
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 1) {
                    Text(item.name)
                        .font(.system(size: 12, weight: .medium))
                        .lineLimit(1).truncationMode(.middle)
                    Text(lookalikeDetail(item))
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.head)
                }
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .allowsHitTesting(several)
    }

    /// "1 file · 8.1 GB  —  Media/Movies"
    private func lookalikeDetail(_ item: NASLookalike) -> String {
        let what = item.files == 1 ? "1 file" : "\(item.files) files"
        let size = ByteCountFormatter.string(fromByteCount: item.bytes, countStyle: .file)
        let folder = item.folder.hasPrefix("/queue/") ? String(item.folder.dropFirst(7)) : item.folder
        return "\(what) \u{00B7} \(size)  \u{2014}  \(folder)"
    }

    private func replaceLine(_ r: NewTorrentQueue.Row, _ rep: NASReplacement) -> some View {
        HStack(spacing: 5) {
            Image(systemName: "arrow.triangle.2.circlepath")
                .font(.system(size: 9.5, weight: .semibold))
            Text(rep.summary)
                .font(.system(size: 10.5, weight: .medium))
                .lineLimit(1).truncationMode(.middle)
            if rep.canTakeBack {
                Button { model.keep(r.hash) } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 8.5, weight: .bold))
                        .frame(width: 14, height: 14)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Don\u{2019}t replace it: the torrent goes where its category says.")
            }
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
                Button(names.shown(name)) { model.apply(name, to: hashes) }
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
