import Foundation

/// What the NAS keeps of a title that left: one row of the last-legs shortlist, and the mark a return leaves.
struct ArrItem: Codable, Hashable, Identifiable {
    let path: String
    let title: String
    let year: Int?
    let type: String
    let daysSincePlay: Int?
    let health: String
    let state: String

    var id: String { path }

    private enum CodingKeys: String, CodingKey { case path, title, year, type, health, state, daysSincePlay = "days_since_play" }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        title = try c.decode(String.self, forKey: .title)
        year = try c.decodeIfPresent(Int.self, forKey: .year)
        type = try c.decode(String.self, forKey: .type)
        daysSincePlay = try c.decodeIfPresent(Int.self, forKey: .daysSincePlay)
        health = try c.decode(String.self, forKey: .health)
        state = try c.decode(String.self, forKey: .state)
    }
}

/// The mark a title's return left. The NAS repeats it for a title already on its way, and never refuses it.
struct ArrRow: Codable, Hashable { let at: Double, by: String, state: String }

/// One of a title's links, exactly as the NAS's rows give it: what it is, how it was found, and its state now.
struct ArrLink: Codable, Hashable, Identifiable {
    let id: String
    let infohash: String
    let name: String
    let size: Int64?
    let seeders: Int?
    /// When it was last checked; "" when it never was. Not a date on the wire, so it stays a word here.
    let checked: String
    let covers: String
    /// alive, no-seeders, unchecked or abandoned.
    let status: String
    /// exact, better, source-unverified or stand-in.
    let match: String
    /// original-download, known-record or search.
    let how: String
    let used: Bool
    let chosen: String
    /// When Magnet put it aside; "" while it is still one it would use.
    let removed: String
    /// "" for a film, "all" for a whole show, "S%02d" for a season, an episode key for a single one.
    let list: String
    let place: Int
    /// "" when the row is a usable link, else why it can't be one ("it holds setup.exe: a program, not a video").
    let fake: String
}

/// What GET /v1/nfo/links says about a title: its links, and which parts can come back by which of them.
struct NasLinks: Codable, Hashable {
    let links: [ArrLink]
    let units: [NasLinkUnit]

    /// How many links could still bring a part back — the NAS's own `usable()`: alive or unchecked, and not put aside.
    var working: Int { links.filter { ($0.status == "alive" || $0.status == "unchecked") && $0.removed.isEmpty }.count }
}

/// One part of a title (a film version, a season, an episode) and the usable links that could bring it back.
/// The `order` already holds only usable links, in the order they'd be tried.
struct NasLinkUnit: Codable, Hashable {
    let unit: String
    let file: String
    let order: [String]
}