import Foundation

// The live search queue's rules. Pure Foundation, no WebKit, so they build into a standalone
// test binary (tools/tests/livequeue). The queue reads a page, these rules say what it is, and
// anything they don't positively recognise pauses the queue: it never reads a page as results
// unless it is sure.

/// One row of a 1337x results list, as the page snapshot reads it.
struct ListRow: Codable, Equatable {
    let name: String
    let href: String          // "/torrent/<id>/<slug>/"
    let sub: String?          // the category id from "/sub/<id>/"
    let seeders: Int?
    let leechers: Int?
    let size: String          // the list's own text, e.g. "61.2 GB"
}

/// What the queue reads from a loaded page, in a private content world (DOM only).
struct PageSnapshot: Codable, Equatable {
    let url: String
    let title: String
    let text: String          // body text, whitespace collapsed, first 20,000 characters
    let markers: [String]     // bot-check markers found in the DOM
    let rows: [ListRow]
    let magnet: String?       // the first magnet link on a detail page
    let errorDetails: Bool    // Cloudflare's block page

    /// Run with callAsyncJavaScript in the queue's private content world. DOM only: page globals
    /// are not visible there. Returns the snapshot as a JSON string (decode(_:) reads it).
    static let script = #"""
    const has = (sel) => document.querySelector(sel) !== null;
    const srcs = Array.from(document.querySelectorAll('script[src], iframe[src]')).map(e => e.getAttribute('src') || '');
    const verifiers = ['challenges.cloudflare.com', 'hcaptcha.com', 'recaptcha.net', 'google.com/recaptcha',
      'gstatic.com/recaptcha', 'turnstile', 'arkoselabs.com', 'funcaptcha.com', 'geetest.com', 'friendlycaptcha.com',
      'captcha-delivery.com', 'perimeterx.net', 'datadome.co', 'imperva.com', 'incapsula.com'];
    const markers = [];
    const add = (name, hit) => { if (hit) markers.push(name); };
    // Cloudflare's "JS detections" script (/scripts/jsd/) rides on ordinary pages: not a check.
    add('challenge-platform', srcs.some(s => s.includes('/cdn-cgi/challenge-platform/') && !s.includes('/scripts/jsd/')));
    add('turnstile-frame', srcs.some(s => s.includes('challenges.cloudflare.com')));
    add('cf-turnstile', has('.cf-turnstile'));
    for (const id of ['challenge-form', 'challenge-stage', 'challenge-running']) add(id, document.getElementById(id) !== null);
    add('sitekey', has('[data-sitekey]'));
    add('cf-chl-opt', Array.from(document.scripts).some(s => !s.src && (s.textContent || '').includes('_cf_chl_opt')));
    add('verifier', srcs.some(s => verifiers.some(v => s.includes(v))));
    const num = (cell) => {
      const t = cell ? (cell.textContent || '').replace(/[,\s]/g, '') : '';
      return /^\d+$/.test(t) ? parseInt(t, 10) : null;
    };
    const rows = [];
    for (const tr of document.querySelectorAll('table.table-list tbody tr')) {
      const link = tr.querySelector('td.coll-1 a[href^="/torrent/"]');
      if (!link) continue;
      const sub = tr.querySelector('td.coll-1 a[href^="/sub/"]');
      const subID = sub ? ((sub.getAttribute('href').match(/^\/sub\/(\d+)\//) || [])[1] || null) : null;
      const sizeCell = tr.querySelector('td.coll-4');
      let size = '';
      if (sizeCell) for (const n of sizeCell.childNodes) {
        if (n.nodeType === 3 && n.textContent.trim()) { size = n.textContent.trim(); break; }
      }
      rows.push({ name: (link.textContent || '').trim(), href: link.getAttribute('href'), sub: subID,
                  seeders: num(tr.querySelector('td.coll-2')), leechers: num(tr.querySelector('td.coll-3')), size });
    }
    const m = document.querySelector('a[href^="magnet:?xt=urn:btih:"]');
    const text = (document.body ? document.body.textContent || '' : '').replace(/\s+/g, ' ').trim().slice(0, 20000);
    return JSON.stringify({ url: location.href, title: document.title || '', text, markers, rows,
                            magnet: m ? m.getAttribute('href') : null,
                            errorDetails: document.getElementById('cf-error-details') !== null });
    """#

    static func decode(_ value: Any?) -> PageSnapshot? {
        guard let json = value as? String, let data = json.data(using: .utf8) else { return nil }
        return try? JSONDecoder().decode(PageSnapshot.self, from: data)
    }
}

/// The main frame's response, from the navigation delegate.
struct MainResponse: Equatable {
    let status: Int
    let cfMitigated: String?
    let server: String?
    let retryAfter: String?

    /// The response the queue judges a load by: a bot check's answer, once seen, stays, so a check that
    /// passes by itself and reloads into the real page still counts as a check.
    static func keeping(_ old: MainResponse?, _ new: MainResponse) -> MainResponse {
        if let old, old.cfMitigated?.lowercased() == "challenge" { return old }
        return new
    }
}

enum ExpectedPage: Equatable { case search, detail }

/// What the queue's web view reports after a load (WebController, Task 7).
enum LivePageEvent: Equatable { case finished, failed(String) }

enum PageState: Equatable {
    case results([ListRow]), noResults, magnet(uri: String, name: String?)
    case challenge(String), rateLimited(retryAfter: TimeInterval?), blocked(String)
    case serverError(Int), badQuery, unknown(String)
}

enum PageClassifier {
    static let challengeTitles = ["just a moment", "attention required", "checking your browser",
                                  "performing security verification"]
    static let blockTexts = ["you have been blocked", "error 1020", "access denied"]
    static let noResultsText = "no results were returned"
    static let badQueryText = "bad search request"

    /// Checks run in a fixed order: bot checks first (they win over anything else on the page),
    /// then refusals, then the content the queue expected. Anything left is unknown.
    static func classify(_ s: PageSnapshot, response: MainResponse?, expected: ExpectedPage, commits: Int = 1) -> PageState {
        let title = s.title.lowercased()
        let text = s.text.lowercased()

        let status = response?.status ?? 200
        let wait = response?.retryAfter.flatMap { TimeInterval($0.trimmingCharacters(in: .whitespaces)) }

        if response?.cfMitigated?.lowercased() == "challenge" { return .challenge("cf-mitigated header") }
        // Cloudflare's error pages (a block, its rate limit, the site being down) are titled "Attention
        // Required!" like old checks; the error box and the status decide.
        if s.errorDetails {
            if status == 429 { return .rateLimited(retryAfter: wait) }
            if (500...599).contains(status) { return .serverError(status) }
            return .blocked("block page")
        }
        if let t = challengeTitles.first(where: { title.contains($0) }) { return .challenge("title: \(t)") }
        if s.url.contains("__cf_chl_") { return .challenge("challenge address") }
        if let m = s.markers.first { return .challenge("marker: \(m)") }
        // The page loaded again by itself (a check that passed on its own, or a script): not the page asked for.
        if commits > 1 { return .unknown("the page navigated by itself") }

        if status == 429 { return .rateLimited(retryAfter: wait) }
        if status == 403 {
            if let b = blockTexts.first(where: { text.contains($0) }) { return .blocked(b) }
            return .blocked("403")
        }
        if (500...599).contains(status) { return .serverError(status) }
        if text.contains(badQueryText) { return .badQuery }

        switch expected {
        case .search:
            if !s.rows.isEmpty { return .results(s.rows) }
            if text.contains(noResultsText) { return .noResults }
            return .unknown("no rows and no no-results text")
        case .detail:
            guard let m = s.magnet else { return .unknown("no magnet link") }
            guard MagnetText.infohash(m) != nil else { return .unknown("magnet without a valid info hash") }
            return .magnet(uri: m, name: MagnetText.displayName(m))
        }
    }
}

// MARK: - The queue's fixed numbers

enum LiveQueueConstants {
    /// Off: Magnet searches no site by itself. LiveQueue.startIfWork is the only way in, and it asks this first.
    static let isOn = false
    static let site = "1337x"
    /// Where the queue searches before MirrorDirectory's remembered replacement is applied.
    static let home = URL(string: "https://1337x.to/")!
    static let pageGap: TimeInterval = 18            // fixed, no jitter
    static let detailPagesPerItem = 2
    static let batchSize = 100                       // pages between 5-minute rests
    static let fetchLimit = 25                       // items per /live/next: a batch fits W4's 30-min lease
    static let batchRest: TimeInterval = 300
    static let settleAfterFinish: TimeInterval = 1.5
    static let checkWindow: TimeInterval = 3600
    static let stopCooldown: TimeInterval = 3600
    static let idleRecheck: TimeInterval = 1800
}

// MARK: - I3: one live search item from the NAS service

struct LiveItem: Codable, Equatable {
    enum Target: String, Codable { case movie, season, episode }
    let id: String
    let query: String
    let target: Target
    let minSeeders: Int
    let page: String?        // a known detail page: skip the search (optional in I3)

    enum CodingKeys: String, CodingKey { case id, query, target, minSeeders = "min_seeders", page }

    /// The item without its lease number (W4's ids are the key plus ".<lease>", "L7.2"), so an item the
    /// queue skipped is still known when it comes back under a new lease.
    var key: String {
        guard let dot = id.lastIndex(of: "."), id[id.index(after: dot)...].allSatisfy(\.isNumber),
              id.index(after: dot) < id.endIndex else { return id }
        return String(id[..<dot])
    }
}

/// I3 GET /v1/nfo/live/next reply. `remaining` is optional: without it the bar shows a done count only.
struct LiveNext: Codable, Equatable {
    let items: [LiveItem]
    let remaining: Int?
}

/// I3 POST /v1/nfo/live/result body.
struct LiveResult: Codable, Equatable {
    enum Outcome: String, Codable { case results, noResults = "no-results" }

    struct Entry: Codable, Equatable {
        let name: String
        let magnet: String
        let seeders: Int
        let leechers: Int
        let size: Int?        // from the list's rounded text; null when unreadable
        let sizeTol: Int      // half a unit of the last digit shown; 0 when the size is unknown
        let page: String

        enum CodingKeys: String, CodingKey { case name, magnet, seeders, leechers, size, sizeTol = "size_tol", page }

        /// Every key is always sent (size as null when unknown), so the service never meets a missing key.
        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: CodingKeys.self)
            try c.encode(name, forKey: .name)
            try c.encode(magnet, forKey: .magnet)
            try c.encode(seeders, forKey: .seeders)
            try c.encode(leechers, forKey: .leechers)
            try c.encode(size, forKey: .size)
            try c.encode(sizeTol, forKey: .sizeTol)
            try c.encode(page, forKey: .page)
        }
    }

    let id: String
    let outcome: Outcome
    let results: [Entry]
}

/// Results not yet acknowledged by the NAS service, kept on disk so a result survives the NAS being
/// down or Magnet quitting. At most one entry per item: a newer result for an id replaces the older.
final class LiveOutbox {
    let file: URL
    private(set) var pending: [LiveResult]

    init(file: URL) {
        self.file = file
        pending = (try? JSONDecoder().decode([LiveResult].self, from: Data(contentsOf: file))) ?? []
    }

    func add(_ r: LiveResult) {
        if let i = pending.firstIndex(where: { $0.id == r.id }) { pending[i] = r } else { pending.append(r) }
        save()
    }

    func remove(id: String) {
        pending.removeAll { $0.id == id }
        save()
    }

    /// After a failed post: the others go first next time, so one result the NAS keeps refusing can't
    /// hold back the rest.
    func moveToBack(id: String) {
        guard let i = pending.firstIndex(where: { $0.id == id }) else { return }
        pending.append(pending.remove(at: i))
        save()
    }

    private func save() {
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? JSONEncoder().encode(pending).write(to: file, options: .atomic)
    }
}

// MARK: - 1337x

enum LeetxQuery {
    /// What 1337x accepts: it refuses "blood"/"bloody" ("Bad search request."), and a daily
    /// show's season "S2024" searches as the bare year.
    static func clean(_ q: String) -> String {
        var s = q.replacingOccurrences(of: "blood(y)?", with: " ", options: [.regularExpression, .caseInsensitive])
        s = s.replacingOccurrences(of: "\\bS(20\\d{2})\\b", with: "$1", options: .regularExpression)
        s = s.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
        return s.trimmingCharacters(in: .whitespaces)
    }
}

enum LeetxURL {
    /// Whether a page is the one the queue asked for: the same torrent id for a detail page, otherwise the
    /// same path, on any mirror (hosts differ when a mirror redirects to its canonical domain).
    static func samePage(_ a: URL, _ b: URL) -> Bool {
        func parts(_ u: URL) -> [String] { u.path.lowercased().split(separator: "/").map(String.init) }
        let pa = parts(a), pb = parts(b)
        if pa.first == "torrent" || pb.first == "torrent" {
            return pa.count >= 2 && pb.count >= 2 && pa[0] == pb[0] && pa[1] == pb[1]
        }
        return pa == pb
    }
    /// Only unreserved characters stay as they are, so "/" and "&" can't split the path.
    private static let segment = CharacterSet(charactersIn:
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")

    static func search(mirror: URL, query: String, target: LiveItem.Target) -> URL {
        let q = LeetxQuery.clean(query).addingPercentEncoding(withAllowedCharacters: segment) ?? ""
        let category = target == .movie ? "Movies" : "TV"
        return URL(string: "category-search/\(q)/\(category)/1/", relativeTo: mirror)!.absoluteURL
    }

    /// A row's link, only when it is one of the site's own torrent pages on this mirror.
    static func detail(mirror: URL, href: String) -> URL? {
        guard href.hasPrefix("/torrent/"), !href.hasPrefix("//"),
              let url = URL(string: href, relativeTo: mirror)?.absoluteURL,
              url.host == mirror.host, url.scheme == mirror.scheme else { return nil }
        return url
    }
}

enum RowPicker {
    /// Rows with at least minSeeders, most seeded first (ties keep page order). Unknown seeders never count.
    static func pick(_ rows: [ListRow], minSeeders: Int, limit: Int) -> [ListRow] {
        let usable = rows.enumerated().filter { ($0.element.seeders ?? -1) >= minSeeders && $0.element.seeders != nil }
        let sorted = usable.sorted { a, b in
            a.element.seeders! != b.element.seeders! ? a.element.seeders! > b.element.seeders! : a.offset < b.offset
        }
        return sorted.prefix(limit).map(\.element)
    }
}

enum SizeText {
    private static let units: [String: Double] = ["B": 1, "KB": 1024, "MB": 1_048_576, "GB": 1_073_741_824,
                                                  "TB": 1_099_511_627_776]

    private static func parts(_ s: String) -> (number: String, multiplier: Double)? {
        let bits = s.trimmingCharacters(in: .whitespaces).split(separator: " ")
        guard bits.count >= 2, let m = units[bits[1].uppercased()] else { return nil }
        let n = bits[0].replacingOccurrences(of: ",", with: "")
        guard Double(n) != nil else { return nil }
        return (n, m)
    }

    /// The list's rounded size in bytes (1024 steps), rounded down.
    static func bytes(_ s: String) -> Int? {
        guard let p = parts(s), let v = Double(p.number) else { return nil }
        return Int((v * p.multiplier).rounded(.down))
    }

    /// I3 size_tol: half a unit of the last digit shown, in the same base, rounded down.
    static func tolerance(_ s: String) -> Int? {
        guard let p = parts(s) else { return nil }
        let decimals = p.number.split(separator: ".").dropFirst().first?.count ?? 0
        return Int((0.5 * pow(10, -Double(decimals)) * p.multiplier).rounded(.down))
    }
}

enum MagnetText {
    private static func item(_ key: String, in uri: String) -> String? {
        guard let q = uri.split(separator: "?", maxSplits: 1).dropFirst().first else { return nil }
        for pair in q.split(separator: "&") {
            let kv = pair.split(separator: "=", maxSplits: 1)
            if kv.count == 2, kv[0].lowercased() == key { return String(kv[1]) }
        }
        return nil
    }

    static func displayName(_ uri: String) -> String? {
        guard let raw = item("dn", in: uri) else { return nil }
        return raw.replacingOccurrences(of: "+", with: " ").removingPercentEncoding
    }

    /// The info hash as 40 lowercase hex digits (a 32-character base32 hash is converted), or nil.
    static func infohash(_ uri: String) -> String? {
        guard let xt = item("xt", in: uri), xt.lowercased().hasPrefix("urn:btih:") else { return nil }
        let hash = String(xt.dropFirst("urn:btih:".count))
        if hash.count == 40, hash.allSatisfy(\.isHexDigit) { return hash.lowercased() }
        guard hash.count == 32 else { return nil }
        let alphabet = Array("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
        var bits = 0, value = 0, out = ""
        for c in hash.uppercased() {
            guard let i = alphabet.firstIndex(of: c) else { return nil }
            value = (value << 5) | i; bits += 5
            if bits >= 8 { bits -= 8; out += String(format: "%02x", (value >> bits) & 0xff) }
        }
        return out.count == 40 ? out : nil
    }
}

// MARK: - Pacing

/// A fixed gap between pages (no jitter). Each bot check in the last hour doubles it; a second
/// check within the hour, or a refusal (403/429), stops the queue for at least an hour.
struct Pacer: Equatable {
    enum Verdict: Equatable { case go(gap: TimeInterval), stop(until: Date, why: String) }

    let base: TimeInterval
    private(set) var checks: [Date] = []

    init(base: TimeInterval = LiveQueueConstants.pageGap) { self.base = base }

    private func recent(_ now: Date) -> [Date] {
        checks.filter { now.timeIntervalSince($0) < LiveQueueConstants.checkWindow }
    }

    func gap(now: Date) -> TimeInterval { base * pow(2, Double(recent(now).count)) }

    mutating func recordCheck(at now: Date) -> Verdict {
        let earlier = recent(now)
        checks = earlier + [now]
        if !earlier.isEmpty {
            return .stop(until: now + LiveQueueConstants.stopCooldown, why: "a second bot check within an hour")
        }
        return .go(gap: gap(now: now))
    }

    mutating func recordRefusal(status: Int, retryAfter: TimeInterval?, at now: Date) -> Verdict {
        .stop(until: now + max(retryAfter ?? 0, LiveQueueConstants.stopCooldown), why: "the site answered \(status)")
    }
}
