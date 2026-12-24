import Foundation

// What the NAS service answers about the films and shows that are on it. The NAS decides and the
// Mac shows, so these are its words as they come. Whatever an answer may leave out is optional.

struct NasKeep: Codable, Hashable {
    let why: String
    /// A day; "" or nil: with no end.
    let until: String?
}

/// A film or a show that is on the NAS, however many folders it lies in.
struct NasTitle: Codable, Hashable, Identifiable {
    /// Its folder; the owner's own when one of them is.
    let id: String
    let folders: [String]
    let kind: String
    let title: String
    let year: Int?
    let edition: String?
    let home: String
    let volume: String
    let size: Int64?
    /// Made here, so there is no other copy like it.
    let made: Bool
    let keep: NasKeep?
    /// The key of its picture, or "".
    let poster: String?
    let since: Double?
    let last: Double?
    /// What each of its folders takes, in their order; nil from a NAS that doesn't say.
    var sizes: [Int64?]? = nil

    var film: Bool { kind == "movie" }
    var stays: Bool { home == "staying" }
    /// The owner moved it to Visiting. While its files still lie in the owner's own folder, the move is on its way.
    var moved: Bool { keep?.why == "moved" }

    /// Whether some of it is on that volume.
    func lies(on volume: String) -> Bool { folders.isEmpty ? self.volume == volume : folders.contains { $0.hasPrefix(volume + "/") } }

    /// What it takes there; nil when nobody knows.
    func size(on volume: String) -> Int64? {
        let here = folders.indices.filter { folders[$0].hasPrefix(volume + "/") }
        if here.count == folders.count { return size }
        guard let sizes, sizes.count == folders.count else { return nil }
        return here.reduce(0) { sum, i in sum.flatMap { all in sizes[i].map { all + $0 } } }
    }

    /// The same title, perhaps in another folder since.
    func same(as t: NasTitle) -> Bool {
        id == t.id || (kind, title, year ?? 0, edition ?? "") == (t.kind, t.title, t.year ?? 0, t.edition ?? "")
    }
}

struct NasTitles: Codable { let titles: [NasTitle], reading: Bool }

struct NasSeason: Codable, Hashable { let number: Int, here: Int, of: Int, size: Int64, format: String? }

/// Where a title can go, and why it can't now ("" when it can).
struct NasWay: Codable, Hashable { let to: String, why: String }

/// What a title's own page shows: on the wire it is the title with more in it.
struct NasPage: Decodable, Hashable {
    let title: NasTitle
    let format: String?
    let seasons: [NasSeason]
    let move: NasWay?

    init(title: NasTitle, format: String?, seasons: [NasSeason], move: NasWay?) {
        (self.title, self.format, self.seasons, self.move) = (title, format, seasons, move)
    }

    private enum CodingKeys: String, CodingKey { case format, seasons, move }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = try NasTitle(from: decoder)
        format = try c.decodeIfPresent(String.self, forKey: .format)
        seasons = try c.decodeIfPresent([NasSeason].self, forKey: .seasons) ?? []
        move = try c.decodeIfPresent(NasWay.self, forKey: .move)
    }
}

/// What fills a volume, in bytes.
struct NasVolume: Codable, Hashable, Identifiable {
    let path: String
    let size: Int64
    let free: Int64
    /// The owner's goal, in percent.
    let goal: Int
    /// What the coming month's episodes will take; nil until that was counted once.
    let episodes: Int64?
    let movies: Int64, shows: Int64, visiting: Int64, other: Int64

    var id: String { path }
}

struct NasRoom: Codable { let volumes: [NasVolume], reading: Bool }

struct NasFile: Codable, Hashable { let path: String, size: Int64 }

/// A title on the week's list: one that may leave, or a question about one that stays.
struct NasLine: Codable, Hashable, Identifiable {
    let id: Int
    let side: String
    let guid: String
    let folder: String
    let title: String
    let by: String
    let why: String
    let state: String
    /// What the NAS last said about it.
    let said: String
    let due: Double
    let files: [NasFile]
    let bytes: Int64
}

struct NasWeek: Codable { let stage: String, leaving: [NasLine], asked: [NasLine] }

/// A title in the Trash, or on its way in or out.
struct NasTrashed: Codable, Hashable, Identifiable {
    let title: String
    let from: String
    let folder: String?
    let state: String
    let at: Double
    let until: Double?
    let why: String
    let bytes: Int64

    var id: String { from + "|" + String(at) }
}

struct NasTrash: Codable {
    let days: Int
    /// Why nothing can go into it now, or "".
    let off: String
    let items: [NasTrashed]
    /// The question about a deletion names every file.
    var lists: Bool? = nil
}

/// What the owner is asked before something goes to the Trash or is deleted (state "ask"), or what began.
/// `confirm` sent back is a yes to exactly these files.
struct NasQuestion: Codable, Hashable {
    let state: String
    let title: String
    let bytes: Int64?
    let warnings: [String]?
    let confirm: String?
    /// Every folder the yes is for: the NAS takes all that have the title's name.
    var folders: [Folder]? = nil

    struct Folder: Codable, Hashable {
        let folder: String
        let bytes: Int64?
        /// Every file in it the yes is for.
        var list: [NasFile]? = nil
    }
}

struct NasGone: Codable, Hashable {
    let title: String, year: Int?, kind: String, at: Double, by: String, why: String
    /// nil when the NAS didn't keep it.
    var bytes: Int64?
}

/// What the AI wrote to the owner.
struct NasMessage: Codable, Hashable, Identifiable {
    struct About: Codable, Hashable { let title: String, year: Int?, kind: String }

    let id: Int
    let at: Double
    let title: String
    let text: [String]
    let titles: [About]
    let answers: [String]
    let seen: Double?
}

struct NasWriting: Codable { let write: Bool, running: Bool, next: String?, message: NasMessage? }

/// How the AI stands: its two jobs, its connection and what it has used.
struct NasDecider: Codable, Hashable {
    struct Rows: Codable, Hashable { let on: Bool, running: Bool, next: String? }
    /// `limit`: how far the NAS lets `stage` go: off, paper, ask or auto.
    struct Choose: Codable, Hashable {
        let stage: String, limit: String, running: Bool, next: String?
        /// It only lists what it would pick, and nothing leaves.
        var practises: Bool { stage == "paper" || limit == "paper" }
    }
    struct Step: Codable, Hashable { let ok: Bool, why: String? }
    struct Test: Codable, Hashable { let running: Bool, passed: Bool?, at: Double?, steps: [String: Step]? }
    struct Connection: Codable, Hashable { let style: String, address: String, model: String, home: Bool, key: Bool, test: Test? }
    struct Tokens: Codable, Hashable { let month: String, used: Int, limit: Int }

    let rows: Rows
    let choose: Choose
    let connection: Connection?
    let tokens: Tokens
    /// Whether a key may be sent over the connection this was asked on; nil from a NAS that takes none.
    var keys: Bool? = nil
}
