import SwiftUI

/// The list of one side, or what search or the favorites show in its place, and what it adds up to.
/// The heading over it and the folders between them are parts of their own: see FilesLayout.
struct BrowsePane: View {
    @ObservedObject var browse: BrowseStore
    let left: Bool
    var connected: Bool = true
    /// How far each running transfer is, by what it copies.
    var copying: [String: Int] = [:]
    var onAddToQueue: ([Entry]) -> Void = { _ in }
    var destinationName: String = ""
    var onRename: (Entry) -> Void = { _ in }
    var onDelete: ([Entry]) -> Void = { _ in }
    var onNewFolder: () -> Void = { }
    var onQueueRenamed: (Entry, String) -> Void = { _, _ in }
    var onBulkRename: ([Entry]) -> Void = { _ in }
    var onReplace: (Entry) -> Void = { _ in }
    var replacingName: String? = nil
    var onReplaceWith: (Entry) -> Void = { _ in }
    var onMoveToFolder: ([Entry]) -> Void = { _ in }
    var onDownloadToMac: (([Entry]) -> Void)? = nil
    var onSetCategory: ((Entry, FileTags.Category) -> Void)? = nil
    var isFavorite: (String) -> Bool = { _ in false }
    var onToggleFavorite: (Entry) -> Void = { _ in }
    var onFavoriteCurrentFolder: () -> Void = { }
    /// nil leaves this pane exactly as it was before favorites existed.
    var favorites: FavoritesStore? = nil
    /// A VALUE, not read off `favorites`, for the same reason as `searchActive`.
    var favoritesActive: Bool = false
    var onPickFavorite: (Favorite) -> Void = { _ in }
    /// nil leaves this pane exactly as it was before search existed.
    var search: SearchStore? = nil
    /// Passed as a VALUE, not read off `search`. SwiftUI compares a view's stored
    /// properties to decide whether to re-run its body, and an unchanged class
    /// reference counts as unchanged — so branching on `search.active` directly
    /// meant the pane never noticed search mode being entered or left.
    var searchActive: Bool = false
    var onPickResult: (Entry) -> Void = { _ in }
    /// Set after picking a search result, so the table can scroll to it.
    var reveal: String? = nil
    /// Rows dragged here from the other pane.
    var onDropPaths: (([String], _ into: String) -> Void)? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Over the list it is about, which stays: a folder that can't be read again keeps its last rows.
            if let error = browse.error, !browse.entries.isEmpty, !searchActive, !favoritesActive {
                Text(error).font(.system(size: 12)).foregroundStyle(Theme.orange).fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 7).padding(FilesLayout.insets(left: left))
                Rule()
            }
            content
            if let search, searchActive {
                SearchStatusLine(search: search, left: left)
            } else if let favorites, favoritesActive {
                FavoritesStatusLine(favorites: favorites, left: left)
            } else {
                ListStatusLine(browse: browse, connected: connected, left: left)
            }
        }
        .background(Theme.surface)
    }

    @ViewBuilder
    private var content: some View {
        if let search, searchActive {
            SearchPane(search: search, left: left, onPick: onPickResult)
        } else if let favorites, favoritesActive {
            FavoritesPane(favorites: favorites, left: left, onPick: onPickFavorite)
        } else if let error = browse.error, browse.entries.isEmpty {
            // A failed listing must offer a way out.
            PaneNote(error, needsOwner: true, actions: [("Try Again", { Task { await browse.reload() } })]
                + (browse.canGoUp ? [("Enclosing Folder", { Task { await browse.goUp() } })] : []))
        } else {
            ZStack(alignment: .top) {
                FileTable(browse: browse,
                          left: left,
                          copying: copying,
                          paneKey: browse.mode == .seedbox ? "source" : "dest",
                          onAddToQueue: onAddToQueue,
                          destinationName: destinationName,
                          onRename: onRename,
                          onDelete: onDelete,
                          onNewFolder: onNewFolder,
                          onQueueRenamed: onQueueRenamed,
                          onBulkRename: onBulkRename,
                          onReplace: onReplace,
                          replacingName: replacingName,
                          onReplaceWith: onReplaceWith,
                          onMoveToFolder: onMoveToFolder,
                          onDownloadToMac: onDownloadToMac,
                          onSetCategory: onSetCategory,
                          isFavorite: isFavorite,
                          onToggleFavorite: onToggleFavorite,
                          onFavoriteCurrentFolder: onFavoriteCurrentFolder,
                          reveal: reveal,
                          onDropPaths: onDropPaths)
                if browse.loading && browse.entries.isEmpty {
                    ProgressView().controlSize(.small)
                        .frame(maxWidth: .infinity).padding(.top, FileColumns.head + 24)
                }
            }
        }
    }
}
