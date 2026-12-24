import Foundation

/// Every way to let a title leave, over all the pages. They all go by the store's one `canLeave`.
@MainActor func leaveTests() async {
    let gb: Int64 = 1_000_000_000
    let film = Made.title("Example Movie", stays: false, volume: "/queue/Disk2", size: 10 * gb), other = Made.title("Another Example", stays: false, volume: "/queue/Disk2", size: 10 * gb)
    let kept = Made.title("Second Sample", volume: "/queue/Disk2", size: 10 * gb)
    let fake = Fake()
    fake.titles = [film, other, kept]
    fake.volumes = [Made.disk("Disk2", size: 1000 * gb, free: 20 * gb)]
    fake.weekNow = NasWeek(stage: "auto", leaving: [Made.line(1, of: film)], asked: [Made.line(2, of: kept, state: "asked", side: "ask")])
    fake.deciderNow = NasDecider(rows: .init(on: false, running: false, next: nil), choose: .init(stage: "auto", limit: "auto", running: false, next: nil),
                                 connection: nil, tokens: .init(month: "2026-12", used: 0, limit: 0))
    let model = NasModel { fake }

    /// What the pages offer now, by the words on them.
    func ways() -> Set<String> {
        func has(_ lever: Lever, _ t: NasTitle) -> Bool {
            let page = NasPage(title: t, format: nil, seasons: [], move: NasWay(to: "", why: ""))
            return model.facts(for: page, followed: false, now: testNow, calendar: testCalendar).contains { $0.levers.contains(lever) }
        }
        let all: [(String, Bool)] = [
            ("a title's page: Move to Trash", has(.trash, other)), ("a title's page: Let It Leave", has(.letGo, kept)),
            ("Arrivals & Departures: Let It Leave", (model.weekLines(film: true)).flatMap(model.levers).contains(.letGo)),
            ("Arrivals & Departures: Offload a Movie", !model.choices(film: true, leave: true).isEmpty),
            ("Arrivals & Departures: Offload 1 Title", !model.offloadable.isEmpty), ("Arrivals & Departures: Make Room", model.roomToMake != nil),
            ("Arrivals & Departures: Ask me before offloading", model.asksFirst != nil),
            ("Storage: Make Room", (model.volumes ?? []).contains(where: model.canMakeRoom)), ("the strip counts what waits for a yes", model.needsOwner > 0),
        ]
        return Set(all.filter(\.1).map(\.0))
    }

    /// What the pages say about leaving, but for the promise that nothing does without a yes.
    func says() -> [String] {
        let t = [film, other, kept], tabs = LibraryTab.allCases
        let marks = t.flatMap { t in [LibraryTab.all, .staying, .visiting].map { NasWords.under(t, tab: $0, line: model.line(of: t), stage: model.stage, now: testNow, calendar: testCalendar).text } }
        let rows = model.weekLines(film: true).compactMap {
            NasWords.rowState($0, of: model.title(in: $0.folder), stage: model.stage, heading: "Leaving", now: testNow, calendar: testCalendar)?.text
        }
        let facts = t.flatMap { t in
            model.facts(for: NasPage(title: t, format: nil, seasons: [], move: NasWay(to: "", why: "")), followed: false, now: testNow, calendar: testCalendar).flatMap { [$0.key, $0.text, $0.note] }
        }
        let texts = tabs.flatMap { [NasWords.library($0, canLeave: model.canLeave) ?? "", NasWords.libraryEmpty($0, find: "", canLeave: model.canLeave)] }
        return (marks + rows + facts + texts + [NasWords.chooseText(leave: false, canLeave: model.canLeave)]).filter {
            $0.range(of: "leav|when you say yes", options: [.regularExpression, .caseInsensitive]) != nil && !$0.hasPrefix("They never leave without your yes.")
        }
    }

    await model.refresh([.titles, .week, .room, .trash, .decider])
    check("the pages say what leaves, and when", Set(says()).isSuperset(of: ["Can it leave?", "Leaves", "Ready to leave", "It can leave when Magnet needs the room"]), "\(Set(says()))")
    check("with the Trash there are nine signs that a title can leave", ways().count == 9, ways().sorted().joined(separator: ", "))
    fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder it is in", items: [])
    await model.refresh([.trash])
    check("switch the Trash off, and all of them are gone", ways().isEmpty, ways().sorted().joined(separator: ", "))
    check("nor does any page say that something leaves", says().isEmpty, "\(Set(says()))")
    check("a title of the list visits as any other does", NasWords.mark(film, line: model.line(of: film), stage: model.stage, now: testNow, calendar: testCalendar).text == "Visiting")
    check("in Staying a title still moves to Visiting", NasWords.library(.staying, canLeave: false) == "They never leave without your yes. Drag one onto Visiting to move it there.")
    allTexts += LibraryTab.allCases.flatMap { [NasWords.library($0, canLeave: false) ?? "", NasWords.libraryEmpty($0, find: "", canLeave: false)] } + [NasWords.chooseText(leave: false, canLeave: false)]
    fake.forgetCalls()
    model.offloadAll()
    await model.pull(.letGo, fake.weekNow.asked[0])
    check("and nothing asks for a yes any more", model.asking == nil && fake.calls.isEmpty)
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    check("switch it on again, and they are back", ways().count == 9)
    fake.answers404 = ["trash"]
    let none = NasModel { fake }
    await none.refresh([.titles, .week, .room, .trash, .decider])
    check("a NAS without a Trash has none of them", !none.canLeave && none.offloadable.isEmpty && none.roomToMake == nil && none.choices(film: true, leave: true).isEmpty
          && !none.canMakeRoom(fake.volumes[0]) && none.asksFirst == nil && none.needsOwner == 0)
}
