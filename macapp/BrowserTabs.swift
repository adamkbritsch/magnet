import Foundation

// The browser's rules, kept free of WebKit and SwiftUI so they can be tested on their
// own (tools/tests/tabs): what the address bar does with what you type, how the tab
// list opens, closes and reopens tabs, when a link gets a new tab, and when the star
// shows a page's site as already on the bar.

/// What the address bar does with what you typed: an address goes there, anything else
/// searches the home site.
enum AddressInput {
    static func destination(_ typed: String, home: URL?) -> URL? {
        let text = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if text.contains("://") {
            return URL(string: text)
        }
        let lower = text.lowercased()
        // A pasted magnet link goes to the client; about:blank is an address. Only these
        // two: a typed javascript: would run inside whatever page is open.
        if lower.hasPrefix("magnet:") || lower.hasPrefix("about:"), !text.contains(" ") {
            return URL(string: text)
        }
        let isLocalhost = lower == "localhost" || lower.hasPrefix("localhost:") || lower.hasPrefix("localhost/")
        if isLocalhost, !text.contains(" ") {
            return URL(string: "http://" + text)
        }
        if text.contains(" ") || !text.contains(".") {
            return search(text, home: home)
        }
        return URL(string: "https://" + text)
    }

    /// The home site's own search page: `/search/<terms>/1/`, the shape 1337x uses.
    static func search(_ terms: String, home: URL?) -> URL? {
        guard let home, let scheme = home.scheme, let host = home.host else { return nil }
        var allowed = CharacterSet.urlPathAllowed
        allowed.remove("/")
        guard let encoded = terms.addingPercentEncoding(withAllowedCharacters: allowed) else { return nil }
        let port = home.port.map { ":\($0)" } ?? ""
        return URL(string: "\(scheme)://\(host)\(port)/search/\(encoded)/1/")
    }
}

/// A tab with a job of its own. It is never saved and never comes back with Reopen Closed Tab.
enum TabRole: String, Codable { case liveQueue }

/// One tab, as it is saved: where it is and what it is called.
struct TabRecord: Codable, Equatable, Identifiable {
    let id: UUID
    var url: URL?
    var title: String
    var role: TabRole? = nil
}

/// The tabs, which one is showing, and the ones closed recently (for Reopen Closed Tab).
struct TabList: Codable, Equatable {
    private(set) var tabs: [TabRecord]
    private(set) var selected: Int
    private(set) var closed: [TabRecord] = []
    /// Where each closed tab was, so it comes back in its place.
    private(set) var closedAt: [Int] = []
    /// Tabs opened behind from one page line up after each other in the order you
    /// opened them, as in Safari and Chrome: the page, and the last tab it opened.
    /// Forgotten as soon as another tab is shown.
    private(set) var run: OpenerRun?

    struct OpenerRun: Codable, Equatable {
        let opener: UUID
        let last: UUID
    }

    private enum CodingKeys: String, CodingKey { case tabs, selected, closed, closedAt }

    static let closedLimit = 20

    init(home: URL?) {
        tabs = [TabRecord(id: UUID(), url: home, title: "")]
        selected = 0
    }

    /// A saved list is checked on the way in: a selection or a closed tab's place out
    /// of range would otherwise crash the app at every launch.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        tabs = try c.decode([TabRecord].self, forKey: .tabs)
        guard !tabs.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .tabs, in: c, debugDescription: "no tabs")
        }
        selected = min(max(try c.decodeIfPresent(Int.self, forKey: .selected) ?? 0, 0), tabs.count - 1)
        let closed = try c.decodeIfPresent([TabRecord].self, forKey: .closed) ?? []
        let places = (try c.decodeIfPresent([Int].self, forKey: .closedAt) ?? []).map { max($0, 0) }
        let kept = min(closed.count, places.count)
        self.closed = Array(closed.suffix(kept))
        closedAt = Array(places.suffix(kept))
    }

    var current: TabRecord { tabs[selected] }

    @discardableResult
    mutating func open(_ url: URL?, after index: Int, select: Bool) -> TabRecord {
        let record = TabRecord(id: UUID(), url: url, title: "")
        let at = min(max(index + 1, 0), tabs.count)
        tabs.insert(record, at: at)
        if select {
            selected = at
            run = nil
        } else if at <= selected {
            selected += 1
        }
        return record
    }

    /// Closing the selected tab shows the one to its right, else the one to its left.
    /// The last tab is replaced by a fresh home tab: the pane is never empty.
    mutating func close(_ id: UUID, home: URL?) {
        guard let index = tabs.firstIndex(where: { $0.id == id }) else { return }
        if tabs[index].role == nil {
            closed.append(tabs[index])
            closedAt.append(index)
        }
        if closed.count > Self.closedLimit {
            closed.removeFirst(closed.count - Self.closedLimit)
            closedAt.removeFirst(closedAt.count - Self.closedLimit)
        }
        tabs.remove(at: index)
        if index == selected { run = nil }
        if tabs.isEmpty {
            tabs = [TabRecord(id: UUID(), url: home, title: "")]
            selected = 0
        } else if index < selected {
            selected -= 1
        } else if index == selected {
            selected = min(index, tabs.count - 1)
        }
    }

    /// A tab with a role, last in the strip, behind whatever is showing.
    @discardableResult
    mutating func openBehind(_ url: URL?, role: TabRole) -> TabRecord {
        let record = TabRecord(id: UUID(), url: url, title: "", role: role)
        tabs.append(record)
        return record
    }

    /// What is saved: the list without its role tabs. A selected role tab hands the
    /// selection to the next tab, and a list of role tabs alone saves one home tab.
    func withoutRoleTabs(home: URL?) -> TabList {
        var copy = self
        let before = tabs[..<selected].filter { $0.role == nil }.count
        copy.tabs = tabs.filter { $0.role == nil }
        copy.run = nil
        if copy.tabs.isEmpty {
            copy.tabs = [TabRecord(id: UUID(), url: home, title: "")]
            copy.selected = 0
        } else {
            copy.selected = min(before, copy.tabs.count - 1)
        }
        return copy
    }

    @discardableResult
    mutating func reopen() -> TabRecord? {
        guard let record = closed.popLast(), let at = closedAt.popLast() else { return nil }
        let index = min(max(at, 0), tabs.count)
        tabs.insert(record, at: index)
        selected = index
        run = nil
        return record
    }

    mutating func select(_ id: UUID) {
        if let index = tabs.firstIndex(where: { $0.id == id }), index != selected {
            selected = index
            run = nil
        }
    }

    /// Next (+1) or previous (-1), wrapping round.
    mutating func step(_ delta: Int) {
        let n = tabs.count
        guard n > 0 else { return }
        selected = ((selected + delta) % n + n) % n
        run = nil
    }

    @discardableResult
    mutating func open(_ url: URL?, from opener: UUID, select: Bool) -> TabRecord {
        var after = tabs.firstIndex { $0.id == opener } ?? selected
        if let run, run.opener == opener, let last = tabs.firstIndex(where: { $0.id == run.last }) {
            after = last
        }
        let record = open(url, after: after, select: select)
        if !select { run = OpenerRun(opener: opener, last: record.id) }
        return record
    }

    mutating func update(_ id: UUID, url: URL?, title: String) {
        guard let index = tabs.firstIndex(where: { $0.id == id }) else { return }
        tabs[index].url = url
        tabs[index].title = title
    }
}

/// Where a link opens.
enum TabOpening: Equatable {
    /// In this tab, as today.
    case here
    /// A new tab behind this one (Cmd-click, middle-click, Cmd-click on a bookmark).
    case background
    /// A new tab in front (a link meant to open in a new window, that you really clicked).
    case foreground
    /// Nowhere: a window the page opened on its own.
    case drop

    /// A file (a `.torrent`, a download) is fetched in place even with Cmd held: a new
    /// tab has no click of its own on record, so the download would be refused there.
    static func forLink(commandKey: Bool, middleButton: Bool, isFile: Bool = false) -> TabOpening {
        guard !isFile else { return .here }
        return commandKey || middleButton ? .background : .here
    }

    /// A page asking for a new window gets a tab only when a real click on that exact
    /// page is on record. A match on the site alone is not enough: a tab-under advert
    /// answers every real click by opening the current page (same site) in a new
    /// window, which would turn each click into a duplicate tab. Nor is a copy of the
    /// opener itself: a real click on an in-page anchor (`href="#"`) records the page
    /// it is on, which is exactly the page the advert opens. Cmd or the middle button
    /// put the tab behind instead of in front.
    static func forPopup(destination: URL, opener: URL? = nil, clicks: [(url: URL, at: Date)], now: Date,
                         commandKey: Bool = false, middleButton: Bool = false,
                         window: TimeInterval = 2) -> TabOpening {
        if let opener, EatenClick.samePage(opener, destination) { return .drop }
        let clicked = clicks.contains { click in
            let age = now.timeIntervalSince(click.at)
            return age >= 0 && age <= window && EatenClick.samePage(click.url, destination)
        }
        guard clicked else { return .drop }
        return forLink(commandKey: commandKey, middleButton: middleButton) == .background ? .background : .foreground
    }
}

/// Whether a page's site is already one of the bar's sites, under any of its domains.
enum BarMembership {
    /// The bar address the page's site matches, if any.
    static func siteOnBar(_ page: URL, bar: [URL], alsoKnownAs: (URL) -> [String]) -> URL? {
        guard let host = page.host else { return nil }
        let site = registrableDomain(host)
        return bar.first { entry in
            var domains = Set(alsoKnownAs(entry).map(registrableDomain))
            if let h = entry.host { domains.insert(registrableDomain(h)) }
            return domains.contains(site)
        }
    }
}

/// How much a tab's first page is trusted.
enum TabTrust {
    /// A tab you opened (+, a bookmark, the address bar) is the app's own request, and
    /// its redirects are trusted, which is what lets a mirror 302 to its new domain. A
    /// tab a page opened (Cmd-click, a clicked new-window link) gets only what the
    /// click would have had in place: its own site and redirects within it. Otherwise
    /// an on-site redirector Cmd-clicked would carry an advert straight into a tab.
    static func firstChain(for url: URL, openedByPage: Bool) -> RedirectGuard.Chain {
        RedirectGuard.Chain(appInitiated: !openedByPage, anchorDomain: url.host.map(registrableDomain))
    }
}

/// Whether a site's icon is a plain picture. The bytes come from the site, and
/// NSImage would also take a PDF or an SVG, which have no business in a favicon.
enum IconBytes {
    static func isBitmap(_ data: Data) -> Bool {
        let b = [UInt8](data.prefix(12))
        func starts(_ p: [UInt8]) -> Bool { b.count >= p.count && Array(b.prefix(p.count)) == p }
        if starts([0x89, 0x50, 0x4E, 0x47]) { return true }               // PNG
        if starts([0x00, 0x00, 0x01, 0x00]) { return true }               // ICO
        if starts([0xFF, 0xD8, 0xFF]) { return true }                     // JPEG
        if starts(Array("GIF8".utf8)) { return true }                     // GIF
        if starts(Array("BM".utf8)), b.count >= 6 { return true }         // BMP
        if starts(Array("RIFF".utf8)), b.count >= 12, Array(b[8..<12]) == Array("WEBP".utf8) { return true }
        return false
    }
}

/// One rebuild per route check. Check Again hears the route go live and then asks
/// again when the check returns; when the two land more than the debounce apart, every
/// tab (and Cloudflare's check) would load twice. The key names the route check and
/// the filters, so a repeat of the same one is skipped.
struct RebuildGate {
    private var last: String?

    mutating func shouldApply(key: String) -> Bool {
        guard key != last else { return false }
        last = key
        return true
    }
}
