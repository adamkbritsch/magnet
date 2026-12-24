import SwiftUI

/// The list of one side, or what search or the favorites show in its place, and what it adds up to.
/// The heading over it and the folders between them are parts of their own: see FilesLayout.
struct BrowsePane: View {
    @ObservedObject var browse: BrowseStore
    let left: Bool
    var connected: Bool = true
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
    var onDropPaths: (([String]) -> Void)? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Over the list it is about, which stays: a folder that can't be read again keeps its last rows.
            if let error = browse.error, !browse.entries.isEmpty, !searchActive, !favoritesActive {
                Text(error).font(.system(size: 12)).foregroundStyle(Theme.orange).fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 7).padding(FilesLayout.insets(left: left))
                Rule()
            }
            content
            Divider().overlay(ShuttleTheme.hairline)
            if let search, searchActive {
                SearchStatusLine(search: search)
            } else if let favorites, favoritesActive {
                FavoritesStatusLine(favorites: favorites)
            } else {
                ListStatusLine(browse: browse, connected: connected)
            }
        }
        .background(Theme.surface)
    }

    @ViewBuilder
    private var content: some View {
        if let search, searchActive {
            SearchPane(search: search, onPick: onPickResult)
        } else if let favorites, favoritesActive {
            FavoritesPane(favorites: favorites, onPick: onPickFavorite)
        } else if let error = browse.error, browse.entries.isEmpty {
            failure(error)
        } else {
            ZStack(alignment: .top) {
                FileTable(browse: browse,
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
                        .frame(maxWidth: .infinity).padding(.top, 24)
                }
            }
        }
    }

    /// A failed listing must offer a way out. Without this the pane was a dead end:
    /// the only recovery was the menu bar or relaunching.
    private func failure(_ text: String) -> some View {
        VStack(spacing: 9) {
            Image(systemName: "exclamationmark.triangle")
                .font(.system(size: 22, weight: .light))
                .foregroundStyle(Theme.orange)
            Text(text)
                .font(.system(size: 11.5))
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 18)
            HStack(spacing: 8) {
                Button("Try Again") { Task { await browse.reload() } }
                if browse.canGoUp {
                    Button("Go Up") { Task { await browse.goUp() } }
                }
            }
            .controlSize(.small)
            .padding(.top, 2)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func centered(_ text: String, symbol: String) -> some View {
        VStack(spacing: 8) {
            Image(systemName: symbol)
                .font(.system(size: 22, weight: .light))
                .foregroundStyle(.tertiary)
            Text(text)
                .font(.system(size: 11.5))
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 18)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// The destination pane's footer: what will happen, and the button that does it.
/// Remaining space on the chosen destination volume, so the number that would
/// otherwise arrive as a rejection ("not enough space") is visible beforehand.
struct FreeSpaceLabel: View {
    @ObservedObject var store: RelayStore
    let destPath: String
    /// Asked instead of `store.targets` directly, so the Mac reports the volume the
    /// path is actually on rather than nothing at all — the relay has no drop target
    /// matching a local path, so the prefix search would simply find none.
    var backend: FileBackend? = nil

    var body: some View {
        if let free = backend?.freeBytes(for: destPath) ?? legacyFree {
            Text("\(humanBytes(free)) free")
                .font(.system(size: 10.5))
                .foregroundStyle(free < 20_000_000_000 ? Theme.orange : .secondary)
        }
    }

    private var legacyFree: Int64? {
        store.targets
            .first { destPath == $0.path || destPath.hasPrefix($0.path + "/") }?
            .freeBytes
    }
}

struct SendBar: View {
    /// Where the send is going, so the button says it. "Send to NAS" on a build that
    /// can also send to the Mac is a button that lies half the time.
    var destinationBackend: FileBackend? = nil
    var store: RelayStore?
    let sources: [Entry]
    let destination: String
    let enabled: Bool
    let action: () -> Void
    /// A NAS item armed to be replaced. Shown, never actioned from here: the ONLY
    /// way to perform a replace is the seedbox item's own right-click menu, which
    /// names what it would replace. This bar reports the armed state and offers a
    /// way out of it, because state that outlives a sheet and is invisible would be
    /// a trap.
    var replacing: Entry? = nil
    var onCancelReplace: () -> Void = { }

    private var sendLabel: String {
        "Send to " + (destinationBackend?.shortLabel ?? "NAS")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let replacing {
                HStack(spacing: 8) {
                    Image(systemName: "arrow.triangle.2.circlepath")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(Theme.orange)
                    Text("Replacing")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(.secondary)
                    Text(replacing.name)
                        .font(.system(size: 11, weight: .medium))
                        .lineLimit(1).truncationMode(.middle)
                    Text("— right-click what should replace it. Send is paused.")
                        .font(.system(size: 10.5))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    Spacer(minLength: 6)
                    Button("Cancel", action: onCancelReplace)
                        .buttonStyle(.plain)
                        .font(.system(size: 10.5))
                        .foregroundStyle(ShuttleTheme.accent)
                }
                .padding(.horizontal, 10)
                .padding(.top, 6)
                .padding(.bottom, 2)
            }
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(label)
                        .font(.system(size: 11.5, weight: sources.isEmpty ? .regular : .medium))
                        .foregroundStyle(sources.isEmpty ? .secondary : .primary)
                        .lineLimit(1).truncationMode(.middle)
                    // The resolved destination, so there is never ambiguity about
                    // where something lands.
                    HStack(spacing: 8) {
                        Text("into \(destination)")
                            .font(.system(size: 10.5, design: .monospaced))
                            .foregroundStyle(.secondary)
                            .lineLimit(1).truncationMode(.head)
                        if let store {
                            FreeSpaceLabel(store: store, destPath: destination,
                                           backend: destinationBackend)
                        }
                    }
                }
                Spacer()
                Button(action: action) {
                    Text(sendLabel).font(.system(size: 12, weight: .medium))
                }
                // The one primary action in the window, so it carries the icon's
                // blue as a filled button rather than a bezelled default one.
                .buttonStyle(.borderedProminent)
                .tint(ShuttleTheme.accent)
                // No ⌘↩ here. A SwiftUI shortcut is window-wide, and this window
                // also holds a browser and qBittorrent: ⌘↩ typed into either would
                // queue a transfer. ⌘↩ is Files > Send Selection instead, which only
                // acts while Files is on screen and the keyboard is not elsewhere.
                .disabled(!enabled)
            }
            .padding(.horizontal, 10)
            .padding(.top, 8)
        }
    }

    private var label: String {
        // While armed, say why the button is dead rather than leaving the user to
        // press a greyed-out Send and guess.
        if replacing != nil { return "Replace armed — use the right-click menu, or Cancel" }
        switch sources.count {
        case 0: return "Select something on the left"
        case 1: return sources[0].name
        default: return "\(sources.count) items"
        }
    }
}
