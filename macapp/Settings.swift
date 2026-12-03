import Foundation

/// A hand-checked mirror set. `page`, when present, is the Wikipedia article whose
/// infobox publishes the live domain list.
struct CuratedMirror: Equatable, Identifiable {
    var id: String
    var name: String
    var page: String?
    var urls: [String]

    init(id: String, name: String, page: String? = nil, urls: [String]) {
        self.id = id; self.name = name; self.page = page; self.urls = urls
    }

    init?(plist: [String: Any]) {
        guard let id = plist["id"] as? String, !id.isEmpty else { return nil }
        self.id = id
        self.name = (plist["name"] as? String) ?? id
        self.page = (plist["page"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        self.urls = (plist["urls"] as? [String]) ?? []
    }

    var plist: [String: Any] {
        var out: [String: Any] = ["id": id, "name": name, "urls": urls]
        if let page, !page.isEmpty { out["page"] = page }
        return out
    }
}

/// Everything that used to be a constant compiled into the source.
///
/// The shipped defaults are deliberately EMPTY: no sites, no bookmark folder, no home
/// URL, no NAS. Anything else would be one person's setup baked into everyone's build.
/// A configured machine fills these in through Settings, or in bulk with
/// `tools/seed-local.sh`.
///
/// Features degrade quietly rather than being gated behind switches -- an unset
/// qBittorrent URL simply means magnets are not forwarded, and an unset NAS means
/// downloads stay local. There is nothing to turn on, only something to fill in.
@MainActor
final class AppSettings: ObservableObject {
    static let shared = AppSettings()

    private let d = UserDefaults.standard
    /// Suppresses persistence while `init` populates the published properties.
    private var loading = true

    // MARK: Identity

    /// Also the UserDefaults domain, so it must never be changed casually: a new id
    /// orphans every setting and every Keychain grant tied to the old one.
    nonisolated static var bundleID: String {
        Bundle.main.bundleIdentifier ?? "x1337"
    }

    nonisolated static var appName: String {
        (Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String) ?? "x1337"
    }

    // MARK: Where the app opens

    @Published var homeURL: String { didSet { put("home.url", homeURL) } }

    var home: URL? { URL(string: homeURL.trimmingCharacters(in: .whitespaces)) }

    // MARK: Sites

    /// Firefox bookmark folder mirrored into the bar. Empty means no import at all,
    /// which is the shipped default -- one person's folder name is not a sensible
    /// thing to guess at.
    @Published var bookmarkFolder: String { didSet { put("bookmarks.folderName", bookmarkFolder) } }

    /// Hosts that are infrastructure rather than a place to obtain things, filtered
    /// out of the bar on top of the structural private/CGNAT/.local rules.
    @Published var infrastructureHosts: [String] { didSet { put("bookmarks.infraHosts", infrastructureHosts) } }

    // MARK: Route

    @Published var proxyHost: String { didSet { put("proxy.host", proxyHost) } }
    @Published var proxyPort: Int { didSet { put("proxy.port", proxyPort) } }
    /// The same proxy's address on the home network, tried when the one above does not
    /// answer (say the NAS has dropped off Tailscale). Optional.
    @Published var proxyHomeHost: String { didSet { put("proxy.homeHost", proxyHomeHost) } }
    @Published var proxyKeychainService: String { didSet { put("proxy.keychainService", proxyKeychainService) } }

    var proxyConfigured: Bool { !proxyHost.trimmingCharacters(in: .whitespaces).isEmpty }

    // MARK: Torrent client

    @Published var qbBaseURL: String { didSet { put("qb.baseURL", qbBaseURL) } }
    /// Separate from the proxy service because this credential is often shared with a
    /// dedicated qBittorrent client app.
    @Published var qbKeychainService: String { didSet { put("qb.keychainService", qbKeychainService) } }

    /// Install the search plugin for a site when the site is added to the bar.
    ///
    /// On by default, but it does nothing at all until a client is configured, so it
    /// cannot surprise anyone who has not set one up.
    @Published var syncSearchPlugins: Bool { didSet { put("qb.syncPlugins", syncSearchPlugins) } }

    /// Whether qBittorrent's own interface is showing beside the browser. On by
    /// default; it only ever appears once a qBittorrent address is set.
    @Published var qbPaneShown: Bool { didSet { put("qb.pane.shown", qbPaneShown) } }
    /// Where the divider was dragged to, as qBittorrent's share of the window: one for
    /// side by side and one for stacked, because a share that suits one rarely suits
    /// the other. Remembered across launches.
    @Published var qbPaneFractionWide: Double { didSet { put("qb.pane.fraction.wide", qbPaneFractionWide) } }
    @Published var qbPaneFractionStacked: Double {
        didSet { put("qb.pane.fraction.stacked", qbPaneFractionStacked) }
    }

    var qbBase: URL? { URL(string: qbBaseURL.trimmingCharacters(in: .whitespaces)) }
    var qbConfigured: Bool { qbBase != nil }
    /// The pane needs a real web address, not merely something URL() accepts.
    var qbPaneAvailable: Bool {
        guard let base = qbBase, let scheme = base.scheme?.lowercased() else { return false }
        return (scheme == "http" || scheme == "https") && base.host != nil
    }
    var qbPaneVisible: Bool { qbPaneShown && qbPaneAvailable }

    /// Whether Files (the seedbox, NAS and Mac file browser that was Shuttle) covers
    /// the right-hand pane. Remembered across launches, like the qBittorrent pane.
    @Published var shuttleShown: Bool { didSet { put("shuttle.shown", shuttleShown) } }

    // MARK: Automatic downloads

    /// The NAS service behind Automatic mode (nas/automatic), e.g. http://nas:8790.
    /// Empty by default: until it is set, Automatic mode shows how to set it up.
    @Published var automaticServer: String { didSet { put("automatic.server", automaticServer) } }
    /// Mac notifications from Automatic: an episode is ready, a better copy replaced
    /// one, something needs you. All on until turned off.
    @Published var notifyArrived: Bool { didSet { put("automatic.notify.arrived", notifyArrived) } }
    @Published var notifyUpgraded: Bool { didSet { put("automatic.notify.upgraded", notifyUpgraded) } }
    @Published var notifyAttention: Bool { didSet { put("automatic.notify.attention.on", notifyAttention) } }
    /// Which side of the app is showing: "manual" (the browser) or "automatic".
    @Published var mode: String { didSet { put("ui.mode", mode) } }

    var automaticBase: URL? {
        let s = automaticServer.trimmingCharacters(in: .whitespaces)
        guard !s.isEmpty, let url = URL(string: s), url.host != nil else { return nil }
        return url
    }
    var isAutomatic: Bool { mode == "automatic" }

    // MARK: Download archive

    @Published var nasHost: String { didSet { put("nas.host", nasHost) } }
    @Published var nasShare: String { didSet { put("nas.share", nasShare) } }
    @Published var nasUser: String { didSet { put("nas.user", nasUser) } }
    @Published var archiveRoot: String { didSet { put("archive.root", archiveRoot) } }
    @Published var archiveLocalPath: String { didSet { put("archive.localPath", archiveLocalPath) } }
    /// Category raw value -> folder name.
    @Published var categoryFolders: [String: String] { didSet { put("archive.folders", categoryFolders) } }
    /// File hosts allowed to hand this Mac a download even though they are not a site
    /// in the bar. Empty by default: a real one gets added the first time it is
    /// refused, and an advert's host never does.
    @Published var allowedDownloadHosts: [String] {
        didSet { put("downloads.allowedHosts", allowedDownloadHosts) }
    }

    /// A share can only be mounted if we know all three.
    var nasConfigured: Bool {
        ![nasHost, nasShare, nasUser].contains { $0.trimmingCharacters(in: .whitespaces).isEmpty }
    }

    var localRoot: URL {
        let path = archiveLocalPath.trimmingCharacters(in: .whitespaces)
        if path.isEmpty { return Self.defaultLocalRoot }
        return URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
    }

    nonisolated static var defaultLocalRoot: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("\(appName)-Library")
    }

    nonisolated static let defaultCategoryFolders = [
        "books": "Books", "moviesAndTV": "TV", "games": "Games",
        "everything": "Misc", "other": "Misc",
    ]

    // MARK: Mirrors

    @Published var curatedMirrors: [CuratedMirror] {
        didSet { put("mirrors.curated", curatedMirrors.map(\.plist)) }
    }
    @Published var fmhyEnabled: Bool { didSet { put("mirrors.fmhy.enabled", fmhyEnabled) } }
    /// Hours between upstream refreshes. Domains get seized, so this is checked far
    /// more often than a plain list of links would justify.
    @Published var mirrorRefreshHours: Int { didSet { put("mirrors.refreshHours", mirrorRefreshHours) } }

    var mirrorRefreshInterval: TimeInterval { TimeInterval(max(1, mirrorRefreshHours) * 3600) }

    // MARK: Appearance

    /// How large sites are drawn. Trackers are dense pages laid out for monitors that
    /// are no longer the ones anyone owns, so the default is a little over life size.
    @Published var siteZoom: Double { didSet { put("site.zoom", siteZoom) } }
    /// Pages in another language are translated into this Mac's language as they load.
    @Published var translatePages: Bool { didSet { put("site.translate", translatePages) } }
    nonisolated static let defaultSiteZoom: Double = 1.05
    nonisolated static let siteZoomRange: ClosedRange<Double> = 0.5...3.0

    /// Clamped on the way out. A stored zero -- from a cleared field, or a hand-edited
    /// preference -- would draw an invisible page, and Settings is reached THROUGH that
    /// page, so there would be no way back.
    var effectiveSiteZoom: Double {
        min(max(siteZoom, AppSettings.siteZoomRange.lowerBound),
            AppSettings.siteZoomRange.upperBound)
    }

    // MARK: -

    private init() {
        let d = UserDefaults.standard
        homeURL = d.string(forKey: "home.url") ?? ""
        bookmarkFolder = d.string(forKey: "bookmarks.folderName") ?? ""
        infrastructureHosts = d.stringArray(forKey: "bookmarks.infraHosts") ?? []

        proxyHost = d.string(forKey: "proxy.host") ?? ""
        proxyHomeHost = d.string(forKey: "proxy.homeHost") ?? ""
        let port = d.integer(forKey: "proxy.port")
        proxyPort = port > 0 ? port : 8888
        proxyKeychainService = d.string(forKey: "proxy.keychainService")
            ?? "\(AppSettings.bundleID).proxy"

        qbBaseURL = d.string(forKey: "qb.baseURL") ?? ""
        syncSearchPlugins = (d.object(forKey: "qb.syncPlugins") as? Bool) ?? true
        qbKeychainService = d.string(forKey: "qb.keychainService")
            ?? "\(AppSettings.bundleID).qbittorrent"
        qbPaneShown = (d.object(forKey: "qb.pane.shown") as? Bool) ?? true
        // Anything outside a sane share is a damaged value, not a preference.
        func share(_ key: String) -> Double {
            let v = d.double(forKey: key)
            return v >= 0.05 && v <= 0.95 ? v : 0.5
        }
        qbPaneFractionWide = share("qb.pane.fraction.wide")
        qbPaneFractionStacked = share("qb.pane.fraction.stacked")
        shuttleShown = d.bool(forKey: "shuttle.shown")

        automaticServer = d.string(forKey: "automatic.server") ?? ""
        notifyArrived = d.object(forKey: "automatic.notify.arrived") as? Bool ?? true
        notifyUpgraded = d.object(forKey: "automatic.notify.upgraded") as? Bool ?? true
        notifyAttention = d.object(forKey: "automatic.notify.attention.on") as? Bool ?? true
        mode = d.string(forKey: "ui.mode") == "automatic" ? "automatic" : "manual"

        nasHost = d.string(forKey: "nas.host") ?? ""
        nasShare = d.string(forKey: "nas.share") ?? ""
        nasUser = d.string(forKey: "nas.user") ?? ""
        archiveRoot = d.string(forKey: "archive.root") ?? "Direct"
        archiveLocalPath = d.string(forKey: "archive.localPath") ?? ""
        categoryFolders = (d.dictionary(forKey: "archive.folders") as? [String: String])
            ?? AppSettings.defaultCategoryFolders

        allowedDownloadHosts = d.stringArray(forKey: "downloads.allowedHosts") ?? []

        curatedMirrors = ((d.array(forKey: "mirrors.curated") as? [[String: Any]]) ?? [])
            .compactMap(CuratedMirror.init(plist:))
        fmhyEnabled = (d.object(forKey: "mirrors.fmhy.enabled") as? Bool) ?? true
        let hours = d.integer(forKey: "mirrors.refreshHours")
        mirrorRefreshHours = hours > 0 ? hours : 6

        siteZoom = Config.siteZoom
        translatePages = Config.translatePages

        loading = false
    }

    /// An empty string is an absent setting, not a stored blank -- otherwise a cleared
    /// field would persist as "" and shadow any future default.
    private func put(_ key: String, _ value: Any) {
        guard !loading else { return }
        if let text = value as? String, text.trimmingCharacters(in: .whitespaces).isEmpty {
            d.removeObject(forKey: key)
        } else if let list = value as? [Any], list.isEmpty {
            d.removeObject(forKey: key)
        } else {
            d.set(value, forKey: key)
        }
    }

    /// Used by the tests, and by anyone who wants to start over.
    func resetAll() {
        for key in ["home.url", "bookmarks.folderName", "bookmarks.infraHosts",
                    "proxy.host", "proxy.port", "proxy.keychainService",
                    "qb.baseURL", "qb.keychainService", "qb.syncPlugins",
                    "qb.plugins.signature", "qb.plugins.failed",
                    "qb.pane.shown", "qb.pane.zoom", "qb.pane.autoLogin",
                    "qb.pane.fraction.wide", "qb.pane.fraction.stacked",
                    "shuttle.shown",
                    "automatic.server", "ui.mode", "automatic.sources.signature",
                    "nas.host", "nas.share", "nas.user", "archive.root",
                    "archive.localPath", "archive.folders", "downloads.allowedHosts",
                    "mirrors.curated", "mirrors.fmhy.enabled", "mirrors.refreshHours",
                    "site.zoom"] {
            d.removeObject(forKey: key)
        }
    }
}

/// Reads for code that cannot touch the MainActor-isolated store -- Keychain helpers,
/// download filing, reachability probes.
///
/// UserDefaults is itself thread-safe, so this is not a cache; it exists so the key
/// names and their fallbacks live in exactly one place rather than being repeated at
/// each nonisolated call site.
enum Config {
    private static var d: UserDefaults { .standard }
    private static func string(_ key: String) -> String {
        (d.string(forKey: key) ?? "").trimmingCharacters(in: .whitespaces)
    }

    static var bundleID: String { Bundle.main.bundleIdentifier ?? "x1337" }

    static var proxyKeychainService: String {
        let s = string("proxy.keychainService")
        return s.isEmpty ? "\(bundleID).proxy" : s
    }

    static var qbKeychainService: String {
        let s = string("qb.keychainService")
        return s.isEmpty ? "\(bundleID).qbittorrent" : s
    }

    /// The proxy address, readable without the MainActor -- every probe in the app
    /// has to reach it, and probes run wherever they run.
    static var proxyHost: String { string("proxy.host") }
    static var proxyHomeHost: String { string("proxy.homeHost").trimmingCharacters(in: .whitespaces) }
    static var proxyPort: UInt16 {
        let stored = d.integer(forKey: "proxy.port")
        return stored > 0 && stored <= 65535 ? UInt16(stored) : 8888
    }

    static var notifyArrived: Bool { d.object(forKey: "automatic.notify.arrived") as? Bool ?? true }
    static var notifyUpgraded: Bool { d.object(forKey: "automatic.notify.upgraded") as? Bool ?? true }
    static var notifyAttention: Bool { d.object(forKey: "automatic.notify.attention.on") as? Bool ?? true }

    /// The NAS service behind Automatic mode, for the off-main client.
    static var automaticBase: URL? {
        let s = string("automatic.server")
        guard !s.isEmpty, let url = URL(string: s), url.host != nil else { return nil }
        return url
    }

    static var nasHost: String { string("nas.host") }
    static var nasShare: String { string("nas.share") }
    static var nasUser: String { string("nas.user") }

    /// All three are needed to mount anything, so an incomplete setup counts as none.
    static var nasConfigured: Bool {
        !nasHost.isEmpty && !nasShare.isEmpty && !nasUser.isEmpty
    }

    static var archiveRoot: String {
        let s = string("archive.root")
        return s.isEmpty ? "Direct" : s
    }

    static var allowedDownloadHosts: Set<String> {
        Set((d.stringArray(forKey: "downloads.allowedHosts") ?? [])
            .map { $0.trimmingCharacters(in: .whitespaces).lowercased() }
            .filter { !$0.isEmpty })
    }

    static var localRoot: URL {
        let s = string("archive.localPath")
        if s.isEmpty { return AppSettings.defaultLocalRoot }
        return URL(fileURLWithPath: (s as NSString).expandingTildeInPath)
    }

    /// The zoom a launch would start at, clamped the same way the live setting is.
    static var translatePages: Bool { UserDefaults.standard.bool(forKey: "site.translate") }

    static var siteZoom: Double {
        let stored = d.double(forKey: "site.zoom")
        guard stored > 0 else { return AppSettings.defaultSiteZoom }
        return min(max(stored, AppSettings.siteZoomRange.lowerBound),
                   AppSettings.siteZoomRange.upperBound)
    }

    /// Folder for a category, by its raw value.
    static func categoryFolder(_ raw: String) -> String {
        let map = (d.dictionary(forKey: "archive.folders") as? [String: String])
            ?? AppSettings.defaultCategoryFolders
        return map[raw] ?? AppSettings.defaultCategoryFolders[raw] ?? "Misc"
    }
}
