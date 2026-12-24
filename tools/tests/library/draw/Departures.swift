import SwiftUI

@MainActor func drawDepartures() async {
    /// The page, and over it the dialog that is open.
    func page(_ name: String, width: CGFloat = 880, height: CGFloat = 900, _ model: NasModel) async {
        await draw(name, width: width, height: height) { ZStack { DeparturesView(model: model); NasDialogHost(model: model) } }
    }
    func visiting(_ fake: Fake) -> [NasTitle] { fake.titles.filter { !$0.stays && !$0.moved } }
    /// Three more that the owner moved, one of them still on its way.
    func moveSome(_ fake: Fake) {
        let ids = fake.titles.filter { t in t.film && t.stays && !t.made && !fake.weekNow.asked.contains { $0.folder == t.id } }.prefix(3).map(\.id)
        fake.titles = fake.titles.map { t in
            guard ids.contains(t.id) else { return t }
            return Made.title(t.title, year: t.year, film: t.film, stays: t.id == ids[0], volume: t.volume, size: t.size, keep: NasKeep(why: "moved", until: "2027-01-22"), poster: t.poster)
        }
    }

    let ask = await stocked(moveSome)
    await page("departures-ask", ask.model)
    await page("departures-narrow", width: 740, height: 640, ask.model)
    await page("departures-wide", width: 1440, ask.model)

    let auto = await stocked { fake in
        moveSome(fake)
        fake.deciderNow = NasDecider(rows: fake.deciderNow.rows, choose: .init(stage: "auto", limit: "auto", running: false, next: nil), connection: nil, tokens: fake.deciderNow.tokens)
        fake.weekNow = NasWeek(stage: "auto", leaving: fake.weekNow.leaving.filter { $0.id != 2 }, asked: fake.weekNow.asked)
    }
    await page("departures-auto", auto.model)

    let empty = await stocked { fake in
        fake.titles = fake.titles.filter { !$0.moved }
        fake.weekNow = NasWeek(stage: "off", leaving: [], asked: [])
        fake.volumes.removeAll { NasWords.needed($0) > 0 }
    }
    await page("departures-empty", height: 480, empty.model)

    let noTrash = await stocked { fake in
        moveSome(fake)
        fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder it is in", items: [])
    }
    await page("departures-no-trash", noTrash.model)

    let full = await stocked { fake in fake.weekNow = NasWeek(stage: "ask", leaving: [], asked: fake.weekNow.asked) }
    full.fake.refuses = ["off": "it has begun"]
    await full.model.pull(.keepIt, full.model.week!.asked[0])
    await page("departures-room", full.model)

    let going = await stocked { fake in
        let lines = visiting(fake).enumerated().map { Made.line($0.offset, of: $0.element, state: ["agreed", "going", "listed"][min($0.offset, 2)], said: $0.offset == 1 ? "waiting for a quiet moment" : "") }
        fake.weekNow = NasWeek(stage: "ask", leaving: lines, asked: [])
    }
    await page("departures-going", going.model)

    await page("departures-reading", height: 300, NasModel { nil })

    ask.model.offloadAll()
    await page("ask-offload", height: 680, ask.model)
    await ask.model.pull(.letGo, ask.model.week!.asked[0])
    await page("ask-offload-one", height: 680, ask.model)
    let many = (1...14).map { Made.title("Example Movie \($0)", year: 2000 + $0, stays: false) }
    ask.model.asking = .offload(OffloadPlan(titles: many, questions: [], lines: many.enumerated().map { Made.line($0.offset, of: $0.element) }))
    await page("ask-offload-many", height: 640, ask.model)
    ask.model.asking = nil

    for (name, leave) in [("choose-leave", true), ("choose-move", false)] {
        let ticks = Set(ask.model.choices(film: true, leave: leave).prefix(2).map(\.id))
        await draw(name) {
            ZStack {
                DeparturesView(model: ask.model)
                Color.black.opacity(0.4)
                ChooseDialog(model: ask.model, film: true, leave: leave, ticked: ticks) {}
            }
        }
    }
    ask.fake.titles.removeAll { !$0.film && $0.stays }
    await ask.model.refresh([.titles])
    ask.model.asking = .choose(film: false, leave: false)
    await page("choose-none", height: 680, ask.model)
}
