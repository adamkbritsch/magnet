import AppKit
import SwiftUI

struct RootView: View {
    @StateObject private var routes = RouteStore()
    @StateObject private var web = WebController()
    @StateObject private var bookmarks = BookmarkStore()
    @StateObject private var blocker = ContentBlocker()
    @StateObject private var plugins = SearchPluginSync()
    @StateObject private var automatic = AutomaticModel()
    @StateObject private var sources = AutoSourceSync()
    @StateObject private var qbPane = QBPaneController()
    /// Files: Shuttle's seedbox, NAS and Mac browser. Its stores exist from launch so
    /// its Settings tab works and its transfers survive it being hidden; its view is
    /// built the first time it is shown and then kept.
    @StateObject private var shuttle = ShuttleStores()
    @State private var shuttleMounted = false
    @State private var generation = 0
    @ObservedObject private var settings = AppSettings.shared
    @State private var showSettings = false
    /// The tab Settings opens on; Automatic mode's own "Settings..." asks for its tab.
    @State private var settingsTab: SettingsTab = .sites
    @State private var started = false
    /// The domain actually opened, which may be a mirror of the configured home.
    @State private var homeURL: URL?
    /// Where the divider is while it is being dragged; nil otherwise.
    @State private var dragFraction: CGFloat?

    /// Hooks between the app's parts, set once at launch: Files and qBittorrent (each
    /// hears and asks the other), Files and the NAS, and Automatic's notifications.
    private func connectServices() {
        // Files follows qBittorrent, and can ask things of it (SeedboxLink).
        QBWatcher.shared.showInPane = { name in
            settings.qbPaneShown = true
            qbPane.filter(name)
        }
        QBWatcher.shared.start()
        // A torrent added with no category is asked about over qBittorrent's pane.
        NewTorrents.shared.reveal = {
            guard settings.qbPaneAvailable, !settings.qbPaneShown else { return }
            withAnimation(.easeInOut(duration: 0.22)) { settings.qbPaneShown = true }
        }
        // A new torrent can be chosen to replace something on the NAS; the NAS does it.
        NewTorrents.shared.tellNAS = { hash, target, mode in
            guard let client = AutoClient.current() else { return "Automatic on the NAS isn\u{2019}t set up in Magnet" }
            do {
                _ = try await client.replaceWhenDone(hash: hash, target: target, mode: mode)
                return nil
            } catch {
                return error.localizedDescription
            }
        }
        NewTorrents.shared.findOnNAS = { hash, category in
            guard let client = AutoClient.current(),
                  let found = try? await client.replaceCandidates(hash: hash, category: category) else { return nil }
            return found.candidates.map {
                NASLookalike(path: $0.path, name: $0.name, isDir: $0.isDir, files: $0.files, bytes: $0.bytes,
                             together: $0.together)
            }
        }
        NewTorrents.shared.askNAS = {
            guard let client = AutoClient.current(), let d = try? await client.replacements() else { return nil }
            return NASReplaceState(
                decisions: d.replaces.mapValues { NASReplacement(path: $0.target, isDir: $0.isDir, status: $0.status,
                                                                 mode: $0.mode ?? "replace", together: $0.together) },
                questions: (d.asking ?? [:]).mapValues { q in
                    LookalikeQuestion(category: q.category, found: q.candidates.map {
                        NASLookalike(path: $0.path, name: $0.name, isDir: $0.isDir, files: $0.files, bytes: $0.bytes,
                             together: $0.together)
                    })
                })
        }
        // What became of each torrent, behind the bell in the top-right corner.
        NewTorrents.shared.onTorrents = { TorrentHistory.shared.observe(qb: $0) }
        TorrentHistory.shared.start()
        NewTorrents.shared.start()
        FilesHooks.copyWhenDone = { src, destDir, destName, onConflict in
            guard let client = AutoClient.current() else {
                throw AutoClientError(message: "Set up Automatic first (Settings \u{2192} Automatic)")
            }
            let r = try await client.copyWhenDone(src: src, destDir: destDir, destName: destName,
                                                  onConflict: onConflict)
            return (r.waiting, r.message)
        }
        // Automatic's notifications: looked for whatever is showing, and a click opens
        // Files at the show it is about (its page beside the files), or at Activity.
        AutoNotifier.shared.onAttention = { automatic.attention = $0 }
        AutoNotifier.shared.onOpen = { show in
            NSApp.activate(ignoringOtherApps: true)
            NotificationCenter.default.post(name: .qbModeFiles, object: nil)
            if let show {
                automatic.filesPane = nil
                automatic.openShow(show)
            } else {
                automatic.closeShow()
                automatic.filesPane = .activity
            }
        }
        FileTagsFeed.shared.connect(automatic: automatic)
        AutoNotifier.shared.start()
    }

    var body: some View {
        // qBittorrent's pane and the rest of Magnet, placed by PaneSplit: the left half
        // of a wide window, the top of a narrow one, slid away when hidden.
        GeometryReader { geo in
            let axis = PaneSplit.axis(for: geo.size)
            let paneVisible = settings.qbPaneVisible
            let stored = axis == .horizontal ? settings.qbPaneFractionWide : settings.qbPaneFractionStacked
            QBSplitLayout(shown: paneVisible, fraction: dragFraction ?? CGFloat(stored)) {
                QBPaneView(controller: qbPane, inTitlebar: true,
                           cover: AnyView(NewTorrentsCover(model: NewTorrents.shared, picker: { row in
                               AnyView(NASReplacePicker(model: NewTorrents.shared, row: row))
                           }))) {
                    settingsTab = .client
                    showSettings = true
                }
                .allowsHitTesting(paneVisible)
                .accessibilityHidden(!paneVisible)

                // Its bar is in the titlebar row unless the pane sits above it, and it
                // leaves room for the window buttons only when nothing is to its left.
                magnetColumn(inTitlebar: !(paneVisible && axis == .vertical),
                             gutter: !paneVisible, paneAxis: axis)

                if paneVisible {
                    // Live while dragging, saved when let go: one write per drag rather
                    // than one per frame.
                    PaneDivider(axis: axis, onDrag: { position in
                        dragFraction = PaneSplit.fraction(forDragTo: position, in: geo.size)
                    }, onEnd: {
                        guard let dragged = dragFraction else { return }
                        if axis == .horizontal { settings.qbPaneFractionWide = Double(dragged) }
                        else { settings.qbPaneFractionStacked = Double(dragged) }
                        dragFraction = nil
                    }, onReset: {
                        withAnimation(.easeInOut(duration: 0.22)) {
                            if axis == .horizontal { settings.qbPaneFractionWide = Double(PaneSplit.defaultFraction) }
                            else { settings.qbPaneFractionStacked = Double(PaneSplit.defaultFraction) }
                        }
                    })
                    .transition(.opacity)
                }
            }
        }
        .clipped()
        .background(Theme.surface)
        // qBittorrent's text colour and its blue for every native control -- buttons,
        // toggles, progress, focus rings -- so the whole window reads as one app with
        // the qBittorrent pane beside it.
        .foregroundStyle(Theme.text)
        .tint(Theme.accent)
        .modifier(QBPaneTriggers(settings: settings, pane: qbPane))
        .modifier(HeldReviewPrompt())
        // Movies and TV downloads Plex would not match: rename them or change their category.
        .modifier(UnmatchedReviewPrompt())
        // Torrents waiting out their superseeding in Seeding, and those put out of sight in
        // Hidden, are listed under their category in the pane, and not under All.
        .onReceive(NewTorrents.shared.$apart) { qbPane.setApart($0) }
        .onReceive(NotificationCenter.default.publisher(for: .qbTogglePane)) { _ in togglePane() }
        .sheet(isPresented: $showSettings, onDismiss: {
            settingsTab = .sites
        }) {
            SettingsPane(routes: routes, bookmarks: bookmarks, blocker: blocker,
                         plugins: plugins, automatic: automatic, sources: sources,
                         shuttle: shuttle, syncSources: syncSources, initialTab: settingsTab)
        }
        .task {
            guard !started else { return }
            started = true
            web.onLoadFailure = { _ in }
            bookmarks.start()
            connectServices()
            // After the bar is read, never before: sent earlier, the list would hold only
            // the hand-added sites, and the NAS would stop searching all the others.
            syncSources()
            DownloadManager.shared.onMessage = { text, isError in
                web.showToast(text, isError: isError)
            }
            // Every site in the bar counts as a download source, so bookmarking a new
            // one in Firefox is all it takes for its downloads to be captured.
            DownloadManager.shared.knownSources = {
                var domains = Set<String>()
                for bm in bookmarks.visible + bookmarks.hiddenBookmarks {
                    if let host = bm.url.host { domains.insert(registrableDomain(host)) }
                }
                return domains
            }
            MirrorDirectory.shared.onSwitch = { name, url in
                web.showToast("\(name) moved to \(url.host ?? url.absoluteString)", isError: false)
            }
            // Independent of the web view, so it must not delay first paint.
            Task { await MirrorDirectory.shared.refresh() }
            // Filters first: a web view built before they compile would browse
            // unprotected until the next rebuild.
            await blocker.load()
            await openHome()
        }
        // A home set for the first time in Settings should take effect without a
        // relaunch, which is the whole first-run path.
        .onChange(of: settings.homeURL) { _, _ in
            Task { await openHome() }
        }
        .onChange(of: routes.status) { _, new in
            if case .live = new { applyRoute() }
        }
        // Home always means the browser's home page; Back and Reload act on whichever
        // side is showing, so Cmd-R in Automatic mode never reloads a hidden page.
        .onReceive(NotificationCenter.default.publisher(for: .qbHome)) { _ in
            guard !Self.sheetAttached else { return }
            setShuttle(false)
            goHome()
        }
        .onReceive(NotificationCenter.default.publisher(for: .qbBack)) { _ in
            if !settings.shuttleShown { web.goBack() }
        }
        .onReceive(NotificationCenter.default.publisher(for: .qbReload)) { _ in
            // The side with the keyboard: Cmd-R while working in qBittorrent reloads
            // qBittorrent, not the page beside it.
            if settings.qbPaneVisible && qbPane.hasKeyboardFocus { qbPane.toggleReload() }
            else if settings.shuttleShown {
                NotificationCenter.default.post(name: .shuttleRefresh, object: nil)
                if automatic.filesPane != nil { Task { await automatic.refresh() } }
            }
            else if web.isLoading { web.stop() } else { web.reload() }
        }
        .onReceive(NotificationCenter.default.publisher(for: .qbSettings)) { _ in
            // Settings opens on what is showing: Files' own tab while Files is up.
            if settings.shuttleShown { settingsTab = .files }
            showSettings = true
        }
        .onReceive(NotificationCenter.default.publisher(for: .shuttleToggle)) { _ in toggleShuttle() }
        // A Files dialog that arrives while Files is hidden -- a send's conflict,
        // answered by the relay after the user had moved on -- brings Files back, so
        // the question appears over what it is about.
        .onReceive(NotificationCenter.default.publisher(for: .shuttleReveal)) { _ in
            shuttleMounted = true
            settings.shuttleShown = true
        }
        .onReceive(NotificationCenter.default.publisher(for: .qbRecheck)) { _ in
            Task { await routes.resolve(); applyRoute() }
        }
        .onChange(of: routes.proxyNeedsCredentials) { _, needed in
            if needed {
                web.showToast("The NAS proxy sign-in could not be read, so every site is "
                              + "refused. Open Settings \u{2192} Connection and set it again.",
                              isError: true)
            }
        }
        .onChange(of: settings.siteZoom) { _, _ in web.applyZoom() }
        .modifier(PluginSyncTriggers(bookmarks: bookmarks, settings: settings,
                                     sync: syncPlugins))
        .modifier(AutomaticTriggers(bookmarks: bookmarks, settings: settings,
                                    automatic: automatic, sources: sources, syncSources: syncSources))
        .modifier(FilesTriggers(settings: settings, store: shuttle.store, automatic: automatic,
                                mounted: $shuttleMounted))
        .modifier(ProxyTriggers(settings: settings, apply: {
            await routes.resolve()
            applyRoute()
        }))
    }

    private func togglePane() {
        guard settings.qbPaneAvailable else { return }
        withAnimation(.easeInOut(duration: 0.22)) { settings.qbPaneShown.toggle() }
    }

    private func toggleShuttle() { setShuttle(!settings.shuttleShown) }

    /// Whether a sheet or dialog is attached to the window. Nothing may swap the
    /// right-hand pane under one: its controls belong to the side that would be
    /// hidden, and a sheet over the side it does not belong to cannot be answered.
    private static var sheetAttached: Bool {
        (NSApp.mainWindow ?? NSApp.keyWindow)?.attachedSheet != nil
    }

    private func setShuttle(_ on: Bool) {
        guard on != settings.shuttleShown, !Self.sheetAttached else { return }
        if on { shuttleMounted = true }
        withAnimation(.easeInOut(duration: 0.18)) { settings.shuttleShown = on }
    }

    /// The right-hand pane: Magnet's browser (or Automatic), with Files laid over the
    /// whole of it -- its bar included -- while Files is on.
    private func magnetColumn(inTitlebar: Bool, gutter: Bool, paneAxis: PaneSplit.Axis) -> some View {
        let filesOn = settings.shuttleShown
        return ZStack {
            browserColumn(inTitlebar: inTitlebar, gutter: gutter, paneAxis: paneAxis)
                .opacity(filesOn ? 0 : 1)
                .allowsHitTesting(!filesOn)
                .accessibilityHidden(filesOn)
                // Hidden is not enough: its default buttons would still answer Return.
                .disabled(filesOn)
            if shuttleMounted {
                // Not .disabled while hidden: that would reach its sheets too, and a
                // sheet already open when Files went away would be left with every
                // control greyed out over the window. Its few window-wide keys stand
                // down on ShuttlePresence instead.
                ShuttleView(stores: shuttle, inTitlebar: inTitlebar, gutter: gutter,
                            paneAxis: paneAxis, onTogglePane: togglePane,
                            onToggleShuttle: toggleShuttle,
                            onSettings: { settingsTab = .files; showSettings = true },
                            chrome: filesChrome)
                    .opacity(filesOn ? 1 : 0)
                    .allowsHitTesting(filesOn)
                    .accessibilityHidden(!filesOn)
            }
        }
        // Over both sides: a download or a magnet can finish while Files is up.
        .overlay(alignment: .bottom) { toastView }
        .animation(.easeInOut(duration: 0.2), value: web.toast)
    }

    /// Automatic, inside Files: its strip, its views over the panes, a show's page beside them.
    private var filesChrome: FilesChrome {
        let openSettings = { settingsTab = .automatic; showSettings = true }
        return FilesChrome(strip: AnyView(FilesAutoStrip(model: automatic, openSettings: openSettings)),
                           cover: AnyView(FilesAutoCover(model: automatic, settings: settings,
                                                         openSettings: openSettings)),
                           side: AnyView(FilesShowPanel(model: automatic)),
                           corner: AnyView(TorrentHistoryButton()))
    }

    private func browserColumn(inTitlebar: Bool, gutter: Bool, paneAxis: PaneSplit.Axis) -> some View {
        VStack(spacing: 0) {
            TopBar(routes: routes, web: web, bookmarks: bookmarks,
                   blocker: blocker, settings: settings, automatic: automatic,
                   showSettings: $showSettings, inTitlebar: inTitlebar, gutter: gutter,
                   paneAxis: paneAxis, onTogglePane: togglePane,
                   onToggleShuttle: toggleShuttle,
                   onHome: { goHome() })
            Divider().overlay(Theme.hairline)
            content
        }
        .background(Theme.surface)
    }

    @ViewBuilder
    private var content: some View {
        ZStack(alignment: .bottom) {
            if settings.home == nil {
                SetupView { showSettings = true }
            } else {
                switch routes.status {
            case .probing:
                VStack(spacing: 12) {
                    ProgressView().controlSize(.small)
                    Text("Finding a route…")
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            case .offline(let why):
                OfflineView(reason: why) {
                    Task { await routes.resolve(); applyRoute() }
                } onSettings: { showSettings = true }
            case .live:
                VStack(spacing: 0) {
                    if let note = routes.note {
                        RouteNoteBar(text: note, onCheck: {
                            Task { await routes.resolve(); applyRoute() }
                        }, onDismiss: { routes.dismissNote() })
                    }
                    ZStack {
                        WebPane(controller: web, generation: generation)
                            .modifier(PageTranslationHost(translator: web.translator, settings: settings))
                        if web.isChallenged {
                            Theme.surface
                            VStack(spacing: 12) {
                                ProgressView().controlSize(.small)
                                Text("Clearing Cloudflare's check…")
                                    .font(.system(size: 12)).foregroundStyle(.secondary)
                                Text("The site shows an empty page while this runs.")
                                    .font(.system(size: 10.5)).foregroundStyle(.tertiary)
                            }
                        }
                    }
                }
                }
            }
        }
    }

    /// Downloads and mirror moves report here in either mode, so a download that ends
    /// while Automatic is showing is still heard about.
    @ViewBuilder
    private var toastView: some View {
        if let toast = web.toast {
            Text(toast)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(.white)
                .padding(.horizontal, 14).padding(.vertical, 9)
                .background(
                    Capsule().fill(web.toastIsError
                                   ? Theme.red
                                   : Theme.green)
                )
                .padding(.bottom, 22)
                .transition(.move(edge: .bottom).combined(with: .opacity))
        }
    }

    /// Settles on a domain before probing, so a dead home domain reads as "use a
    /// mirror" rather than "you are offline". The probe itself only asks whether the
    /// proxy answers; which site is being opened no longer enters into it.
    private func openHome() async {
        guard let configured = settings.home else {
            homeURL = nil
            return
        }
        // Resolved, not probed. This used to pre-flight the home domain and then every
        // mirror of it, serially, six seconds each -- measured at THIRTY SECONDS before
        // the first byte was requested, with an empty window the whole time. The probe
        // bought nothing: a domain that is genuinely down still fails on load, and the
        // failure path already moves to one that answers. So: show the page, and let
        // being wrong cost a redirect rather than making being right cost half a minute.
        homeURL = MirrorDirectory.shared.resolve(configured)
        await routes.resolve()
        applyRoute()
    }

    /// Rebuilds the web view so a stylesheet change takes effect, and puts the user
    /// back on the page they were reading rather than bouncing them home.
    private func applyRoute() {
        web.rebuild(proxies: routes.proxyConfigurations(), ruleLists: blocker.ruleLists)
        generation += 1
        if let homeURL { web.load(homeURL) }
    }

    private func goHome() { if let homeURL { web.load(homeURL) } }

    private func syncPlugins() {
        let sites = Bookmark.withHome(bookmarks.visible, home: settings.home).map(\.url)
        plugins.syncIfNeeded(sites: sites, alsoKnownAs: Self.mirrorDomains)
    }

    /// The bar's sites become the places Automatic mode searches for new episodes.
    private func syncSources() {
        let local = AutoSources.sites(from: bookmarks.visible, home: settings.home)
        sources.reconcile(remote: automatic.overview?.sources?.sites ?? sources.status?.sites, local: local)
        sources.syncIfNeeded(local)
    }

    /// Every domain a site is also known by, so a chip saved at last month's mirror
    /// still finds its plugin.
    static func mirrorDomains(_ url: URL) -> [String] {
        guard let set = MirrorDirectory.shared.set(owning: url) else { return [] }
        return set.candidates.compactMap(\.host)
    }
}

/// Automatic mode's side effects, kept out of the root view's modifier chain for the
/// same type-checker reason as PluginSyncTriggers.
///
/// - Polls the NAS only while Automatic mode is on screen.
/// - Sends the bar's sites to the NAS at launch and whenever they, the home site or
///   the NAS address change: adding a site to the bar is how a source is added.
/// - Takes the keyboard away from the hidden web view, which would otherwise keep
///   receiving keystrokes while Automatic mode is showing.
private struct AutomaticTriggers: ViewModifier {
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var settings: AppSettings
    @ObservedObject var automatic: AutomaticModel
    let sources: AutoSourceSync
    let syncSources: () -> Void
    @State private var addressSettle: Task<Void, Never>?

    func body(content: Content) -> some View {
        content
            // Polls only while Files (where Automatic now lives) is on screen.
            .onAppear { automatic.setActive(settings.shuttleShown) }
            .onChange(of: bookmarks.visible.map(\.id)) { _, _ in syncSources() }
            .onChange(of: settings.homeURL) { _, _ in syncSources() }
            // Typed a character at a time: act once the address has settled.
            .onChange(of: settings.automaticServer) { _, value in
                addressSettle?.cancel()
                addressSettle = Task {
                    try? await Task.sleep(for: .milliseconds(800))
                    guard !Task.isCancelled, settings.automaticServer == value else { return }
                    sources.serverChanged()
                    syncSources()
                    await automatic.refresh()
                }
            }
            // The NAS reports the list it holds; a mismatch (it lost it) is resent.
            .onChange(of: automatic.overview?.sources?.sites.map(\.name)) { _, _ in syncSources() }
            // Minimized, hidden, on another Space or covered: no polling.
            .onReceive(NotificationCenter.default.publisher(for: NSWindow.didChangeOcclusionStateNotification)) { _ in
                automatic.setVisible(NSApp.windows.contains {
                    $0.isVisible && !$0.isSheet && $0.occlusionState.contains(.visible)
                })
            }
            // Cmd-1 and Cmd-2: Manual (the browser) or Files.
            .onReceive(NotificationCenter.default.publisher(for: .qbModeManual)) { _ in
                guard (NSApp.mainWindow ?? NSApp.keyWindow)?.attachedSheet == nil else { return }
                settings.shuttleShown = false
            }
            .onReceive(NotificationCenter.default.publisher(for: .qbModeFiles)) { _ in
                guard (NSApp.mainWindow ?? NSApp.keyWindow)?.attachedSheet == nil else { return }
                settings.shuttleShown = true
            }
    }
}

/// A proxy address changed in Settings → Connection takes effect once it has settled:
/// the route is checked again and the browser rebuilt on it, so "changes apply as you
/// make them" holds for the one setting every page depends on.
private struct ProxyTriggers: ViewModifier {
    @ObservedObject var settings: AppSettings
    let apply: () async -> Void
    @State private var settle: Task<Void, Never>?

    func body(content: Content) -> some View {
        content
            .onChange(of: settings.proxyHost) { _, _ in schedule() }
            .onChange(of: settings.proxyPort) { _, _ in schedule() }
            .onChange(of: settings.proxyHomeHost) { _, _ in schedule() }
    }

    private func schedule() {
        settle?.cancel()
        let host = settings.proxyHost, port = settings.proxyPort
        settle = Task {
            try? await Task.sleep(for: .milliseconds(800))
            guard !Task.isCancelled, settings.proxyHost == host, settings.proxyPort == port else { return }
            await apply()
        }
    }
}

/// Files' side effects.
///
/// - Builds its view the first time it is shown (or at launch, if it was left on).
/// - Tells its store and its shortcuts whether it is on screen: hidden, it does not
///   poll the relay and its window-wide Esc and menu commands stand down.
/// - Moves the keyboard off whichever side just went away, so keys typed next cannot
///   land in a page or file list nobody can see -- unless it is in qBittorrent,
///   which is on screen either way.
/// - Pauses Automatic's polling while Files covers it.
private struct FilesTriggers: ViewModifier {
    @ObservedObject var settings: AppSettings
    let store: RelayStore
    let automatic: AutomaticModel
    @Binding var mounted: Bool

    func body(content: Content) -> some View {
        content
            .onAppear { apply(settings.shuttleShown, resign: false) }
            .onChange(of: settings.shuttleShown) { _, on in apply(on, resign: true) }
    }

    private func apply(_ on: Bool, resign: Bool) {
        if on { mounted = true }
        ShuttlePresence.shared.visible = on
        store.setVisible(on)
        automatic.setActive(on)
        FileTagsFeed.shared.setActive(on)
        guard resign, let window = NSApp.mainWindow ?? NSApp.keyWindow else { return }
        var view = window.firstResponder as? NSView
        while let current = view {
            if current is QBClickThroughWebView { return }
            view = current.superview
        }
        window.makeFirstResponder(nil)
    }
}

/// The qBittorrent pane's side effects.
///
/// - Loads it the first time it is shown, never at launch while hidden.
/// - Follows a change of qBittorrent's address once it has settled, rather than loading
///   every half-typed address on the way.
/// - Gives a refused sign-in another chance when the saved one is changed.
private struct QBPaneTriggers: ViewModifier {
    @ObservedObject var settings: AppSettings
    let pane: QBPaneController
    @State private var addressSettle: Task<Void, Never>?

    func body(content: Content) -> some View {
        content
            .onAppear { pane.setShown(settings.qbPaneVisible, base: settings.qbBase) }
            .onChange(of: settings.qbPaneVisible) { _, visible in
                pane.setShown(visible, base: settings.qbBase)
            }
            .onChange(of: settings.qbBaseURL) { _, value in
                addressSettle?.cancel()
                addressSettle = Task {
                    try? await Task.sleep(for: .milliseconds(800))
                    guard !Task.isCancelled, settings.qbBaseURL == value else { return }
                    pane.setShown(settings.qbPaneVisible, base: settings.qbBase)
                }
            }
            .onReceive(NotificationCenter.default.publisher(for: .qbCredentialsChanged)) { _ in
                pane.credentialsChanged()
            }
    }
}

/// A site added to the bar becomes a search plugin in qBittorrent.
///
/// Driven off the bar rather than off the add button, so a site added on another
/// machine, or one added before the client was configured, is picked up too. Kept in
/// its own modifier because the root view's chain is already long enough that the
/// type checker gives up on it.
private struct PluginSyncTriggers: ViewModifier {
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var settings: AppSettings
    let sync: () -> Void

    func body(content: Content) -> some View {
        content
            .onChange(of: bookmarks.visible.map(\.id)) { _, _ in sync() }
            .onChange(of: settings.qbBaseURL) { _, _ in sync() }
            .onChange(of: settings.syncSearchPlugins) { _, on in if on { sync() } }
    }
}

// MARK: - Top bar

private struct TopBar: View {
    @ObservedObject var routes: RouteStore
    @ObservedObject var web: WebController
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var blocker: ContentBlocker
    @ObservedObject var settings: AppSettings
    @ObservedObject var automatic: AutomaticModel
    @Binding var showSettings: Bool
    /// In the window's titlebar row, so its controls line up with the window buttons.
    let inTitlebar: Bool
    /// At the window's left edge, so it leaves room for the window buttons.
    let gutter: Bool
    let paneAxis: PaneSplit.Axis
    let onTogglePane: () -> Void
    let onToggleShuttle: () -> Void
    let onHome: () -> Void

    /// Hands the page to the default browser, which reaches it directly rather than
    /// through the proxy. Falls back to the home site when nothing has loaded yet --
    /// which is exactly the case where the proxy is down and this button is the only
    /// thing on screen that still works.
    private func openExternally() {
        guard let url = web.currentURL
            ?? AppSettings.shared.home.map({ MirrorDirectory.shared.resolve($0) })
        else { return }
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https"
        else { return }
        NSWorkspace.shared.open(url)
    }

    var body: some View {
        VStack(spacing: 0) {
            ZStack(alignment: .bottom) {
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

                    // The window's one switch, in the same place on Files' bar.
                    ModeSwitch(files: false, onToggle: onToggleShuttle)

                    ChromeButton(symbol: "chevron.left", help: "Back") { web.goBack() }
                        .opacity(web.canGoBack ? 1 : 0.3)
                        .disabled(!web.canGoBack)

                    Button(action: onHome) {
                        HStack(spacing: 6) {
                            if let icon = NSApp.applicationIconImage {
                                Image(nsImage: icon).resizable().frame(width: 16, height: 16)
                            }
                            Text("1337x")
                                .font(.system(size: 12.5, weight: .semibold))
                        }
                        .padding(.horizontal, 8)
                        .frame(height: 22)
                    }
                    .buttonStyle(QBTabButtonStyle(selected: false, resting: Theme.pillFill))
                    .help("Back to the homepage")
                    .contextMenu {
                        if let home = AppSettings.shared.home {
                            InstanceMenuItems(url: home,
                                              open: { web.load($0) },
                                              report: { web.showToast($0, isError: $1) })
                            Button("Copy Address") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(
                                    MirrorDirectory.shared.resolve(home).absoluteString,
                                    forType: .string)
                            }
                            Divider()
                        }
                        Button("Reload") { web.reload() }
                        Button("Settings\u{2026}") { showSettings = true }
                    }

                    Spacer(minLength: 8)

                    ShieldPill(blocker: blocker)
                    RoutePill(routes: routes, showSettings: $showSettings)
                    // The way out. Everything here goes through the NAS, so when a
                    // site wants something this app deliberately will not do -- a
                    // sign-in, a payment page, a download it refuses -- the answer is
                    // a real browser, which reaches it directly and is built for it.
                    ChromeButton(symbol: "arrow.up.forward.app",
                                 help: "Open this page in your browser") {
                        openExternally()
                    }
                    ChromeButton(symbol: web.isLoading ? "xmark" : "arrow.clockwise",
                                 help: web.isLoading ? "Stop" : "Reload") {
                        web.isLoading ? web.stop() : web.reload()
                    }
                    // Settings used to be reachable only from the route pill's menu
                    // and Cmd-comma, which is no way to find a seven-tab pane.
                    ChromeButton(symbol: "gearshape", help: "Settings") {
                        showSettings = true
                    }
                    // The window's top-right corner, in the same place on Files' bar.
                    TorrentHistoryButton()
                }
                .padding(.horizontal, 12)
                .frame(height: inTitlebar ? Theme.titlebarBandHeight : Theme.barHeight)
                .frame(maxHeight: .infinity, alignment: .top)

                if web.isLoading {
                    GeometryReader { geo in
                        Rectangle().fill(Theme.accent)
                            .frame(width: geo.size.width * max(0.02, web.progress), height: 2)
                    }
                    .frame(height: 2)
                }
            }
            .frame(height: Theme.barHeight)

            BookmarkBar(bookmarks: bookmarks, web: web)
        }
        .animation(.easeInOut(duration: 0.18), value: web.isLoading)
    }
}

/// The configured Firefox bookmark folder plus any sites added by hand, grouped by
/// what each site is actually for. Grouping is presentation only -- the underlying list, its order,
/// and pinning are untouched, so a pinned chip still leads its own section.
///
/// Chips can be dragged between sections to correct the built-in classification.
private struct BookmarkBar: View {
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var web: WebController
    @ObservedObject private var categories = CategoryStore.shared
    @ObservedObject private var mirrors = MirrorDirectory.shared
    @State private var hoveredID: String?
    @State private var hoveredLabel: String?
    @State private var dropTarget: BookmarkCategory?

    var body: some View {
        ZStack {
            Theme.chrome
            HStack(spacing: 0) {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 0) {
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
        Button {
            let url = MirrorDirectory.shared.resolve(bm.url)
            // A click here is the deliberate act that re-arms a blocked NAS mount.
            DownloadManager.shared.userOpenedFromBar(url)
            web.load(url)
        } label: {
            HStack(spacing: 5) {
                Circle()
                    .fill(hoveredID == bm.id ? Color.white.opacity(0.85) : Theme.accent)
                    .frame(width: 5, height: 5)
                Text(bm.chipLabel)
                    .font(.system(size: 11.5, weight: .medium))
                    .lineLimit(1)
            }
            .padding(.horizontal, 9)
            .frame(height: 21)
        }
        .buttonStyle(QBTabButtonStyle(selected: false, resting: Theme.pillFill))
        .onHover { hoveredID = $0 ? bm.id : nil }
        .help(bm.title.isEmpty ? bm.url.absoluteString : bm.title)
        .onDrag { NSItemProvider(object: bm.url.absoluteString as NSString) }
        .contextMenu {
            InstanceMenuItems(url: bm.url,
                              open: { web.load($0) },
                              report: { web.showToast($0, isError: $1) })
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

/// Every domain the app knows for a site, so one can be chosen by hand.
///
/// Automatic picks by probing, and probes run DIRECTLY from this Mac -- on a proxied
/// route that measures the wrong thing, and the domain it settles on may not be the
/// one that actually works. This is the manual override for that.
private struct InstanceMenuItems: View {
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

private struct ShieldPill: View {
    @ObservedObject var blocker: ContentBlocker

    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: blocker.ruleLists.isEmpty ? "shield.slash" : "shield.lefthalf.filled")
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(blocker.ruleLists.isEmpty
                                 ? Theme.red
                                 : Theme.green)
            Text(blocker.ruleLists.isEmpty ? "Off" : "Blocking")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(Color.primary.opacity(0.7))
        }
        .padding(.horizontal, 8)
        .frame(height: 22)
        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Theme.pillFill))
        .help(blocker.status)
    }
}

private struct RoutePill: View {
    @ObservedObject var routes: RouteStore
    @Binding var showSettings: Bool

    private var tint: StatusTint {
        if routes.proxyNeedsCredentials { return .needsAuth }
        switch routes.status {
        case .probing: return .probing
        case .offline: return .offline
        case .live: return .live
        }
    }

    private var title: String {
        // A proxy that cannot authenticate refuses every site, so say so instead of
        // reporting the route as live.
        if routes.proxyNeedsCredentials { return "Sign-in needed" }
        switch routes.status {
        case .probing: return "Checking…"
        case .offline: return "Offline"
        case .live(let r): return r.label
        }
    }

    var body: some View {
        Menu {
            Button("Check Again") {
                NotificationCenter.default.post(name: .qbRecheck, object: nil)
            }
            Divider()
            Button("Settings…") { showSettings = true }
        } label: {
            HStack(spacing: 6) {
                Circle().fill(tint.color).frame(width: 7, height: 7)
                Text(title)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(Color.primary.opacity(0.78))
            }
            .padding(.horizontal, 9)
            .frame(height: 22)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Theme.pillFill))
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
    }
}

private struct OfflineView: View {
    let reason: String
    let onRetry: () -> Void
    let onSettings: () -> Void

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "antenna.radiowaves.left.and.right.slash")
                .font(.system(size: 36, weight: .light))
                .foregroundStyle(.tertiary)
            Text("Can't reach the site").font(.system(size: 17, weight: .semibold))
            Text(reason)
                .font(.system(size: 12)).foregroundStyle(.secondary)
                .multilineTextAlignment(.center).padding(.horizontal, 40)
            HStack(spacing: 10) {
                Button("Try Again", action: onRetry).keyboardShortcut(.defaultAction)
                Button("Settings…", action: onSettings)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

// MARK: - First run

/// What the window shows before anything is configured. The app ships with no sites,
/// no home and no services, so this is the honest first screen rather than a route
/// probe against nothing.
private struct SetupView: View {
    let onOpenSettings: () -> Void

    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: "square.grid.2x2")
                .font(.system(size: 34, weight: .light))
                .foregroundStyle(.tertiary)
            Text("No site set up yet").font(.system(size: 17, weight: .semibold))
            Text("Choose a site to open, and add the ones you use to the bar. "
                 + "A torrent client, a NAS archive and mirror lists are all optional "
                 + "and can be filled in later.")
                .font(.system(size: 12))
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: 380)
            Button("Open Settings", action: onOpenSettings)
                .keyboardShortcut(.defaultAction)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

// MARK: - Settings

enum SettingsTab: String, CaseIterable, Identifiable {
    case sites, connection, client, files, automatic, categories, downloads, mirrors, appearance, blocking, about
    var id: String { rawValue }

    var title: String {
        switch self {
        case .sites: return "Sites"
        case .connection: return "Connection"
        case .client: return "Torrent Client"
        case .files: return "Files"
        case .automatic: return "Automatic"
        case .categories: return "Categories"
        case .downloads: return "Downloads"
        case .mirrors: return "Mirrors"
        case .appearance: return "Appearance"
        case .blocking: return "Blocking"
        case .about: return "About"
        }
    }

    var symbol: String {
        switch self {
        case .sites: return "globe"
        case .connection: return "network"
        case .client: return "arrow.down.circle"
        case .files: return "folder"
        case .automatic: return "tv"
        case .categories: return "tag"
        case .downloads: return "internaldrive"
        case .mirrors: return "arrow.triangle.branch"
        case .appearance: return "paintbrush"
        case .blocking: return "shield.lefthalf.filled"
        case .about: return "info.circle"
        }
    }
}

/// Shared field styling, so every tab reads as one form.
private struct SettingRow<Content: View>: View {
    let label: String
    var hint: String?
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label).font(.system(size: 11, weight: .medium))
            content
            if let hint {
                Text(hint)
                    .font(.system(size: 10)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

private struct MonoField: View {
    let placeholder: String
    @Binding var text: String
    var width: CGFloat?

    var body: some View {
        TextField(placeholder, text: $text)
            .textFieldStyle(.roundedBorder)
            .font(.system(size: 12, design: .monospaced))
            .frame(width: width)
    }
}

struct SettingsPane: View {
    @ObservedObject var routes: RouteStore
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var blocker: ContentBlocker
    @ObservedObject var plugins: SearchPluginSync
    @ObservedObject var automatic: AutomaticModel
    @ObservedObject var sources: AutoSourceSync
    let shuttle: ShuttleStores
    let syncSources: () -> Void
    @ObservedObject private var settings = AppSettings.shared
    @Environment(\.dismiss) private var dismiss
    @State private var tab: SettingsTab

    init(routes: RouteStore, bookmarks: BookmarkStore, blocker: ContentBlocker,
                     plugins: SearchPluginSync, automatic: AutomaticModel, sources: AutoSourceSync,
                     shuttle: ShuttleStores,
                     syncSources: @escaping () -> Void, initialTab: SettingsTab = .sites) {
        self.routes = routes
        self.bookmarks = bookmarks
        self.blocker = blocker
        self.plugins = plugins
        self.automatic = automatic
        self.sources = sources
        self.shuttle = shuttle
        self.syncSources = syncSources
        _tab = State(initialValue: initialTab)
    }

    var body: some View {
        VStack(spacing: 0) {
            TabView(selection: $tab) {
                SitesTab(bookmarks: bookmarks, settings: settings)
                    .tabItem { Label(SettingsTab.sites.title, systemImage: SettingsTab.sites.symbol) }
                    .tag(SettingsTab.sites)
                ConnectionTab(routes: routes, settings: settings)
                    .tabItem { Label(SettingsTab.connection.title, systemImage: SettingsTab.connection.symbol) }
                    .tag(SettingsTab.connection)
                ClientTab(settings: settings, plugins: plugins, bookmarks: bookmarks)
                    .tabItem { Label(SettingsTab.client.title, systemImage: SettingsTab.client.symbol) }
                    .tag(SettingsTab.client)
                ShuttleSettingsView(store: shuttle.store)
                    .tabItem { Label(SettingsTab.files.title, systemImage: SettingsTab.files.symbol) }
                    .tag(SettingsTab.files)
                AutomaticTab(settings: settings, automatic: automatic, sources: sources,
                             bookmarks: bookmarks, syncSources: syncSources)
                    .tabItem { Label(SettingsTab.automatic.title, systemImage: SettingsTab.automatic.symbol) }
                    .tag(SettingsTab.automatic)
                CategoriesTab(relay: shuttle.store.api)
                    .tabItem { Label(SettingsTab.categories.title, systemImage: SettingsTab.categories.symbol) }
                    .tag(SettingsTab.categories)
                DownloadsTab(settings: settings)
                    .tabItem { Label(SettingsTab.downloads.title, systemImage: SettingsTab.downloads.symbol) }
                    .tag(SettingsTab.downloads)
                MirrorsTab(settings: settings)
                    .tabItem { Label(SettingsTab.mirrors.title, systemImage: SettingsTab.mirrors.symbol) }
                    .tag(SettingsTab.mirrors)
                AppearanceTab(settings: settings)
                    .tabItem { Label(SettingsTab.appearance.title, systemImage: SettingsTab.appearance.symbol) }
                    .tag(SettingsTab.appearance)
                BlockingTab(blocker: blocker)
                    .tabItem { Label(SettingsTab.blocking.title, systemImage: SettingsTab.blocking.symbol) }
                    .tag(SettingsTab.blocking)
                AboutTab(settings: settings)
                    .tabItem { Label(SettingsTab.about.title, systemImage: SettingsTab.about.symbol) }
                    .tag(SettingsTab.about)
            }
            .padding(.top, 8)

            Divider().overlay(Theme.hairline)
            HStack {
                Text("Changes apply as you make them.")
                    .font(.system(size: 10.5)).foregroundStyle(.tertiary)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.defaultAction)
                // Escape as well. A sheet whose only exit is one button is one layout
                // mistake away from being a trap -- which is exactly what happened when
                // this tab outgrew the pane and pushed that button off the bottom.
                Button("") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                    .opacity(0).frame(width: 0, height: 0).accessibilityHidden(true)
            }
            .padding(.horizontal, 16).padding(.vertical, 10)
        }
        // Wide enough for every tab's full name: at 620 the nine labels clipped to
        // "Conne\u{2026}" and "Autom\u{2026}". Still narrower than the smallest window.
        .frame(width: 840, height: 580)
    }
}

// MARK: Automatic

private struct AutomaticTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var automatic: AutomaticModel
    @ObservedObject var sources: AutoSourceSync
    @ObservedObject var bookmarks: BookmarkStore
    let syncSources: () -> Void
    @State private var editingToken = false
    @State private var tokenDraft = ""
    @State private var tokenError: String?
    @State private var hasToken = AutoToken.value != nil
    @State private var sending = false
    @State private var sendResult: (ok: Bool, text: String)?
    @State private var space: AutoSeedboxSpace?
    @State private var planDraft = ""
    @State private var planError: String?

    private var localSites: [AutoSite] {
        AutoSources.sites(from: bookmarks.visible, home: settings.home)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                SettingRow(label: "NAS service",
                           hint: "Where nas/automatic answers, such as http://192.168.1.10:8790. A plain-http host also has to be listed in MAGNET_HTTP_HOSTS when Magnet is built.") {
                    MonoField(placeholder: "http://nas.local:8790", text: $settings.automaticServer)
                }

                SettingRow(label: "API token",
                           hint: "nas/automatic/deploy.sh --token puts it here for you. Kept in a file only this account can read, not in the Keychain, so no permission prompt ever interrupts a poll.") {
                    HStack(spacing: 8) {
                        Text(hasToken ? "Saved" : "Not set")
                            .font(.system(size: 12))
                            .foregroundStyle(hasToken ? Color.secondary : Theme.orange)
                        Button(hasToken ? "Replace\u{2026}" : "Set\u{2026}") { tokenDraft = ""; editingToken = true }
                    }
                }

                if AutoClient.current() != nil {
                    SettingRow(label: "Seedbox sign-in on the NAS",
                               hint: "Sends the qBittorrent sign-in Magnet already uses for magnets. It is checked against the seedbox once and then kept only on the NAS. A refused sign-in is never retried by itself, so a wrong password cannot get the NAS's address banned.") {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 8) {
                                loginStatus
                                if QBCredentialStore.exists() {
                                    Button(automatic.health?.seedboxLogin == true ? "Send Again" : "Send Magnet's Sign-In") { send() }
                                        .disabled(sending)
                                }
                                if sending { ProgressView().controlSize(.small) }
                            }
                            if let r = sendResult {
                                Text(r.text).font(.system(size: 10.5))
                                    .foregroundStyle(r.ok ? Theme.green : Theme.red)
                            }
                        }
                    }
                }

                if AutoClient.current() != nil {
                    SettingRow(label: "Seedbox plan",
                               hint: "The size you pay for. A shared seedbox reports its whole server's disk as free, so the room is worked out from this instead: the plan less what the seedbox holds, counted every half hour. It decides when downloads may start, and when superseeding gives way.") {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 6) {
                                TextField("750", text: $planDraft)
                                    .frame(width: 70).multilineTextAlignment(.trailing)
                                    .onSubmit { savePlan() }
                                Text("GB").font(.system(size: 12)).foregroundStyle(.secondary)
                                Button("Save") { savePlan() }
                                    .disabled(planDraft == space?.quotaBytes.map { Self.gb($0) })
                            }
                            if let error = planError {
                                Text(error).font(.system(size: 10.5)).foregroundStyle(Theme.red)
                            } else if let s = space, s.quotaBytes != nil, let used = s.usedBytes, let free = s.freeBytes {
                                Text("\(AutoFormat.bytes(used)) used, \(AutoFormat.bytes(free)) free")
                                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                            }
                        }
                    }
                }

                SettingRow(label: "Notifications",
                           hint: "Shown by macOS while Magnet is open, whichever mode is showing; Magnet looks at the NAS every two minutes. Clicking one opens the show it is about.") {
                    VStack(alignment: .leading, spacing: 6) {
                        Toggle("When a new episode is ready in the library", isOn: $settings.notifyArrived)
                        Toggle("When a better copy replaces one", isOn: $settings.notifyUpgraded)
                        Toggle("When something needs me", isOn: $settings.notifyAttention)
                    }
                    .toggleStyle(.checkbox).font(.system(size: 12))
                }

                Divider()

                SettingRow(label: "Where it searches",
                           hint: "The sites in the bar decide it, the home site included. Each one is matched to an indexer that can search TV, and only those are searched for new episodes. Add a site to the bar and it is searched; hide or remove it and it stops.") {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 8) {
                            if AutoClient.current() != nil {
                                if sources.busy {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Button("Send Sites Now") { syncNowFromHere() }
                                }
                            }
                            Text(statusLine).font(.system(size: 10.5)).foregroundStyle(.secondary)
                        }
                        coverageList
                    }
                }
            }
            .padding(18)
        }
        .sheet(isPresented: $editingToken) { tokenSheet }
        .task {
            await automatic.refresh()
            await loadPlan()
            await sources.refresh()
            // The NAS applies a new list when Prowlarr is awake, which can be minutes
            // away; keep the list honest while the tab is open.
            while !Task.isCancelled, sources.status?.pending ?? false {
                try? await Task.sleep(for: .seconds(5))
                await sources.refresh()
            }
        }
    }

    @ViewBuilder private var loginStatus: some View {
        if let h = automatic.health {
            if h.seedboxBlocked {
                Text(h.seedboxError ?? "The seedbox refused it").font(.system(size: 12)).foregroundStyle(Theme.red)
            } else if h.seedboxLogin {
                Text("On the NAS").font(.system(size: 12)).foregroundStyle(.secondary)
            } else {
                Text("Not sent yet").font(.system(size: 12)).foregroundStyle(Theme.orange)
            }
        } else {
            Text(automatic.error ?? "Checking\u{2026}").font(.system(size: 12)).foregroundStyle(.secondary)
        }
    }

    private var statusLine: String {
        if !sources.message.isEmpty { return sources.message }
        guard let st = sources.status else { return AutoClient.current() == nil ? "Set the NAS service and token first." : "" }
        if let err = st.error, !err.isEmpty, st.pending { return err }
        if st.pending { return "Sent; the NAS applies it when Prowlarr is awake." }
        if let at = st.appliedAt.flatMap(AutoDate.parse) {
            return "Applied \(at.formatted(.relative(presentation: .named)))."
        }
        return ""
    }

    @ViewBuilder private var coverageList: some View {
        let coverage = sources.status?.coverage ?? []
        let sent = Set((sources.status?.sites ?? []).map(\.name))
        VStack(alignment: .leading, spacing: 4) {
            ForEach(localSites, id: \.name) { site in
                let row = coverage.first { $0.site == site.name }
                HStack(spacing: 8) {
                    Circle()
                        .fill(row?.searched == true ? Theme.green
                              : (row == nil ? Color.secondary.opacity(0.4) : Color.secondary.opacity(0.25)))
                        .frame(width: 6, height: 6)
                    Text(site.name).font(.system(size: 11.5, weight: .medium)).frame(width: 150, alignment: .leading)
                    Text(row?.explanation ?? (sent.contains(site.name) ? "Waiting for the NAS" : "Not sent yet"))
                        .font(.system(size: 11)).foregroundStyle(row?.searched == true ? .primary : .secondary)
                        .lineLimit(1).truncationMode(.tail)
                }
            }
        }
    }

    private var tokenSheet: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("API token").font(.system(size: 13, weight: .semibold))
            Text("API_TOKEN from the service's .env on the NAS.")
                .font(.system(size: 11)).foregroundStyle(.secondary)
            SecureField("Token", text: $tokenDraft).textFieldStyle(.roundedBorder)
            if let tokenError {
                Text(tokenError).font(.system(size: 10.5)).foregroundStyle(Theme.red)
            }
            HStack {
                Spacer()
                Button("Cancel") { editingToken = false }.keyboardShortcut(.cancelAction)
                Button("Save") {
                    do {
                        try AutoToken.save(tokenDraft)
                        hasToken = AutoToken.value != nil
                        sources.serverChanged()
                        tokenDraft = ""
                        editingToken = false
                        syncSources()
                        Task { await automatic.refresh(); await sources.refresh() }
                    } catch {
                        tokenError = error.localizedDescription
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(tokenDraft.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20)
        .frame(width: 360)
    }

    /// 750000000000 -> "750".
    static func gb(_ bytes: Int64) -> String { String(Int((Double(bytes) / 1e9).rounded())) }

    private func loadPlan() async {
        guard let client = AutoClient.current(), let got = try? await client.seedboxSpace() else { return }
        space = got
        if planDraft.isEmpty, let q = got.quotaBytes { planDraft = Self.gb(q) }
    }

    private func savePlan() {
        let text = planDraft.trimmingCharacters(in: .whitespaces)
        let gb = text.isEmpty ? 0 : Double(text.replacingOccurrences(of: ",", with: "."))
        guard let gb, gb >= 0 else { planError = "A number of GB, such as 750"; return }
        guard let client = AutoClient.current() else { return }
        planError = nil
        Task {
            do {
                space = try await client.setSeedboxPlan(gb > 0 ? Int64(gb * 1e9) : nil)
                await automatic.refresh()
            } catch {
                planError = error.localizedDescription
            }
        }
    }

    private func send() {
        sending = true
        sendResult = nil
        Task {
            let err = await automatic.sendSeedboxLogin()
            sending = false
            sendResult = err.map { (false, $0) } ?? (true, "Sent. The seedbox accepted it.")
        }
    }

    private func syncNowFromHere() {
        sources.syncNow(localSites)
    }
}

// MARK: Sites

private struct SitesTab: View {
    @ObservedObject var bookmarks: BookmarkStore
    @ObservedObject var settings: AppSettings
    @State private var newTitle = ""
    @State private var newURL = ""
    @State private var infraText = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                SettingRow(label: "Home site",
                           hint: "Opened at launch and by the Home button. Leave empty and the app shows its setup screen instead.") {
                    MonoField(placeholder: "https://example.com/", text: $settings.homeURL)
                }

                Divider()

                SettingRow(label: "Sites in the bar",
                           hint: bookmarks.extras.isEmpty
                                 ? "None yet. Add one below, or mirror a Firefox bookmark folder."
                                 : "\(bookmarks.extras.count) added by hand.") {
                    if !bookmarks.extras.isEmpty {
                        VStack(spacing: 2) {
                            ForEach(bookmarks.extras) { bm in
                                HStack(spacing: 8) {
                                    Image(systemName: Categoriser.category(for: bm.url).symbol)
                                        .font(.system(size: 10)).foregroundStyle(.tertiary).frame(width: 14)
                                    Text(bm.chipLabel).font(.system(size: 11.5))
                                    Text(bm.url.host ?? "")
                                        .font(.system(size: 10, design: .monospaced))
                                        .foregroundStyle(.tertiary).lineLimit(1)
                                    Spacer()
                                    Button {
                                        bookmarks.removeExtra(bm)
                                    } label: {
                                        Image(systemName: "minus.circle")
                                    }
                                    .buttonStyle(.plain).foregroundStyle(.secondary)
                                }
                                .padding(.vertical, 2)
                            }
                        }
                        .padding(8)
                        .background(RoundedRectangle(cornerRadius: 6).fill(Theme.pillFill))
                    }
                }

                HStack(spacing: 8) {
                    TextField("Name", text: $newTitle).textFieldStyle(.roundedBorder).frame(width: 130)
                    MonoField(placeholder: "https://example.com/", text: $newURL)
                    Button("Add") { addSite() }.disabled(URL(string: newURL.trimmed)?.host == nil)
                }

                Divider()

                SettingRow(label: "Mirror a Firefox bookmark folder",
                           hint: statusLine) {
                    HStack(spacing: 8) {
                        TextField("Folder name", text: $settings.bookmarkFolder)
                            .textFieldStyle(.roundedBorder)
                        Button("Refresh") { bookmarks.refresh(force: true) }
                    }
                }

                SettingRow(label: "Never show these hosts",
                           hint: "Comma separated. Your own infrastructure — a seedbox, a NAS — rather than somewhere you get things from. Private, LAN and tailnet addresses are always excluded.") {
                    MonoField(placeholder: "seedbox.example.com", text: $infraText)
                        .onSubmit { commitInfra() }
                }

                if !bookmarks.hiddenBookmarks.isEmpty {
                    Divider()
                    SettingRow(label: "Hidden from the bar",
                               hint: "Hidden with the chip's context menu.") {
                        VStack(spacing: 2) {
                            ForEach(bookmarks.hiddenBookmarks) { bm in
                                HStack {
                                    Text(bm.chipLabel).font(.system(size: 11))
                                    Spacer()
                                    Button("Show") { bookmarks.setHidden(bm, false) }
                                        .buttonStyle(.link).font(.system(size: 11))
                                }
                            }
                        }
                    }
                }
            }
            .padding(18)
        }
        .onAppear { infraText = settings.infrastructureHosts.joined(separator: ", ") }
        .onDisappear { commitInfra() }
    }

    private var statusLine: String {
        let folder = settings.bookmarkFolder.trimmed
        if folder.isEmpty { return "Empty means no import. Nothing is read from Firefox." }
        if let error = bookmarks.lastError { return error }
        return "\(bookmarks.bookmarks.count) sites mirrored from “\(folder)”."
    }

    private func addSite() {
        guard let url = URL(string: newURL.trimmed), url.host != nil else { return }
        bookmarks.addExtra(title: newTitle.trimmed, url: url)
        newTitle = ""; newURL = ""
    }

    private func commitInfra() {
        let hosts = infraText.split(separator: ",")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        if hosts != settings.infrastructureHosts { settings.infrastructureHosts = hosts }
    }
}

// MARK: Connection

private struct ConnectionTab: View {
    @ObservedObject var routes: RouteStore
    @ObservedObject var settings: AppSettings
    @State private var editingCredentials = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                SettingRow(label: "Route",
                           hint: "Every site loads through the NAS forward proxy. There "
                               + "is no direct option: reaching these sites straight from "
                               + "this Mac is what an ordinary browser already does, and a "
                               + "tunnel that quietly stops being used on a permissive "
                               + "network looks exactly like one that is working.") {
                    HStack(spacing: 6) {
                        Image(systemName: "lock.shield")
                            .foregroundStyle(.secondary)
                        Text(routeHint).font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }

                Divider()

                SettingRow(label: "Forward proxy",
                           hint: "An HTTP CONNECT proxy, used by the Via NAS route. It must be a FORWARD proxy: a reverse proxy terminates TLS and rewrites the origin, so a Cloudflare challenge behind one never completes. CONNECT tunnels raw TLS straight through, and the challenge solves normally.") {
                    HStack(spacing: 8) {
                        MonoField(placeholder: "proxy host or IP", text: $settings.proxyHost)
                        MonoField(placeholder: "port",
                                  text: Binding(get: { String(settings.proxyPort) },
                                                set: { settings.proxyPort = Int($0) ?? settings.proxyPort }),
                                  width: 70)
                    }
                }

                SettingRow(label: "At home (optional)",
                           hint: "The same proxy's address on your home network, used when the address above does not answer -- say the NAS has dropped off Tailscale. Sites still load only through the proxy, never directly.") {
                    MonoField(placeholder: "home network address", text: $settings.proxyHomeHost)
                }

                SettingRow(label: "Proxy sign-in",
                           hint: "Stored in the Keychain, never in a file. Required when the proxy is published through Docker, which rewrites the source address and makes IP allowlisting useless.") {
                    HStack(spacing: 8) {
                        Text(ProxyCredentialStore.exists() ? "Saved" : "Not set")
                            .font(.system(size: 11))
                            .foregroundStyle(ProxyCredentialStore.exists() ? .secondary : .tertiary)
                        Button("Set…") { editingCredentials = true }
                    }
                }

                Divider()
                HStack(spacing: 8) {
                    Button("Check Now") {
                        NotificationCenter.default.post(name: .qbRecheck, object: nil)
                    }
                    Text(statusText).font(.system(size: 11)).foregroundStyle(.secondary)
                }
            }
            .padding(18)
        }
        .sheet(isPresented: $editingCredentials) {
            CredentialSheet(title: "Proxy sign-in") { user, pass in
                ProxyCredentialStore.save(user: user, pass: pass)
            }
        }
    }

    private var routeHint: String {
        switch routes.status {
        case .probing: return "Checking the proxy\u{2026}"
        case .offline: return "Not reachable — nothing will load"
        case .live: return "Tunnelled through the NAS over Tailscale"
        }
    }

    private var statusText: String {
        switch routes.status {
        case .probing: return "Checking…"
        case .offline(let why): return why
        case .live(let route): return "Live on \(route.label)."
        }
    }
}

// MARK: Torrent client

private struct ClientTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject var plugins: SearchPluginSync
    @ObservedObject var bookmarks: BookmarkStore
    @State private var editingCredentials = false
    @State private var testResult: String?

    /// What each site in the bar maps to, worked out locally so the list is honest
    /// before anything is installed rather than only after a sync has run.
    /// Exactly what a sync would act on, so the list below and the button agree.
    private var syncedSites: [URL] {
        Bookmark.withHome(bookmarks.visible, home: settings.home).map(\.url)
    }

    private var coverage: [(site: String, plugin: String?)] {
        var seen = Set<String>()
        var rows: [(String, String?)] = []
        for url in syncedSites {
            guard let host = url.host, SearchPluginPlan.isSearchableSite(host) else { continue }
            let domain = registrableDomain(host)
            guard !seen.contains(domain) else { continue }
            seen.insert(domain)
            let candidates = [domain] + RootView.mirrorDomains(url).map { registrableDomain($0) }
            let match = candidates.lazy.compactMap { SearchPluginCatalogue.plugin(forDomain: $0) }.first
            rows.append((domain, match?.site))
        }
        return rows.map { (site: $0.0, plugin: $0.1) }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                SettingRow(label: "qBittorrent Web API",
                           hint: "Magnet and .torrent links are posted here instead of being handed to another app, and it is what the qBittorrent pane shows (\u{2303}\u{2318}S). Often a reverse proxy in front of the client rather than the client's own port, which is what makes this work on networks that block it. Empty means magnets are left alone.") {
                    MonoField(placeholder: "http://host:8080/", text: $settings.qbBaseURL)
                }

                SettingRow(label: "Sign-in",
                           hint: "Stored in the Keychain, in the same item as the proxy sign-in.") {
                    HStack(spacing: 8) {
                        Text(QBCredentialStore.exists() ? "Saved" : "Not set")
                            .font(.system(size: 11))
                            .foregroundStyle(QBCredentialStore.exists() ? .secondary : .tertiary)
                        Button("Set…") { editingCredentials = true }
                    }
                }

                Divider()

                Toggle("Add a search plugin when a site is added",
                       isOn: $settings.syncSearchPlugins)
                    .font(.system(size: 12, weight: .medium))
                Text("Sites in the bar are matched against a built-in list of published "
                     + "qBittorrent search plugins, and the missing ones are installed. "
                     + "Only these addresses are ever fetched -- nothing a page suggests. "
                     + "Plugins are never removed.")
                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                HStack(spacing: 8) {
                    Button(plugins.busy ? "Syncing\u{2026}" : "Sync Now") {
                        plugins.syncNow(sites: syncedSites, alsoKnownAs: RootView.mirrorDomains)
                    }
                    .disabled(plugins.busy || settings.qbBase == nil)
                    if !plugins.status.isEmpty {
                        Text(plugins.status).font(.system(size: 11)).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                if !coverage.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(coverage, id: \.site) { row in
                            HStack(spacing: 6) {
                                Text(row.site)
                                    .font(.system(size: 10.5, design: .monospaced))
                                    .frame(width: 190, alignment: .leading)
                                Text(row.plugin ?? "no published plugin")
                                    .font(.system(size: 10.5))
                                    .foregroundStyle(row.plugin == nil ? .tertiary : .secondary)
                            }
                        }
                    }
                    .padding(.top, 2)
                }

                Divider()
                HStack(spacing: 8) {
                    Button("Test Reachability") { test() }
                        .disabled(settings.qbBase == nil)
                    if let testResult {
                        Text(testResult).font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }
                Text("Reachability only — a sign-in failure shows when a magnet is actually sent.")
                    .font(.system(size: 10)).foregroundStyle(.tertiary)
            }
            .padding(18)
        }
        .sheet(isPresented: $editingCredentials) {
            CredentialSheet(title: "qBittorrent sign-in") { user, pass in
                QBCredentialStore.save(username: user, password: pass)
                NotificationCenter.default.post(name: .qbCredentialsChanged, object: nil)
            }
        }
    }

    private func test() {
        guard let base = settings.qbBase else { return }
        testResult = "Checking…"
        Task {
            let ok = await Reachability.answers(base)
            testResult = ok ? "Answering." : "No answer."
        }
    }
}

// MARK: Downloads

private struct DownloadsTab: View {
    @ObservedObject var settings: AppSettings
    @State private var mountResult: String?
    @State private var hostsText = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("Files download to this Mac first and move to the share once whole — "
                     + "a download writes incrementally, and doing that over SMB is slow and "
                     + "leaves half-written files when the link drops.")
                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                SettingRow(label: "Staging folder on this Mac",
                           hint: "Anything left here means the share was unreachable; it is swept over on the next successful mount.") {
                    HStack(spacing: 8) {
                        MonoField(placeholder: AppSettings.defaultLocalRoot.path,
                                  text: $settings.archiveLocalPath)
                        Button("Reveal") {
                            NSWorkspace.shared.activateFileViewerSelecting([settings.localRoot])
                        }
                    }
                }

                Divider()

                SettingRow(label: "SMB share",
                           hint: "Mounted only when a download starts. Leave any field empty and downloads simply stay on this Mac.") {
                    HStack(spacing: 8) {
                        MonoField(placeholder: "host", text: $settings.nasHost)
                        MonoField(placeholder: "share", text: $settings.nasShare, width: 130)
                        MonoField(placeholder: "user", text: $settings.nasUser, width: 110)
                    }
                }

                SettingRow(label: "Folder on the share",
                           hint: "Point this at a folder nothing else manages. If it is somewhere a media pipeline watches, captured files get imported, renamed and moved out from under you.") {
                    MonoField(placeholder: "Direct", text: $settings.archiveRoot, width: 180)
                }

                SettingRow(label: "File hosts allowed to send downloads",
                           hint: "A site in the bar can always send you a file, and so "
                               + "can the site you are reading. Anything else is "
                               + "refused — that is what stops a page starting a "
                               + "download off the back of a click you meant for "
                               + "something else. When a real file host is refused, "
                               + "its name is in the message; add it here once. "
                               + "Comma separated.") {
                    MonoField(placeholder: "1fichier.com, datanodes.to", text: $hostsText)
                }

                SettingRow(label: "Where each kind goes",
                           hint: "The site's own category decides; the file extension only breaks the tie for a site that covers several types.") {
                    HStack(spacing: 8) {
                        ForEach(Categoriser.alwaysShown) { category in
                            VStack(alignment: .leading, spacing: 2) {
                                Label(category.label, systemImage: category.symbol)
                                    .font(.system(size: 9)).foregroundStyle(.tertiary).labelStyle(.iconOnly)
                                MonoField(placeholder: category.label,
                                          text: Binding(
                                            get: { settings.categoryFolders[category.rawValue] ?? "" },
                                            set: { settings.categoryFolders[category.rawValue] = $0 }),
                                          width: 92)
                            }
                        }
                    }
                }

                Divider()
                HStack(spacing: 8) {
                    Button("Mount Now") { mount() }
                        .disabled(!settings.nasConfigured)
                    if let mountResult {
                        Text(mountResult).font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }
            }
            .padding(18)
        }
        .onAppear { hostsText = settings.allowedDownloadHosts.joined(separator: ", ") }
        .onDisappear { commitHosts() }
    }

    /// Stored as registrable domains, so a host added as a full URL or with a `www.`
    /// still matches what a download actually arrives from.
    /// Exact hosts, as the download check compares them (Downloads.isTrustedFileHost):
    /// a file host is approved host by host, never by its whole domain. Reducing the
    /// entry to its domain here meant a CDN host such as dl3.example.com, typed in as the
    /// refusal named it, was saved as example.com and never matched.
    private func commitHosts() {
        let hosts = hostsText.split(separator: ",")
            .map { $0.trimmingCharacters(in: .whitespaces).lowercased() }
            .map { entry -> String in
                guard let url = URL(string: entry), let host = url.host else {
                    // A bare host with a path or port typed after it.
                    return String(entry.split(separator: "/").first ?? "")
                        .split(separator: ":").first.map(String.init) ?? entry
                }
                return host
            }
            .filter { !$0.isEmpty && $0.contains(".") }
        if hosts != settings.allowedDownloadHosts { settings.allowedDownloadHosts = hosts }
    }

    private func mount() {
        mountResult = "Mounting…"
        DispatchQueue.global(qos: .userInitiated).async {
            let volume = DownloadManager.ensureMounted()
            DispatchQueue.main.async {
                mountResult = volume == nil ? "Could not mount." : "Mounted."
            }
        }
    }
}

// MARK: Mirrors

private struct MirrorsTab: View {
    @ObservedObject var settings: AppSettings
    @ObservedObject private var directory = MirrorDirectory.shared
    @State private var newID = ""
    @State private var newName = ""
    @State private var newPage = ""
    @State private var newURLs = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("When a site stops answering, the app moves to another of its domains "
                     + "and remembers the choice. Only a transport failure counts — an HTTP "
                     + "rejection, a Cloudflare challenge above all, proves the domain is alive.")
                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                SettingRow(label: "Your mirror sets",
                           hint: settings.curatedMirrors.isEmpty
                                 ? "None. Add one below to give a site somewhere to fall back to."
                                 : "Checked before anything discovered in bulk.") {
                    if !settings.curatedMirrors.isEmpty {
                        VStack(spacing: 3) {
                            ForEach(settings.curatedMirrors) { set in
                                HStack(spacing: 8) {
                                    Text(set.name).font(.system(size: 11.5, weight: .medium))
                                    if let page = set.page {
                                        Label(page, systemImage: "arrow.clockwise")
                                            .font(.system(size: 9)).foregroundStyle(.tertiary)
                                    }
                                    Text("\(set.urls.count) domains")
                                        .font(.system(size: 10)).foregroundStyle(.tertiary)
                                    Spacer()
                                    Button {
                                        settings.curatedMirrors.removeAll { $0.id == set.id }
                                    } label: { Image(systemName: "minus.circle") }
                                        .buttonStyle(.plain).foregroundStyle(.secondary)
                                }
                            }
                        }
                        .padding(8)
                        .background(RoundedRectangle(cornerRadius: 6).fill(Theme.pillFill))
                    }
                }

                SettingRow(label: "Add a set",
                           hint: "A Wikipedia article name is optional; when given, the domain list is re-read from that article's infobox, which is how a site that rotates domains keeps working.") {
                    VStack(spacing: 6) {
                        HStack(spacing: 8) {
                            TextField("id", text: $newID).textFieldStyle(.roundedBorder).frame(width: 110)
                            TextField("Name", text: $newName).textFieldStyle(.roundedBorder).frame(width: 130)
                            TextField("Wikipedia article (optional)", text: $newPage)
                                .textFieldStyle(.roundedBorder)
                        }
                        HStack(spacing: 8) {
                            MonoField(placeholder: "https://a.example/, https://b.example/", text: $newURLs)
                            Button("Add") { addSet() }.disabled(newID.trimmed.isEmpty)
                        }
                    }
                }

                Divider()

                Toggle("Also use FMHY's published mirror list", isOn: $settings.fmhyEnabled)
                    .font(.system(size: 11.5))
                Text("Adds mirrors for hundreds of sites in bulk. Your own sets always win.")
                    .font(.system(size: 10)).foregroundStyle(.tertiary)

                SettingRow(label: "Re-check upstreams every") {
                    HStack(spacing: 8) {
                        MonoField(placeholder: "6",
                                  text: Binding(get: { String(settings.mirrorRefreshHours) },
                                                set: { settings.mirrorRefreshHours = Int($0) ?? 6 }),
                                  width: 60)
                        Text("hours").font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }

                HStack(spacing: 8) {
                    Button("Refresh Now") { Task { await directory.refresh(force: true) } }
                    Text(directory.status).font(.system(size: 11)).foregroundStyle(.secondary)
                }
            }
            .padding(18)
        }
    }

    private func addSet() {
        let urls = newURLs.split(separator: ",")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        let id = newID.trimmed
        guard !id.isEmpty, !settings.curatedMirrors.contains(where: { $0.id == id }) else { return }
        settings.curatedMirrors.append(
            CuratedMirror(id: id,
                          name: newName.trimmed.isEmpty ? id : newName.trimmed,
                          page: newPage.trimmed.isEmpty ? nil : newPage.trimmed,
                          urls: urls))
        newID = ""; newName = ""; newPage = ""; newURLs = ""
    }
}

// MARK: Appearance

private struct AppearanceTab: View {
    @ObservedObject var settings: AppSettings
    /// The field is edited as text and committed on Return, rather than bound straight
    /// to the setting: the page rezooms live, so a half-typed "1" would throw it to the
    /// minimum and back on the way to "105".
    @State private var zoomText = ""

    private var zoomPercent: String {
        String(Int((settings.effectiveSiteZoom * 100).rounded()))
    }

    private func nudgeZoom(_ delta: Double) {
        settings.siteZoom = min(AppSettings.siteZoomRange.upperBound,
                                max(AppSettings.siteZoomRange.lowerBound,
                                    settings.effectiveSiteZoom + delta))
    }

    private func commitZoom() {
        guard let typed = Double(zoomText.trimmingCharacters(in: .whitespaces)), typed > 0
        else { zoomText = zoomPercent; return }
        settings.siteZoom = min(AppSettings.siteZoomRange.upperBound,
                                max(AppSettings.siteZoomRange.lowerBound, typed / 100))
        zoomText = zoomPercent
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                SettingRow(label: "Site zoom",
                           hint: "How large pages are drawn. This reflows the layout rather "
                               + "than magnifying the finished picture, so nothing is cut "
                               + "off at the right-hand edge. Pinch on any page to go "
                               + "further still.") {
                    HStack(spacing: 8) {
                        MonoField(placeholder: "105", text: $zoomText, width: 60)
                        Text("%").font(.system(size: 11)).foregroundStyle(.secondary)
                        Stepper("",
                                onIncrement: { nudgeZoom(0.05) },
                                onDecrement: { nudgeZoom(-0.05) })
                            .labelsHidden()
                        Spacer()
                        Button("Reset") { settings.siteZoom = AppSettings.defaultSiteZoom }
                            .font(.system(size: 11))
                            .disabled(abs(settings.siteZoom - AppSettings.defaultSiteZoom) < 0.005)
                    }
                    .onSubmit { commitZoom() }
                }
                .onAppear { zoomText = zoomPercent }
                .onChange(of: settings.siteZoom) { _, _ in zoomText = zoomPercent }

                SettingRow(label: "Translate pages",
                           hint: "Pages in another language are translated into "
                               + "\(Locale.current.localizedString(forLanguageCode: Locale.current.language.languageCode?.identifier ?? "en") ?? "your language") "
                               + "as they load, on this Mac. macOS asks once to download each language.") {
                    Toggle("Translate automatically", isOn: $settings.translatePages)
                        .toggleStyle(.switch).controlSize(.small)
                }

                Divider()

                // Sites are shown as their authors built them.
                //
                // There was a restyling engine here that imposed one theme across every
                // site: one typeface, one palette, backgrounds stripped, logos replaced
                // with text. It looked good and it could not be reconciled with the
                // content blocker. Both want authority over the same elements -- the
                // blocker hides things, the restyler repaints everything it can reach --
                // and adverts kept surfacing through the repaint. Blocking wins; it is
                // the one of the two that matters.
                Text("Sites keep their own appearance.")
                    .font(.system(size: 12, weight: .medium))
                Text("Pages are shown as their authors built them. An earlier version "
                     + "imposed a single theme across every site, which fought with the "
                     + "content blocker over the same elements and let adverts through. "
                     + "Blocking is the more important of the two.")
                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(18)
        }
    }
}


private struct BlockingTab: View {
    @ObservedObject var blocker: ContentBlocker

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                SettingRow(label: "Content blocking", hint: blocker.status) {
                    HStack(spacing: 6) {
                        Image(systemName: blocker.ruleLists.isEmpty ? "shield.slash" : "shield.lefthalf.filled")
                            .foregroundStyle(blocker.ruleLists.isEmpty
                                             ? Theme.red : Theme.green)
                        Text(blocker.ruleLists.isEmpty ? "Off" : "Blocking")
                            .font(.system(size: 12, weight: .medium))
                    }
                }

                Text("Converted from uBlock Origin's own filter lists into WebKit's native "
                     + "content blocker. Network and cosmetic rules carry over; uBO scriptlets "
                     + "and procedural filters have no WebKit equivalent.")
                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                Text("Rebuild the lists with tools/build-blocklist.py, then rebuild the app.")
                    .font(.system(size: 10)).foregroundStyle(.tertiary)
            }
            .padding(18)
        }
    }
}

// MARK: About

private struct AboutTab: View {
    @ObservedObject var settings: AppSettings

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                row("Name", AppSettings.appName)
                row("Version", (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "—")
                row("Bundle id", AppSettings.bundleID)
                row("Settings domain", AppSettings.bundleID)
                row("Staging folder", settings.localRoot.path)
                Divider()
                Text("The bundle id is also where settings are stored and how Keychain items "
                     + "and macOS permissions are matched, so changing it starts over.")
                    .font(.system(size: 10)).foregroundStyle(.tertiary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(18)
        }
    }

    @ViewBuilder
    private func row(_ label: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(label).font(.system(size: 11, weight: .medium)).frame(width: 110, alignment: .leading)
            Text(value).font(.system(size: 11, design: .monospaced))
                .foregroundStyle(.secondary).textSelection(.enabled)
        }
    }
}

// MARK: Credentials

/// Writes a username and password straight to the Keychain. Nothing is ever read
/// back for display: a read is an ACL check, and an ACL check the user has not
/// permanently approved is a password box.
private struct CredentialSheet: View {
    let title: String
    let onSave: (String, String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var user = ""
    @State private var pass = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title).font(.system(size: 14, weight: .semibold))
            TextField("Username", text: $user).textFieldStyle(.roundedBorder)
            SecureField("Password", text: $pass).textFieldStyle(.roundedBorder)
            Text("Saved to your login Keychain. Choose “Always Allow” when macOS asks, "
                 + "or it will ask again every time.")
                .font(.system(size: 10)).foregroundStyle(.tertiary)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Save") { onSave(user, pass); dismiss() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(user.isEmpty)
            }
        }
        .padding(18)
        .frame(width: 340)
    }
}

private extension String {
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}

/// A line over the browser for something worth knowing while sites still load: the
/// proxy is reached by its home address, or its Tailscale sign-in expires soon.
private struct RouteNoteBar: View {
    let text: String
    let onCheck: () -> Void
    let onDismiss: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "exclamationmark.triangle").foregroundStyle(Theme.orange)
            Text(text).font(.system(size: 11.5)).foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Button("Check Again", action: onCheck).controlSize(.small)
            Button { onDismiss() } label: { Image(systemName: "xmark").font(.system(size: 9, weight: .semibold)) }
                .buttonStyle(.plain).foregroundStyle(.secondary).help("Hide until the route is checked again")
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 7)
        .background(Theme.orange.opacity(0.12))
        .overlay(alignment: .bottom) { Divider().overlay(Theme.hairline) }
    }
}
