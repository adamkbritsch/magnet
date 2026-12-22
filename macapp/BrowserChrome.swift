import AppKit
import SwiftUI

// The browser's chrome, top to bottom:
//   1. the titlebar row: qBittorrent toggle, Browser | Transfer, the tabs, +, the bell
//   2. the toolbar: back, forward, reload, the address bar (with the star), the
//      blocking and route pills, open in your browser, Settings
//   3. the bookmarks bar: the home site first, then the sections of sites

/// Rows 1 and 2, with the bookmarks bar under them.
struct BrowserBar: View {
    @ObservedObject var routes: RouteStore
    @ObservedObject var tabs: TabStore
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var blocker: ContentBlocker
    @ObservedObject var settings: AppSettings
    @Binding var showSettings: Bool
    /// In the window's titlebar row, so its controls line up with the window buttons.
    let inTitlebar: Bool
    /// At the window's left edge, so it leaves room for the window buttons.
    let gutter: Bool
    let paneAxis: PaneSplit.Axis
    let onTogglePane: () -> Void
    let onToggleShuttle: () -> Void
    /// The home site as opened (possibly a mirror): where new tabs go.
    let home: URL?

    var body: some View {
        VStack(spacing: 0) {
            titlebarRow
            toolbarRow
            BookmarkBar(bookmarks: bookmarks, tabs: tabs, settings: settings, home: home,
                        showSettings: $showSettings)
        }
    }

    private var titlebarRow: some View {
        ZStack {
            Theme.chrome
            if inTitlebar { WindowDragArea() }
            HStack(spacing: 10) {
                if gutter { Color.clear.frame(width: Theme.trafficLightGutter, height: 1) }
                // qBittorrent's own interface, beside the browser in a wide window and
                // above it in a narrow one. Absent until qBittorrent's address is set.
                if settings.qbPaneAvailable {
                    let shown = settings.qbPaneVisible
                    ChromeButton(symbol: paneAxis == .horizontal
                                    ? "sidebar.left" : "rectangle.topthird.inset.filled",
                                 help: (shown ? "Hide" : "Show") + " qBittorrent (\u{2303}\u{2318}S)",
                                 isOn: shown,
                                 action: onTogglePane)
                }
                // The window's one switch, in the same place on Transfer's bar.
                ModeSwitch(files: false, onToggle: onToggleShuttle)
                TabStrip(tabs: tabs, home: home)
                // The window's top-right corner, in the same place on Transfer's bar.
                TorrentHistoryButton()
            }
            .padding(.horizontal, 12)
            .frame(height: inTitlebar ? Theme.titlebarBandHeight : Theme.barHeight)
            .frame(maxHeight: .infinity, alignment: .top)
        }
        .frame(height: Theme.barHeight)
    }

    private var toolbarRow: some View {
        let web = tabs.selected
        return ZStack(alignment: .bottom) {
            Theme.chrome
            HStack(spacing: 6) {
                ChromeButton(symbol: "chevron.left", help: "Back (\u{2318}[)", enabled: web.canGoBack) {
                    web.goBack()
                }
                ChromeButton(symbol: "chevron.right", help: "Forward (\u{2318}])", enabled: web.canGoForward) {
                    web.goForward()
                }
                ChromeButton(symbol: web.isLoading ? "xmark" : "arrow.clockwise",
                             help: web.isLoading ? "Stop" : "Reload (\u{2318}R)") {
                    web.isLoading ? web.stop() : web.reload()
                }
                AddressField(tabs: tabs, bookmarks: bookmarks, settings: settings, home: home)
                    .padding(.horizontal, 4)
                ShieldPill(blocker: blocker)
                RoutePill(routes: routes, showSettings: $showSettings)
                // The way out. Everything here goes through the NAS, so when a site
                // wants something this app deliberately will not do -- a sign-in, a
                // payment page, a download it refuses -- the answer is a real browser,
                // which reaches it directly and is built for it.
                ChromeButton(symbol: "arrow.up.forward.app", help: "Open this page in your browser") {
                    openExternally()
                }
                ChromeButton(symbol: "gearshape", help: "Settings") { showSettings = true }
            }
            .padding(.horizontal, 12)
            .frame(maxHeight: .infinity)
            if web.isLoading {
                GeometryReader { geo in
                    Rectangle().fill(Theme.accent)
                        .frame(width: geo.size.width * max(0.02, web.progress), height: 2)
                }
                .frame(height: 2)
            }
        }
        .frame(height: 36)
        .animation(.easeInOut(duration: 0.18), value: web.isLoading)
    }

    /// Hands the page to the default browser, which reaches it directly rather than
    /// through the proxy. Falls back to the home site when nothing has loaded yet --
    /// which is exactly the case where the proxy is down and this button is the only
    /// thing on screen that still works.
    private func openExternally() {
        guard let url = tabs.selected.currentURL
            ?? AppSettings.shared.home.map({ MirrorDirectory.shared.resolve($0) })
        else { return }
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https"
        else { return }
        NSWorkspace.shared.open(url)
    }
}

// MARK: - Tabs

/// The tabs, then +. Tabs share the room up to 180 points each; below 72 they show
/// only their icon, and past 34 each the strip scrolls.
struct TabStrip: View {
    @ObservedObject var tabs: TabStore
    let home: URL?

    private static let spacing: CGFloat = 4
    private static let plusWidth: CGFloat = 30

    var body: some View {
        GeometryReader { geo in
            let records = tabs.list.tabs
            let count = CGFloat(max(records.count, 1))
            let room = geo.size.width - Self.plusWidth - Self.spacing * count
            let width = min(180, max(34, room / count))
            let overflows = width * count > room + 0.5
            Group {
                if overflows {
                    // Keeps the tab on screen in view as tabs open, close and switch.
                    ScrollViewReader { proxy in
                        ScrollView(.horizontal, showsIndicators: false) { row(records, width: width) }
                            .onAppear { proxy.scrollTo(tabs.list.current.id) }
                            .onChange(of: tabs.list.current.id) { _, id in
                                withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(id) }
                            }
                    }
                } else {
                    row(records, width: width)
                }
            }
            .frame(width: geo.size.width, height: geo.size.height, alignment: .leading)
        }
    }

    private func row(_ records: [TabRecord], width: CGFloat) -> some View {
        HStack(spacing: Self.spacing) {
            ForEach(records) { record in
                TabItem(record: record, selected: record.id == tabs.list.current.id, width: width, home: home,
                        needsYou: record.role == .liveQueue && tabs.liveQueueNeedsYou,
                        onSelect: { tabs.select(record.id) },
                        onClose: { tabs.close(record.id) },
                        onCloseOthers: { tabs.closeOthers(than: record.id) },
                        onReopen: { tabs.reopen() },
                        canReopen: !tabs.list.closed.isEmpty)
                    .id(record.id)
            }
            ChromeButton(symbol: "plus", help: "New Tab (\u{2318}T)") { tabs.newTab() }
        }
        .frame(maxHeight: .infinity)
    }
}

private struct TabItem: View {
    let record: TabRecord
    let selected: Bool
    let width: CGFloat
    let home: URL?
    /// The search queue's tab, paused on something only the owner can clear.
    let needsYou: Bool
    let onSelect: () -> Void
    let onClose: () -> Void
    let onCloseOthers: () -> Void
    let onReopen: () -> Void
    let canReopen: Bool
    @State private var hovering = false

    private var title: String {
        if record.role == .liveQueue { return LiveQueueBar.title }
        if !record.title.isEmpty { return record.title }
        if let host = record.url?.host { return host }
        return "New Tab"
    }

    var body: some View {
        let compact = width < 72
        HStack(spacing: 6) {
            if compact {
                // Too narrow for both: the close button takes the icon's place on hover.
                if hovering { closeButton } else { icon }
            } else {
                icon
                Text(title)
                    .font(.system(size: 11.5, weight: selected ? .medium : .regular))
                    .foregroundStyle(Color.primary.opacity(selected ? 0.92 : 0.66))
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer(minLength: 0)
                if selected || hovering { closeButton }
            }
        }
        .padding(.horizontal, compact ? 0 : 8)
        .frame(width: width, height: 26)
        .background(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .fill(selected ? Color.primary.opacity(0.11)
                      : hovering ? Color.primary.opacity(0.05) : Color.clear)
        )
        .contentShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
        .onTapGesture(perform: onSelect)
        .onHover { hovering = $0 }
        .help(record.url.map { "\(title)\n\($0.absoluteString)" } ?? title)
        .contextMenu {
            Button("Close Tab", action: onClose)
            Button("Close Other Tabs", action: onCloseOthers)
            Divider()
            Button("Reopen Closed Tab", action: onReopen).disabled(!canReopen)
        }
    }

    @ViewBuilder
    private var icon: some View {
        if record.role == .liveQueue {
            Image(systemName: needsYou ? "exclamationmark.circle.fill" : "magnifyingglass")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(needsYou ? Theme.orange : Color.secondary)
                .frame(width: 14, height: 14)
        } else if let url = record.url ?? home {
            SiteIconView(url: url, size: 14)
        } else {
            Image(systemName: "globe")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(.secondary)
                .frame(width: 14, height: 14)
        }
    }

    private var closeButton: some View {
        TabCloseButton(action: onClose)
    }
}

private struct TabCloseButton: View {
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            Image(systemName: "xmark")
                .font(.system(size: 8, weight: .bold))
                .foregroundStyle(Color.primary.opacity(hovering ? 0.9 : 0.55))
                .frame(width: 16, height: 16)
                .background(Circle().fill(hovering ? Color.primary.opacity(0.12) : Color.clear))
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help("Close Tab (\u{2318}W)")
    }
}

// MARK: - Address bar

/// The page's address: the site in full, the rest of the address dimmer. Click it (or
/// press Cmd-L) to type an address or words to search the home site for.
struct AddressField: View {
    @ObservedObject var tabs: TabStore
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var settings: AppSettings
    let home: URL?
    @State private var editing = false
    @State private var text = ""

    var body: some View {
        let page = tabs.selected.url
        HStack(spacing: 6) {
            if editing {
                AddressTextField(text: $text,
                                 placeholder: "Search \(home?.host ?? "the home site") or enter an address",
                                 onSubmit: go, onCancel: stopEditing)
            } else {
                shown(page)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                    .onTapGesture { startEditing() }
            }
            StarButton(tabs: tabs, bookmarks: bookmarks, settings: settings)
        }
        .padding(.leading, 10)
        .padding(.trailing, 6)
        .frame(height: 26)
        .frame(maxWidth: .infinity)
        .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(Theme.pillFill))
        .overlay(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .strokeBorder(editing ? Theme.accent.opacity(0.7) : Color.clear, lineWidth: 1.5)
        )
        // Another tab: whatever was being typed belonged to the last one.
        .onChange(of: tabs.list.current.id) { _, _ in editing = false }
        .onReceive(NotificationCenter.default.publisher(for: .browserOpenLocation)) { _ in
            guard !settings.shuttleShown,
                  (NSApp.mainWindow ?? NSApp.keyWindow)?.attachedSheet == nil else { return }
            startEditing()
        }
    }

    @ViewBuilder
    private func shown(_ page: URL?) -> some View {
        if let page, let host = page.host {
            let rest = Self.rest(of: page)
            (Text(host).foregroundStyle(Color.primary.opacity(0.9))
             + Text(rest).foregroundStyle(Color.primary.opacity(0.45)))
                .font(.system(size: 12.5))
                .lineLimit(1)
                .truncationMode(.tail)
                .help(page.absoluteString)
        } else {
            Text("Search or enter an address")
                .font(.system(size: 12.5))
                .foregroundStyle(.tertiary)
        }
    }

    /// Everything after the site: the path (unescaped, as a browser shows it) and the
    /// query. A bare "/" is left out.
    static func rest(of url: URL) -> String {
        var rest = url.path
        if rest == "/" { rest = "" }
        if let query = url.query, !query.isEmpty { rest += "?" + (query.removingPercentEncoding ?? query) }
        return rest
    }

    private func startEditing() {
        text = tabs.selected.url?.absoluteString ?? ""
        editing = true
    }

    private func stopEditing() {
        editing = false
    }

    private func go(_ typed: String) {
        stopEditing()
        guard let url = AddressInput.destination(typed, home: home) else { return }
        if url.scheme?.lowercased() == "magnet" {
            tabs.selected.sendTypedMagnet(url)
        } else {
            tabs.load(url)
        }
    }
}

/// The address bar's text box. AppKit's own field, so Return and Esc arrive as the
/// commands they are (insert newline, cancel); in a SwiftUI text field Esc can be
/// taken by word completion instead of leaving the box. Clicking away also leaves it.
private struct AddressTextField: NSViewRepresentable {
    @Binding var text: String
    let placeholder: String
    let onSubmit: (String) -> Void
    let onCancel: () -> Void

    func makeNSView(context: Context) -> NSTextField {
        let field = NSTextField()
        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.font = .systemFont(ofSize: 12.5)
        field.placeholderString = placeholder
        field.lineBreakMode = .byTruncatingTail
        field.cell?.usesSingleLineMode = true
        field.cell?.isScrollable = true
        field.stringValue = text
        field.delegate = context.coordinator
        // Taking focus selects the whole address, ready to be typed over.
        DispatchQueue.main.async { field.window?.makeFirstResponder(field) }
        return field
    }

    func updateNSView(_ field: NSTextField, context: Context) {
        context.coordinator.parent = self
        if field.currentEditor() == nil, field.stringValue != text { field.stringValue = text }
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    final class Coordinator: NSObject, NSTextFieldDelegate {
        var parent: AddressTextField
        init(_ parent: AddressTextField) { self.parent = parent }

        func controlTextDidChange(_ note: Notification) {
            if let field = note.object as? NSTextField { parent.text = field.stringValue }
        }

        func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
            switch selector {
            case #selector(NSResponder.insertNewline(_:)):
                parent.text = textView.string
                parent.onSubmit(textView.string)
                return true
            case #selector(NSResponder.cancelOperation(_:)):
                parent.onCancel()
                return true
            default:
                return false
            }
        }

        func controlTextDidEndEditing(_ note: Notification) { parent.onCancel() }
    }
}

/// Whether this page's site is one of your sites, and the way to make it one: an
/// empty star adds the site to the bar, which also makes it a source Automatic
/// searches and a site whose downloads are caught.
private struct StarButton: View {
    @ObservedObject var tabs: TabStore
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var settings: AppSettings

    var body: some View {
        if let page = tabs.selected.url, ["http", "https"].contains(page.scheme?.lowercased() ?? "") {
            let match = onBar(page)
            Button { act(on: page, match: match) } label: {
                Image(systemName: match == nil ? "star" : "star.fill")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(match == nil ? Color.primary.opacity(0.5) : Theme.accent)
                    .frame(width: 20, height: 20)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(match == nil ? "Add this site to your sites (Automatic searches it too)"
                  : "One of your sites")
        }
    }

    private var barURLs: [URL] {
        Bookmark.withHome(bookmarks.visible, home: settings.home).map(\.url)
    }

    private func onBar(_ page: URL) -> URL? {
        BarMembership.siteOnBar(page, bar: barURLs, alsoKnownAs: RootView.mirrorDomains)
    }

    private func matches(_ page: URL, _ entry: URL) -> Bool {
        BarMembership.siteOnBar(page, bar: [entry], alsoKnownAs: RootView.mirrorDomains) != nil
    }

    private func act(on page: URL, match: URL?) {
        var site = page.host ?? "This site"
        if site.hasPrefix("www.") { site.removeFirst(4) }
        guard match != nil else {
            // A site hidden from the bar is put back rather than added twice.
            if let hidden = bookmarks.hiddenBookmarks.first(where: { matches(page, $0.url) }) {
                bookmarks.setHidden(hidden, false)
                tabs.showToast("\(site) is back on the bar", isError: false)
                return
            }
            guard let scheme = page.scheme, let root = URL(string: "\(scheme)://\(page.host ?? "")/"),
                  bookmarks.addExtra(title: "", url: root) else {
                tabs.showToast("Couldn\u{2019}t add \(site)", isError: true)
                return
            }
            tabs.showToast("Added \(site) to your sites. Automatic searches it too.", isError: false)
            return
        }
        if let extra = bookmarks.extras.first(where: { matches(page, $0.url) }) {
            let alert = NSAlert()
            alert.messageText = "Remove \(site) from your sites?"
            alert.informativeText = "It leaves the bookmarks bar, and Automatic stops searching it."
            alert.addButton(withTitle: "Cancel")
            alert.addButton(withTitle: "Remove")
            if alert.runModal() == .alertSecondButtonReturn {
                bookmarks.removeExtra(extra)
                tabs.showToast("Removed \(site) from your sites", isError: false)
            }
        } else if let home = settings.home, matches(page, home) {
            tabs.showToast("\(site) is your home site; change it in Settings", isError: false)
        } else {
            tabs.showToast("\(site) comes from your Firefox bookmarks; change it there", isError: false)
        }
    }
}

// MARK: - Bookmarks bar

/// The home site, then the configured Firefox bookmark folder plus any sites added by
/// hand, grouped by what each site is actually for. Grouping is presentation only --
/// the underlying list, its order, and pinning are untouched, so a pinned chip still
/// leads its own section.
///
/// Chips can be dragged between sections to correct the built-in classification. A
/// click opens the site in this tab; Cmd-click opens it in a new tab behind.
struct BookmarkBar: View {
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var tabs: TabStore
    @ObservedObject var settings: AppSettings
    let home: URL?
    @Binding var showSettings: Bool
    @ObservedObject private var categories = CategoryStore.shared
    @ObservedObject private var mirrors = MirrorDirectory.shared
    @State private var hoveredLabel: String?
    @State private var dropTarget: BookmarkCategory?

    var body: some View {
        ZStack {
            Theme.chrome
            HStack(spacing: 0) {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 0) {
                        if let homeChip { homeChip.padding(.trailing, 14) }
                        // Empty sections are kept so there is always somewhere to drop
                        // a chip, even for a category nothing is filed under yet.
                        ForEach(Categoriser.group(bookmarks.visible, includingEmpty: true)) { group in
                            section(group)
                        }
                        if bookmarks.visible.isEmpty {
                            Text(emptyBarMessage)
                                .font(.system(size: 11))
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(.horizontal, 12)
                }
            }
        }
        .frame(height: 30)
    }

    /// Opens a site from the bar: here, or behind in a new tab with Cmd held.
    private func open(_ site: URL) {
        let url = MirrorDirectory.shared.resolve(site)
        // A click here is the deliberate act that re-arms a blocked NAS mount.
        DownloadManager.shared.userOpenedFromBar(url)
        if NSEvent.modifierFlags.contains(.command) {
            tabs.newTab(url, opening: .background)
        } else {
            tabs.load(url)
        }
    }

    /// The home site leads the bar unless one of its chips already points there.
    private var homeChip: AnyView? {
        guard let configured = settings.home,
              !bookmarks.visible.contains(where: { $0.url.host == configured.host }) else { return nil }
        let name = mirrors.set(owning: configured)?.name
            ?? Bookmark(title: configured.host ?? "Home", url: configured).chipLabel
        return AnyView(
            BarChip(url: configured, label: name, help: "Your home site", action: { open(configured) })
                .contextMenu {
                    InstanceMenuItems(url: configured,
                                      open: { tabs.load($0) },
                                      report: { tabs.showToast($0, isError: $1) })
                    Button("Copy Address") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(
                            MirrorDirectory.shared.resolve(configured).absoluteString, forType: .string)
                    }
                    Divider()
                    Button("Settings\u{2026}") { showSettings = true }
                }
        )
    }

    /// With nothing configured the bar is legitimately empty, so this says what to do
    /// rather than reporting a failure.
    private var emptyBarMessage: String {
        if bookmarks.folderName.trimmingCharacters(in: .whitespaces).isEmpty {
            return "No sites yet \u{2014} add one in Settings"
        }
        if let error = bookmarks.lastError { return error }
        return bookmarks.folderFound
            ? "No sites in the \u{201C}\(bookmarks.folderName)\u{201D} folder"
            : "Looking for bookmarks\u{2026}"
    }

    @ViewBuilder
    private func section(_ group: BookmarkGroup) -> some View {
        let targeted = dropTarget == group.category
        let collapsed = categories.isCollapsed(group.category)
        HStack(spacing: 0) {
            Button {
                withAnimation(.easeInOut(duration: 0.18)) {
                    categories.toggleCollapsed(group.category)
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: group.category.symbol)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(labelStyle(targeted: targeted, hovered: hoveredLabel == group.id))
                        .frame(width: 16)
                    // Collapsed sections say how much is folded away, so nothing
                    // looks like it has gone missing.
                    if collapsed, !group.items.isEmpty {
                        Text("\(group.items.count)")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(Color.primary.opacity(0.55))
                            .padding(.horizontal, 4)
                            .frame(height: 13)
                            .background(Capsule().fill(Theme.pillFill))
                    }
                }
                .fixedSize()
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .onHover { hoveredLabel = $0 ? group.id : nil }
            .help(collapsed
                  ? "\(group.category.label) \u{2014} click to show"
                  : "\(group.category.label) \u{2014} click to hide")
            .padding(.trailing, collapsed ? 0 : 7)

            if !collapsed {
                HStack(spacing: 6) {
                    ForEach(group.items) { chip($0) }
                }
                // A landing strip, so an empty section is still a target you can hit.
                if group.items.isEmpty {
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(Theme.pillFill)
                        .frame(width: 30, height: 21)
                }
            }
        }
        .padding(.horizontal, 5)
        .padding(.vertical, 2)
        .background(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .fill(targeted ? Theme.accent.opacity(0.18) : Color.clear)
        )
        .padding(.trailing, 14)
        .onDrop(of: [.utf8PlainText], isTargeted: targeting(group.category)) { providers in
            accept(providers, into: group.category)
        }
    }

    private func labelStyle(targeted: Bool, hovered: Bool) -> AnyShapeStyle {
        if targeted { return AnyShapeStyle(Theme.accent) }
        if hovered { return AnyShapeStyle(Color.primary.opacity(0.75)) }
        return AnyShapeStyle(.tertiary)
    }

    private func targeting(_ category: BookmarkCategory) -> Binding<Bool> {
        Binding(
            get: { dropTarget == category },
            set: { isIn in
                if isIn { dropTarget = category }
                else if dropTarget == category { dropTarget = nil }
            }
        )
    }

    private func accept(_ providers: [NSItemProvider], into category: BookmarkCategory) -> Bool {
        guard let provider = providers.first else { return false }
        _ = provider.loadObject(ofClass: NSString.self) { value, _ in
            guard let text = value as? String, let url = URL(string: text) else { return }
            Task { @MainActor in
                CategoryStore.shared.set(category, for: url)
                // Show the result rather than dropping it into a fold.
                CategoryStore.shared.expand(category)
                dropTarget = nil
            }
        }
        return true
    }

    @ViewBuilder
    private func chip(_ bm: Bookmark) -> some View {
        BarChip(url: bm.url, label: bm.chipLabel, help: bm.title.isEmpty ? bm.url.absoluteString : bm.title,
                action: { open(bm.url) })
            .onDrag { NSItemProvider(object: bm.url.absoluteString as NSString) }
            .contextMenu {
                InstanceMenuItems(url: bm.url,
                                  open: { tabs.load($0) },
                                  report: { tabs.showToast($0, isError: $1) })
                Divider()
                if bookmarks.isPinned(bm) {
                    Button("Unpin from Left") { bookmarks.setPinned(bm, false) }
                } else {
                    Button("Pin to Left") { bookmarks.setPinned(bm, true) }
                }
                Button("Hide from Bar") { bookmarks.setHidden(bm, true) }
                Divider()
                Menu("Move to Section") {
                    ForEach(Categoriser.alwaysShown) { category in
                        Button {
                            categories.set(category, for: bm.url)
                        } label: {
                            Label(category.label, systemImage: category.symbol)
                        }
                    }
                }
                if categories.isOverridden(bm.url) {
                    Button("Reset Category") { categories.reset(bm.url) }
                }
                Divider()
                Text(bm.url.absoluteString)
            }
    }
}

/// One site on the bar: its icon and its name.
private struct BarChip: View {
    let url: URL
    let label: String
    let help: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                SiteIconView(url: url, size: 13)
                Text(label)
                    .font(.system(size: 11.5, weight: .medium))
                    .lineLimit(1)
            }
            .padding(.leading, 6)
            .padding(.trailing, 9)
            .frame(height: 21)
        }
        .buttonStyle(QBTabButtonStyle(selected: false, resting: Theme.pillFill))
        .help(help + "\n\u{2318}-click to open in a new tab")
    }
}

/// Every domain the app knows for a site, so one can be chosen by hand.
///
/// Automatic picks by probing, and probes run DIRECTLY from this Mac -- on a proxied
/// route that measures the wrong thing, and the domain it settles on may not be the
/// one that actually works. This is the manual override for that.
struct InstanceMenuItems: View {
    @ObservedObject private var mirrors = MirrorDirectory.shared
    let url: URL
    let open: (URL) -> Void
    let report: (String, Bool) -> Void

    var body: some View {
        if let set = mirrors.set(owning: url), set.candidates.count > 1 {
            Menu("Instance") {
                Button {
                    mirrors.clearOverride(for: set.id)
                    open(mirrors.resolve(url))
                } label: {
                    if mirrors.override(for: set.id) == nil {
                        Label("Automatic", systemImage: "checkmark")
                    } else {
                        Text("Automatic")
                    }
                }
                Divider()
                ForEach(set.candidates, id: \.absoluteString) { candidate in
                    Button {
                        mirrors.use(candidate, for: set.id)
                        open(mirrors.resolve(url))
                    } label: {
                        if candidate.host == mirrors.override(for: set.id)?.host {
                            Label(candidate.host ?? candidate.absoluteString, systemImage: "checkmark")
                        } else {
                            Text(candidate.host ?? candidate.absoluteString)
                        }
                    }
                }
                Divider()
                Button("Check Instances\u{2026}") { survey(set) }
            }
            Divider()
        }
    }

    /// Reports which domains answer, so choosing one is informed rather than a guess.
    private func survey(_ set: MirrorSet) {
        report("Checking \(set.candidates.count) instances of \(set.name)\u{2026}", false)
        Task {
            let results = await mirrors.survey(set.id)
            let live = results.filter(\.answers).compactMap { $0.url.host }
            if live.isEmpty {
                report("None of \(set.name)'s instances answer from this Mac. "
                       + "On a proxied route they may still work \u{2014} pick one by hand.", true)
            } else {
                report("Answering: \(live.joined(separator: ", "))", false)
            }
        }
    }
}
