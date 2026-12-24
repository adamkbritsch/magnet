import SwiftUI

@MainActor func drawAISettings() async {
    let now = Date().timeIntervalSince1970
    func decider(_ c: NasDecider.Connection, stage: String, limit: String, used: Int, of month: Int) -> NasDecider {
        NasDecider(rows: .init(on: true, running: false, next: nil), choose: .init(stage: stage, limit: limit, running: false, next: nil), connection: c,
                   tokens: .init(month: "2026-12", used: used, limit: month), keys: true)
    }
    let own = await stocked { fake in
        fake.taste = "Slow ones are fine\nNo musicals"
        fake.deciderNow = decider(.init(style: "openai", address: "http://my-computer:11434", model: "example-model", home: true, key: true,
                                        test: .init(running: false, passed: true, at: now - 90_000, steps: nil)), stage: "ask", limit: "auto", used: 412_000, of: 0)
    }
    await draw("settings-ai-own", width: 840, height: 860) { AISettingsView(model: own.model) }

    let company = await stocked { fake in
        fake.taste = "Slow ones are fine"
        fake.deciderNow = decider(.init(style: "claude", address: "https://api.anthropic.com", model: "example-model", home: false, key: false,
                                        test: .init(running: false, passed: false, at: now, steps: ["key": .init(ok: false, why: "the key isn\u{2019}t right")])),
                                  stage: "paper", limit: "paper", used: 412_000, of: 2_000_000)
    }
    await draw("settings-ai-company", width: 840, height: 900) { AISettingsView(model: company.model) }

    // As it is before anything is connected, and with the question a company's AI brings.
    let new = await stocked { fake in
        fake.deciderNow = .off
        fake.deciderNow.keys = true
    }
    await draw("settings-ai-new", width: 840, height: 580) { AISettingsView(model: new.model) }
    let asked = AIPage(new.model)
    asked.form = AIForm(.claude, model: "example-model", tokens: 2_000_000)
    new.fake.refuses["connect"] = "This AI belongs to a company. Every page goes to it: what you watched, the titles on the lists, and your own lines about your taste. A free service "
        + "may keep them or train on them. Unless it is free, every run costs you money. The monthly limit stops it."
    await asked.connect()
    await draw("settings-ai-question", width: 840, height: 580) { AISettingsView(model: new.model, page: asked) }

    // What was refused, each beside its button, also while that question is open.
    let refused = AIPage(own.model)
    own.fake.refuses = ["test": "a test is running", "stage": "it can\u{2019}t go further than ask here", "write": "it is writing now", "connect": new.fake.refuses["connect"]!]
    refused.form = AIForm(.claude, model: "example-model", tokens: 2_000_000)
    await refused.connect()
    await refused.choose(on: true, ask: false)
    await refused.write(false)
    await draw("settings-ai-refused", width: 840, height: 900) { AISettingsView(model: own.model, page: refused) }
    let tested = AIPage(own.model)
    await tested.test()
    await draw("settings-ai-untested", width: 840, height: 860) { AISettingsView(model: own.model, page: tested) }

    // Over a connection no key may take, with the taste changed somewhere else, and while a switch and a test are under way.
    let open = await stocked { fake in
        fake.taste = "Slow ones are fine\nNo musicals"
        fake.deciderNow = decider(.init(style: "openai", address: "http://my-computer:11434", model: "example-model", home: true, key: true,
                                        test: .init(running: false, passed: true, at: now - 90_000, steps: nil)), stage: "ask", limit: "auto", used: 412_000, of: 0)
        fake.deciderNow.keys = false
    }
    let busy = AIPage(open.model)
    await busy.look()
    open.fake.taste = "Only Westerns\nNothing after 1970"
    busy.taste = "Slow ones are fine\nNo musicals\nNothing sad"
    await busy.saveTaste()
    open.fake.holds = ["test", "stage"]
    async let test: Void = busy.test()
    async let chosen: Void = busy.choose(on: true, ask: false)
    await open.fake.reached("test")
    await open.fake.reached("stage")
    await draw("settings-ai-busy", width: 840, height: 960) { AISettingsView(model: open.model, page: busy) }
    open.fake.letGo("test")
    open.fake.letGo("stage")
    _ = await (test, chosen)
}
