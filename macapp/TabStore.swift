import AppKit
import Combine
import WebKit

/// The browser's tabs: one WebController per tab, each with its own page, history and
/// redirect guard, all on the shared route, filters, cookies and downloads.
///
/// The tab list itself (which tabs, which is showing, what was closed) is TabList, kept
/// free of WebKit so it can be tested; this class owns the pages behind it. Pages are
/// built on demand: a restored tab costs nothing until it is shown.
@MainActor
final class TabStore: ObservableObject {
    @Published private(set) var list = TabList(home: nil)
    /// Notices from any tab, shown across the window.
    @Published private(set) var toast: String?
    @Published private(set) var toastIsError = false
    /// Bumped when the page on screen is a different web view (another tab, or a
    /// rebuild), so the pane swaps it in.
    @Published private(set) var generation = 0
    /// False until the first route is known: before that no page may be built.
    private(set) var restored = false

    private var controllers: [UUID: WebController] = [:]
    /// The search queue's tab, while it is open.
    private(set) var liveQueueID: UUID?
    /// The queue is paused on something only the owner can clear: its tab shows a warning.
    @Published var liveQueueNeedsYou = false
    /// Its X (or Close Other Tabs) closed it: the queue stops until the next launch.
    var onLiveQueueClosed: (() -> Void)?
    private var proxies: [ProxyConfiguration] = []
    private var ruleLists: [WKContentRuleList] = []
    private var home: URL?
    private var selectedChanges: AnyCancellable?
    private var saveWork: DispatchWorkItem?
    private var toastClear: DispatchWorkItem?
    private var rebuildWork: DispatchWorkItem?
    private var rebuildGate = RebuildGate()
    /// An address asked for before the route was known (the address bar, a chip, Home
    /// during "Finding a route…"): kept, and opened once the route is there, never sent
    /// without it.
    private var waitingAddress: URL?
    private var terminateObserver: NSObjectProtocol?

    init() {
        // The save waits a second to gather changes; quitting must not lose the last one.
        terminateObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.willTerminateNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.saveWork?.cancel()
                self?.save()
            }
        }
    }

    static let defaultsKey = "browser.tabs"

    /// The tab on screen.
    var selected: WebController { controller(for: list.current.id) }

    /// The page behind a tab, built the first time it is asked for. A tab whose page
    /// has not been built yet shows its saved address until it is loaded.
    func controller(for id: UUID, asClick: Bool = false) -> WebController {
        if let existing = controllers[id] { return existing }
        // Before the route is known, a placeholder leaves the shared store's proxy alone.
        let web = WebController(proxies: restored ? proxies : nil, ruleLists: ruleLists)
        let record = list.tabs.first(where: { $0.id == id })
        web.isLiveQueue = record?.role == .liveQueue
        // The queue's tab opens nothing: no new tabs, no windows.
        if !web.isLiveQueue {
            web.onOpenTab = { [weak self] url, opening, byClick in
                self?.open(url, opening: opening, from: id, byClick: byClick)
            }
        }
        web.onToast = { [weak self] text, isError in self?.showToast(text, isError: isError) }
        web.onChange = { [weak self, weak web] in
            guard let self, let web, let url = web.url else { return }
            self.list.update(id, url: url, title: web.title)
            self.scheduleSave()
        }
        // The queue's tab loads only what the queue asks for, so showing it never loads a page.
        if let record, !web.isLiveQueue {
            web.setPending(record.url ?? home, asClick: asClick && record.url != nil)
        }
        controllers[id] = web
        return web
    }

    /// The search queue's tab: opened last, behind, never selected. Nil until the route is known.
    func openLiveQueue() -> WebController? {
        guard restored else { return nil }
        if let id = liveQueueID, let web = controllers[id] { return web }
        let record = list.openBehind(nil, role: .liveQueue)
        liveQueueID = record.id
        return controller(for: record.id)
    }

    // MARK: Route

    /// The route or filters changed (or are known for the first time). Every tab is
    /// rebuilt on them and keeps its page: the one on screen reloads now, the others
    /// when next shown. Requests that arrive together (launch resolves the route and
    /// then hears it go live) are done once, with the latest values.
    func rebuildAll(proxies: [ProxyConfiguration], ruleLists: [WKContentRuleList], home: URL?,
                    check: Int) {
        self.home = home
        // One route check sets off more than one request; only the first rebuilds.
        let key = "\(check)|" + ruleLists.map(\.identifier).joined(separator: ",")
        guard rebuildGate.shouldApply(key: key) else { return }
        self.proxies = proxies
        self.ruleLists = ruleLists
        rebuildWork?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.applyRebuild() }
        rebuildWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25, execute: work)
    }

    private func applyRebuild() {
        rebuildWork = nil
        if !restored {
            restored = true
            // Anything built before the route was known shows nothing and is dropped.
            controllers.values.forEach { $0.tearDown() }
            controllers = [:]
            list = Self.savedList() ?? TabList(home: home)
            let web = selected
            if let waiting = waitingAddress {
                waitingAddress = nil
                web.load(waiting)
            } else {
                web.loadPendingIfNeeded()
                if web.pendingURL == nil, web.url == nil, let home { web.load(home) }
            }
            NavigationLog.write("tabs", "restored \(list.tabs.count) tab(s); showing \(list.selected + 1)")
        } else {
            let showing = list.current.id
            for (id, web) in controllers {
                web.rebuildKeepingPage(proxies: proxies, ruleLists: ruleLists, loadNow: id == showing)
            }
            let web = selected
            if web.url == nil, web.pendingURL == nil, let home { web.load(home) }
        }
        follow(selected)
        generation += 1
    }

    /// Opens an address in the tab on screen: the address bar, a chip, Home. Before the
    /// route is known it waits for it.
    func load(_ url: URL) {
        guard restored else {
            waitingAddress = url
            return
        }
        let web = selected
        web.load(url)
        web.focusPage()
    }

    /// A new home leaves open tabs as they are; new tabs open on it. A tab with no
    /// page at all (the first run, before any home was set) goes there.
    func setHome(_ url: URL?) {
        home = url
        guard restored, let url else { return }
        let web = selected
        if web.url == nil, web.pendingURL == nil { web.load(url) }
    }

    func applyZoom() { controllers.values.forEach { $0.applyZoom() } }

    // MARK: Tabs

    /// A new tab after the current one: on the home page when no address is given.
    func newTab(_ url: URL? = nil, opening: TabOpening = .foreground) {
        open(url, opening: opening, from: list.current.id, byClick: false)
    }

    /// `byClick`: a page opened it (Cmd-click, a clicked new-window link), so its first
    /// page gets the trust of that click rather than the app's (TabTrust).
    private func open(_ url: URL?, opening: TabOpening, from opener: UUID, byClick: Bool) {
        guard restored, opening == .background || opening == .foreground else { return }
        let record = list.open(url ?? home, from: opener, select: opening == .foreground)
        let web = controller(for: record.id, asClick: byClick && url != nil)
        web.loadPendingIfNeeded()
        if opening == .foreground { showSelected() }
        scheduleSave()
    }

    func close(_ id: UUID) {
        guard restored else { return }
        let wasShowing = list.current.id == id
        list.close(id, home: home)
        if let web = controllers.removeValue(forKey: id) { web.tearDown() }
        if wasShowing { showSelected() }
        liveQueueClosed(id)
        scheduleSave()
    }

    private func liveQueueClosed(_ id: UUID) {
        guard id == liveQueueID else { return }
        liveQueueID = nil
        onLiveQueueClosed?()
    }

    /// The kept tab is shown first, so the ones closing never build or load on the way.
    func closeOthers(than id: UUID) {
        guard restored, list.tabs.contains(where: { $0.id == id }) else { return }
        list.select(id)
        for other in list.tabs.map(\.id) where other != id {
            list.close(other, home: home)
            controllers.removeValue(forKey: other)?.tearDown()
            liveQueueClosed(other)
        }
        showSelected()
        scheduleSave()
    }

    func reopen() {
        guard restored, list.reopen() != nil else { return }
        showSelected()
        scheduleSave()
    }

    func select(_ id: UUID) {
        guard restored, id != list.current.id else { return }
        list.select(id)
        showSelected()
        scheduleSave()
    }

    /// Next (+1) or previous (-1) tab, wrapping round.
    func step(_ delta: Int) {
        guard restored, list.tabs.count > 1 else { return }
        list.step(delta)
        showSelected()
        scheduleSave()
    }

    /// Puts the selected tab's page on screen, loading it if it is waiting.
    private func showSelected() {
        let web = selected
        web.loadPendingIfNeeded()
        follow(web)
        generation += 1
        // Once the pane has swapped the page in.
        DispatchQueue.main.async { [weak web] in web?.focusPage() }
    }

    /// The window redraws when the tab on screen changes: its progress, title, back
    /// button and the rest are read through this store.
    private func follow(_ web: WebController) {
        selectedChanges = web.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
    }

    // MARK: Notices

    func showToast(_ text: String, isError: Bool) {
        NavigationLog.write("notice", (isError ? "error: " : "") + text)
        toast = text
        toastIsError = isError
        toastClear?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.toast = nil }
        toastClear = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: work)
    }

    // MARK: Saving

    private func scheduleSave() {
        saveWork?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.save() }
        saveWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1, execute: work)
    }

    private func save() {
        guard restored, let data = try? JSONEncoder().encode(list.withoutRoleTabs(home: home)) else { return }
        UserDefaults.standard.set(data, forKey: Self.defaultsKey)
    }

    private static func savedList() -> TabList? {
        guard let data = UserDefaults.standard.data(forKey: defaultsKey),
              let saved = try? JSONDecoder().decode(TabList.self, from: data),
              !saved.tabs.isEmpty else { return nil }
        return saved
    }
}
