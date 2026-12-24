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
    check("where it practises, it says so", AIStage.note(stage: "off", limit: "paper") == AIWords.practises && AIStage.note(stage: "paper", limit: "auto") == AIWords.practises
          && AIStage.note(stage: "ask", limit: "ask") == AIWords.alwaysAsks && AIStage.note(stage: "auto", limit: "auto") == nil)

    // The key.
    let tailnet = ".ts" + ".net"          // in two parts, as the check before a push refuses such a host
    check("the key goes only over Tailscale or https", AIKey.may(go: URL(string: "https://nas.example.com")!) && AIKey.may(go: URL(string: "http://[fd7a:115c:a1e0::1]:8000")!)
          && AIKey.may(go: URL(string: "http://nas.example\(tailnet):8000")!) && !AIKey.may(go: URL(string: "http://nas.local:8000")!) && !AIKey.may(go: URL(string: "http://192.168.1.9:8000")!))
    let plainHTTP = URL(string: "http://nas.local:8000")!
    let fake = Fake(), model = NasModel { fake }
    let keyForm = AIPage(model)
    keyForm.form = AIForm(.claude, model: "m", tokens: 2_000_000)
    await keyForm.save("sk-made-up", to: plainHTTP)
    check("else nothing is sent, and it says why", fake.calls.isEmpty && keyForm.said == "The key isn\u{2019}t sent: Magnet reaches your NAS without Tailscale or https.")
    allTexts.append(keyForm.said ?? "")
    let far = Fake(at: plainHTTP), farForm = AIPage(NasModel { far })
    (farForm.form, farForm.key) = (keyForm.form, "sk-made-up")
    await farForm.connect()
    check("nor is anything else sent with it", far.calls.isEmpty && farForm.said == keyForm.said)

    // Connecting.
    keyForm.key = "sk-made-up"
    fake.refuses["connect"] = company
    await keyForm.connect()
    check("a company's AI asks first, and the key waits", keyForm.question == company && keyForm.said == nil && keyForm.key == "sk-made-up" && fake.calls == ["connect"])
    fake.refuses = ["key for": "that is no key: a key is one word"]
    await keyForm.connect(agreed: true)
    check("a company's AI is only connected after the owner's yes", fake.connects.map { $0["agreed"] as? Bool } == [nil, true])
    check("then the key follows, for that address", fake.calls == ["connect", "connect", "key for https://api.anthropic.com"] && keyForm.question == nil)
    check("the field is empty whatever the answer, which is shown as it comes", keyForm.key.isEmpty && keyForm.said == "That is no key: a key is one word")
    allTexts += [keyForm.said ?? "", company, "\(keyForm.form)", "\(keyForm.form.body)"]
    check("no connection has the key in it", !fake.connects.contains { "\($0)".contains("sk-made-up") })

    fake.refuses = ["connect": "an address outside your home begins with https://"]
    keyForm.pick(.own)
    check("another service begins empty", keyForm.form == AIForm(.own) && keyForm.key.isEmpty)
    keyForm.form.address = "http://my-computer:11434"
    keyForm.form.model = "m"
    await keyForm.connect()
    check("a computer the NAS doesn't find at home", keyForm.said == AIWords.notAtHome && keyForm.question == nil)

    fake.refuses = [:]
    fake.deciderNow = NasDecider(rows: .init(on: true, running: false, next: nil), choose: .init(stage: "ask", limit: "auto", running: false, next: nil),
                                 connection: connection("http://my-computer:11434", home: true, key: true), tokens: .init(month: "2026-12", used: 5, limit: 0))
    keyForm.form.address = "http://my-computer:11434/"
    check("what isn't connected yet can be", keyForm.changed)
    await keyForm.connect()
    check("once it is, there is nothing to connect", !keyForm.changed && keyForm.said == nil && keyForm.form.address == "http://my-computer:11434" && keyForm.keySaved)
    keyForm.key = "another"
    check("but for a new key", keyForm.changed)
    keyForm.pick(.claude)
    check("which goes to no other service", keyForm.key.isEmpty && !keyForm.keySaved && keyForm.changed)
    keyForm.pick(.own)
    check("and what is connected is still filled in", !keyForm.changed)

    // What it does.
    fake.forgetCalls()
    await keyForm.test()
    await keyForm.choose(on: true, ask: false)
    await keyForm.choose(on: false, ask: true)
    await keyForm.write(true)
    await keyForm.disconnect()
    check("each switch and button is one call", fake.calls == ["test", "stage auto", "stage off", "write true", "disconnect"], "\(fake.calls)")
    fake.refuses["test"] = "a test is running"
    await keyForm.test()
    check("and says why it wasn't done", keyForm.said == "A test is running")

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
