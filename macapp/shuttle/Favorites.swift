import SwiftUI

/// Saved locations, per filesystem.
///
/// The curated counterpart to search. Search answers "where is this?" and pays a
/// walk for the answer; most navigation is not that question at all, it is going
/// back to the same handful of folders. The path bar's recents menu already covers
/// the automatic version of this (an MRU of the last 20), so what it does NOT do
/// is the point: keep something because you said to, and keep it whether or not
/// you were there today.
///
/// Deliberately shaped like `SearchStore`. Both own a pane mode, both survive the
/// `reload()` that wipes `BrowseStore.filter`, and both hand a picked row back to
/// the same navigate-and-highlight path — so mirroring it is what keeps a favorite
/// and a search hit behaving identically.
struct Favorite: Codable, Identifiable, Equatable {
    let path: String
    let name: String
    let isDir: Bool

    var id: String { path }

    /// Favorites store no size or mtime on purpose: they would be a snapshot from
    /// whenever the thing was starred, and a stale size shown confidently is worse
    /// than no size at all.
    var entry: Entry {
        Entry(name: name, path: path, isDir: isDir, size: nil, mtime: nil)
    }
}

@MainActor
final class FavoritesStore: ObservableObject {
    /// Whether the pane is in favorites mode. Same idea as `SearchStore.active`,
    /// and the two are mutually exclusive — see `ShuttleView.enterMode`.
    @Published var active = false
    @Published private(set) var items: [Favorite] = []
    private(set) var backend: FileBackend

    init(backend: FileBackend) {
        self.backend = backend
        items = Self.load(backend.kind)
    }

    /// Keyed by KIND, never by pane role.
    ///
    /// `FileBackend.pathKey` uses source/dest because it remembers where a *pane*
    /// was looking. A favorite belongs to a *filesystem*, and either pane can now
    /// show any of the three — so a role-keyed list would hand the NAS's favorites
    /// to the remote server the moment the pickers were swapped.
    private static func key(_ kind: BackendKind) -> String { "shuttle.favorites.\(kind.rawValue)" }

    private static func load(_ kind: BackendKind) -> [Favorite] {
        guard let data = UserDefaults.standard.data(forKey: key(kind)),
              let list = try? JSONDecoder().decode([Favorite].self, from: data)
        else { return [] }
        return list
    }

    private func save() {
        guard let data = try? JSONEncoder().encode(items) else { return }
        UserDefaults.standard.set(data, forKey: Self.key(backend.kind))
    }

    /// Point at another filesystem. The list is that filesystem's, so it is
    /// reloaded rather than carried over.
    func switchTo(_ next: FileBackend) {
        guard next.kind != backend.kind else { return }
        backend = next
        items = Self.load(next.kind)
        active = false
    }

    /// Leaves favorites mode. Keeps the list, which is the whole point of it.
    func dismiss() { active = false }

    var scopeLabel: String { backend.kind == .nas ? "the NAS" : backend.label }

    /// Alphabetical, by the same natural comparison the file table uses, so
    /// `Season 2` precedes `Season 10`. Path breaks ties, so two folders with the
    /// same name keep a stable order rather than shuffling between launches.
    var sorted: [Favorite] {
        items.sorted {
            let byName = $0.name.localizedStandardCompare($1.name)
            return byName == .orderedSame ? $0.path < $1.path : byName == .orderedAscending
        }
    }

    func contains(_ path: String) -> Bool { items.contains { $0.path == path } }

    /// Every change starts from the SAVED list, not this copy: another store can
    /// have saved since (both panes have one), and writing this copy back whole
    /// would silently drop whatever that one added.
    private func reload() { items = Self.load(backend.kind) }

    func add(_ entry: Entry) {
        reload()
        guard !contains(entry.path) else { return }
        items.append(Favorite(path: entry.path, name: entry.name, isDir: entry.isDir))
        save()
    }

    /// Adds a path with no Entry to hand — the background menu favouriting the
    /// folder the pane is currently showing.
    func addPath(_ path: String) {
        reload()
        guard !contains(path), path != "/" else { return }
        items.append(Favorite(path: path,
                              name: (path as NSString).lastPathComponent,
                              isDir: true))
        save()
    }

    func remove(_ path: String) {
        reload()
        items.removeAll { $0.path == path }
        save()
    }

    /// Follow a path that moved.
    ///
    /// A favorite is a path, and a path is not stable — renaming the thing, or
    /// renaming any FOLDER above it, silently orphans the entry. Rewriting the
    /// prefix keeps the bookmark pointing at the same thing, which is what someone
    /// who saved it meant.
    ///
    /// Descendants matter as much as the item itself: renaming `Season 1` has to
    /// carry every episode favourited inside it, so the match is "equal to, or
    /// underneath" rather than just equal.
    func rename(from old: String, to new: String) {
        guard old != new else { return }
        reload()
        var changed = false
        items = items.map { fav in
            guard fav.path == old || fav.path.hasPrefix(old + "/") else { return fav }
            changed = true
            let moved = new + fav.path.dropFirst(old.count)
            return Favorite(path: moved,
                            // Only the renamed item itself takes a new name; a
                            // descendant keeps its own and just sits somewhere else.
                            name: fav.path == old
                                ? (new as NSString).lastPathComponent : fav.name,
                            isDir: fav.isDir)
        }
        if changed { save() }
    }

    func toggle(_ entry: Entry) {
        reload()
        contains(entry.path) ? remove(entry.path) : add(entry)
    }

    var statusText: String { items.isEmpty ? "" : FilesWords.count(items.count, "favorite") }
}

/// Things from all over a place: each with the folder it is in, and a click goes there. Search and the favorites
/// show the same rows, because they answer the same question.
struct LocationList: View {
    let entries: [Entry]
    let root: String
    let left: Bool
    /// Favorites are kept without one.
    var sizes = true
    let onPick: (Entry) -> Void
    var onRemove: ((Entry) -> Void)?
    @State private var hovered: String?

    var body: some View {
        ScrollView {
            LazyVStack(spacing: 0) {
                ForEach(entries) { entry in
                    row(entry)
                    Rule(color: Ink.soft)
                }
            }
            .padding(FilesLayout.insets(left: left))
        }
        .background(ShuttleTheme.listFill)
    }

    private func row(_ entry: Entry) -> some View {
        let folder = FilesWords.place((entry.path as NSString).deletingLastPathComponent, root: root)
        return Button { onPick(entry) } label: {
            HStack(spacing: FileColumns.gap) {
                NameCell(entry).foregroundStyle(hovered == entry.id ? Theme.orange : Color.primary)
                Text(folder).lineLimit(1)
                    // The folder it is in is the last part, so the beginning gives way.
                    .truncationMode(.head).frame(maxWidth: .infinity, alignment: .leading)
                if sizes { Text(entry.sizeLabel).monospacedDigit().lineLimit(1).frame(width: FileColumns.ideal["Size"], alignment: .trailing) }
            }
            .font(.system(size: 11.5)).foregroundStyle(Ink.dim)
            .frame(height: FileColumns.row)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 ? entry.id : hovered == entry.id ? nil : hovered }
        .help(entry.name + "\nin " + folder)
        .contextMenu {
            Button("Go to Enclosing Folder") { onPick(entry) }
            Button("Copy Path") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(entry.path, forType: .string)
            }
            if let onRemove {
                Divider()
                Button("Remove from Favorites", role: .destructive) { onRemove(entry) }
            }
        }
    }
}

/// Observes the store itself, for the same reason `SearchPane` does.
struct FavoritesPane: View {
    @ObservedObject var favorites: FavoritesStore
    let left: Bool
    let onPick: (Favorite) -> Void

    var body: some View {
        if favorites.items.isEmpty {
            PaneNote("No favorites yet.", "Right-click a folder and choose Add to Favorites, or press \u{2318}D.")
        } else {
            LocationList(entries: favorites.sorted.map(\.entry), root: PaneHead.top(of: favorites.backend), left: left, sizes: false,
                         onPick: { e in if let f = favorites.items.first(where: { $0.path == e.path }) { onPick(f) } },
                         onRemove: { favorites.remove($0.path) })
        }
    }
}

struct FavoritesStatusLine: View {
    @ObservedObject var favorites: FavoritesStore
    let left: Bool
    var body: some View { PaneFooter(text: favorites.statusText, left: left) }
}
