import SwiftUI

/// Lazily-expanding directory tree.
///
/// The whole design is dictated by one measured number: a cold listing on the NAS's
/// FUSE mount costs **1.15–1.40s**, a cold grandchild 2.3–2.5s, and `--dir-cache-time
/// 30s` means re-listing 35 seconds later costs the full price again. Eight parallel
/// expansions took 5.45s wall AND degraded every individual response to 5.45s;
/// 24-way concurrency tripped `api.py`'s `BoundedSemaphore(8)` into hard
/// `503 busy` with no client retry.
///
/// So: **one in-flight listing ever**, a FIFO queue, an indefinite cache, and no
/// prefetching of any kind. Aggregate throughput is ~1.8x worse than fanning out;
/// perceived latency is ~4x better and it structurally cannot trip the 503.
@MainActor
final class TreeStore: ObservableObject {
    /// Directory children by path. A missing key means "never loaded" — that
    /// distinction is what drives the chevron and the spinner.
    @Published private(set) var children: [String: [Entry]] = [:]
    @Published private(set) var loading: Set<String> = []
    @Published private(set) var failed: [String: String] = [:]
    @Published var expanded: Set<String> = []

    private(set) var backend: FileBackend
    private var queue: [String] = []
    private var working = false
    /// Bumped by reset(). A listing that was in flight when the tree was pointed
    /// elsewhere (a pane switched between NAS and Mac) answers for the OLD tree, and
    /// must not be filed under the same path in the new one.
    private var generation = 0

    init(backend: FileBackend) { self.backend = backend }

    /// Point the tree at a different filesystem. Everything cached describes the
    /// old one, so it all goes — including anything queued but not yet listed,
    /// which would otherwise arrive and be filed under a path from the other tree.
    func switchTo(_ next: FileBackend) {
        guard next.kind != backend.kind else { return }
        backend = next
        queue.removeAll()
        reset()
    }

    func isLoaded(_ path: String) -> Bool { children[path] != nil }

    /// Toggling open enqueues a load if this node has never been listed. Deliberately
    /// does NOT re-list a cached node: the only invalidation is an explicit refresh.
    func toggle(_ path: String) {
        if expanded.contains(path) {
            expanded.remove(path)
        } else {
            expanded.insert(path)
            if children[path] == nil { enqueue(path) }
        }
    }

    func refresh(_ path: String) {
        children[path] = nil
        failed[path] = nil
        enqueue(path)
    }

    /// Asks again for every folder that couldn't be read.
    func retry() { failed.keys.sorted().forEach(refresh) }

    /// Drops everything. Used when the pane's root changes.
    func reset() {
        children = [:]; loading = []; failed = [:]; expanded = []
        queue = []
        generation += 1
    }

    private func enqueue(_ path: String) {
        guard !queue.contains(path), !loading.contains(path) else { return }
        queue.append(path)
        Task { await drain() }
    }

    private func drain() async {
        guard !working else { return }        // serial: exactly one in flight, ever
        working = true
        defer { working = false }
        while !queue.isEmpty {
            let path = queue.removeFirst()
            if children[path] != nil { continue }
            loading.insert(path)
            let asked = generation
            let result = await backend.browse(path, limit: 5000)
            guard asked == generation else { continue }
            switch result {
            case .listing(let l):
                // Only directories belong in a tree.
                children[path] = l.entries.filter(\.isDir)
                failed[path] = nil
            case .refused(let why), .unreachable(let why):
                failed[path] = why
            case .unauthorized:
                failed[path] = "Token rejected"
            }
            loading.remove(path)
        }
    }
}

/// The recursive tree view.
///
/// `DisclosureGroup(isExpanded:)` rather than `OutlineGroup`: OutlineGroup's
/// `children:` KeyPath needs the child array to already exist and gives no
/// expand callback, so there is nowhere to hang the lazy load. A `Binding<Bool>`
/// whose setter enqueues is exactly the hook needed.
struct DirTreeView: View {
    @ObservedObject var tree: TreeStore
    @ObservedObject var browse: BrowseStore
    /// The path this tree is rooted at.
    let root: String
    let left: Bool
    /// Reading the seedbox's folders costs seconds: nothing is read before the folders are open.
    let shown: Bool
    /// Source side only: queue this folder for transfer.
    var onAddToQueue: (Entry) -> Void = { _ in }
    /// The destination a queued folder would land in, for the menu wording.
    var destinationName: String = ""
    var onRename: (Entry) -> Void = { _ in }
    var onDelete: (Entry) -> Void = { _ in }
    var onNewFolder: (String) -> Void = { _ in }
    /// NAS side only: copy this folder straight to this Mac.
    var onDownloadToMac: ((Entry) -> Void)? = nil

    @State private var hovered: String?

    /// How far in a folder's row begins; those right under the top begin at the edge.
    private static func indent(_ depth: Int) -> CGFloat { CGFloat(max(0, depth - 1)) * 17 }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                // The top itself has no row: the heading over this names it.
                inside(root, depth: 0)
            }
            .padding(.vertical, 6).padding(FilesLayout.insets(left: left))
        }
        .background(Theme.surface)
        .onChange(of: shown, initial: true) { _, _ in open() }
        .onChange(of: root) { _, _ in
            tree.reset()
            open()
        }
    }

    private func open() {
        if shown, !tree.isLoaded(root), !tree.expanded.contains(root) { tree.toggle(root) }
    }

    /// AnyView, not `some View`: this function calls itself, and an opaque return
    /// type cannot be defined in terms of itself.
    private func node(path: String, name: String, depth: Int) -> AnyView {
        AnyView(nodeBody(path: path, name: name, depth: depth))
    }

    @ViewBuilder
    private func nodeBody(path: String, name: String, depth: Int) -> some View {
        let isOpen = tree.expanded.contains(path)
        let kids = tree.children[path]
        // A directory whose listing came back with no subdirectories loses its
        // chevron, so it stops offering an expansion that would do nothing.
        let mayExpand = kids == nil || !(kids?.isEmpty ?? true)

        VStack(alignment: .leading, spacing: 0) {
            let here = browse.path == path
            HStack(spacing: 6) {
                if mayExpand {
                    Button { tree.toggle(path) } label: {
                        Image(systemName: "chevron.right")
                            .font(.system(size: 8, weight: .semibold))
                            .rotationEffect(.degrees(isOpen ? 90 : 0))
                            .frame(width: 10, height: 21)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).accessibilityLabel((isOpen ? "Close " : "Open ") + name)
                } else {
                    Color.clear.frame(width: 10, height: 1)
                }
                Image(systemName: "folder.fill").font(.system(size: 11)).foregroundStyle(Theme.accent).accessibilityHidden(true)
                Text(name).font(.system(size: 12, weight: here ? .semibold : .regular)).lineLimit(1).truncationMode(.middle)
                    .accessibilityAddTraits(here ? [.isButton, .isSelected] : .isButton)
                    .accessibilityAction { Task { await browse.go(to: path) } }
                Spacer(minLength: 2)
            }
            .foregroundStyle(hovered == path ? Theme.orange : here ? Color.primary : Ink.dim)
            .padding(.leading, Self.indent(depth))
            .frame(height: 21)
            .contentShape(Rectangle())
            .onHover { hovered = $0 ? path : hovered == path ? nil : hovered }
            // A single click navigates the file list, matching FileZilla's tree.
            .onTapGesture { Task { await browse.go(to: path) } }
            .contextMenu {
                // Inside a volume, like the list's rows: a whole volume is not a download.
                if let onDownloadToMac, browse.backend.kind == .nas, depth >= 2 {
                    Button("Direct Download to This Mac") {
                        onDownloadToMac(Entry(name: name, path: path, isDir: true, size: nil, mtime: nil))
                    }
                    Divider()
                }
                if browse.mode == .seedbox {
                    Button(destinationName.isEmpty
                           ? "Add Folder to Queue"
                           : "Add Folder to Queue  →  \(destinationName)") {
                        onAddToQueue(Entry(name: name, path: path, isDir: true,
                                           size: nil, mtime: nil))
                    }
                    Divider()
                }
                Button(browse.mode == .seedbox ? "Open in List" : "Set as Destination") {
                    Task { await browse.go(to: path) }
                }
                Button(isOpen ? "Collapse" : "Expand") { tree.toggle(path) }
                // Gated by depth, because the relay's guards are gated by exactly the
                // same thing and an item that can only ever produce an error toast
                // should not be in the menu at all. Depth 2 means the same thing on
                // both sides, which is why one number covers both.
                //
                // Destination: depth 0 is /queue itself, the LIST of drop targets
                // rather than a target; depth 1 is a drop-target root, a whole media
                // volume ("that is a volume, not something inside one"). Creating a
                // folder INSIDE a volume is ordinary and allowed, so New Folder needs
                // one level less than the two destructive items.
                //
                // Seedbox: depth 2 is exactly MIN_SRC_DEPTH, an individual release.
                // Anything shallower is a whole level of the library and the relay
                // refuses to modify it, just as it refuses to copy it.
                //
                // Verified against the live relay at each depth rather than read off
                // the guard source.
                if depth >= 2 {
                    Button("Rename…") {
                        onRename(Entry(name: name, path: path, isDir: true,
                                       size: nil, mtime: nil))
                    }
                }
                if browse.mode == .destinations, depth >= 1 {
                    Button("New Folder…") { onNewFolder(path) }
                }
                if depth >= 2 {
                    Divider()
                    Button("Delete…", role: .destructive) {
                        onDelete(Entry(name: name, path: path, isDir: true,
                                       size: nil, mtime: nil))
                    }
                }
                Divider()
                Button("Refresh") { tree.refresh(path) }
                Button("Copy Path") {
                    let pb = NSPasteboard.general
                    pb.clearContents()
                    pb.setString(path, forType: .string)
                }
            }

            if isOpen { inside(path, depth: depth) }
        }
        .animation(.easeInOut(duration: 0.18), value: isOpen)
    }

    /// The folders in one, or that they are being read, or why they can't be.
    @ViewBuilder private func inside(_ path: String, depth: Int) -> some View {
        if tree.loading.contains(path) {
            Text("Reading\u{2026}").foregroundStyle(Ink.faint).modifier(TreeNote(indent: Self.indent(depth + 1)))
        } else if let why = tree.failed[path] {
            HStack(spacing: 12) {
                Text(why).foregroundStyle(Theme.orange).help(why)
                PlainAction("Try Again") { tree.refresh(path) }.fixedSize()
            }
            .modifier(TreeNote(indent: Self.indent(depth + 1)))
        } else if let folders = tree.children[path] {
            ForEach(folders) { node(path: $0.path, name: $0.name, depth: depth + 1) }
        }
    }
}

private struct TreeNote: ViewModifier {
    let indent: CGFloat
    func body(content: Content) -> some View {
        content.font(.system(size: 12)).lineLimit(1).truncationMode(.tail).padding(.leading, indent + 16).frame(height: 21)
    }
}
