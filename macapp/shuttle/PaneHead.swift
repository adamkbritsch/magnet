import SwiftUI

/// What the line under a side's name shows. Search and Favorites take the path's place, and only one of them is open.
enum PaneLine: Equatable {
    case path, typing, search, favorites

    @MainActor static func now(typing: Bool, search: SearchStore, favorites: FavoritesStore) -> PaneLine {
        search.active ? .search : favorites.active ? .favorites : typing ? .typing : .path
    }

    @MainActor func show(search: SearchStore, favorites: FavoritesStore) {
        search.active = self == .search
        favorites.active = self == .favorites
    }

    /// A filter hides rows, so its field stays for as long as it holds text.
    static func filterShown(open: Bool, text: String) -> Bool { open || !text.isEmpty }
}

/// A side's heading: which place it shows, what can be opened on it, and the folder as a path to click on.
struct PaneHead: View {
    @ObservedObject var browse: BrowseStore
    @ObservedObject var search: SearchStore
    @ObservedObject var favorites: FavoritesStore
    let left: Bool
    /// The places this side can show. With one there is nothing to choose, and the name is only a name.
    let backends: [FileBackend]
    let volumes: [Target]
    let treeShown: Bool
    let onToggleTree: () -> Void
    let onSwitch: (FileBackend) -> Void

    @State private var typing = false
    @State private var filterOpen = false
    /// Just opened, so the keyboard goes there. Beside a path that is typed the filter is put up anew, and leaves the keyboard alone.
    @State private var filterAsks = false
    /// Kept here and not in the store until Return: a search runs then, and never while typing.
    @State private var draft = ""
    @FocusState private var focus: Field?

    private enum Field { case path, filter, search }

    /// Where a place's path begins: the volumes, the seedbox's own top, or the folder the Mac's home folders are in.
    static func top(of backend: FileBackend) -> String {
        switch backend.kind {
        case .seedbox: return "/seedbox"
        case .nas: return backend.root
        case .mac: return (NSHomeDirectory() as NSString).deletingLastPathComponent
        }
    }

    private var line: PaneLine { .now(typing: typing, search: search, favorites: favorites) }
    private var filtering: Bool { PaneLine.filterShown(open: filterOpen, text: browse.filter) }
    private var name: String { browse.backend.shortLabel }
    private var scope: String { browse.kind == .mac ? "this Mac" : "the \(name)" }

    var body: some View {
        VStack(spacing: 0) {
            heading.frame(height: 24)
            HStack(spacing: 7) { under }
                .font(.system(size: 12.5))
                .frame(height: 30)
        }
        .padding(.top, 17).padding(.bottom, 5)
        .padding(FilesLayout.insets(left: left))
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(Theme.surface)
        .onChange(of: browse.path) { typing = false; filterOpen = false }
        // Opened from the menu, they come over a path that is being typed. It isn't still there, with the keyboard, when they close.
        .onChange(of: search.active || favorites.active) { _, on in if on { typing = false } }
    }

    private var heading: some View {
        HStack(spacing: 15) {
            if backends.count > 1 {
                Menu {
                    ForEach(backends, id: \.kind) { place in choice(place.shortLabel, on: place.kind == browse.kind) { onSwitch(place) } }
                } label: {
                    HStack(spacing: 6) {
                        title
                        Image(systemName: "chevron.up.chevron.down").font(.system(size: 10, weight: .medium)).foregroundStyle(Ink.dim).accessibilityHidden(true)
                    }
                }
                .menuStyle(.button).buttonStyle(PlainStyle(resting: .primary)).menuIndicator(.hidden).fixedSize()
                .help("What this side shows")
            } else {
                title
            }
            ProgressView().controlSize(.mini).opacity(browse.loading ? 1 : 0).accessibilityHidden(!browse.loading)
            Spacer(minLength: 0)
            PaneIcon("list.bullet.indent", "Folders", on: treeShown, action: onToggleTree)
            PaneIcon("magnifyingglass", "Search \(scope)", hint: "\u{2318}F", on: line == .search) { toggle(.search) }
            PaneIcon("star", "Favorites", hint: "\u{21E7}\u{2318}F", on: line == .favorites) { toggle(.favorites) }
            PaneIcon("line.3.horizontal.decrease", "Filter this folder", on: filtering, action: toggleFilter)
        }
    }

    private var title: some View {
        Text(name).font(.system(size: 19, weight: .bold)).tracking(-0.2).lineLimit(1).fixedSize().accessibilityAddTraits(.isHeader)
    }

    // MARK: The line under it

    @ViewBuilder private var under: some View {
        switch line {
        case .path:
            path
            if filtering { filter } else if !browse.recentDirs.isEmpty { recent }
        case .typing:
            field("Type a path and press Return", $draft, .path, leave: { typing = false }) { go(to: draft) }
            close("Cancel") { typing = false }
            if filtering { filter }
        case .search:
            field("Search \(scope)", $draft, .search, leave: closeSearch) {
                search.query = draft
                Task { await search.run() }
            }
            .onAppear { draft = search.query }
            if search.running { ProgressView().controlSize(.mini) }
            close("Close search", action: closeSearch)
        case .favorites:
            Text("Favorites").fontWeight(.medium)
            Spacer(minLength: 0)
            close("Close favorites") { toggle(.favorites) }
        }
    }

    @ViewBuilder private var path: some View {
        let parts = FilesWords.crumbs(browse.path, root: Self.top(of: browse.backend))
        if browse.canGoUp {
            PaneIcon("chevron.left", "Enclosing folder", hint: "\u{2318}\u{2191}", size: 11) { Task { await browse.goUp() } }
        }
        if parts.isEmpty, browse.kind == .nas {
            volume("All volumes", last: true)
        } else if parts.isEmpty {
            Text("All folders").fontWeight(.medium)
        } else {
            // What doesn't fit goes from the middle first; the folder shown here is the last to be cut.
            ViewThatFits(in: .horizontal) {
                crumbs(parts, ends: parts.count)
                crumbs(parts, ends: 2)
                crumbs(parts, ends: 1)
            }
            .layoutPriority(1)
        }
        Button { draft = browse.path; typing = true } label: {
            Color.clear.frame(minWidth: 16, maxWidth: .infinity, maxHeight: .infinity).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Type a path").accessibilityLabel("Type a path")
    }

    /// The first part, the last `ends` of the others, and a menu of what is between them.
    private func crumbs(_ parts: [Crumb], ends: Int) -> some View {
        let hidden = parts.dropFirst().dropLast(ends), shown = parts.dropFirst(1 + hidden.count)
        return HStack(spacing: 7) {
            if browse.kind == .nas { volume(parts[0].name, last: parts.count == 1) } else { crumb(parts[0], last: parts.count == 1) }
            if !hidden.isEmpty {
                slash
                Menu("\u{2026}") { ForEach(hidden, id: \.path) { p in Button(p.name) { go(to: p.path) } } }
                    .menuStyle(.button).buttonStyle(PlainStyle(resting: Ink.dim)).menuIndicator(.hidden).fixedSize()
                    .help(hidden.map(\.name).joined(separator: " / ")).accessibilityLabel("The folders between")
            }
            ForEach(shown, id: \.path) { p in
                slash
                crumb(p, last: p == parts.last)
            }
        }
    }

    private var slash: some View { Text("/").foregroundStyle(Ink.faint).accessibilityHidden(true) }

    @ViewBuilder private func crumb(_ part: Crumb, last: Bool) -> some View {
        if last {
            Text(part.name).fontWeight(.medium).lineLimit(1).truncationMode(.middle).help(part.name)
        } else {
            Button { go(to: part.path) } label: { Text(part.name).lineLimit(1).fixedSize() }.buttonStyle(PlainStyle(resting: Ink.dim))
        }
    }

    private func volume(_ name: String, last: Bool) -> some View {
        Menu {
            ForEach(volumes.filter(\.exists)) { v in
                choice(v.detail.isEmpty ? v.name : "\(v.name), \(v.detail)", on: browse.path == v.path || browse.path.hasPrefix(v.path + "/")) {
                    Task { await browse.goVolume(v.path) }
                }
            }
            Divider()
            choice("All volumes", on: browse.path == browse.rootPath) { go(to: browse.rootPath) }
        } label: {
            HStack(spacing: 3) {
                Text(name).fontWeight(last ? .medium : .regular).lineLimit(1).fixedSize()
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 8, weight: .medium)).accessibilityHidden(true)
            }
        }
        .menuStyle(.button).buttonStyle(PlainStyle(resting: last ? .primary : Ink.dim)).menuIndicator(.hidden).fixedSize()
        .help("Another volume")
    }

    private var recent: some View {
        Menu {
            ForEach(browse.recentDirs.sorted(), id: \.self) { p in
                let place = FilesWords.place(p, root: Self.top(of: browse.backend))
                Button(place.isEmpty ? (browse.kind == .nas ? "All volumes" : "All folders") : place) { go(to: p) }
            }
        } label: {
            Image(systemName: "clock").font(.system(size: 12))
        }
        .menuStyle(.button).buttonStyle(PlainStyle(resting: Ink.dim)).menuIndicator(.hidden).fixedSize()
        .help("Recent folders").accessibilityLabel("Recent folders")
    }

    private var filter: some View {
        HStack(spacing: 7) {
            TextField("Filter", text: $browse.filter).textFieldStyle(.plain).focused($focus, equals: .filter)
                .task { if filterAsks { filterAsks = false; await ask(for: .filter) } }
                .frame(width: 104, height: 22)
                .overlay(alignment: .bottom) { Rule(color: focus == .filter ? Theme.blue : Theme.border) }
                .onExitCommand(perform: toggleFilter)
            close("Clear the filter", escape: false, action: toggleFilter)
        }
    }

    // MARK: Its parts

    private func field(_ hint: String, _ text: Binding<String>, _ which: Field, leave: @escaping () -> Void, submit: @escaping () -> Void) -> some View {
        TextField(hint, text: text).textFieldStyle(.plain).focused($focus, equals: which).onSubmit(submit)
            // Not from `onAppear`, or from what opens it: asked for while the field is still being put up, the keyboard sometimes never comes.
            .task { await ask(for: which) }
            // While the keyboard is in it, Escape doesn't get to the X.
            .onExitCommand(perform: leave)
            .frame(minWidth: 60, maxWidth: .infinity).frame(height: 22)
            .overlay(alignment: .bottom) { Rule(color: focus == which ? Theme.blue : Theme.border) }
    }

    /// Asks until it has the keyboard: a field that had it and is just closing can take it along when it goes, after this one asked.
    private func ask(for which: Field) async {
        for _ in 1...20 {
            focus = which
            try? await Task.sleep(for: .milliseconds(25))
            if focus == which || Task.isCancelled { return }
        }
    }

    /// The X at the end of the line. Escape does the same, wherever the keyboard is.
    private func close(_ label: String, escape: Bool = true, action: @escaping () -> Void) -> some View {
        PaneIcon("xmark", label, hint: escape ? "Esc" : "", size: 11, action: action)
            .background { if escape { EscapeKey(action: action) } }
    }

    private func choice(_ title: String, on: Bool, action: @escaping () -> Void) -> some View {
        Toggle(title, isOn: Binding(get: { on }, set: { _ in action() }))
    }

    // MARK: What they do

    private func go(to path: String) {
        let to = path.trimmingCharacters(in: .whitespacesAndNewlines)
        typing = false
        guard !to.isEmpty, to != browse.path else { return }
        Task { await browse.go(to: to) }
    }

    private func toggle(_ what: PaneLine) {
        typing = false
        (line == what ? PaneLine.path : what).show(search: search, favorites: favorites)
    }

    private func closeSearch() {
        // What it found stays for the next time: on the seedbox a search takes seconds.
        toggle(.search)
    }

    private func toggleFilter() {
        // Closed, it filters nothing any more.
        if filtering { browse.filter = ""; filterOpen = false } else { toggle(line); filterOpen = true; filterAsks = true }
    }
}

/// A symbol that does something: grey, orange under the pointer, blue while what it opens is open.
struct PaneIcon: View {
    let symbol: String
    let label: String
    let hint: String
    let on: Bool
    let size: CGFloat
    let action: () -> Void

    init(_ symbol: String, _ label: String, hint: String = "", on: Bool = false, size: CGFloat = 14, action: @escaping () -> Void) {
        (self.symbol, self.label, self.hint, self.on, self.size, self.action) = (symbol, label, hint, on, size, action)
    }

    var body: some View {
        Button(action: action) { Image(systemName: symbol).font(.system(size: size, weight: size < 13 ? .semibold : .regular)).frame(minWidth: 14, minHeight: 22) }
            .buttonStyle(PlainStyle(resting: on ? Theme.blue : Ink.dim))
            .help(hint.isEmpty ? label : "\(label) (\(hint))")
            .accessibilityLabel(label)
            .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// Escape for the whole window, while Files is on screen with nothing over it: a focused field can take the key
/// before anything around it sees it.
private struct EscapeKey: View {
    @ObservedObject private var presence = ShuttlePresence.shared
    let action: () -> Void

    var body: some View {
        Button("", action: action)
            .keyboardShortcut(.escape, modifiers: [])
            .disabled(!presence.visible || presence.covered)
            .opacity(0).frame(width: 0, height: 0).accessibilityHidden(true)
    }
}
