import Foundation

/// Which AI the owner means, as it is typed in Settings. The key isn't in it: whatever has the form can be shown.
struct AIForm: Equatable {
    enum Service: String, CaseIterable, Identifiable {
        case own, claude, deepseek, other
        var id: String { rawValue }

        var title: String {
            switch self {
            case .own: return "Your own computer"
            case .claude: return "Claude"
            case .deepseek: return "DeepSeek"
            case .other: return "Another service"
            }
        }

        /// Where it answers, when that is always the same.
        var address: String? {
            switch self {
            case .claude: return "https://api.anthropic.com"
            case .deepseek: return "https://api.deepseek.com"
            case .own, .other: return nil
            }
        }

        var keyHint: String {
            (self == .own ? "Only if your computer asks for one. " : "") + "It goes to your NAS and stays there. Magnet doesn\u{2019}t keep it."
        }
    }

    var service: Service
    var address: String
    var model: String
    /// The monthly limit; 0 is none.
    var tokens: Int

    init(_ service: Service, address: String = "", model: String = "", tokens: Int = 0) {
        (self.service, self.address, self.model, self.tokens) = (service, address, model, tokens)
    }

    /// What is connected now.
    init(_ c: NasDecider.Connection, limit: Int) {
        let service = Service.allCases.first { $0.address == c.address } ?? (c.home ? .own : .other)
        self.init(service, address: service.address == nil ? c.address : "", model: c.model, tokens: limit)
    }

    var sentAddress: String { service.address ?? address.trimmingCharacters(in: .whitespaces) }

    var body: [String: Any] {
        ["style": service == .claude ? "claude" : "openai", "address": sentAddress, "model": model.trimmingCharacters(in: .whitespaces),
         "tokens_month": service == .own ? 0 : tokens]
    }

    /// What has to be typed before it can be connected.
    var missing: String? {
        if sentAddress.isEmpty { return "Type its address first" }
        if model.trimmingCharacters(in: .whitespaces).isEmpty { return "Type the model\u{2019}s name first" }
        return service != .own && tokens == 0 ? "Set a monthly limit first" : nil
    }

    static func tasteNote(home: Bool) -> String? { home ? nil : "These lines go to the company that runs your AI." }
}

/// How far choosing what may leave goes. The NAS has a limit of its own, and nothing here asks for more.
enum AIStage {
    static func shown(limit: String) -> Bool { limit != "off" }

    static func written(on: Bool, ask: Bool, limit: String) -> String {
        guard on, shown(limit: limit) else { return "off" }
        return limit == "auto" && ask ? "ask" : limit
    }

    /// Whether "Ask me before offloading" is a choice.
    static func asks(stage: String, limit: String) -> Bool { limit == "auto" && ["ask", "auto"].contains(stage) }

    static func note(stage: String, limit: String) -> String? {
        if limit == "paper" || stage == "paper" { return AIWords.practises }
        return limit == "ask" ? AIWords.alwaysAsks : nil
    }
}

enum AIKey {
    /// The service itself is plain HTTP, so the way to it has to be a closed one.
    static func may(go base: URL) -> Bool { base.scheme?.lowercased() == "https" || base.host.map(Tailnet.isTailnetHost) == true }
}

/// What the AI's page sends, and what came of it.
@MainActor
final class AIPage: ObservableObject {
    @Published var form: AIForm
    /// Only until it is sent.
    @Published var key = ""
    /// Why something wasn't done.
    @Published private(set) var said: String?
    /// The NAS's own sentence about a company's AI, which wants a yes.
    @Published var question: String?
    @Published private(set) var busy = false

    /// The owner's lines as they are typed. nil: not read, or this NAS has none.
    @Published var taste: String?
    @Published private(set) var tasteSaid: String?
    @Published private var savedTaste: String?

    private let model: NasModel
    private var connection: NasDecider.Connection? { model.decider?.connection }

    init(_ model: NasModel) {
        self.model = model
        form = model.decider.flatMap { d in d.connection.map { AIForm($0, limit: d.tokens.limit) } } ?? AIForm(.own)
    }

    // MARK: The connection

    private var connected: AIForm? { connection.map { AIForm($0, limit: model.decider?.tokens.limit ?? 0) } }

    var changed: Bool { !key.isEmpty || form != connected }

    /// The NAS has a key for the address in the form.
    var keySaved: Bool { connection.map { $0.key && $0.address == form.sentAddress } == true }

    /// Another service: with what is connected there, or empty. A key that was typed for one never goes to another.
    func pick(_ service: AIForm.Service) {
        form = connected.flatMap { $0.service == service ? $0 : nil } ?? AIForm(service)
        (key, question, said) = ("", nil, nil)
    }

    func connect(agreed: Bool = false) async {
        guard !busy, let base = model.service()?.base else { return }
        guard key.isEmpty || AIKey.may(go: base) else { return said = AIWords.openWay }
        var body = form.body
        if agreed { body["agreed"] = true }
        question = nil
        let refused = await send { _ = try await $0.connect(body) }
        if let refused {
            if form.service == .own, refused.message.contains("outside your home") {
                said = AIWords.notAtHome
            } else if refused.status == 409, !agreed {
                (question, said) = (refused.message, nil)
            }
            return
        }
        if !key.isEmpty { await save(key, to: base) }
        if let connected { form = connected }
    }

    func save(_ typed: String, to base: URL) async {
        guard AIKey.may(go: base) else { return said = AIWords.openWay }
        let address = form.sentAddress
        key = ""
        await send { _ = try await $0.setKey(typed, for: address) }
    }

    func disconnect() async { await send { _ = try await $0.disconnect() } }

    func test() async { await send { _ = try await $0.testAI() } }

    // MARK: What it does

    func choose(on: Bool, ask: Bool) async {
        let stage = AIStage.written(on: on, ask: ask, limit: model.decider?.choose.limit ?? "off")
        await send { try await $0.setStage(stage) }
    }

    func write(_ on: Bool) async { await send([.message]) { try await $0.setWrite(on) } }

    /// One change, and then how the AI stands. What it answers is said here, on the page, and not on the ones about the NAS.
    @discardableResult
    private func send(_ parts: Set<NasPart> = [.decider], _ call: (NasService) async throws -> Void) async -> AutoClientError? {
        guard let service = model.service(), !busy else { return nil }
        (busy, said) = (true, nil)
        defer { busy = false }
        var refused: AutoClientError?
        do { try await call(service) } catch {
            refused = error as? AutoClientError ?? AutoClientError(message: error.localizedDescription)
            said = refused.map { AIWords.sentence($0.message) }
        }
        await model.refresh(parts)
        return refused
    }

    // MARK: The owner's lines

    var tasteChanged: Bool { taste != savedTaste }

    func readTaste() async {
        guard taste == nil, let lines = try? await model.service()?.words() else { return }
        (taste, savedTaste) = (lines, lines)
    }

    func saveTaste() async {
        guard let typed = taste, let service = model.service() else { return }
        do {
            let lines = try await service.setWords(typed)
            // More may have been typed meanwhile.
            if taste == typed { taste = lines }
            (savedTaste, tasteSaid) = (lines, nil)
        } catch { tasteSaid = AIWords.sentence(error.localizedDescription) }
    }
}

enum AIWords {
    static let openWay = "The key isn\u{2019}t sent: Magnet reaches your NAS without Tailscale or https."
    static let notAtHome = "Your NAS doesn\u{2019}t find that address at your home. Type the computer\u{2019}s number instead of its name, such as http://192.168.1.20:11434."
    static let addressHint = "Where it answers, such as http://192.168.1.20:11434."
    static let otherHint = "Where it answers, such as https://ai.example.com/v1. It has to understand OpenAI\u{2019}s way of asking."
    static let modelHint = "Its name, as the service writes it."
    static let limitHint = "In tokens, for what it reads and what it writes. Once they are used up, it isn\u{2019}t asked again that month."
    static let agree = "Agree and Connect"
    static let choose = "Choose what may leave"
    static let practises = "It only practises for now: it lists what it would pick, and nothing leaves."
    static let alwaysAsks = "Nothing leaves before you say yes."
    static let ask = "Ask me before offloading"
    static let askHint = "Titles in Staying always need your yes, even with this off."
    static let rows = "Order the Recommended rows in Plex"
    static let write = "Write to me"
    static let writeHint = "At most once a week, in its own words. A message can\u{2019}t change anything by itself."
    static let staying = "Staying is read-only for it. It knows what\u{2019}s in there and can\u{2019}t change a thing."
    static let taste = "About your taste"
    static let tasteHint = "What it should know about what you like, one thing on each line."
    static let imdb = "Information courtesy of IMDb (https://www.imdb.com). Used with permission."
    static let all = [openWay, notAtHome, addressHint, otherHint, modelHint, limitHint, agree, choose, practises, alwaysAsks, ask, askHint, rows, write, writeHint, staying,
                      taste, tasteHint, imdb]

    /// The NAS's words, which begin small.
    static func sentence(_ text: String) -> String { text.prefix(1).uppercased() + text.dropFirst() }
}

extension NasWords {
    static func tested(_ c: NasDecider.Connection, now: Date = Date(), calendar: Calendar = .current) -> Mark {
        if c.test?.running == true { return Mark(text: "Being tested now\u{2026}") }
        guard let test = c.test, let passed = test.passed else { return Mark(text: "Not tested yet. It isn\u{2019}t asked for anything before it has passed.") }
        guard passed else {
            let why = ["key", "form", "long"].lazy.compactMap { test.steps?[$0] }.first { !$0.ok }?.why ?? ""
            return Mark(text: "Its test didn\u{2019}t pass" + (why.isEmpty ? "" : ": \(why)"), needsOwner: true)
        }
        guard let at = test.at.map({ Date(timeIntervalSince1970: $0) }) else { return Mark(text: "Passed its test") }
        let day = ActivityDays.day(at, now: now, calendar: calendar)
        return Mark(text: "Passed its test \(day == "Today" ? "today" : "on \(day)") at \(ActivityDays.time(at, calendar))")
    }
}
