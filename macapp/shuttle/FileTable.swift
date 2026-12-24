import SwiftUI
import UniformTypeIdentifiers

// MARK: - Column helpers

extension Entry {
    var sizeLabel: String {
        // FileZilla leaves the size cell blank for directories; so does this.
        guard !isDir, let size else { return "" }
        return humanBytes(size)
    }

    var kindLabel: String {
        if isDir { return "Folder" }
        let ext = (name as NSString).pathExtension
        guard !ext.isEmpty else { return "File" }
        if let t = UTType(filenameExtension: ext), let d = t.localizedDescription {
            return d
        }
        return ext.uppercased() + " file"
    }

    /// Sort keys. Directories carry -1 so they never interleave by size.
    var sortSize: Int64 { isDir ? -1 : (size ?? 0) }
    var sortDate: Double { mtime ?? 0 }
    var sortName: NaturalName { NaturalName(name) }
    var sortKind: NaturalName { NaturalName(kindLabel) }
}

/// What is dragged to a side goes into the folder under the pointer, or into the one the side shows.
enum FilesDrop {
    /// Nil where letting go does nothing: on the side it came from, in the folder it is in already, and in itself.
    static func target(row: Entry?, dragged: [String], shown: String) -> String? {
        let into = row.flatMap { $0.isDir && $0.name != ".." ? $0.path : nil } ?? shown
        let nowhere = dragged.contains { path in
            [shown, into].contains((path as NSString).deletingLastPathComponent) || into == path || into.hasPrefix(path + "/")
        }
        return nowhere ? nil : into
    }
}

/// A name that sorts the way Finder sorts, wrapped so it can still be reached
/// through a KeyPathComparator and keep the table's comparator array homogeneous.
///
/// Swift's `<` on String compares Unicode scalars, which is wrong twice over for
/// filenames. Measured on a real episode listing:
///
///   plain `<`      Episode 1 | Episode 10 | Episode 11 | Episode 2 | Episode 20 | Episode 3
///   this           Episode 1 | Episode 2 | Episode 3 | Episode 10 | Episode 11 | Episode 20
///
/// It also folds case, so `ep01`, `EP02` and `Ep10` group together instead of every
/// lowercase name being stranded after every uppercase one. `.numeric` alone fixes the
/// digits but not the case; localizedStandardCompare is what Finder itself uses.
struct NaturalName: Comparable {
    let value: String
    init(_ value: String) { self.value = value }

    static func < (a: NaturalName, b: NaturalName) -> Bool {
        a.value.localizedStandardCompare(b.value) == .orderedAscending
    }

    static func == (a: NaturalName, b: NaturalName) -> Bool {
        a.value.localizedStandardCompare(b.value) == .orderedSame
    }
}

// MARK: - The table

/// FileZilla-style file list: sortable, resizable, reorderable columns, with
/// directories pinned above files and a ".." row pinned above everything.
struct FileTable: View {
    @ObservedObject var browse: BrowseStore
    let left: Bool
    /// How far each running transfer is, by what it copies.
    var copying: [String: Int] = [:]
    /// Distinguishes the two panes' persisted column layouts.
    let paneKey: String
    /// Source pane only: queue these for transfer. Empty on the destination side.
    var onAddToQueue: ([Entry]) -> Void = { _ in }
    /// The destination the source pane would send to, for the menu item's wording.
    var destinationName: String = ""
    /// NAS side only: ask to rename this item.
    var onRename: (Entry) -> Void = { _ in }
    var onDelete: ([Entry]) -> Void = { _ in }
    var onNewFolder: () -> Void = { }
    var onQueueRenamed: (Entry, String) -> Void = { _, _ in }
    var onBulkRename: ([Entry]) -> Void = { _ in }
    /// NAS side only: arm this item to be replaced by something from the seedbox.
    var onReplace: (Entry) -> Void = { _ in }
    /// The name of the armed NAS item, when there is one. Seedbox side only: it is
    /// what lets that pane offer "Replace <that>" on the item doing the replacing.
    var replacingName: String? = nil
    var onReplaceWith: (Entry) -> Void = { _ in }
    /// NAS side only: move these into a folder here, existing or new.
    var onMoveToFolder: ([Entry]) -> Void = { _ in }
    /// NAS side only: copy these straight to this Mac.
    var onDownloadToMac: (([Entry]) -> Void)? = nil
    /// The Category column's change: give a seedbox torrent this category, move a NAS
    /// item into its folder, or send a Mac item to it.
    var onSetCategory: ((Entry, FileTags.Category) -> Void)? = nil
    /// Whether a path is already saved, so the menu item can say which way it goes
    /// rather than making you find out by clicking.
    var isFavorite: (String) -> Bool = { _ in false }
    var onToggleFavorite: (Entry) -> Void = { _ in }
    var onFavoriteCurrentFolder: () -> Void = { }
    /// A row to scroll into view once it exists — how a picked search result is
    /// actually shown rather than merely selected.
    var reveal: String? = nil
    /// Rows dropped here from the other pane, by path, and the folder they go into: the one
    /// under the pointer, or the one this pane shows. The owner decides what the paths are; a
    /// drag from another app matches nothing there and is ignored.
    var onDropPaths: (([String], _ into: String) -> Void)? = nil

    @State private var sortOrder = [KeyPathComparator(\Entry.sortName)]
    @State private var over: ListDrop.Over?
    @State private var ground = ListDrop.Ground()
    @State private var customization = TableColumnCustomization<Entry>()
    @State private var loadedCustomization = false
    @State private var narrow = false
    @ObservedObject private var tags = FileTags.shared

    private var defaultsKey: String { "shuttle.table.columns.\(paneKey)" }

    /// Directories first, then the user's chosen sort. FileZilla's
    /// "Prioritize directories" default, and it also stops a header click from
    /// fighting api.py's own dirs-first ordering.
    /// FileZilla pins ".." to row 0. It has to live INSIDE the table (rendering it
    /// above the table put it above the column header, which looked detached), so it
    /// is synthesised here and forced first past any sort order.
    private var parentEntry: Entry? {
        guard browse.canGoUp else { return nil }
        let up = (browse.path as NSString).deletingLastPathComponent
        return Entry(name: "..", path: up.isEmpty ? "/" : up,
                     isDir: true, size: nil, mtime: nil)
    }

    private var rows: [Entry] {
        let ordered = browse.visibleEntries.sorted(using: sortOrder)
        // Partitioned, not sorted a second time. The old second `sorted` returned
        // false for same-kind pairs and relied on that preserving the first sort's
        // order — but Swift's sort is introsort and is NOT documented as stable, so
        // that only held because small arrays fall back to insertion sort. `filter`
        // does guarantee order, and it is O(n) rather than another O(n log n) pass
        // over a comparator that is now considerably more expensive.
        let sorted = ordered.filter(\.isDir) + ordered.filter { !$0.isDir }
        return (parentEntry.map { [$0] } ?? []) + sorted
    }

    private func isParent(_ e: Entry) -> Bool { e.name == ".." }

    /// Where the revealed row sits in the CURRENT sort, or nil when it is not here.
    private var revealRow: Int? {
        guard let reveal else { return nil }
        return rows.firstIndex { $0.path == reveal }
    }

    var body: some View {
        VStack(spacing: 0) {
            Table(of: Entry.self, selection: $browse.selection,
                  sortOrder: $sortOrder, columnCustomization: shownColumns) {
                TableColumn("Name", sortUsing: KeyPathComparator(\Entry.sortName)) { e in
                    NameCell(e).help(isParent(e) ? "Enclosing folder" : tip(e))
                }
                .width(min: least("Name"), ideal: ideal("Name"))
                // Permanently first and visible, like FileZilla's `fixed` column flag.
                .disabledCustomizationBehavior([.visibility, .reorder])
                .customizationID("name")

                TableColumn("Size", sortUsing: KeyPathComparator(\Entry.sortSize)) { e in small(e.sizeLabel, .trailing) }
                    .width(min: least("Size"), ideal: ideal("Size"), max: 100)
                    .alignment(.trailing)
                    .customizationID("size")

                TableColumn("Category") { e in categoryCell(e) }
                    .width(min: CategoryMark.narrowest(tags.library?.categories ?? []), ideal: ideal("Category"), max: 260)
                    .customizationID("category")

                TableColumn("Type", sortUsing: KeyPathComparator(\Entry.sortKind)) { e in small(e.kindLabel, .leading) }
                    .width(min: least("Type"), ideal: ideal("Type"), max: 260)
                    // Hidden by default: it is what lets a pane stay usable at 330pt.
                    .defaultVisibility(.hidden)
                    .customizationID("kind")

                TableColumn("Changed", sortUsing: KeyPathComparator(\Entry.sortDate)) { e in
                    small(FilesWords.changed(e.mtime), .trailing).help(isParent(e) ? "" : tip(e))
                }
                .width(min: least("Changed"), ideal: ideal("Changed"), max: 120)
                .alignment(.trailing)
                .customizationID("modified")
            } rows: {
                // Every row but ".." can be dragged to the other pane. Dragging one of
                // several selected rows takes them all, as Finder does.
                ForEach(rows) { e in
                    TableRow(e)
                        .itemProvider { isParent(e) ? nil : NSItemProvider(object: e.path as NSString) }
                }
            }
            // Alternating backgrounds are OFF entirely. They paint their banding across
            // the whole scroll area, not just occupied rows, so a short listing showed
            // a stack of grey phantom rows below the real ones that read as a broken
            // skeleton loader. Finder still stripes; Transmit and ForkLift do not, and
            // without it the pane reads as one clean surface. Hover and selection
            // carry row tracking on their own.
            .background(TableRowScroller(row: revealRow))
            .background(ColumnFit(key: "shuttle.table.widths.\(paneKey)", columns: (anyCategory ? 1 : 0) + (narrow ? 0 : 2)))
            .tableStyle(.inset(alternatesRowBackgrounds: false))
            .environment(\.defaultMinListRowHeight, FileColumns.row)
            .scrollContentBackground(.hidden)
            // The rows' text stands under the heading's; the list has some room of its own beside it.
            .padding(.leading, FilesLayout.insets(left: left).leading - FileColumns.side)
            .padding(.trailing, FilesLayout.insets(left: left).trailing - FileColumns.side)
            .overlay(alignment: .top) { Rule().padding(.top, FileColumns.head - 1).allowsHitTesting(false) }
            .background(ShuttleTheme.listFill)
            .onGeometryChange(for: Bool.self) { $0.size.width < FileColumns.narrow } action: { narrow = $0 }
            .overlay {
                if browse.visibleEntries.isEmpty && !browse.loading { nothing }
            }
            .contextMenu(forSelectionType: String.self) { paths in
                // Right-clicking a row outside the selection passes just that row,
                // which is FileZilla's behaviour too. Bulk rename needs the SAME set
                // in drawing order, so it is resolved separately rather than
                // reordering everything else.
                rowMenu(for: resolve(paths), ordered: resolveOrdered(paths))
            } primaryAction: { paths in
                // FileZilla's two double-click actions, both of them:
                // "Dir doubleclick action = Enter directory" and
                // "File doubleclick action = add to queue".
                if paths.count == 1, let p = paths.first,
                   p == parentEntry?.path, browse.canGoUp {
                    Task { await browse.goUp() }
                    return
                }
                let items = resolve(paths)
                if items.count == 1, let e = items.first, e.isDir {
                    Task { await browse.open(e) }
                    return
                }
                // Files queue. Source side only: the destination pane's contents
                // are already home and there is nowhere to send them. A mixed
                // selection queues the files and leaves the folders — opening one
                // of several would not be a meaningful answer either.
                let files = items.filter { !$0.isDir }
                if !files.isEmpty, browse.mode == .seedbox {
                    onAddToQueue(files)
                }
            }
            .onAppear(perform: loadCustomization)
            // The key follows the filesystem this pane shows, which can change under
            // it (seedbox, NAS, this Mac). Loaded only once, the old layout used to
            // stay up and then be saved under the new key.
            .onChange(of: defaultsKey) { _, _ in
                loadedCustomization = false
                customization = TableColumnCustomization<Entry>()
                loadCustomization()
            }
            .onChange(of: customization) { _, new in save(new) }
            // Right-clicking empty space below the rows, like FileZilla.
            .contextMenu { backgroundMenu }
            .background(ListDrop.GroundView(ground: ground))
            .onDrop(of: [.utf8PlainText], delegate: ListDrop(rows: rows, shown: browse.path, ground: ground, over: $over, send: onDropPaths))
            // Around the folder under the pointer, or around the whole list.
            .overlay(alignment: .topLeading) {
                if let over, over.into != nil {
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .strokeBorder(Color.accentColor, lineWidth: 2)
                        .frame(width: over.row?.width, height: over.row?.height)
                        .offset(x: over.row?.minX ?? 0, y: over.row?.minY ?? 0)
                        .allowsHitTesting(false)
                }
            }
        }
    }

    /// Resolves against the REAL entries, so ".." can never end up in a selection
    /// or be handed to the enqueue path.
    private func resolve(_ paths: Set<String>) -> [Entry] {
        browse.visibleEntries.filter { paths.contains($0.path) }
    }

    /// The selection in the order the table is currently DRAWING it, which is what
    /// sequential numbering has to follow — number by `resolve`'s order and the items
    /// come out numbered by the relay's listing order, not the one on screen.
    ///
    /// Deliberately additive: `resolve` keeps its own order because Send's
    /// predictability is defined against it. The `!isParent` filter is not optional —
    /// `rows` carries the synthesised ".." entry, which must never reach a rename.
    private func resolveOrdered(_ paths: Set<String>) -> [Entry] {
        rows.filter { !isParent($0) && paths.contains($0.path) }
    }

    @ViewBuilder private var nothing: some View {
        if !browse.entries.isEmpty {
            PaneNote("Nothing here has \u{201C}\(browse.filter.trimmingCharacters(in: .whitespaces))\u{201D} in its name.")
        } else {
            PaneNote("This folder is empty.", browse.mode == .destinations ? "Send something here from the left." : "")
        }
    }

    // MARK: - The columns

    private func least(_ column: String) -> CGFloat { FileColumns.least[column] ?? 0 }
    private func ideal(_ column: String) -> CGFloat { FileColumns.ideal[column] ?? 0 }

    private func small(_ text: String, _ side: Alignment) -> some View {
        Text(text).font(.system(size: 11.5)).monospacedDigit().foregroundStyle(Ink.dim).lineLimit(1).frame(maxWidth: .infinity, alignment: side)
    }

    private func tip(_ e: Entry) -> String {
        e.name + (e.mtime == nil ? "" : "\nChanged " + FilesWords.changedInFull(e.mtime))
    }

    private var anyCategory: Bool { browse.entries.contains { tags.tag(for: $0, on: browse.kind) != nil } }

    /// The owner's choice of columns. Where nothing was chosen, Category is left out while no row has one, and the date
    /// in a narrow side; that isn't the owner's choice, so it isn't kept.
    private var shownColumns: Binding<TableColumnCustomization<Entry>> {
        let without = [anyCategory ? nil : "category", narrow ? "modified" : nil].compactMap { $0 }.filter { customization[visibility: $0] == .automatic }
        return Binding(get: {
            var c = customization
            for id in without { c[visibility: id] = .hidden }
            return c
        }, set: { new in
            var c = new
            for id in without where c[visibility: id] == .hidden { c[visibility: id] = .automatic }
            customization = c
        })
    }

    /// The parent folder's name carrying this file's extension, or nil when there
    /// is nothing useful to take. Nil for a file sitting directly in the source
    /// root, where the parent is the root itself and naming a film after it would
    /// be worse than leaving it alone.
    private func parentFolderName(for entry: Entry) -> String? {
        let parent = (entry.path as NSString).deletingLastPathComponent
        guard parent != browse.rootPath, parent != "/" else { return nil }
        let folder = (parent as NSString).lastPathComponent
        guard !folder.isEmpty, folder != "." else { return nil }
        let ext = (entry.name as NSString).pathExtension
        return ext.isEmpty ? folder : folder + "." + ext
    }

    /// Whether the rows in this pane are deep enough for the relay to act on them.
    ///
    /// The same rule DirTreeView applies by node depth, expressed in the pane's own
    /// terms: the rows are one level below `browse.path`, so they are actionable
    /// exactly when the pane itself is at least one level inside its root.
    ///
    /// Destination: `/queue` is the LIST of drop targets, not a target, so its rows
    /// are whole media volumes — validate_rename and validate_delete refuse them
    /// ("that is a volume, not something inside one") and validate_mkdir refuses
    /// `/queue` as a parent. Source: the relay refuses anything shallower than an
    /// individual release (MIN_SRC_DEPTH = 2 under /seedbox), so at the seedbox root
    /// the rows are library levels rather than releases. Both boundaries were checked
    /// against the live relay, not read off the guard source.
    private var rowsAreActionable: Bool {
        let base = browse.backend.actionableBase
        guard browse.path.hasPrefix(base) else { return false }
        return !browse.path.dropFirst(base.count).split(separator: "/").isEmpty
    }

    @ViewBuilder
    private func rowMenu(for items: [Entry], ordered: [Entry] = []) -> some View {
        if items.isEmpty {
            backgroundMenu
        } else {
            // From the NAS, wherever the panes point: one step to this Mac.
            if let onDownloadToMac, browse.backend.kind == .nas, rowsAreActionable {
                Button("Direct Download to This Mac") { onDownloadToMac(items) }
                Divider()
            }
            if browse.mode == .seedbox, rowsAreActionable {
                Button(addLabel(items)) { onAddToQueue(items) }
                // Movies whose useful metadata lives on the folder, not the file:
                // Some.Film.2024.2160p.BluRay-GROUP/movie.mkv. Offered for one file
                // at a time — two files in the same folder would both want the same
                // name — and only when there is a real parent to take a name from.
                if items.count == 1, let e = items.first, !e.isDir,
                   let renamed = parentFolderName(for: e) {
                    Button("Rename to Parent Folder Name") {
                        onQueueRenamed(e, renamed)
                    }
                }
                // Only while something on the NAS is armed. Naming the target in
                // the item is the point: it is the last chance to notice you are
                // about to delete the wrong thing.
                if let replacingName, items.count == 1, let e = items.first {
                    Button("Replace “\(replacingName)”") { onReplaceWith(e) }
                }
                Divider()
            }
            if items.count == 1, let e = items.first, e.isDir {
                Button(browse.mode == .seedbox ? "Enter Directory" : "Set as Destination") {
                    Task { await browse.open(e) }
                }
            }
            // Delete works on both sides; the relay deletes on the seedbox over rclone.
            // Rename does not: the relay refuses it there, because the name is what
            // the client seeding those files tracks. One seedbox item still gets a
            // Rename, which copies it to the other pane under the new name; several get no bulk rename on the seedbox, since
            // every one of them would be refused. New Folder stays destination-only
            // too -- the relay has no seedbox mkdir.
            if rowsAreActionable {
                if items.count == 1, let e = items.first {
                    Button("Rename…") { onRename(e) }
                } else if items.count > 1, browse.mode == .destinations {
                    Button("Rename \(items.count) Items…") { onBulkRename(ordered) }
                }
                if browse.mode == .destinations {
                    Button("New Folder…") { onNewFolder() }
                    // Just "Move": the sheet browses, so the destination is not
                    // necessarily a folder here, and naming one in the menu item
                    // would describe only the narrowest thing it does.
                    Button("Move…") { onMoveToFolder(items) }
                    // One item only: replacing is a swap, and "replace these six
                    // with that one" has no sensible meaning.
                    if items.count == 1, let e = items.first {
                        Button("Replace…") { onReplace(e) }
                    }
                }
                Divider()
                Button(items.count == 1
                       ? "Delete…"
                       : "Delete \(items.count) Items…", role: .destructive) {
                    onDelete(items)
                }
            }
            if items.count == 1 { Divider() }
            // A torrent's folder or file: the same torrent in qBittorrent's own list.
            if browse.backend.kind == .seedbox, items.count == 1,
               let t = SeedboxLink.shared.torrent(owning: items[0].path), let show = SeedboxLink.shared.actions?.show {
                Button("Show in qBittorrent") { show(t.name) }
            }
            if items.count == 1, tags.library != nil {
                categoryRowItems(items[0])
            }
            if items.count == 1, let e = items.first {
                Button(isFavorite(e.path) ? "Remove from Favorites" : "Add to Favorites") {
                    onToggleFavorite(e)
                }
            }
            Button(items.count == 1 ? "Copy Path" : "Copy \(items.count) Paths") {
                copy(items.map(\.path))
            }
            Divider()
            backgroundMenu
        }
    }

    @ViewBuilder
    private var backgroundMenu: some View {
        Button("Refresh") { Task { await browse.reload() } }
        if browse.canGoUp {
            Button("Enclosing Folder") { Task { await browse.goUp() } }
        }
        Button(isFavorite(browse.path)
               ? "Remove This Folder from Favorites"
               : "Add This Folder to Favorites") { onFavoriteCurrentFolder() }
        Button("Copy Current Path") { copy([browse.path]) }
    }

    // MARK: - The Category column

    @ViewBuilder
    private func categoryCell(_ e: Entry) -> some View {
        if let tag = tags.tag(for: e, on: browse.kind) {
            CategoryMark(tag: tag, percent: copying[e.path])
                .help(CategoryMark.whole(tag) + "\n" + origin(tag))
                .contextMenu { tagMenu(e, tag) }
        }
    }

    /// Right-clicking a row's tag.
    @ViewBuilder
    private func tagMenu(_ e: Entry, _ tag: FileTags.Tag) -> some View {
        Text(origin(tag))
        showItems(e, tag)
        if !tag.automatic, !tag.folder, onSetCategory != nil, canRecategorize(e) {
            Divider()
            changeItems(e, tag)
        }
    }

    /// The same, in the row's own menu.
    @ViewBuilder
    private func categoryRowItems(_ e: Entry) -> some View {
        let tag = tags.tag(for: e, on: browse.kind)
        showItems(e, tag)
        if tag?.automatic != true, tag?.folder != true, onSetCategory != nil, canRecategorize(e) {
            Menu("Category") {
                if let tag {
                    Text(origin(tag))
                    Divider()
                }
                changeItems(e, tag)
            }
        }
        Divider()
    }

    /// The NAS's volumes and category folders stay where they are; on the Mac anything
    /// can be sent.
    private func canRecategorize(_ e: Entry) -> Bool {
        switch browse.kind {
        case .mac: return true
        case .nas: return rowsAreActionable && !tags.holdsCategoryFolder(e.path)
        case .seedbox: return rowsAreActionable
        }
    }

    @ViewBuilder
    private func showItems(_ e: Entry, _ tag: FileTags.Tag?) -> some View {
        if let tag, tag.kind == "tv", tags.canFollow {
            // An ended show has nothing left to follow: only its page is offered.
            if tag.show?.ended != true {
                if let show = tag.show, show.following {
                    Button("Unfollow \(show.title)") { tags.unfollow(show) }
                } else if !tag.automatic, let name = tag.show?.title ?? tag.showName, !name.isEmpty {
                    Button("Follow \(name)") { tags.follow(tag) }
                }
            }
        }
        if let page = tags.page(for: e, on: browse.kind) {
            Button({ if case .title(_, let film) = page { return FileTags.pageLabel(film: film) } else { return FileTags.pageLabel(film: false) } }()) { tags.open(page) }
        }
        if let tag, tag.kind == "tv", tags.canFollow, tags.canBring(tag) {
            Button("Bring to NAS") { tags.bringToNAS(tag) }
        }
    }

    @ViewBuilder
    private func changeItems(_ e: Entry, _ tag: FileTags.Tag?) -> some View {
        if let lib = tags.library, let onSetCategory {
            ForEach(FileTags.offered(lib, for: e, current: tag?.category, made: browse.kind == .nas && FileTags.title(at: e.path)?.made == true)) { c in
                let target = changeTarget(e, c)
                Button(target.label) { onSetCategory(e, c) }.disabled(!target.possible)
            }
        }
    }

    /// What choosing a category does here, in so many words.
    private func changeTarget(_ e: Entry, _ c: FileTags.Category) -> (label: String, possible: Bool) {
        switch browse.kind {
        case .seedbox:
            guard let t = SeedboxLink.shared.torrent(owning: e.path) else {
                return ("\(c.shown): not part of a torrent", false)
            }
            guard !tags.copying(t.hash) else { return ("\(c.shown): wait until its copy to the NAS finishes", false) }
            guard !c.folders.isEmpty else {
                return ("Move into \(c.shown) (no NAS folder yet, so nothing is copied)", true)
            }
            let then = !c.removeAfter ? ""
                : c.superseedSeconds.map { ", then removes it from the seedbox after \(FileTags.span($0)) of superseeding" }
                    ?? ", then removes it from the seedbox"
            return ("Move into \(c.shown): " + (t.finished ? "copies to the NAS now" : "copies to the NAS when it finishes")
                    + then, true)
        case .nas:
            guard let f = FileTags.sameVolume(c, as: e.path) else {
                return ("\(c.shown) has no folder on \(FileTags.volumeName(e.path))", false)
            }
            return ("Move into \(c.shown) on \(FileTags.volumeName(f))\u{2026}", true)
        case .mac:
            guard let f = tags.roomiest(c) else { return ("\(c.shown) has no NAS folder yet", false) }
            return ("Send to the NAS\u{2019}s \(c.shown) folder on \(FileTags.volumeName(f))", true)
        }
    }

    /// Where the tag comes from: the folder it is in.
    private func origin(_ tag: FileTags.Tag) -> String {
        if tag.folder {
            switch (browse.kind, tag.kind) {
            case (.seedbox, "apart") where tag.label == QBSeeding.category:
                return "Seeding\u{2019}s folder: torrents wait out their superseeding here once copied"
            case (.seedbox, "apart"):
                return "\(tag.label)\u{2019}s folder: torrents put out of sight; each keeps its own category"
            case (.seedbox, _) where tag.automatic:
                return "Automatic\u{2019}s folder: its downloads, which it takes to their shows\u{2019} folders"
            case (.seedbox, _):
                return "The \(tag.label) category\u{2019}s folder: qBittorrent keeps its torrents here"
            default:
                return "The \(tag.label) category\u{2019}s folder on \(FileTags.volumeName(tag.place))"
            }
        }
        let folder = (tag.place as NSString).lastPathComponent
        let where_ = browse.kind == .seedbox
            ? "the seedbox\u{2019}s \(folder) folder"
            : "\(FileTags.volumeName(tag.place))\u{2019}s \(folder) folder"
        if tag.automatic { return "In \(where_): Automatic\u{2019}s, so it goes to its show\u{2019}s folder by itself" }
        return (tag.inherited ? "Inside " : "In ") + where_
    }

    private func addLabel(_ items: [Entry]) -> String {
        let what: String
        if items.count == 1 {
            what = items[0].isDir ? "Folder" : "File"
        } else {
            what = "\(items.count) Items"
        }
        return destinationName.isEmpty
            ? "Add \(what) to Queue"
            : "Add \(what) to Queue  →  \(destinationName)"
    }

    private func copy(_ paths: [String]) {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(paths.joined(separator: "\n"), forType: .string)
    }

    // TableColumnCustomization is Codable but @AppStorage cannot hold it directly,
    // so it round-trips through JSON in UserDefaults under a per-pane key.
    private func loadCustomization() {
        guard !loadedCustomization else { return }
        loadedCustomization = true
        guard let data = UserDefaults.standard.data(forKey: defaultsKey),
              let v = try? JSONDecoder().decode(TableColumnCustomization<Entry>.self, from: data)
        else { return }
        customization = v
    }

    private func save(_ v: TableColumnCustomization<Entry>) {
        guard let data = try? JSONEncoder().encode(v) else { return }
        UserDefaults.standard.set(data, forKey: defaultsKey)
    }
}

// MARK: - Under a list, and in its place

/// The last line of a side.
struct PaneFooter: View {
    let text: String
    let left: Bool

    var body: some View {
        VStack(spacing: 0) {
            Rule()
            Text(text).font(.system(size: 11.5)).monospacedDigit().foregroundStyle(Ink.dim).lineLimit(1)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
                .padding(FilesLayout.insets(left: left))
        }
        .frame(height: FilesLayout.footer)
    }
}

/// What a side says when it has no rows to show, and what can be done about it.
struct PaneNote: View {
    let text: String
    let more: String
    let needsOwner: Bool
    let actions: [(title: String, run: () -> Void)]

    init(_ text: String, _ more: String = "", needsOwner: Bool = false, actions: [(title: String, run: () -> Void)] = []) {
        (self.text, self.more, self.needsOwner, self.actions) = (text, more, needsOwner, actions)
    }

    var body: some View {
        VStack(spacing: 5) {
            Text(text).font(.system(size: 12.5)).foregroundStyle(needsOwner ? Theme.orange : Ink.dim)
            if !more.isEmpty { Text(more).font(.system(size: 12)).foregroundStyle(Ink.faint) }
            if !actions.isEmpty {
                HStack(spacing: 18) { ForEach(actions.indices, id: \.self) { i in PlainAction(actions[i].title, action: actions[i].run) } }.padding(.top, 5)
            }
        }
        .multilineTextAlignment(.center)
        .lineLimit(5)
        // The width is what bounds the height: while the split is being sized a text can be offered next to none, and
        // would then ask for a height that grows the window past the screen.
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: 260)
        .padding(.horizontal, 18)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

// MARK: - Status line

/// What the list holds, or what is chosen in it.
struct ListStatusLine: View {
    @ObservedObject var browse: BrowseStore
    let connected: Bool
    let left: Bool

    var body: some View { PaneFooter(text: text, left: left) }

    var text: String {
        guard connected else { return "Not connected." }

        let selected = browse.selectedEntries
        if !selected.isEmpty { return FilesWords.chosen(selected) }
        // Past the limit the counts would be wrong.
        if let total = browse.truncatedTotal { return FilesWords.cut(shown: browse.entries.count, of: total) }
        return FilesWords.footer(folders: browse.dirCount, files: browse.fileCount, bytes: browse.byteTotal)
    }
}


/// Rows dragged over the list. The list as a whole takes them and looks which row is under the pointer: with targets of the rows'
/// own, the system's table would keep every drag for itself, also the ones that belong to none of them.
private struct ListDrop: DropDelegate {
    /// Where the pointer is: the folder that would get it, and that folder's row, or no row when it is the one the list shows.
    struct Over: Equatable { var into: String?, row: CGRect? }

    /// What the list lies on, to find its rows from, and what is being dragged over it.
    final class Ground { weak var view: NSView?; var dragged: [String] = [] }

    struct GroundView: NSViewRepresentable {
        let ground: Ground
        func makeNSView(context: Context) -> NSView { let v = NSView(); ground.view = v; return v }
        func updateNSView(_ view: NSView, context: Context) { ground.view = view }
    }

    let rows: [Entry], shown: String, ground: Ground
    @Binding var over: Over?
    let send: (([String], _ into: String) -> Void)?

    func validateDrop(info: DropInfo) -> Bool { send != nil && info.hasItemsConforming(to: [.utf8PlainText]) }

    func dropEntered(info: DropInfo) {
        ground.dragged = []
        over = under(info.location)
        paths(info) { ground.dragged = $0 }
    }

    func dropUpdated(info: DropInfo) -> DropProposal? {
        let now = under(info.location)
        if now != over { over = now }
        return DropProposal(operation: now.into == nil ? .forbidden : .copy)
    }

    func dropExited(info: DropInfo) { over = nil }

    func performDrop(info: DropInfo) -> Bool {
        let row = self.row(at: info.location)?.entry
        over = nil
        guard let send else { return false }
        paths(info) { dragged in
            if let into = FilesDrop.target(row: row, dragged: dragged, shown: shown) { send(dragged, into) }
        }
        return true
    }

    private func under(_ p: CGPoint) -> Over {
        let there = row(at: p), into = FilesDrop.target(row: there?.entry, dragged: ground.dragged, shown: shown)
        return Over(into: into, row: into == nil || into == shown ? nil : there?.place)
    }

    private func row(at p: CGPoint) -> (entry: Entry, place: CGRect)? {
        guard let view = ground.view, let table = NSTableView.near(view) else { return nil }
        func turned(_ y: CGFloat) -> CGFloat { view.isFlipped ? y : view.bounds.height - y }
        let there = table.convert(NSPoint(x: p.x, y: turned(p.y)), from: view)
        // What is behind the heads counts as visible for the table, but nobody sees it.
        var seen = table.visibleRect
        if let clip = table.enclosingScrollView?.contentView {
            seen = seen.intersection(NSRect(x: seen.minX, y: clip.bounds.minY + clip.contentInsets.top, width: seen.width, height: clip.bounds.height))
        }
        let n = seen.contains(there) ? table.row(at: there) : -1
        guard rows.indices.contains(n) else { return nil }
        let r = view.convert(table.rect(ofRow: n).intersection(seen), from: table)
        return (rows[n], CGRect(x: 4, y: view.isFlipped ? r.minY : view.bounds.height - r.maxY, width: view.bounds.width - 8, height: r.height))
    }

    private func paths(_ info: DropInfo, then: @escaping ([String]) -> Void) {
        let providers = info.itemProviders(for: [.utf8PlainText]), group = DispatchGroup()
        var paths = [String](repeating: "", count: providers.count)
        for (i, p) in providers.enumerated() {
            group.enter()
            _ = p.loadObject(ofClass: NSString.self) { obj, _ in
                if let s = obj as? String { DispatchQueue.main.async { paths[i] = s } }
                DispatchQueue.main.async { group.leave() }
            }
        }
        group.notify(queue: .main) { then(paths.filter { !$0.isEmpty }) }
    }
}

/// Scrolls the enclosing table to a row.
///
/// SwiftUI's `Table` has no scroll-to-selection, and `ScrollViewReader` does not
/// work on its rows — so selecting a search result would highlight something the
/// user cannot see whenever the folder is longer than the pane. This reaches the
/// `NSTableView` underneath and scrolls it.
private struct TableRowScroller: NSViewRepresentable {
    let row: Int?

    final class Coordinator { var last: Int? }
    func makeCoordinator() -> Coordinator { Coordinator() }
    func makeNSView(context: Context) -> NSView { NSView(frame: .zero) }

    func updateNSView(_ view: NSView, context: Context) {
        guard let row, context.coordinator.last != row else { return }
        context.coordinator.last = row
        // Next runloop turn: the reveal is set as the new listing publishes, and the
        // table has not laid out its rows yet at this point.
        DispatchQueue.main.async {
            guard let table = NSTableView.near(view), row < table.numberOfRows else { return }
            Self.centre(table, on: row)
        }
    }

    /// Puts the row in the MIDDLE of the pane, not merely on screen.
    ///
    /// `scrollRowToVisible` does the least work that satisfies "visible", so a row
    /// below the fold ends up flush against the bottom edge — technically revealed,
    /// but it reads as the last thing in the folder rather than as the thing you
    /// searched for. Centring it also shows the neighbours either side, which is
    /// most of the value of being shown where something lives.
    ///
    /// Clamped at both ends, so a row near the start or end of a folder simply sits
    /// as close to centre as the list allows instead of scrolling into blank space.
    private static func centre(_ table: NSTableView, on row: Int) {
        guard let clip = table.enclosingScrollView?.contentView else {
            table.scrollRowToVisible(row)          // no scroll view: better than nothing
            return
        }
        let rect = table.rect(ofRow: row)
        guard rect.height > 0 else { return }
        let limit = max(0, table.bounds.height - clip.bounds.height)
        var y = rect.midY - clip.bounds.height / 2
        y = min(max(0, y), limit)
        clip.scroll(to: NSPoint(x: clip.bounds.origin.x, y: y))
        table.enclosingScrollView?.reflectScrolledClipView(clip)
    }
}
