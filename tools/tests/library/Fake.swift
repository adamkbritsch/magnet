import Foundation

/// A NAS that answers what a test, or a picture, sets here. Every title is made up.
@MainActor
final class Fake: NasService {
    nonisolated let base: URL
    init(at base: URL = URL(string: "https://nas.example.com")!) { self.base = base }

    var titles: [NasTitle] = []
    var pages: [String: NasPage] = [:]
    var volumes: [NasVolume] = []
    var reading = false
    var weekNow = NasWeek(stage: "off", leaving: [], asked: [])
    var trashNow = NasTrash(days: 30, off: "", items: [])
    var goneNow: [NasGone] = []
    var arrivalsNow: [ArrItem] = []
    var linksNow = NasLinks(links: [], units: [])
    var broughtBack: [(path: String, by: String)] = []
    var deciderNow = NasDecider.off
    var writingNow = NasWriting(write: true, running: false, next: nil, message: nil)
    var taste = ""
    var pictures: [String: Data] = [:]

    /// What the next questions about the Trash get; when it is empty, a question and then a yes to it.
    var trashAnswers: [NasQuestion] = []
    /// What a move still waits for.
    var waits = ""

    /// Every change that was asked for, in order: "keep Example Movie false".
    private(set) var calls: [String] = []
    /// The exact files a yes was for, by its call.
    private(set) var files: [String: [NasFile]] = [:]
    /// The connections that were sent.
    private(set) var connects: [[String: Any]] = []
    /// The title the last keep was about, in the folder it named.
    private(set) var kept: NasTitle?
    /// The pictures that were asked for, in order.
    private(set) var picked: [String] = []
    /// How often each answer was read.
    private(set) var reads: [String: Int] = [:]
    func forgetCalls() { calls = [] }

    /// Reads the NAS doesn't have: "titles", "room", "week", "trash", "departed", "links", "decider", "message", "words".
    var answers404: Set<String> = []
    /// Reads that get no answer.
    var fails: Set<String> = []
    /// Changes it says no to, by the beginning of the call ("keep", "yes 2"), and why.
    var refuses: [String: String] = [:]
    /// Changes that happen, but whose answer gets lost.
    var loses: Set<String> = []
    /// Reads and changes that wait until `letGo`, by what they are.
    private var held: [String: [CheckedContinuation<Void, Never>]] = [:]
    var holds: Set<String> = []

    func letGo(_ what: String) {
        holds.remove(what)
        held.removeValue(forKey: what)?.forEach { $0.resume() }
    }

    /// Waits until something is held there.
    func reached(_ what: String) async { while held[what]?.isEmpty != false { await Task.yield() } }

    private func wait(_ what: String) async { if holds.contains(what) { await withCheckedContinuation { held[what, default: []].append($0) } } }

    private func lose(_ call: String) throws {
        if loses.contains(where: { call == $0 || call.hasPrefix($0 + " ") }) { throw AutoClientError(message: "The NAS did not answer in time.") }
    }

    private func read(_ what: String) throws {
        reads[what, default: 0] += 1
        if answers404.contains(what) { throw AutoClientError(message: "no such endpoint", status: 404) }
        if fails.contains(what) { throw AutoClientError(message: "The NAS did not answer in time.") }
    }

    private func change(_ call: String) throws {
        calls.append(call)
        if let why = refuses.first(where: { call == $0.key || call.hasPrefix($0.key + " ") })?.value {
            throw AutoClientError(message: why, status: 409)
        }
    }

    func titles(since tag: String?) async throws -> (list: NasTitles, tag: String?)? {
        try read("titles")
        let now = NasTitles(titles: titles, reading: reading)
        await wait("titles")
        return (now, nil)
    }

    func page(_ id: String) async throws -> NasPage {
        try read("page")
        guard let page = pages[id] else { throw AutoClientError(message: "no such title", status: 404) }
        return page
    }

    func room() async throws -> NasRoom { try read("room"); return NasRoom(volumes: volumes, reading: reading) }
    func week() async throws -> NasWeek { try read("week"); return weekNow }

    func weekDo(_ body: [String: Any]) async throws {
        let what = body["do"] as? String ?? "?"
        let call = [what, (body["id"] as? Int).map(String.init) ?? body["folder"] as? String ?? ""].joined(separator: " ")
        if let list = body["files"] as? [[String: Any]] {
            files[call] = list.map { NasFile(path: $0["path"] as? String ?? "", size: ($0["size"] as? NSNumber)?.int64Value ?? -1) }
        }
        try change(call)
        await wait(call)
        try lose(call)
    }

    func keep(_ t: NasTitle, _ keep: Bool) async throws -> String {
        kept = t
        try change("keep \(t.title) \(keep)")
        await wait("keep \(t.title)")
        try lose("keep \(t.title)")
        return waits
    }


    func setGoal(_ path: String, _ percent: Int) async throws {
        try change("goal \(path) \(percent)")
        try lose("goal \(path)")
    }

    func trash() async throws -> NasTrash { try read("trash"); return trashNow.lists == nil ? NasTrash(days: trashNow.days, off: trashNow.off, items: trashNow.items, lists: lists) : trashNow }
    /// Whether its question about a deletion names the files.
    var lists = true

    func trashDo(_ what: String, _ folder: String, confirm: String?) async throws -> NasQuestion {
        let name = (folder as NSString).lastPathComponent
        let call = ["trash", what, name, confirm].compactMap { $0 }.joined(separator: " ")
        try change(call)
        await wait("trash \(name)")
        try lose(call)
        if !trashAnswers.isEmpty { return trashAnswers.removeFirst() }
        if confirm == nil, what == "now" { return .delete(confirm: "one", bytes: 43_000_000_000, title: name) }
        return confirm == nil && what != "back" ? .ask(confirm: "one", bytes: 43_000_000_000, title: name)
            : NasQuestion(state: what == "in" ? "moving" : what == "now" ? "deleting" : "going back", title: name, bytes: nil,
                          warnings: nil, confirm: nil)
    }

    func departed() async throws -> [NasGone] { try read("departed"); return goneNow }
    func arrivals() async throws -> [ArrItem] { try read("arrivals"); return arrivalsNow }
    func links(_ target: String) async throws -> NasLinks { try read("links"); return linksNow }
    func bringBack(_ path: String, _ by: String) async throws -> ArrRow {
        try change("bring back \(path) \(by)"); broughtBack.append((path, by))
        return ArrRow(at: 1_766_531_100, by: by, state: "arriving")
    }
    func decider() async throws -> NasDecider { try read("decider"); return deciderNow }
    func setStage(_ stage: String) async throws {
        try change("stage \(stage)")
        await wait("stage")
        try lose("stage")
    }

    func message() async throws -> NasWriting { try read("message"); return writingNow }

    func messageDo(_ body: [String: Any]) async throws {
        try change((["message", body["do"] as? String ?? "?"] + [(body["id"] as? Int).map(String.init), body["answer"] as? String].compactMap { $0 })
            .joined(separator: " "))
        try lose("message \(body["do"] as? String ?? "?")")
    }

    func setWrite(_ on: Bool) async throws {
        try change("write \(on)")
        try lose("write")
    }

    func describeAgain(_ folders: [String]) async throws {
        try change("describe " + folders.map { ($0 as NSString).lastPathComponent }.joined(separator: ", "))
    }

    func picture(_ key: String, width: Int) async throws -> Data {
        try read("picture")
        picked.append(key)
        await wait("picture")
        await wait("picture \(key)")
        guard let data = pictures[key] else { throw AutoClientError(message: "no such picture", status: 404) }
        return data
    }

    func connect(_ body: [String: Any]) async throws -> NasDecider {
        connects.append(body)
        try change("connect")
        await wait("connect")
        return deciderNow
    }

    func testAI() async throws {
        try change("test")
        await wait("test")
        try lose("test")
    }

    func setKey(_ key: String, for address: String) async throws -> NasDecider { try change("key for \(address)"); return deciderNow }
    func words() async throws -> String { try read("words"); return taste }

    func setWords(_ text: String, was: String) async throws -> String {
        try change("words")
        await wait("words")
        guard was == taste else { throw AutoClientError(message: "The lines have changed since you opened them.", status: 409) }
        taste = text
        try lose("words")
        return taste
    }

    func runRows() async throws {
        try change("run rows")
        try lose("run rows")
    }

    func runChoose() async throws { try change("run choose") }
}

extension NasQuestion {
    static func ask(confirm: String, bytes: Int64, title: String = "Example Movie (2020)", warnings: [String] = []) -> NasQuestion {
        NasQuestion(state: "ask", title: title, bytes: bytes, warnings: warnings, confirm: confirm)
    }

    /// The question about a deletion, which names every file.
    static func delete(confirm: String, bytes: Int64, title: String = "Example Movie (2020)", files: [String] = ["Example Movie.mkv"]) -> NasQuestion {
        let folder = "/queue/Disk2/magnet-trash/\(title) #1"
        return NasQuestion(state: "ask", title: title, bytes: bytes, warnings: [], confirm: confirm,
                           folders: [.init(folder: folder, bytes: bytes, list: files.map { NasFile(path: "\(folder)/\($0)", size: bytes / Int64(files.count)) })])
    }
}

extension NasDecider {
    static let off = NasDecider(rows: .init(on: false, running: false, next: nil), choose: .init(stage: "off", limit: "off", running: false, next: nil),
                                connection: nil, tokens: .init(month: "2026-12", used: 0, limit: 0))
}

/// Made-up titles and volumes for the tests and the pictures.
enum Made {
    static let volume = "/queue/Disk3"

    static func title(_ name: String, year: Int? = 2020, film: Bool = true, stays: Bool = true, volume: String = volume, size: Int64? = 43_000_000_000,
                      made: Bool = false, keep: NasKeep? = nil, poster: String? = nil, since: Double? = nil, last: Double? = nil,
                      folders: [String]? = nil) -> NasTitle {
        let shelf = film ? (stays ? "Movies" : "movies-automated") : (stays ? "TV" : "tv-automated")
        let folder = "\(volume)/\(shelf)/\(name)" + (year.map { " (\($0))" } ?? "")
        return NasTitle(id: folders?.first ?? folder, folders: folders ?? [folder], kind: film ? "movie" : "show", title: name, year: year, edition: "",
                        home: stays ? "staying" : "visiting", volume: volume, size: size, made: made, keep: keep, poster: poster, since: since, last: last)
    }

    static func disk(_ name: String = "Disk3", size: Int64, free: Int64, goal: Int = 90, episodes: Int64? = 0, movies: Int64 = 0, shows: Int64 = 0,
                     visiting: Int64 = 0, other: Int64 = 0) -> NasVolume {
        NasVolume(path: "/queue/\(name)", size: size, free: free, goal: goal, episodes: episodes, movies: movies, shows: shows, visiting: visiting, other: other)
    }

    static func line(_ id: Int, of t: NasTitle, state: String = "listed", side: String = "leave", by: String = "ai", why: String = "You finished it in March",
                     said: String = "", due: Double = 0, files: [NasFile]? = nil) -> NasLine {
        let files = files ?? [NasFile(path: t.id + "/\(t.title).mkv", size: t.size ?? 0)]
        return NasLine(id: id, side: side, guid: "plex://\(id)", folder: t.id, title: t.title, by: by, why: why, state: state, said: said, due: due,
                       files: files, bytes: files.reduce(0) { $0 + $1.size })
    }
}
