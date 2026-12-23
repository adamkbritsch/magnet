import SwiftUI

/// Settings > Categories: the seedbox's categories, and the NAS folders a finished
/// torrent in each goes to. The NAS does the sorting (nas/automatic/app/automatic/
/// sorter.py) and keeps qBittorrent's own category list in step with this one.
struct CategoriesTab: View {
    /// The Files relay, for browsing NAS folders.
    let relay: RelayAPI

    @State private var data: AutoCategories?
    @State private var error: String?
    @State private var newName = ""
    @State private var picking: PickTarget?
    @State private var deleting: AutoCategory?
    @ObservedObject private var names = CategoryNames.shared

    private struct PickTarget: Identifiable {
        let category: String
        var id: String { category }
    }

    private var trimmedName: String { newName.trimmingCharacters(in: .whitespaces) }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("A category is a place: on the seedbox, its own folder in qBittorrent\u{2019}s downloads; on the "
                     + "NAS, the folders below. When a torrent in a category finishes, it is copied to one of them. "
                     + "TV and movies get their category by themselves; give any other torrent one by right-clicking "
                     + "its tag in Files or in the qBittorrent pane. A category made or deleted in qBittorrent is "
                     + "made or deleted here too. A folder whose volume would drop below \(floorText) free is skipped.")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                if let error {
                    Text(error).font(.system(size: 11)).foregroundStyle(.red)
                }
                if let data {
                    ForEach(data.categories) { cat in
                        card(cat, free: data.free)
                    }
                    HStack(spacing: 8) {
                        TextField("New category", text: $newName)
                            .textFieldStyle(.roundedBorder).frame(width: 220)
                            .onSubmit(add)
                        Button("Add Category", action: add).disabled(trimmedName.isEmpty)
                    }
                } else if error == nil {
                    ProgressView().controlSize(.small)
                }
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task { await load() }
        .sheet(item: $picking) { target in
            NASFolderPicker(relay: relay) { folder in
                picking = nil
                guard let folder, let cat = data?.categories.first(where: { $0.name == target.category }),
                      !cat.folders.contains(folder) else { return }
                change(["action": "update", "name": cat.name, "folders": cat.folders + [folder]])
            }
        }
        .confirmationDialog("Delete the category \(names.shown(deleting?.name ?? ""))?",
                            isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                            titleVisibility: .visible) {
            if let cat = deleting {
                Button("Delete", role: .destructive) { change(["action": "delete", "name": cat.name]) }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("It is removed from the seedbox's categories too. Torrents in it keep their files.")
        }
    }

    private var floorText: String {
        ByteCountFormatter.string(fromByteCount: data?.floor ?? 50_000_000_000, countStyle: .file)
    }

    @ViewBuilder
    private func card(_ cat: AutoCategory, free: [String: Int64]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(names.shown(cat.name)).font(.system(size: 13, weight: .semibold))
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                if cat.kind == "custom" {
                    Button("Delete\u{2026}") { deleting = cat }.font(.system(size: 11))
                }
            }
            Text(summary(cat) + " Superseeds for \(Self.span(cat.superseedFor)) once downloaded.")
                .font(.system(size: 11)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if cat.folders.isEmpty {
                Text("No folder yet: nothing in this category is copied.")
                    .font(.system(size: 11)).foregroundStyle(.orange)
            }
            ForEach(cat.folders, id: \.self) { folder in
                HStack(spacing: 8) {
                    Image(systemName: "folder").font(.system(size: 11)).foregroundStyle(.secondary)
                    Text(Self.label(folder)).font(.system(size: 12))
                    if let bytes = free[Self.volume(folder)] {
                        Text(ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file) + " free")
                            .font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button {
                        change(["action": "update", "name": cat.name, "folders": cat.folders.filter { $0 != folder }])
                    } label: {
                        Image(systemName: "minus.circle")
                    }
                    .buttonStyle(.borderless)
                    .help("Stop using this folder")
                }
            }
            HStack {
                Button("Add Folder\u{2026}") { picking = PickTarget(category: cat.name) }.font(.system(size: 11))
                Spacer()
                Toggle("Refuse downloads with a program in them", isOn: Binding(
                    get: { cat.checks },
                    set: { change(["action": "update", "name": cat.name, "check_files": $0]) }))
                    .toggleStyle(.checkbox).font(.system(size: 11))
                    .help("On: a download carrying a program (.exe and the like) is stopped and held on the "
                          + "seedbox until you approve it or have a replacement found. Off: nothing is held, and "
                          + "the whole download is copied as it is, folder and all.")
                Toggle("Remove from the seedbox after copying", isOn: Binding(
                    get: { cat.removeAfter },
                    set: { change(["action": "update", "name": cat.name, "remove_after": $0]) }))
                    .toggleStyle(.checkbox).font(.system(size: 11))
            }
            HStack(spacing: 6) {
                Spacer()
                Text("Superseeds after download for").font(.system(size: 11))
                    .help("Every finished torrent super-seeds for this long, out of sight in Files and the "
                          + "qBittorrent pane. It gives way when the seedbox needs the room; removal after "
                          + "copying waits until it ends.")
                SuperseedLength(seconds: cat.superseedFor) { secs in
                    change(["action": "update", "name": cat.name, "superseed_seconds": secs])
                }
            }
        }
        .padding(12)
        .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 8))
    }

    /// "3 days" from 259200.
    static func span(_ secs: Int) -> String {
        for (unit, size) in [("week", 604_800), ("day", 86_400), ("hour", 3_600)] where secs >= size && secs % size == 0 {
            let n = secs / size
            return "\(n) \(unit)\(n == 1 ? "" : "s")"
        }
        return "\(secs / 3_600) hours"
    }

    private func summary(_ cat: AutoCategory) -> String {
        guard cat.checks else {
            return "Programs are not refused: the whole download is copied as it is, folder and all, to the "
                + "folder with the most free space."
        }
        if cat.automated == true {
            return cat.kind == "tv"
                ? "Only given by hand. Each episode goes into its show\u{2019}s season folder in this category\u{2019}s own "
                    + "folders; \(names.shown("TV")) never places anything there."
                : "Only given by hand. Each movie goes to this category\u{2019}s own folder with the most free space; "
                    + "\(names.shown("Movies")) never places anything there."
        }
        switch cat.kind {
        case "tv":
            return "Given to new torrents by themselves. Each episode goes into its show's season folder, on the "
                + "volume that already has the show; a new show goes to the folder with the most free space."
        case "movies":
            return "Given to new torrents by themselves. Each movie goes to the folder with the most free space."
        default:
            return "Copied as it is to the folder with the most free space."
        }
    }

    /// "/queue/Disk2/Movies" -> "Disk2 > Movies".
    static func label(_ path: String) -> String {
        path.split(separator: "/").dropFirst().joined(separator: " \u{203A} ")
    }

    static func volume(_ path: String) -> String {
        "/" + path.split(separator: "/").prefix(2).joined(separator: "/")
    }

    // MARK: - Talking to the NAS

    private func load() async {
        guard let client = AutoClient.current() else {
            error = "Set up Automatic first (Settings \u{2192} Automatic): the NAS does the sorting."
            return
        }
        do {
            data = try await client.categories()
            names.take(data?.categories ?? [])
            error = nil
        } catch {
            self.error = "Could not read the categories from the NAS: \(error.localizedDescription)"
        }
    }

    private func add() {
        let name = trimmedName
        guard !name.isEmpty else { return }
        newName = ""
        change(["action": "add", "name": name])
    }

    private func change(_ body: [String: Any]) {
        guard let client = AutoClient.current() else { return }
        Task {
            do {
                data = try await client.changeCategory(body)
                names.take(data?.categories ?? [])
                error = nil
                // Files' Category column shows the change at once, not on its next look.
                await FileTagsFeed.shared.load()
            } catch {
                self.error = error.localizedDescription
                await load()
            }
        }
    }
}

extension CategoryNames {
    func take(_ categories: [AutoCategory]) { take(categories.map { ($0.name, $0.label) }) }
}

/// Asks the NAS what the categories are called when Magnet opens and when it comes forward, at
/// most once a minute, and hands the names to qBittorrent's page.
struct CategoryNamesKeeper: ViewModifier {
    let pane: QBPaneController
    @State private var asked = Date.distantPast

    func body(content: Content) -> some View {
        content
            .onAppear { ask() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in ask() }
            .onReceive(CategoryNames.shared.$labels) { pane.setCategoryNames($0) }
    }

    private func ask() {
        guard Date().timeIntervalSince(asked) > 60, let client = AutoClient.current() else { return }
        asked = Date()
        Task {
            // Not answering: the names it gave last stay.
            if let got = try? await client.categories() { CategoryNames.shared.take(got.categories) }
        }
    }
}

/// Browses the NAS through the Files relay and hands back the folder chosen, or nil.
struct NASFolderPicker: View {
    let relay: RelayAPI
    let onDone: (String?) -> Void

    @State private var path = "/queue"
    @State private var folders: [Entry] = []
    @State private var loading = false
    @State private var error: String?

    private var atTop: Bool { path == "/queue" }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Button {
                    path = (path as NSString).deletingLastPathComponent
                } label: {
                    Image(systemName: "chevron.left")
                }
                .disabled(atTop)
                Text(atTop ? "NAS" : CategoriesTab.label(path))
                    .font(.system(size: 12, weight: .semibold)).lineLimit(1).truncationMode(.middle)
                Spacer()
                if loading { ProgressView().controlSize(.small) }
            }
            List(folders) { f in
                Button {
                    path = f.path
                } label: {
                    Label(f.name, systemImage: "folder")
                }
                .buttonStyle(.plain)
            }
            .frame(minHeight: 260)
            if let error {
                Text(error).font(.system(size: 11)).foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button("Cancel") { onDone(nil) }.keyboardShortcut(.cancelAction)
                Button(atTop ? "Choose" : "Choose \((path as NSString).lastPathComponent)") { onDone(path) }
                    .keyboardShortcut(.defaultAction)
                    .disabled(atTop)
            }
        }
        .padding(16)
        .frame(width: 460, height: 420)
        .task(id: path) { await list() }
    }

    private func list() async {
        loading = true
        defer { loading = false }
        switch await relay.browse(path, limit: 2000) {
        case .listing(let l):
            folders = l.entries.filter { $0.isDir && !$0.name.hasPrefix("_") && !$0.name.hasPrefix(".") }
                .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
            error = nil
        case .refused(let why), .unreachable(let why):
            folders = []
            error = why
        case .unauthorized:
            folders = []
            error = "The Files relay refused Magnet's token (Settings \u{2192} Files)."
        }
    }
}

/// How long a category superseeds: a number and hours, days or weeks, from an hour to a year.
private struct SuperseedLength: View {
    let seconds: Int
    let onChange: (Int) -> Void
    @State private var count = 1
    @State private var unit = 604_800
    @State private var loaded = false

    var body: some View {
        HStack(spacing: 4) {
            TextField("", value: $count, format: .number)
                .frame(width: 38).multilineTextAlignment(.trailing).font(.system(size: 11))
            Stepper("", value: $count, in: 1...365).labelsHidden().controlSize(.small)
            Picker("", selection: $unit) {
                Text(count == 1 ? "hour" : "hours").tag(3_600)
                Text(count == 1 ? "day" : "days").tag(86_400)
                Text(count == 1 ? "week" : "weeks").tag(604_800)
            }
            .labelsHidden().fixedSize().controlSize(.small)
        }
        .onAppear {
            (count, unit) = Self.split(seconds)
            loaded = true
        }
        .onChange(of: count) { _, _ in commit() }
        .onChange(of: unit) { _, _ in commit() }
    }

    private func commit() {
        guard loaded else { return }
        let secs = min(max(1, count) * unit, 365 * 86_400)
        if secs != seconds { onChange(secs) }
    }

    /// 604800 -> (1, week); 259200 -> (3, day); 7200 -> (2, hour).
    static func split(_ secs: Int) -> (Int, Int) {
        for size in [604_800, 86_400, 3_600] where secs >= size && secs % size == 0 {
            return (secs / size, size)
        }
        return (max(1, secs / 3_600), 3_600)
    }
}
