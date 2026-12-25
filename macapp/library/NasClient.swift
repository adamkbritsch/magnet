import Foundation

/// Everything the pages about the NAS ask of its service. The app's is `AutoClient`; the tests have their own.
protocol NasService: Sendable {
    var base: URL { get }

    /// `tag`: the one that came with the list already here; nil when that list still holds.
    func titles(since tag: String?) async throws -> (list: NasTitles, tag: String?)?
    func page(_ id: String) async throws -> NasPage
    func room() async throws -> NasRoom
    func week() async throws -> NasWeek
    func weekDo(_ body: [String: Any]) async throws
    /// What the title still waits for, or "".
    func keep(_ t: NasTitle, _ keep: Bool) async throws -> String
    func setGoal(_ path: String, _ percent: Int) async throws
    func trash() async throws -> NasTrash
    /// `what`: in, back or now. Without `confirm`, "in" and "now" only answer with their question.
    func trashDo(_ what: String, _ folder: String, confirm: String?) async throws -> NasQuestion
    func departed() async throws -> [NasGone]
    /// The titles that left that still have enough left of their links to return.
    func arrivals() async throws -> [ArrItem]
    /// A title's links, and which of its parts can come back by which of them. `target`: the title's folder.
    func links(_ target: String) async throws -> NasLinks
    /// Puts one back. The NAS does this once, however it is asked, and repeats the mark it left the first time.
    func bringBack(_ path: String, _ by: String) async throws -> ArrRow
    func decider() async throws -> NasDecider
    func setStage(_ stage: String) async throws
    func message() async throws -> NasWriting
    func messageDo(_ body: [String: Any]) async throws
    func setWrite(_ on: Bool) async throws
    func describeAgain(_ folders: [String]) async throws
    func picture(_ key: String, width: Int) async throws -> Data

    func connect(_ body: [String: Any]) async throws -> NasDecider
    /// The NAS only says that the test began.
    func testAI() async throws
    /// The caller makes sure that `base` is reached over Tailscale or https.
    func setKey(_ key: String, for address: String) async throws -> NasDecider
    func words() async throws -> String
    /// `was`: the lines the change was made of, exactly as `words()` gave them. When they aren't there any more, nothing changes.
    func setWords(_ text: String, was: String) async throws -> String
    func runRows() async throws
    func runChoose() async throws
}

extension AutoClient: NasService {
    func titles(since tag: String?) async throws -> (list: NasTitles, tag: String?)? {
        let (data, response) = try await answer("GET", "v1/titles", headers: tag.map { ["If-None-Match": $0] } ?? [:])
        if response.statusCode == 304 { return nil }
        return (try decode(NasTitles.self, data), response.value(forHTTPHeaderField: "ETag"))
    }

    func page(_ id: String) async throws -> NasPage {
        try decode(NasPage.self, await request("GET", "v1/title", query: [.init(name: "id", value: id)]))
    }

    func room() async throws -> NasRoom { try decode(NasRoom.self, await request("GET", "v1/room")) }

    func week() async throws -> NasWeek { try decode(NasWeek.self, await request("GET", "v1/decider/week")) }

    func weekDo(_ body: [String: Any]) async throws {
        _ = try await request("POST", "v1/decider/week", body: body, timeout: 90)
    }

    func keep(_ t: NasTitle, _ keep: Bool) async throws -> String {
        struct Kept: Decodable { let waits: String? }
        return try decode(Kept.self, await request("POST", "v1/decider/keep", body: ["folder": t.id, "title": t.title, "keep": keep],
                                                   timeout: 90)).waits ?? ""
    }

    func setGoal(_ path: String, _ percent: Int) async throws {
        _ = try await request("PUT", "v1/decider/goals", body: ["path": path, "goal": percent])
    }

    func trash() async throws -> NasTrash { try decode(NasTrash.self, await request("GET", "v1/trash")) }

    func trashDo(_ what: String, _ folder: String, confirm: String?) async throws -> NasQuestion {
        var body: [String: Any] = ["do": what, "folder": folder]
        if let confirm { body["confirm"] = confirm }
        return try decode(NasQuestion.self, await request("POST", "v1/trash", body: body, timeout: 90))
    }

    func departed() async throws -> [NasGone] {
        struct Gone: Decodable { let titles: [NasGone] }
        return try decode(Gone.self, await request("GET", "v1/departed")).titles
    }

    func arrivals() async throws -> [ArrItem] {
        struct Held: Decodable { let items: [ArrItem] }
        return try decode(Held.self, await request("GET", "v1/nfo/offloaded/last-legs")).items
    }

    func links(_ target: String) async throws -> NasLinks {
        try decode(NasLinks.self, await request("GET", "v1/nfo/links", query: [.init(name: "target", value: target)]))
    }

    func bringBack(_ path: String, _ by: String) async throws -> ArrRow {
        struct Made: Decodable { let row: ArrRow }
        return try decode(Made.self, await request("POST", "v1/nfo/bring-back", body: ["path": path, "by": by], timeout: 90)).row
    }

    func decider() async throws -> NasDecider { try decode(NasDecider.self, await request("GET", "v1/decider")) }

    func setStage(_ stage: String) async throws { _ = try await request("PUT", "v1/decider/stage", body: ["stage": stage]) }

    func message() async throws -> NasWriting { try decode(NasWriting.self, await request("GET", "v1/decider/message")) }

    func messageDo(_ body: [String: Any]) async throws { _ = try await request("POST", "v1/decider/message", body: body) }

    func setWrite(_ on: Bool) async throws { _ = try await request("PUT", "v1/decider/message", body: ["write": on]) }

    func describeAgain(_ folders: [String]) async throws {
        _ = try await request("POST", "v1/nfo/process", body: ["reason": "manual", "paths": folders])
    }

    func picture(_ key: String, width: Int) async throws -> Data {
        try await request("GET", "v1/poster/\(key)", query: [.init(name: "w", value: String(width))])
    }

    func connect(_ body: [String: Any]) async throws -> NasDecider {
        try decode(NasDecider.self, await request("PUT", "v1/decider/connection", body: body))
    }

    func testAI() async throws { _ = try await request("POST", "v1/decider/test") }

    func setKey(_ key: String, for address: String) async throws -> NasDecider {
        try decode(NasDecider.self, await answer("PUT", "v1/decider/key", body: ["address": address, "key": key], redirects: false).0)
    }

    private struct Taste: Decodable { let text: String }

    func words() async throws -> String { try decode(Taste.self, await request("GET", "v1/decider/words")).text }

    func setWords(_ text: String, was: String) async throws -> String {
        try decode(Taste.self, await request("PUT", "v1/decider/words", body: ["text": text, "was": was])).text
    }

    func runRows() async throws { _ = try await request("POST", "v1/decider/rows") }

    func runChoose() async throws { _ = try await request("POST", "v1/decider/choose") }
}
