import Foundation

// The browser's rules, kept free of WebKit and SwiftUI so they can be tested on their
// own (tools/tests/browser): what the address bar does with what you type, how the tab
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

/// One tab, as it is saved: where it is and what it is called.
struct TabRecord: Codable, Equatable, Identifiable {
    let id: UUID
    var url: URL?
    var title: String
}

/// The tabs, which one is showing, and the ones closed recently (for Reopen Closed Tab).
struct TabList: Codable, Equatable {
    private(set) var tabs: [TabRecord]
    private(set) var selected: Int
    private(set) var closed: [TabRecord] = []
    /// Where each closed tab was, so it comes back in its place.
    private(set) var closedAt: [Int] = []

    static let closedLimit = 20

    init(home: URL?) {
        tabs = [TabRecord(id: UUID(), url: home, title: "")]
        selected = 0
    }

    var current: TabRecord { tabs[selected] }

    @discardableResult
    mutating func open(_ url: URL?, after index: Int, select: Bool) -> TabRecord {
        let record = TabRecord(id: UUID(), url: url, title: "")
        let at = min(max(index + 1, 0), tabs.count)
        tabs.insert(record, at: at)
        if select {
            selected = at
        } else if at <= selected {
            selected += 1
        }
        return record
    }

    /// Closing the selected tab shows the one to its right, else the one to its left.
    /// The last tab is replaced by a fresh home tab: the pane is never empty.
    mutating func close(_ id: UUID, home: URL?) {
        guard let index = tabs.firstIndex(where: { $0.id == id }) else { return }
        closed.append(tabs[index])
        closedAt.append(index)
        if closed.count > Self.closedLimit {
            closed.removeFirst(closed.count - Self.closedLimit)
            closedAt.removeFirst(closedAt.count - Self.closedLimit)
        }
        tabs.remove(at: index)
        if tabs.isEmpty {
            tabs = [TabRecord(id: UUID(), url: home, title: "")]
            selected = 0
        } else if index < selected {
            selected -= 1
        } else if index == selected {
            selected = min(index, tabs.count - 1)
        }
    }

    @discardableResult
    mutating func reopen() -> TabRecord? {
        guard let record = closed.popLast(), let at = closedAt.popLast() else { return nil }
        let index = min(at, tabs.count)
        tabs.insert(record, at: index)
        selected = index
        return record
    }

    mutating func select(_ id: UUID) {
        if let index = tabs.firstIndex(where: { $0.id == id }) { selected = index }
    }

    /// Next (+1) or previous (-1), wrapping round.
    mutating func step(_ delta: Int) {
        let n = tabs.count
        guard n > 0 else { return }
        selected = ((selected + delta) % n + n) % n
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

    static func forLink(commandKey: Bool, middleButton: Bool) -> TabOpening {
        commandKey || middleButton ? .background : .here
    }

    /// A page asking for a new window gets a tab only when a real click on that exact
    /// page is on record. A match on the site alone is not enough: a tab-under advert
    /// answers every real click by opening the current page (same site) in a new
    /// window, which would turn each click into a duplicate tab.
    static func forPopup(destination: URL, clicks: [(url: URL, at: Date)], now: Date,
                         window: TimeInterval = 2) -> TabOpening {
        let clicked = clicks.contains { click in
            let age = now.timeIntervalSince(click.at)
            return age >= 0 && age <= window && EatenClick.samePage(click.url, destination)
        }
        return clicked ? .foreground : .drop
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
