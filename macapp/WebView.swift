import AppKit
import SwiftUI
import WebKit

/// Compiles the converted uBlock Origin lists into WebKit's native content blocker.
///
/// WKWebView cannot run a Firefox extension, but WebKit ships the same engine
/// Safari content blockers use. Compilation is cached on disk by identifier, so the
/// ~5s first run happens once per list version and later launches are instant.
@MainActor
final class ContentBlocker: ObservableObject {
    @Published private(set) var ruleLists: [WKContentRuleList] = []
    @Published private(set) var status: String = "Loading filters…"
    @Published private(set) var ruleCount: Int = 0

    private let store = WKContentRuleListStore.default()

    func load() async {
        guard let store else { status = "Content blocker unavailable"; return }
        guard let resources = Bundle.main.resourceURL else { return }

        let files = ((try? FileManager.default.contentsOfDirectory(atPath: resources.path)) ?? [])
            .filter { $0.hasPrefix("blocklist-") && $0.hasSuffix(".json") }
            .sorted()
        if files.isEmpty { status = "No filter lists bundled"; return }

        var loaded: [WKContentRuleList] = []
        var total = 0
        for file in files {
            let url = resources.appendingPathComponent(file)
            // Version the identifier by content size so a rebuilt list recompiles
            // instead of silently serving the stale cached bytecode.
            let attrs = try? FileManager.default.attributesOfItem(atPath: url.path)
            let size = (attrs?[.size] as? Int) ?? 0
            let identifier = "\(file).\(size)"

            if let cached = try? await store.contentRuleList(forIdentifier: identifier) {
                loaded.append(cached)
                continue
            }
            guard let json = try? String(contentsOf: url, encoding: .utf8) else { continue }
            total += json.reduce(0) { $1 == "{" ? $0 + 1 : $0 }
            if let compiled = try? await store.compileContentRuleList(forIdentifier: identifier,
                                                                      encodedContentRuleList: json) {
                loaded.append(compiled)
            }
        }
        ruleLists = loaded
        ruleCount = total
        if loaded.isEmpty {
            status = "Filters failed to load"
        } else {
            var text = "\(loaded.count) filter lists active"
            if loaded.count < files.count {
                // A list that fails to compile vanishes without this; try? eats it.
                text += " (\(files.count - loaded.count) failed to compile)"
            }
            // Age is the failure nobody sees: the shield says Blocking either way,
            // while ad hosts that appeared since generation walk straight through.
            if let first = files.first {
                let url = resources.appendingPathComponent(first)
                if let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
                   let modified = attrs[.modificationDate] as? Date {
                    let days = Int(Date().timeIntervalSince(modified) / 86_400)
                    if days >= 10 {
                        text += " — built \(days) days ago; rebuild the app to refresh them"
                    }
                }
            }
            status = text
        }
    }
}

@MainActor
final class WebController: NSObject, ObservableObject {
    @Published private(set) var isLoading = false
    @Published private(set) var progress: Double = 0
    @Published private(set) var canGoBack = false
    @Published private(set) var canGoForward = false
    /// The page's title and address, for the tab and the address bar.
    @Published private(set) var title = ""
    @Published private(set) var url: URL?
    @Published private(set) var toast: String?
    @Published private(set) var toastIsError = false
    /// True while Cloudflare's interstitial is on screen. It renders 1337x's own
    /// nav bar with zero listings for ~6s, which reads as a broken page rather than
    /// a loading one — so the UI covers it instead of showing a half-page.
    @Published private(set) var isChallenged = false

    /// Reported when a load fails in a way that suggests the route is blocked.
    var onLoadFailure: ((String) -> Void)?
    /// Asked to open a page in another tab: a Cmd-click or middle-click (behind this
    /// one), or a link meant for a new window that you really clicked (in front).
    var onOpenTab: ((URL, TabOpening, _ byClick: Bool) -> Void)?
    /// Where notices go when the window shows them rather than this page.
    var onToast: ((String, Bool) -> Void)?
    /// The page's address or title changed, so the saved tab list can follow.
    var onChange: (() -> Void)?
    /// The search queue's tab: it loads only what the queue asks for, translates nothing,
    /// never switches mirror on its own, and reports its loads to the queue.
    var isLiveQueue = false
    /// The web view was replaced (route or filters changed); the queue redoes its step.
    var onRebuilt: (() -> Void)?
    /// A main-frame load finished or failed (queue tab only).
    var onPageEvent: ((LivePageEvent) -> Void)?
    /// The main-frame response the queue judges this load by (queue tab only): the last one, except
    /// that a bot check's answer, once seen, stays until the next load.
    private(set) var lastMainResponse: MainResponse?
    /// Main-frame commits since the queue's last load (queue tab only); more than one means the page
    /// navigated by itself, as a check page does when it passes.
    private(set) var mainCommits = 0
    /// The page this tab shows once it is first looked at: a restored tab, or one a
    /// rebuild left unloaded because it was not the one on screen.
    private(set) var pendingURL: URL?

    private(set) var webView: WKWebView!
    /// What the current navigation chain came from, carried across its redirects.
    /// An on-site redirector defeats any per-hop rule, so the chain is what is judged.
    private var chain = RedirectGuard.Chain(appInitiated: true, anchorDomain: nil)
    /// Plain-HTTP addresses just opened over HTTPS instead. A site whose HTTPS page sends
    /// you straight back to the same HTTP address would otherwise loop for ever; it is
    /// left to fail once instead.
    private var recentUpgrades: [String: Date] = [:]
    /// True between starting a navigation and finishing it.
    private var navigationInFlight = false
    /// Whether the navigation now in flight began with a click. A file offered by a
    /// navigation nobody started is a different thing from one you asked for, and by
    /// the time the response arrives that distinction is no longer visible.
    private var navigationWasClicked = false
    /// Session verdicts from the leave-site dialog, by registrable domain. In memory
    /// on purpose: an advert host refused today should not shadow a real site that
    /// someday lives at the same domain forever.
    private var approvedDomains: Set<String> = []
    private var deniedDomains: Set<String> = []
    /// When a refusal last happened. A hijack that rotates hosts would otherwise put
    /// up a fresh dialog per click; for a few seconds after a "no", newcomers are
    /// blocked silently instead of asked about.
    private var lastDenial: Date?
    private static let denialQuietPeriod: TimeInterval = 8
    /// Where real pointers have recently been, reported by the in-page listener.
    /// What makes a "link activation" believable.
    private var trustedClicks: [(key: String, at: Date)] = []
    /// The same clicks with their full address. A new window becomes a tab only for a
    /// click on that exact page (TabOpening.forPopup).
    private var exactClicks: [(url: URL, at: Date)] = []
    /// The page a real click asked for, until it commits. A tab-under advert can
    /// cancel it; EatenClick says when to load it again.
    private var clickInFlight: EatenClick?
    /// A replayed click on its way through the policy check, so it still counts as
    /// clicked for the download step.
    private var replayingClick: URL?
    /// A tab a page opened (Cmd-click, a clicked new-window link) loads its first page
    /// as the click it was, not as the app's own request (TabTrust): an on-site
    /// redirector must not carry an advert into the new tab on the app's trust.
    private var pendingAsClick = false
    /// That first page, until it commits: it still counts as clicked for the download
    /// step, and a rebuild before it commits loads it as a click again.
    private var clickOpen: URL?
    /// Set when the tab closes. A task still running (the mirror fallback) must not
    /// load a page into a web view that no longer has its guard attached.
    private(set) var isClosed = false
    /// A leave-site question is up or about to be. One at a time: an advert firing
    /// on every click must not stack them.
    private var askingToLeave = false
    /// A download the response step just asked about and was told yes. The download
    /// door fires straight afterwards for the same file and must not ask twice.
    private var approvedResponse: (url: URL?, at: Date)?
    private var observations: [NSKeyValueObservation] = []
    private var toastClear: DispatchWorkItem?
    private var challengeTimeout: DispatchWorkItem?
    private let sender = MagnetSender()
    /// Translates pages in another language, when Settings asks for it.
    let translator = PageTranslator()
    /// Saves the sign-ins typed into sites, and fills them in next time.
    let passwords = SitePasswords()

    /// Where magnet links are pushed. Often a reverse proxy in front of the client
    /// rather than the client itself, which is what makes this work on networks that
    /// block the client's own port. Nil until configured.
    var qbBase: URL? { AppSettings.shared.qbBase }

    /// Built on the current route and filters: a tab opened later must not browse
    /// outside the proxy, or unfiltered, even for a moment.
    /// Before the route is known, `proxies` is nil and the shared store is left alone:
    /// a placeholder must not switch every page to a direct connection.
    init(proxies: [ProxyConfiguration]? = [], ruleLists: [WKContentRuleList] = []) {
        super.init()
        passwords.onSaved = { [weak self] host in
            self?.showToast("Saved your sign-in for \(host)", isError: false)
        }
        rebuild(proxies: proxies, ruleLists: ruleLists)
    }

    /// WKWebView reads proxy settings when its data store is set up, so switching
    /// routes means building a new web view. Cookies and the content blocker are
    /// unaffected — the data store is the shared default one.
    func rebuild(proxies: [ProxyConfiguration]?, ruleLists: [WKContentRuleList]) {
        let config = WKWebViewConfiguration()
        let store = WKWebsiteDataStore.default()
        if let proxies { store.proxyConfigurations = proxies }
        config.websiteDataStore = store
        for list in ruleLists { config.userContentController.add(list) }

        // Self-hosted banners, which no filter list can reach. Added regardless of the
        // restyling toggle: it is blocking, not decoration.
        config.userContentController.addUserScript(BannerBlocker.userScript())

        // Real-click evidence, from a world the page cannot reach into.
        config.userContentController.addUserScript(TrustedClicks.userScript())
        config.userContentController.removeScriptMessageHandler(
            forName: TrustedClicks.handlerName, contentWorld: .defaultClient)
        config.userContentController.add(self, contentWorld: .defaultClient,
                                         name: TrustedClicks.handlerName)

        // Each in its own world: the page can neither see these scripts nor call them.
        config.userContentController.addUserScript(SitePasswords.userScript())
        config.userContentController.add(passwords, contentWorld: SitePasswords.world,
                                         name: SitePasswords.handlerName)
        config.userContentController.add(translator, contentWorld: PageTranslator.world,
                                         name: PageTranslator.handlerName)

        let old = webView
        // The content controller retains its message handlers, and the handler is
        // this object, which owns the web view: an uncleared handler is a cycle and
        // every rebuild would leak the previous web view.
        old?.configuration.userContentController.removeScriptMessageHandler(
            forName: TrustedClicks.handlerName, contentWorld: .defaultClient)
        old?.configuration.userContentController.removeScriptMessageHandler(
            forName: SitePasswords.handlerName, contentWorld: SitePasswords.world)
        old?.configuration.userContentController.removeScriptMessageHandler(
            forName: PageTranslator.handlerName, contentWorld: PageTranslator.world)
        let fresh = SiteWebView(frame: .zero, configuration: config)
        fresh.allowsBackForwardNavigationGestures = true
        fresh.allowsMagnification = true
        // Sites are drawn larger than they ship. Page zoom reflows the layout, unlike
        // magnification, which scales the finished picture and pushes the right-hand
        // side of a table off the window.
        fresh.pageZoom = AppSettings.shared.effectiveSiteZoom
        fresh.underPageBackgroundColor = Theme.surfaceNS
        // Trackers serve different (worse) pages to anything that looks automated.
        fresh.customUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            + "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15"
        fresh.navigationDelegate = self
        fresh.uiDelegate = self
        translator.webView = fresh
        translator.reset()

        observations = [
            fresh.observe(\.estimatedProgress, options: [.new]) { [weak self] v, _ in
                Task { @MainActor in self?.progress = v.estimatedProgress }
            },
            fresh.observe(\.isLoading, options: [.new]) { [weak self] v, _ in
                Task { @MainActor in self?.isLoading = v.isLoading }
            },
            fresh.observe(\.canGoBack, options: [.new]) { [weak self] v, _ in
                Task { @MainActor in self?.canGoBack = v.canGoBack }
            },
            fresh.observe(\.canGoForward, options: [.new]) { [weak self] v, _ in
                Task { @MainActor in self?.canGoForward = v.canGoForward }
            },
            fresh.observe(\.title, options: [.new]) { [weak self] v, _ in
                Task { @MainActor in
                    guard let self, let title = v.title, title != self.title else { return }
                    self.title = title
                    self.onChange?()
                }
            },
            fresh.observe(\.url, options: [.new]) { [weak self] v, _ in
                Task { @MainActor in
                    guard let self, let url = v.url, url != self.url else { return }
                    self.url = url
                    self.onChange?()
                }
            },
        ]
        webView = fresh
        canGoBack = false
        canGoForward = false
        old?.stopLoading()
    }

    /// A rebuild (route or filters changed) that keeps the page: reloaded now when
    /// this tab is on screen, otherwise when it is next shown.
    func rebuildKeepingPage(proxies: [ProxyConfiguration], ruleLists: [WKContentRuleList],
                            loadNow: Bool) {
        // A page that never loaded (the route was down) leaves the web view with no
        // address; the last one asked for is reloaded instead.
        let page = webView.url ?? pendingURL ?? url
        // A tab a page opened whose first page never arrived is still that click.
        let asClick = webView.url == nil && (pendingAsClick || clickOpen != nil)
        rebuild(proxies: proxies, ruleLists: ruleLists)
        if isLiveQueue {
            onRebuilt?()
            return
        }
        guard let page, !isClosed else { return }
        if !loadNow { setPending(page, asClick: asClick) } else if asClick { loadAsClick(page) } else { load(page) }
    }

    /// Shown in the tab and the address bar until the page is loaded.
    func setPending(_ url: URL?, asClick: Bool = false) {
        pendingURL = url
        pendingAsClick = asClick && url != nil
        if let url, self.url == nil { self.url = url }
    }

    /// Loads the waiting page, once, when the tab is first shown.
    func loadPendingIfNeeded() {
        guard let page = pendingURL else { return }
        if pendingAsClick { loadAsClick(page) } else { load(page) }
    }

    /// A closed tab: its page stops, and the message handlers that hold this object
    /// (and so its web view) are cleared, or the closed tab would live on.
    func tearDown() {
        isClosed = true
        pendingURL = nil
        clickOpen = nil
        onOpenTab = nil
        onToast = nil
        onChange = nil
        let controller = webView.configuration.userContentController
        controller.removeScriptMessageHandler(forName: TrustedClicks.handlerName, contentWorld: .defaultClient)
        controller.removeScriptMessageHandler(forName: SitePasswords.handlerName, contentWorld: SitePasswords.world)
        controller.removeScriptMessageHandler(forName: PageTranslator.handlerName, contentWorld: PageTranslator.world)
        observations = []
        webView.stopLoading()
        webView.navigationDelegate = nil
        webView.uiDelegate = nil
        webView.removeFromSuperview()
    }

    /// Zoom is a property of the view rather than of its data store, so changing it
    /// needs neither a fresh web view nor a reload -- the page reflows in place.
    func applyZoom() {
        webView.pageZoom = AppSettings.shared.effectiveSiteZoom
    }

    /// Whatever is on screen, so a rebuild can put the user back where they were.
    var currentURL: URL? { webView.url }

    /// The sites you actually use: everything in the bar, plus every domain of any
    /// mirror set the destination belongs to. This is the allow-list, drawn from your
    /// configuration rather than from a filter list.
    private func knownDomains(for destination: URL) -> Set<String> {
        var domains = DownloadManager.shared.knownSources()
        if let set = MirrorDirectory.shared.set(owning: destination) {
            for candidate in set.candidates {
                if let host = candidate.host { domains.insert(registrableDomain(host)) }
            }
        }
        return domains
    }

    func load(_ url: URL) {
        guard !isClosed else { return }
        clickInFlight = nil
        pendingURL = nil
        pendingAsClick = false
        clickOpen = nil
        // The app asked for this, so trust it and every redirect it triggers -- that is
        // what lets a mirror 302 to its canonical domain.
        chain = RedirectGuard.Chain(appInitiated: true,
                                    anchorDomain: url.host.map(registrableDomain))
        if isLiveQueue { lastMainResponse = nil; mainCommits = 0 }
        webView.load(URLRequest(url: url))
    }

    /// What the search queue reads from the page, in its own content world (page globals are not visible
    /// there). Nil when the call fails or the web view was replaced while it ran.
    func snapshot() async -> PageSnapshot? {
        guard !isClosed, let view = webView else { return nil }
        let value = try? await view.callAsyncJavaScript(PageSnapshot.script, arguments: [:], in: nil,
                                                         contentWorld: .world(name: "magnet-queue"))
        guard !isClosed, view === webView else { return nil }
        return PageSnapshot.decode(value)
    }

    /// The page's source, read the same way, for the queue's pause captures.
    func pageSource() async -> String? {
        guard !isClosed, let view = webView else { return nil }
        let value = try? await view.callAsyncJavaScript("return document.documentElement.outerHTML;", arguments: [:],
                                                         in: nil, contentWorld: .world(name: "magnet-queue"))
        guard view === webView else { return nil }
        return value as? String
    }
    /// The first page of a tab a page opened, judged as the click that opened it: its
    /// own site and redirects within it, nothing further (TabTrust).
    func loadAsClick(_ url: URL) {
        guard !isClosed else { return }
        clickInFlight = nil
        pendingURL = nil
        pendingAsClick = false
        clickOpen = url
        chain = TabTrust.firstChain(for: url, openedByPage: true)
        webView.load(URLRequest(url: url))
    }

    /// Keyboard to the page, as a browser does after you switch tabs or press Return
    /// in the address bar: Space and the arrows scroll it straight away.
    func focusPage() {
        guard !isClosed, let window = webView.window else { return }
        window.makeFirstResponder(webView)
    }

    /// A magnet link pasted into the address bar: you typed it, so it goes straight to
    /// the client, with the same checks a clicked one gets.
    func sendTypedMagnet(_ url: URL) { handleMagnet(url) }

    func reload() { clickInFlight = nil; webView.reload() }
    func goBack() { clickInFlight = nil; webView.goBack() }
    func goForward() { clickInFlight = nil; webView.goForward() }
    func stop() { clickInFlight = nil; webView.stopLoading() }

    /// Loads again a page you clicked that a blocked advert redirect cancelled.
    /// After the current policy decision has returned, never inside it.
    private func replay(_ url: URL) {
        NavigationLog.write("navigate", "replay \(NavigationLog.describe(url)): a blocked redirect "
            + "cancelled the click that asked for it")
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.load(url)
            self.replayingClick = url
        }
    }

    func showToast(_ text: String, isError: Bool) {
        if let onToast { onToast(text, isError); return }
        NavigationLog.write("notice", (isError ? "error: " : "") + text)
        toast = text
        toastIsError = isError
        toastClear?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.toast = nil }
        toastClear = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: work)
    }

    /// The leave-site dialog. Modal, Cancel default, and outside the page's reach.
    /// The leave-site question, unless a refusal seconds ago already answers it. Asked
    /// once the current WebKit callback has returned: a new-window request waits for
    /// its answer, and the page would sit frozen behind the dialog.
    private func confirmLeave(_ url: URL, opening: TabOpening) {
        if let last = lastDenial, Date().timeIntervalSince(last) < Self.denialQuietPeriod {
            // Hijacks rotate hosts; people do not refuse one link and click another
            // within a breath.
            NavigationLog.write("navigate", "no dialog for \(NavigationLog.describe(url)): a refusal "
                + "\(Int(Date().timeIntervalSince(last)))s ago answers it")
            return
        }
        guard !askingToLeave else { return }
        askingToLeave = true
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.askToLeave(for: url, opening: opening)
            self.askingToLeave = false
        }
    }

    private func askToLeave(for url: URL, opening: TabOpening) {
        guard !isClosed, let host = url.host else { return }
        let domain = registrableDomain(host)
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "Leave for \(host)?"
        alert.informativeText = "The page is sending this window to \(host), which is "
            + "not one of your sites. Adverts here do this from a click on anything "
            + "at all. If you did not just click a link to it, cancel."
        // Cancel first, so Return refuses. A dialog raised by an advert must cost a
        // deliberate act to approve and nothing to dismiss.
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Go There")
        if alert.runModal() == .alertSecondButtonReturn {
            approvedDomains.insert(domain)
            // A fresh app-initiated load, not a resurrection of the advert's request:
            // this is now something a person asked for by name. A link you Cmd-clicked
            // or that wanted a new window still gets its tab.
            if opening != .here, let onOpenTab {
                onOpenTab(url, opening, false)
            } else {
                load(url)
            }
        } else {
            deniedDomains.insert(domain)
            lastDenial = Date()
        }
    }

    fileprivate func handleMagnet(_ url: URL) {
        // Only a magnet claims to carry an info hash. A .torrent link is an ordinary
        // URL that the client fetches itself -- checking it for a hash rejected every
        // real one, which is a bug this guard introduced.
        if url.scheme?.lowercased() == "magnet", !MagnetSender.isValidMagnet(url) {
            showToast("That link is not a real magnet — nothing was sent.", isError: true)
            return
        }
        // Recorded at the moment of choosing, with the page it was chosen from --
        // before the client is consulted, because the choice was made either way and
        // whether qBittorrent happened to be reachable says nothing about it.
        ChoiceLog.record(choice: url, page: webView.url)
        let name = MagnetSender.displayName(for: url)
        showToast("Sending \(name)…", isError: false)
        guard let base = qbBase else {
            showToast("No torrent client configured \u{2014} open Settings", isError: true)
            return
        }
        QBCredentialStore.withCredentials { [weak self] creds in
            guard let self else { return }
            guard let creds else {
                self.showToast("No qBittorrent sign-in saved — open Settings", isError: true)
                return
            }
            Task {
                let result = await self.sender.send(url, base: base, credentials: creds)
                await MainActor.run {
                    switch result {
                    case .added(let n): self.showToast("Sent to qBittorrent: \(n)", isError: false)
                    case .failed(let why): self.showToast("Couldn't send: \(why)", isError: true)
                    }
                }
            }
        }
    }
}

extension WebController: WKScriptMessageHandler {
    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.name == TrustedClicks.handlerName,
              let href = message.body as? String,
              let url = URL(string: href),
              // A magnet has no host, so this used to drop every magnet click on the
              // floor -- which is why the magnet door had nothing better to trust than
              // a navigation type a page can forge.
              let key = RedirectGuard.clickKey(for: url) else { return }
        let now = Date()
        trustedClicks.append((key, now))
        exactClicks.append((url, now))
        // A few seconds of history is the whole point; more is just a list to scan.
        trustedClicks.removeAll { now.timeIntervalSince($0.at) > 4 }
        exactClicks.removeAll { now.timeIntervalSince($0.at) > 4 }
    }
}

extension WebController {
    /// WKNavigationAction.buttonNumber is a mask in NSEvent.pressedMouseButtons
    /// order: 1 left, 2 right, 4 middle.
    static let middleButton = 4

    /// Where a link you clicked opens: here, or behind with Cmd or the middle button.
    /// A file stays here (TabOpening.forLink).
    fileprivate func opening(for action: WKNavigationAction, to url: URL) -> TabOpening {
        let command = action.modifierFlags.contains(.command)
        let middle = action.buttonNumber == Self.middleButton
        guard command || middle else { return .here }
        let isFile = url.pathExtension.lowercased() == "torrent"
            || DownloadManager.shared.mayBeDownload(url, pageURL: webView.url)
        return TabOpening.forLink(commandKey: command, middleButton: middle, isFile: isFile)
    }

    static func typeName(_ type: WKNavigationType) -> String {
        switch type {
        case .linkActivated: return "link"
        case .formSubmitted: return "form"
        case .formResubmitted: return "form-again"
        case .backForward: return "back/forward"
        case .reload: return "reload"
        case .other: return "other"
        @unknown default: return "unknown"
        }
    }
}

extension WebController: WKNavigationDelegate {
    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.allow); return }

        // Carried to the response, which cannot see it. A server redirect keeps the
        // click that started the chain -- following one is still something you asked
        // for -- so this is only cleared by a navigation that began without one.
        switch navigationAction.navigationType {
        case .linkActivated, .formSubmitted, .formResubmitted, .backForward, .reload:
            navigationWasClicked = true
        case .other:
            // A redirect arrives as `.other` with no way to tell it from a script
            // navigation, so a chain that began with a click keeps its click.
            if let replaying = replayingClick, EatenClick.samePage(replaying, url) {
                // A click replayed after an advert cancelled it is still that click.
                navigationWasClicked = true
                replayingClick = nil
            } else if let opened = clickOpen, !navigationInFlight, EatenClick.samePage(opened, url) {
                // The first page of a tab a click opened is that click.
                navigationWasClicked = true
            } else if !navigationInFlight {
                navigationWasClicked = false
            }
        @unknown default:
            navigationWasClicked = false
        }

        // A page sending the window somewhere else entirely, which is what a redirect
        // ad does on the first click anywhere.
        let isMainFrame = navigationAction.targetFrame?.isMainFrame ?? true
        if isMainFrame, url.scheme?.lowercased() != "magnet" {
            var kind: RedirectGuard.NavigationKind
            switch navigationAction.navigationType {
            case .linkActivated, .formSubmitted, .formResubmitted: kind = .userLink
            case .backForward, .reload: kind = .history
            default: kind = .script
            }
            // WebKit calls a scripted click() on an anchor a link activation; the
            // in-page listener knows whether a real pointer was ever on a link to
            // this destination. No real click, no costume: it is judged as the
            // script navigation it is, which is blocked silently rather than
            // dignified with a dialog. This is what stops a hijack from turning
            // every click into either a redirect or a question.
            let declared = kind
            if kind == .userLink,
               !RedirectGuard.clickMatches(destination: url, clicks: trustedClicks,
                                           now: Date()) {
                kind = .script
            }

            // Back and forward are always the user, and a browser that will not go back
            // is worse than any advert.
            if kind == .history {
                NavigationLog.write("navigate", "\(Self.typeName(navigationAction.navigationType)) "
                    + "\(NavigationLog.describe(webView.url)) -> \(NavigationLog.describe(url)) "
                    + "[\(navigationAction.request.httpMethod ?? "GET")]: allow (back, forward or reload)")
            }
            if kind != .history {
                let verdict = RedirectGuard.explain(from: webView.url, to: url, navigationType: kind,
                                                    chain: chain, known: knownDomains(for: url),
                                                    approved: approvedDomains, denied: deniedDomains)
                NavigationLog.write("navigate", "\(Self.typeName(navigationAction.navigationType))"
                    + (declared == .userLink && kind == .script ? " (no real click on a link there)" : "")
                    + " \(NavigationLog.describe(webView.url)) -> \(NavigationLog.describe(url)) "
                    + "[\(navigationAction.request.httpMethod ?? "GET")]: \(verdict.decision) -- \(verdict.reason)")
                switch verdict.decision {
                case .allow:
                    // Cmd-click or middle-click: the guard has passed it as a real
                    // click, so it opens behind this page instead of replacing it.
                    // A file is fetched in place even then: the new tab would have no
                    // click of its own, and the download would be refused there.
                    if kind == .userLink, let onOpenTab,
                       opening(for: navigationAction, to: url) == .background {
                        decisionHandler(.cancel)
                        NavigationLog.write("navigate", "\(NavigationLog.describe(url)) opened in a tab behind")
                        onOpenTab(url, .background, true)
                        return
                    }
                    // Spent here, not at didCommit. The page currently on screen keeps
                    // running for the whole provisional phase, so a flag that outlived
                    // this decision let that page slip its own navigation through on
                    // the trust of the one you asked for.
                    chain.appInitiated = false
                    // Only now. Setting the anchor before the decision aimed the chain
                    // at the very URL being judged, so `anchor == destination` always
                    // held and every click was allowed -- which is why a link straight
                    // to an advertiser sailed through, and the block you saw was a
                    // later hop, once the page was already there.
                    if kind == .userLink {
                        chain = RedirectGuard.Chain(
                            appInitiated: false,
                            anchorDomain: url.host.map(registrableDomain))
                        // A POST cannot be replayed from its URL, so only a GET is kept.
                        if (navigationAction.request.httpMethod ?? "GET").uppercased() == "GET" {
                            clickInFlight = EatenClick(url: url, at: Date())
                        }
                    }
                case .block:
                    // Silently. A redirect you never asked for is not an event worth
                    // reporting -- announcing the block is its own interruption, and
                    // it arrives exactly as often as the adverts do.
                    decisionHandler(.cancel)
                    if let again = clickInFlight?.blocked(now: Date()) { replay(again) }
                    return
                case .confirm:
                    // The navigation is dead either way; the dialog decides whether a
                    // fresh, app-initiated one follows. Nothing the page does can
                    // answer an NSAlert, which is the entire point -- its predecessor
                    // ("click the link again") was satisfied by the advert clicking
                    // for you.
                    decisionHandler(.cancel)
                    confirmLeave(url, opening: onOpenTab == nil ? .here : opening(for: navigationAction, to: url))
                    return
                }
            }
        }

        // A plain-HTTP page cannot load in this browser (HTTPSUpgrade says why): open the
        // same address over HTTPS, as Chrome would. Only a navigation already allowed
        // above gets here, so trusting the upgraded load like one of the app's own
        // trusts nothing new. A `.torrent` keeps its address: only a real click on that
        // exact link may send one to the client.
        let now = Date()
        recentUpgrades = recentUpgrades.filter { now.timeIntervalSince($0.value) < 10 }
        if isMainFrame, url.pathExtension.lowercased() != "torrent",
           recentUpgrades[url.absoluteString] == nil,
           let secure = HTTPSUpgrade.target(for: url, method: navigationAction.request.httpMethod,
                                            allowedHTTP: HTTPSUpgrade.allowedHTTPHosts) {
            NavigationLog.write("navigate", "upgrade \(NavigationLog.describe(url)) -> "
                + "\(NavigationLog.describe(secure)): plain HTTP cannot load here")
            recentUpgrades[url.absoluteString] = now
            decisionHandler(.cancel)
            load(secure)
            return
        }

        // The whole point of the old Torrent Control extension, done natively.
        //
        // A torrent handed to the client is a download that starts, so it takes the
        // same evidence a redirect does -- and for exactly the same reason. This once
        // asked only whether WebKit called the navigation a link activation, which is
        // the signal a scripted `click()` forges: a page could append an anchor to a
        // magnet, click it itself, and put a torrent in your client having never been
        // touched. It was also reachable from a cross-origin advert frame, and on the
        // `.torrent` side it handed the client whatever URL the page named, making the
        // seedbox fetch for a stranger.
        let isMagnet = url.scheme?.lowercased() == "magnet"
        if isMagnet || url.pathExtension.lowercased() == "torrent" {
            NavigationLog.write("torrent", "\(isMagnet ? "magnet" : NavigationLog.describe(url)) "
                + "main frame: \(isMainFrame), real click: "
                + "\(RedirectGuard.clickMatches(destination: url, clicks: trustedClicks, now: Date()))")
            // An advert in a frame does not get to add torrents to your client, and
            // only a real click on a link to this exact torrent counts, seen by the
            // in-page listener that a page cannot lie to.
            guard isMainFrame,
                  RedirectGuard.clickMatches(destination: url, clicks: trustedClicks, now: Date()) else {
                decisionHandler(.cancel)
                return
            }
            if isMagnet {
                decisionHandler(.cancel)
                handleMagnet(url)
                return
            }
            // A `.torrent` is fetched HERE, with this browser's session -- the seedbox
            // fetching the URL itself fails on any site that wants a sign-in or a
            // Cloudflare check -- and only from a trusted host. The download step
            // sends the file to the seedbox rather than saving it.
            guard DownloadManager.shared.isTrustedFileHost(url, pageURL: webView.url) else {
                decisionHandler(.cancel)
                return
            }
            navigationWasClicked = true
            decisionHandler(.allow)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        // Anna's Archive serves its files as ordinary navigations, so without this
        // they either render as junk or silently do nothing.
        let disposition = DownloadManager.shared.disposition(navigationResponse,
                                                             pageURL: webView.url,
                                                             userInitiated: navigationWasClicked)
        if navigationResponse.isForMainFrame {
            let status = (navigationResponse.response as? HTTPURLResponse)?.statusCode ?? 0
            NavigationLog.write("response", "\(NavigationLog.describe(navigationResponse.response.url)) "
                + "\(status) \(navigationResponse.response.mimeType ?? "?"): \(disposition)")
            if isLiveQueue {
                let http = navigationResponse.response as? HTTPURLResponse
                lastMainResponse = MainResponse.keeping(lastMainResponse,
                    MainResponse(status: status, cfMitigated: http?.value(forHTTPHeaderField: "cf-mitigated"),
                                 server: http?.value(forHTTPHeaderField: "Server"),
                                 retryAfter: http?.value(forHTTPHeaderField: "Retry-After")))
            }
        }
        switch disposition {
        case .capture:
            // Asked here rather than after the download object exists, so a refusal
            // never opens a connection at all.
            let url = navigationResponse.response.url
            if DownloadManager.shared.isPreApproved(url) {
                decisionHandler(.download)
                return
            }
            // A torrent goes to the seedbox, never onto this disk, so there is no file
            // here to ask about (one that is not a real torrent is thrown away).
            if DownloadManager.isTorrent(filename: navigationResponse.response.suggestedFilename ?? "",
                                         mime: navigationResponse.response.mimeType),
               AppSettings.shared.qbBase != nil {
                approvedResponse = (url, Date())
                decisionHandler(.download)
                return
            }
            let size = navigationResponse.response.expectedContentLength
            let approved = DownloadManager.approve(
                filename: url?.lastPathComponent ?? "",
                host: url?.host ?? "an unknown host",
                bytes: size > 0 ? size : nil)
            // Answered here, so the download door does not ask the same question again
            // a moment later. Two identical dialogs per file is not just noise: it is
            // what teaches someone to tick "always allow" to stop the nagging, and
            // that tick is the thing that makes a dropper silent.
            if approved { approvedResponse = (url, Date()) }
            decisionHandler(approved ? .download : .cancel)
        case .refuse(let why):
            // Cancelled, not allowed: allowing an unrenderable response paints the
            // raw bytes into the window.
            showToast(why, isError: true)
            decisionHandler(.cancel)
        case .allow:
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView,
                 navigationResponse: WKNavigationResponse,
                 didBecome download: WKDownload) {
        admit(download, page: webView.url)
    }

    func webView(_ webView: WKWebView,
                 navigationAction: WKNavigationAction,
                 didBecome download: WKDownload) {
        // This path skips the response policy step entirely, so the check has to be
        // repeated here or it is not a check at all.
        admit(download, page: webView.url)
    }

    /// Take the download, or cancel it. Nothing is written without an answer.
    private func admit(_ download: WKDownload, page: URL?) {
        let url = download.originalRequest?.url
        let manager = DownloadManager.shared
        if let why = manager.refusalReason(forDownloadOf: url, page: page,
                                           userInitiated: navigationWasClicked) {
            download.cancel(nil)
            showToast(why, isError: true)
            return
        }
        // Just answered at the response step for this same file.
        if let recent = approvedResponse, recent.url == url,
           Date().timeIntervalSince(recent.at) < 30 {
            approvedResponse = nil
            manager.attach(download, page: page)
            return
        }
        // A host approved once is not asked about again, nor a torrent, which goes to
        // the seedbox rather than this disk; everything else asks.
        let torrent = DownloadManager.isTorrent(filename: url?.lastPathComponent ?? "", mime: nil)
            && AppSettings.shared.qbBase != nil
        if !manager.isPreApproved(url) && !torrent {
            let approved = DownloadManager.approve(
                filename: url?.lastPathComponent ?? "",
                host: url?.host ?? "an unknown host",
                bytes: download.progress.totalUnitCount > 0
                    ? download.progress.totalUnitCount : nil)
            guard approved else {
                download.cancel(nil)
                return
            }
        }
        manager.attach(download, page: page)
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        navigationInFlight = true
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        NavigationLog.write("commit", NavigationLog.describe(webView.url))
        clickInFlight = nil
        clickOpen = nil
        onChange?()
        if isLiveQueue { mainCommits += 1 } else { translator.reset() }
        // Spent. It covered this navigation and its redirects; it does not extend to
        // whatever the page does once it is on screen.
        chain.appInitiated = false
        chain.anchorDomain = webView.url?.host.map(registrableDomain) ?? chain.anchorDomain
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        NavigationLog.write("finish", NavigationLog.describe(webView.url))
        navigationInFlight = false
        if isLiveQueue { onPageEvent?(.finished) } else { translator.pageLoaded() }
        // The site's icon for the tab and the bar, read through this page's own route.
        MainActor.assumeIsolated { SiteIcons.shared.capture(from: webView) }
        // The challenge page reloads itself when solved, so this fires again with
        // the real page and clears the flag.
        webView.evaluateJavaScript("document.title") { [weak self] value, _ in
            guard let self else { return }
            let title = ((value as? String) ?? "").lowercased()
            let challenged = title.contains("just a moment")
                || title.contains("attention required")
                || title.contains("checking your browser")
            self.isChallenged = challenged
            self.challengeTimeout?.cancel()
            if challenged {
                NavigationLog.write("challenge", "\(NavigationLog.describe(webView.url)) covered while the check runs")
                // Never hold the cover indefinitely — if the challenge stalls, show
                // the page so the user can interact with it (some need a click).
                let work = DispatchWorkItem { [weak self] in self?.isChallenged = false }
                self.challengeTimeout = work
                DispatchQueue.main.asyncAfter(deadline: .now() + 15, execute: work)
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        navigationInFlight = false
        isChallenged = false
        report(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        navigationInFlight = false
        isChallenged = false
        report(error)
    }

    private func report(_ error: Error) {
        let ns = error as NSError
        let failingURL = (ns.userInfo[NSURLErrorFailingURLErrorKey] as? URL)
            ?? (ns.userInfo[NSURLErrorFailingURLStringErrorKey] as? String).flatMap { URL(string: $0) }
        NavigationLog.write("fail", "\(NavigationLog.describe(failingURL)) \(ns.domain) \(ns.code): "
            + ns.localizedDescription)
        if ns.code == NSURLErrorCancelled {
            if let again = clickInFlight?.cancelled(failingURL, now: Date()) { replay(again) }
            return
        }
        if ns.domain == "WebKitErrorDomain" && (ns.code == 101 || ns.code == 102) { return }
        // The queue paces its own retries; it never hops mirrors or shows a notice here.
        if isLiveQueue {
            onPageEvent?(.failed("\(ns.domain) \(ns.code)"))
            return
        }

        // A chip pointing at a site that has gone away used to do nothing at all:
        // the only consumer of onLoadFailure is an empty closure, so the previous
        // page simply stayed on screen and the click looked ignored. Only main-frame
        // navigations reach here — blocked subresources never do — so this stays
        // quiet during normal browsing.
        let failing = (ns.userInfo[NSURLErrorFailingURLErrorKey] as? URL)
            ?? (ns.userInfo[NSURLErrorFailingURLStringErrorKey] as? String).flatMap { URL(string: $0) }

        // A site that publishes several domains gets moved to one that answers
        // rather than reported as broken.
        if ns.domain == NSURLErrorDomain, WebFailure.isTransport(ns.code),
           let failing, let set = MirrorDirectory.shared.set(owning: failing) {
            showToast("\(set.name) is not answering on \(failing.host ?? "that domain") — trying another…",
                      isError: false)
            Task { [weak self] in
                let alternate = await MirrorDirectory.shared.alternate(for: failing)
                guard let self, !self.isClosed else { return }
                if let alternate {
                    self.load(alternate)
                } else {
                    self.showToast("No working domain found for \(set.name)", isError: true)
                }
            }
            onLoadFailure?(ns.localizedDescription)
            return
        }

        // Worth naming, because the remedy is a rebuild rather than anything in
        // Settings: ATS lives in the bundle's Info.plist and cannot be changed while
        // the app runs.
        if ns.domain == NSURLErrorDomain,
           ns.code == NSURLErrorAppTransportSecurityRequiresSecureConnection {
            let host = failing?.host ?? "That site"
            showToast("\(host) is plain HTTP, which macOS blocks. Use an https domain "
                      + "for it, or add the host to MAGNET_HTTP_HOSTS in local.env and "
                      + "rebuild.", isError: true)
            onLoadFailure?(ns.localizedDescription)
            return
        }

        if let host = failing?.host {
            showToast("\(host) — \(ns.localizedDescription)", isError: true)
        } else {
            showToast(ns.localizedDescription, isError: true)
        }
        onLoadFailure?(ns.localizedDescription)
    }
}

extension WebController: WKUIDelegate {
    func webView(_ webView: WKWebView,
                 createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        // Tracker sites monetise with popunders. Unlike the qBittorrent app — where
        // an unrecognised link is handed to the default browser — here that would
        // BE the ad behaviour, so target=_blank is dropped entirely. Magnets are
        // still caught, because they arrive through the navigation delegate.
        // Same evidence as the main door. `window.open('magnet:...')` fired from a
        // click on something unrelated leaves no matching trusted click, and a real
        // target=_blank magnet anchor you clicked still does.
        if let url = navigationAction.request.url, url.scheme?.lowercased() == "magnet",
           RedirectGuard.clickMatches(destination: url, clicks: trustedClicks, now: Date()) {
            handleMagnet(url)
        }
        // Download links commonly open in a new tab, so dropping every target=_blank
        // would kill the download along with the ads. Loading it in THIS view keeps
        // the popunder defence intact -- nothing new is opened, and the response
        // still has to satisfy the download check to be captured. Deliberately not
        // handed to the default browser: on a tracker page that IS the ad behaviour.
        // Followed in this view only when it is plainly a file. Anything else a popup
        // asks for is dropped: on these sites `window.open` is the advert, and loading
        // it here put it on screen without the redirect guard ever seeing it.
        let followed = navigationAction.request.url.map {
            DownloadManager.shared.mayBeDownload($0, pageURL: webView.url)
        } ?? false
        if followed, let url = navigationAction.request.url {
            NavigationLog.write("popup", "\(NavigationLog.describe(url)) from "
                + "\(NavigationLog.describe(webView.url)): a file, loaded here")
            webView.load(URLRequest(url: url))
            return nil
        }
        // A link meant to open in a new window, that you clicked: a tab in front. Only
        // for a click on that exact page; the tab-under advert opens the current page
        // (same site) on every click, and a site match would turn each into a tab.
        // A copy of the opener itself is the advert too, even after a real click on an
        // in-page anchor (which records the page it is on). Cmd or the middle button
        // put the tab behind.
        if let url = navigationAction.request.url, let onOpenTab,
           ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
            let opening = TabOpening.forPopup(
                destination: url, opener: webView.url, clicks: exactClicks, now: Date(),
                commandKey: navigationAction.modifierFlags.contains(.command),
                middleButton: navigationAction.buttonNumber == Self.middleButton)
            if opening != .drop {
                // Still judged as the click it is: an advertiser's page gets no tab.
                let verdict = RedirectGuard.explain(from: webView.url, to: url, navigationType: .userLink,
                                                    chain: chain, known: knownDomains(for: url),
                                                    approved: approvedDomains, denied: deniedDomains)
                NavigationLog.write("popup", "\(NavigationLog.describe(url)) from "
                    + "\(NavigationLog.describe(webView.url)): clicked, \(verdict.decision) -- \(verdict.reason)")
                switch verdict.decision {
                case .allow: onOpenTab(url, opening, true)
                case .confirm: confirmLeave(url, opening: opening)
                case .block: break
                }
                return nil
            }
        }
        NavigationLog.write("popup", "\(NavigationLog.describe(navigationAction.request.url)) from "
            + "\(NavigationLog.describe(webView.url)): dropped")
        return nil
    }

    func webView(_ webView: WKWebView,
                 runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping () -> Void) {
        // Ad scripts love alert(). Swallow rather than interrupt.
        completionHandler()
    }
}

/// The site's web view, which takes the click that brings the window forward.
///
/// AppKit's default is to spend that click on activating the window, so with another
/// app in front every link and button on the page needed two clicks. The qBittorrent
/// pane beside it already took the first click (QBClickThroughWebView); this one did
/// not, which is why only the site pane felt broken.
final class SiteWebView: WKWebView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

struct WebPane: NSViewRepresentable {
    let controller: WebController
    /// Changing this forces SwiftUI to swap in the rebuilt web view after a
    /// route switch, which otherwise keeps showing the old one.
    let generation: Int

    func makeNSView(context: Context) -> NSView {
        let container = NSView()
        attach(controller.webView, to: container)
        return container
    }

    func updateNSView(_ container: NSView, context: Context) {
        if controller.webView.superview !== container {
            container.subviews.forEach { $0.removeFromSuperview() }
            attach(controller.webView, to: container)
        }
    }

    private func attach(_ web: WKWebView, to container: NSView) {
        web.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(web)
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            web.topAnchor.constraint(equalTo: container.topAnchor),
            web.bottomAnchor.constraint(equalTo: container.bottomAnchor),
        ])
    }
}
