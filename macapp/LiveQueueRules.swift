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
}

/// The main frame's response, from the navigation delegate.
struct MainResponse: Equatable {
    let status: Int
    let cfMitigated: String?
    let server: String?
    let retryAfter: String?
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
    static func classify(_ s: PageSnapshot, response: MainResponse?, expected: ExpectedPage) -> PageState {
        let title = s.title.lowercased()
        let text = s.text.lowercased()

        if response?.cfMitigated?.lowercased() == "challenge" { return .challenge("cf-mitigated header") }
        if let t = challengeTitles.first(where: { title.contains($0) }) { return .challenge("title: \(t)") }
        if s.url.contains("__cf_chl_") { return .challenge("challenge address") }
        if let m = s.markers.first { return .challenge("marker: \(m)") }

        let status = response?.status ?? 200
        if status == 429 {
            let wait = response?.retryAfter.flatMap { TimeInterval($0.trimmingCharacters(in: .whitespaces)) }
            return .rateLimited(retryAfter: wait)
        }
        if s.errorDetails { return .blocked("block page") }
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
            guard validInfohash(m) else { return .unknown("magnet without a valid info hash") }
            return .magnet(uri: m, name: nil)
        }
    }

    /// 40 hex digits or 32 base32 characters after "xt=urn:btih:".
    static func validInfohash(_ uri: String) -> Bool {
        guard let r = uri.range(of: "xt=urn:btih:", options: .caseInsensitive) else { return false }
        let hash = uri[r.upperBound...].prefix { $0 != "&" }
        let hex = CharacterSet(charactersIn: "0123456789abcdefABCDEF")
        let b32 = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz234567")
        let scalars = hash.unicodeScalars
        if hash.count == 40 { return scalars.allSatisfy { hex.contains($0) } }
        if hash.count == 32 { return scalars.allSatisfy { b32.contains($0) } }
        return false
    }
}
