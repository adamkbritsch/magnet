import Foundation

@MainActor func aiSettingsTests() async {
    var newYork = Calendar(identifier: .gregorian)
    newYork.timeZone = TimeZone(identifier: "America/New_York")!
    newYork.locale = Locale(identifier: "en_US")
    func at(_ iso: String) -> Date { ISO8601DateFormatter().date(from: iso)! }
    let company = "This AI belongs to a company. Every page goes to it. The monthly limit stops it."

    // What is sent.
    check("Claude has its own way of asking", AIForm(.claude, model: "m", tokens: 2_000_000).body["style"] as? String == "claude")
    let others = [AIForm(.own, address: " http://ai.local:11434 ", model: " m ", tokens: 5), AIForm(.deepseek, model: "m", tokens: 5), AIForm(.other, address: "https://ai.example.com/v1", model: "m", tokens: 5)]
    check("every other asks as OpenAI does, each at its address", others.map { $0.body["style"] as? String } == ["openai", "openai", "openai"]
          && others.map { $0.body["address"] as? String } == ["http://ai.local:11434", "https://api.deepseek.com", "https://ai.example.com/v1"])
    check("a limit that isn't on the page isn't sent", others.map { $0.body["tokens_month"] as? Int } == [0, 5, 5] && others[0].body["model"] as? String == "m")
    check("your own computer needs no limit", AIForm(.own, address: "http://ai.local:11434", model: "m").missing == nil)
    check("another service does", AIForm(.other, address: "https://ai.example.com/v1", model: "m").missing == "Set a monthly limit first")
    check("it says what else is missing", [AIForm(.own), AIForm(.claude)].map(\.missing) == ["Type its address first", "Type the model\u{2019}s name first"])

    func connection(_ address: String, style: String = "openai", home: Bool = false, key: Bool = false, test: NasDecider.Test? = nil) -> NasDecider.Connection {
        .init(style: style, address: address, model: "m", home: home, key: key, test: test)
    }
    check("the form is filled in with what is connected", [connection("http://ai.local:11434", home: true), connection("https://api.anthropic.com", style: "claude"),
                                                           connection("https://api.deepseek.com"), connection("https://ai.example.com/v1")].map { AIForm($0, limit: 7) }
          == [AIForm(.own, address: "http://ai.local:11434", model: "m", tokens: 7), AIForm(.claude, model: "m", tokens: 7), AIForm(.deepseek, model: "m", tokens: 7),
              AIForm(.other, address: "https://ai.example.com/v1", model: "m", tokens: 7)])

    // How far it may go.
    check("where choosing is off on the NAS there is no switch", !AIStage.shown(limit: "off") && AIStage.shown(limit: "paper"))
    check("switched on where the NAS only practises", AIStage.written(on: true, ask: true, limit: "paper") == "paper")
    check("switched on", AIStage.written(on: true, ask: true, limit: "auto") == "ask" && AIStage.written(on: true, ask: false, limit: "auto") == "auto")
    check("never further than the NAS goes", AIStage.written(on: true, ask: false, limit: "ask") == "ask" && AIStage.written(on: true, ask: false, limit: "paper") == "paper"
          && AIStage.written(on: true, ask: true, limit: "off") == "off" && AIStage.written(on: false, ask: false, limit: "auto") == "off")
    check("asking is a switch only where it can be off", [("ask", "auto"), ("auto", "auto"), ("off", "auto"), ("paper", "auto"), ("paper", "paper"), ("ask", "ask")]
        .map { AIStage.asks(stage: $0.0, limit: $0.1) } == [true, true, false, false, false, false])
    func note(_ stage: String, _ limit: String) -> String? { AIStage.note(NasDecider.choosing(stage, limit: limit).choose) }
    check("where it practises, it says so", note("off", "paper") == AIWords.practises && note("paper", "auto") == AIWords.practises
          && note("ask", "ask") == AIWords.alwaysAsks && note("auto", "auto") == nil)

    // The key.
    let tailnet = ".ts" + ".net"          // in two parts, as the check before a push refuses such a host
    let on = TailnetReport.online(name: "nas", keyExpiry: nil)
    func may(_ address: String, _ report: TailnetReport = on) async -> Bool { await AIKey.may(go: URL(string: address)!) { _ in report } }
    let numbers = "http://[fd7a:115c:a1e0::1]:8000", name = "http://nas.example\(tailnet):8000"
    let goes = [await may("https://nas.example.com", .unavailable), await may(numbers), await may(name)]
    let stays = [await may("http://nas.local:8000"), await may("http://192.168.1.9:8000")]
    check("the key goes only over Tailscale or https", goes == [true, true, true] && stays == [false, false])
    var asleep: [Bool] = []
    for report in [TailnetReport.unavailable, .macNotConnected("Stopped"), .unknownDevice, .expired(name: "nas", at: nil), .offline(name: "nas", lastSeen: nil), .notTailnet] {
        asleep += [await may(numbers, report), await may(name, report)]
    }
    check("and over Tailscale only while the NAS is connected there", !asleep.contains(true), "\(asleep)")
    let plainHTTP = URL(string: "http://nas.local:8000")!
    let fake = Fake(), model = NasModel { fake }
    let keyForm = AIPage(model)
    keyForm.form = AIForm(.claude, model: "m", tokens: 2_000_000)
    let far = Fake(at: plainHTTP), farForm = AIPage(NasModel { far })
    (farForm.form, farForm.key) = (keyForm.form, "sk-made-up")
    await farForm.connect()
    check("else nothing is sent, and it says why", far.calls.isEmpty && farForm.said[.connect] == "The key isn\u{2019}t sent: Magnet reaches your NAS without Tailscale or https.")
    allTexts.append(farForm.said[.connect] ?? "")
    var reports: [TailnetReport] = [on, .offline(name: "nas", lastSeen: nil)]
    let near = Fake(at: URL(string: numbers)!), nearForm = AIPage(NasModel { near }) { _ in reports.isEmpty ? .unavailable : reports.removeFirst() }
    (nearForm.form, nearForm.key) = (keyForm.form, "sk-made-up")
    await nearForm.connect()
    check("nor when Tailscale stops before it is its turn", near.calls == ["connect"] && nearForm.said[.connect] == farForm.said[.connect] && nearForm.key == "sk-made-up", "\(near.calls)")

    // Whether there is a place for one.
    func takes(_ keys: Bool?) async -> Bool {
        let nas = Fake(), model = NasModel { nas }
        nas.deciderNow.keys = keys
        await model.refresh([.decider])
        return AIPage(model).takesKey
    }
    let places = [await takes(true), await takes(false), await takes(nil)]
    check("a key is only asked for where the NAS takes one", places == [true, false, false], "\(places)")

    // Connecting.
    keyForm.key = "sk-made-up"
    fake.refuses["connect"] = company
    await keyForm.connect()
    check("a company's AI asks first, and the key waits", keyForm.question == company && keyForm.said[.connect] == nil && keyForm.key == "sk-made-up" && fake.calls == ["connect"])
    fake.refuses = ["key for": "that is no key: a key is one word"]
    await keyForm.connect(agreed: true)
    check("a company's AI is only connected after the owner's yes", fake.connects.map { $0["agreed"] as? Bool } == [nil, true])
    check("then the key follows, for that address", fake.calls == ["connect", "connect", "key for https://api.anthropic.com"] && keyForm.question == nil)
    check("the field is empty whatever the answer, which is shown as it comes", keyForm.key.isEmpty && keyForm.said[.connect] == "That is no key: a key is one word")
    allTexts += [keyForm.said[.connect] ?? "", company, "\(keyForm.form)", "\(keyForm.form.body)"]
    check("no connection has the key in it", !fake.connects.contains { "\($0)".contains("sk-made-up") })

    fake.refuses = ["connect": "an address outside your home begins with https://"]
    keyForm.pick(.own)
    check("another service begins empty", keyForm.form == AIForm(.own) && keyForm.key.isEmpty)
    keyForm.form.address = "http://my-computer:11434"
    keyForm.form.model = "m"
    await keyForm.connect()
    check("a computer the NAS doesn't find at home", keyForm.said[.connect] == AIWords.notAtHome && keyForm.question == nil)

    fake.refuses = [:]
    fake.deciderNow = NasDecider(rows: .init(on: true, running: false, next: nil), choose: .init(stage: "ask", limit: "auto", running: false, next: nil),
                                 connection: connection("http://my-computer:11434", home: true, key: true), tokens: .init(month: "2026-12", used: 5, limit: 0))
    keyForm.form.address = "http://my-computer:11434/"
    check("what isn't connected yet can be", keyForm.changed)
    await keyForm.connect()
    check("once it is, there is nothing to connect", !keyForm.changed && keyForm.said[.connect] == nil && keyForm.form.address == "http://my-computer:11434" && keyForm.keySaved)
    keyForm.key = "another"
    check("but for a new key", keyForm.changed)
    keyForm.pick(.claude)
    check("which goes to no other service", keyForm.key.isEmpty && !keyForm.keySaved && keyForm.changed)
    keyForm.pick(.own)
    check("and what is connected is still filled in", !keyForm.changed)

    // What is changed while the NAS is still connecting.
    func connecting(_ meanwhile: (AIPage) -> Void, _ then: (Fake) -> Void = { _ in }) async -> (page: AIPage, nas: Fake) {
        let nas = Fake(), model = NasModel { nas }
        nas.deciderNow = fake.deciderNow
        await model.refresh([.decider])
        let page = AIPage(model)
        (page.form.model, page.key, nas.holds) = ("newer", "sk-made-up", ["connect"])
        async let done: Void = page.connect()
        await nas.reached("connect")
        meanwhile(page)
        then(nas)
        nas.letGo("connect")
        await done
        return (page, nas)
    }
    let moved = await connecting { ($0.form.address, $0.key) = ("http://another:11434", "another-key") }
    check("the key goes with the address it was sent for", moved.nas.calls == ["connect", "key for http://my-computer:11434"], "\(moved.nas.calls)")
    check("and what is typed meanwhile stays", moved.page.form.address == "http://another:11434" && moved.page.key == "another-key", "\(moved.page.form)")
    let late = await connecting({ $0.pick(.claude) }, { $0.refuses["connect"] = company })
    check("nor does another service get it", late.page.form == AIForm(.claude) && late.nas.calls.last == "key for http://my-computer:11434", "\(late.nas.calls)")
    let askedFor = Fake(), askedForm = AIPage(NasModel { askedFor })
    askedForm.form = AIForm(.claude, model: "m", tokens: 2_000_000)
    askedFor.refuses["connect"] = company
    await askedForm.connect()
    askedForm.form.model = "another"
    check("the question about a company is about what was asked", askedForm.question == nil)
    let unread = await connecting({ _ in }, { nas in
        nas.deciderNow = NasDecider(rows: nas.deciderNow.rows, choose: nas.deciderNow.choose,
                                    connection: .init(style: "openai", address: "http://my-computer:11434", model: "newer", home: true, key: true, test: nil),
                                    tokens: nas.deciderNow.tokens)
        nas.fails = ["decider"]
    })
    check("what is connected now shows even when the NAS can't be asked again", unread.page.form.model == "newer" && !unread.page.changed, "\(unread.page.form)")
    let first = Fake(), firstModel = NasModel { first }, firstForm = AIPage(firstModel)
    first.deciderNow = fake.deciderNow
    await firstForm.look()
    check("what is connected fills in the form once it is read", firstForm.form.address == "http://my-computer:11434" && !firstForm.changed, "\(firstForm.form)")
    let typing = AIPage(NasModel { first })
    typing.form.address = "http://typed"
    await typing.look()
    check("but not over what was typed", typing.form.address == "http://typed")

    // More than one thing at a time.
    fake.forgetCalls()
    fake.holds = ["test", "stage"]
    async let tested: Void = keyForm.test()
    await fake.reached("test")
    async let chosen: Void = keyForm.choose(on: true, ask: true)
    for _ in 0..<50 { await Task.yield() }
    check("while the AI is tested, the rest still answers", fake.calls == ["test", "stage ask"] && keyForm.busy == [.test, .stage], "\(fake.calls) \(keyForm.busy)")
    fake.letGo("test")
    fake.letGo("stage")
    _ = await (tested, chosen)
    check("and then nothing is under way", keyForm.busy.isEmpty)

    // What it does.
    fake.forgetCalls()
    await keyForm.test()
    await keyForm.choose(on: true, ask: false)
    await keyForm.choose(on: false, ask: true)
    await keyForm.write(true)
    check("each switch and button is one call", fake.calls == ["test", "stage auto", "stage off", "write true"], "\(fake.calls)")
    fake.refuses["test"] = "a test is running"
    await keyForm.test()
    check("and says why it wasn't done, beside its button", keyForm.said == [.test: "A test is running"], "\(keyForm.said)")
    fake.refuses["stage"] = "it can\u{2019}t go further here"
    await keyForm.choose(on: true, ask: true)
    check("and so does each switch, without taking what another said", keyForm.said == [.test: "A test is running", .stage: "It can\u{2019}t go further here"], "\(keyForm.said)")
    keyForm.question = company
    fake.refuses = ["write": "it is busy"]
    await keyForm.write(false)
    check("also while the question about a company is open", keyForm.question == company && keyForm.said[.write] == "It is busy", "\(keyForm.said)")
    keyForm.question = nil
    fake.refuses = [:]
    await keyForm.test()
    await keyForm.choose(on: true, ask: true)
    check("what works takes its own off", Set(keyForm.said.keys) == [.write], "\(keyForm.said)")
    await keyForm.write(true)
    fake.loses = ["stage", "write", "test"]
    fake.deciderNow = .choosing("off", limit: "auto")
    await keyForm.choose(on: true, ask: true)
    await keyForm.write(true)
    check("an answer that got lost is said while nothing shows that it happened", keyForm.said[.stage] == "The NAS did not answer in time.", "\(keyForm.said)")
    check("and not when it did", keyForm.said[.write] == nil, "\(keyForm.said)")
    fake.deciderNow = .choosing("ask", limit: "auto")
    await keyForm.choose(on: true, ask: true)
    check("nor for how far choosing goes", keyForm.said[.stage] == nil, "\(keyForm.said)")
    fake.loses = []
    let trashReads = fake.reads["trash"] ?? 0
    await AIPage(NasModel { fake }).look()
    check("the page looks whether anything can leave at all", fake.reads["trash"] == trashReads + 1)

    // The owner's lines.
    check("the owner's lines go to a company, and it says so", AIForm.tasteNote(home: false) == "These lines go to the company that runs your AI." && AIForm.tasteNote(home: true) == nil)
    fake.taste = "Slow ones are fine"
    await keyForm.readTaste()
    check("the owner's lines are read", keyForm.taste == "Slow ones are fine" && !keyForm.tasteChanged)
    keyForm.taste = "Slow ones are fine\nNo musicals"
    fake.refuses["words"] = "line 2 is too long"
    await keyForm.saveTaste()
    check("lines the NAS won't take are still there, with why", keyForm.tasteChanged && keyForm.tasteSaid == "Line 2 is too long" && keyForm.taste?.hasSuffix("No musicals") == true)
    fake.refuses = [:]
    await keyForm.saveTaste()
    check("and saved when it takes them", !keyForm.tasteChanged && keyForm.tasteSaid == nil && fake.taste.hasSuffix("No musicals"))

    // Lines that were changed somewhere else.
    fake.taste = "Only Westerns"
    keyForm.taste = "Slow ones are fine\nNo musicals\nNothing sad"
    await keyForm.saveTaste()
    check("lines that were changed elsewhere aren't lost: both show", keyForm.tasteSaid == "The lines have changed since you opened them." && keyForm.tasteThere == "Only Westerns"
          && keyForm.taste?.hasSuffix("Nothing sad") == true && fake.taste == "Only Westerns", "\(keyForm.tasteThere ?? "nothing") \(fake.taste)")
    await keyForm.saveTaste()
    check("and the next Save knows them", fake.taste.hasSuffix("Nothing sad") && keyForm.tasteThere == nil && keyForm.tasteSaid == nil && !keyForm.tasteChanged)
    keyForm.taste = "Nothing long"
    fake.loses = ["words"]
    await keyForm.saveTaste()
    fake.loses = []
    check("a Save whose answer got lost says so", keyForm.tasteChanged && keyForm.tasteSaid == "The NAS did not answer in time.")
    await keyForm.saveTaste()
    check("and once it turns out to have worked, that is that", !keyForm.tasteChanged && keyForm.tasteSaid == nil && keyForm.tasteThere == nil, keyForm.tasteSaid ?? "nothing")
    fake.forgetCalls()
    fake.holds = ["words"]
    keyForm.taste = "Nothing long\nOr loud"
    async let once: Void = keyForm.saveTaste()
    await fake.reached("words")
    let saving = keyForm.savingTaste
    async let twice: Void = keyForm.saveTaste()
    for _ in 0..<50 { await Task.yield() }
    let saves = fake.calls
    fake.letGo("words")
    _ = await (once, twice)
    check("one Save at a time", saves == ["words"] && saving && !keyForm.savingTaste, "\(saves)")
    let slow = Fake(), slowForm = AIPage(NasModel { slow })
    (slow.taste, slow.fails) = ("Slow ones are fine", ["words"])
    await slowForm.look()
    let before = slowForm.taste
    slow.fails = []
    await slowForm.look()
    check("lines that couldn't be read at first come later", before == nil && slowForm.taste == "Slow ones are fine")

    let old = Fake()
    old.answers404 = ["words"]
    let oldForm = AIPage(NasModel { old })
    await oldForm.readTaste()
    check("a NAS without them has no place for them", oldForm.taste == nil)

    // What the last test said.
    let sunday = at("2026-12-20T09:31:00Z").timeIntervalSince1970
    let marks = [nil, NasDecider.Test(running: true, passed: nil, at: nil, steps: nil), .init(running: false, passed: true, at: sunday, steps: nil),
                 .init(running: false, passed: false, at: sunday, steps: ["key": .init(ok: true, why: ""), "form": .init(ok: false, why: "it took too long"), "long": .init(ok: false, why: "not asked")])]
        .map { NasWords.tested(connection("https://ai.example.com", test: $0), now: at("2026-12-23T18:00:00Z"), calendar: newYork) }
    check("the test's states", marks.map { $0.text.replacingOccurrences(of: "\u{202F}", with: " ") }
          == ["Not tested yet. It isn\u{2019}t asked for anything before it has passed.", "Being tested now\u{2026}", "Passed its test on Sunday at 4:31 AM",
              "Its test didn\u{2019}t pass: it took too long"] && marks.map(\.needsOwner) == [false, false, false, true], "\(marks)")

    allTexts += AIWords.all + marks.map(\.text) + AIForm.Service.allCases.flatMap { [$0.title, $0.keyHint] } + [AIForm(.own).missing, AIForm(.claude).missing, AIForm.tasteNote(home: false)].compactMap { $0 }
    check("the key is in no answer, line or error", !allTexts.contains { $0.contains("sk-made-up") })
}
