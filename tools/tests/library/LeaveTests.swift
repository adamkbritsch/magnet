import Foundation

/// Every way to let a title leave, over all the pages. They all go by the store's one `canLeave`.
@MainActor func leaveTests() async {
    let gb: Int64 = 1_000_000_000
    let film = Made.title("Example Movie", stays: false, volume: "/queue/Disk2", size: 10 * gb)
    let other = Made.title("Another Example", stays: false, volume: "/queue/Disk2", size: 10 * gb, since: testNow.timeIntervalSince1970 - 86_400)
    let kept = Made.title("Second Sample", volume: "/queue/Disk2", size: 10 * gb)
    let fake = Fake()
    fake.titles = [film, other, kept]
    fake.volumes = [Made.disk("Disk2", size: 1000 * gb, free: 20 * gb)]
    fake.weekNow = NasWeek(stage: "auto", leaving: [Made.line(1, of: film)], asked: [Made.line(2, of: kept, state: "asked", side: "ask")])
    fake.deciderNow = NasDecider(rows: .init(on: false, running: false, next: nil), choose: .init(stage: "auto", limit: "auto", running: false, next: "2026-12-27"),
                                 connection: .init(style: "openai", address: "http://ai.local", model: "example-model", home: true, key: false,
                                                   test: .init(running: false, passed: true, at: nil, steps: nil)),
                                 tokens: .init(month: "2026-12", used: 0, limit: 0))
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
            ("Arrivals & Departures: Keep under a new arrival", model.arrivals(film: true, now: testNow).contains { model.arrivalLever($0) != nil }),
            ("Storage: Make Room", (model.volumes ?? []).contains(where: model.canMakeRoom)), ("the strip counts what waits for a yes", model.needsOwner > 0),
            ("Activity: Run Now for what may leave", model.jobs.contains { $0.lever == .runChoose }),
            ("Settings > AI: Choose what may leave", model.decider.map { AIStage.shown($0.choose, canLeave: model.canLeave) } == true),
        ]
        return Set(all.filter(\.1).map(\.0))
    }

    // One that was moved to Visiting, one on its way there, and one that is still being watched: each has its day.
    let since = epoch("2026-12-12"), until = "2027-01-23"
    let moved = Made.title("Sample Night", stays: false, keep: NasKeep(why: "moved", until: until), since: since)
    let onItsWay = Made.title("Placeholder", keep: NasKeep(why: "moved", until: until)), watched = Made.title("Example Show", film: false, stays: false, keep: NasKeep(why: "watching", until: until), since: since)
    func under(_ t: NasTitle) -> String { NasWords.mark(t, line: nil, stage: model.stage, now: testNow, calendar: testCalendar).text }
    func row(_ t: NasTitle) -> Fact { model.facts(for: NasPage(title: t, format: nil, seasons: [], move: NasWay(to: "", why: "")), followed: false, now: testNow, calendar: testCalendar)[0] }

    /// What the pages say about leaving, and until when, but for the promise that nothing does without a yes.
    func says() -> [String] {
        let t = [film, other, kept, moved, onItsWay, watched], tabs = LibraryTab.allCases
        let marks = t.flatMap { t in [LibraryTab.all, .staying, .visiting].map { NasWords.under(t, tab: $0, line: model.line(of: t), stage: model.stage, now: testNow, calendar: testCalendar).text } }
        let rows = model.weekLines(film: true).compactMap {
            NasWords.rowState($0, of: model.title(in: $0.folder), stage: model.stage, heading: "Leaving", now: testNow, calendar: testCalendar)?.text
        }
        let facts = t.flatMap { t in
            model.facts(for: NasPage(title: t, format: nil, seasons: [], move: NasWay(to: "", why: "")), followed: false, now: testNow, calendar: testCalendar).flatMap { [$0.key, $0.text, $0.note] }
        }
        let texts = tabs.flatMap { [NasWords.library($0, canLeave: model.canLeave) ?? "", NasWords.libraryEmpty($0, find: "", canLeave: model.canLeave)] }
        return (marks + rows + facts + texts + [NasWords.chooseText(leave: false, canLeave: model.canLeave)]).filter {
            $0.range(of: "leav|when you say yes|until", options: [.regularExpression, .caseInsensitive]) != nil && !$0.hasPrefix("They never leave without your yes.")
        }
    }

    await model.refresh([.titles, .week, .room, .trash, .decider])
    check("the pages say what leaves, and when", Set(says()).isSuperset(of: ["Can it leave?", "Leaves", "Ready to leave", "It can leave when Magnet needs the room", "Here until January 23", "Stays until January 23",
                                                                                                "Until January 23 or longer", "It stays there until January 23 or longer"]), "\(Set(says()))")
    check("with the Trash there are twelve signs that a title can leave", ways().count == 12, ways().sorted().joined(separator: ", "))
    fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder it is in", items: [])
    await model.refresh([.trash])
    check("switch the Trash off, and all of them are gone", ways().isEmpty, ways().sorted().joined(separator: ", "))
    check("nor does any page say that something leaves", says().isEmpty, "\(Set(says()))")
    check("a title of the list visits as any other does", NasWords.mark(film, line: model.line(of: film), stage: model.stage, now: testNow, calendar: testCalendar).text == "Visiting")
    check("a day that would only matter for leaving isn't named", [moved, onItsWay, watched].map(under) == ["Since December 12", "Moving to Visiting", "Stays"], "\([moved, onItsWay, watched].map(under))")
    check("nor on the title's page", [moved, onItsWay, watched].map(row) == [Fact("Visiting", "Since December 12", "You moved it here yourself", levers: [.keep]),
          Fact("Visiting", "On its way there", "", levers: [.keep]), Fact("Stays", "For now", "You\u{2019}re still watching it", levers: [.keep])], "\([moved, onItsWay, watched].map(row))")
    check("in Staying a title still moves to Visiting", NasWords.library(.staying, canLeave: false) == "They never leave without your yes. Drag one onto Visiting to move it there.")
    allTexts += LibraryTab.allCases.flatMap { [NasWords.library($0, canLeave: false) ?? "", NasWords.libraryEmpty($0, find: "", canLeave: false)] } + [NasWords.chooseText(leave: false, canLeave: false)]
    fake.forgetCalls()
    model.offloadAll()
    await model.pull(.letGo, fake.weekNow.asked[0])
    check("and nothing asks for a yes any more", model.asking == nil && fake.calls.isEmpty)
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    check("switch it on again, and they are back", ways().count == 12)
    fake.answers404 = ["trash"]
    let none = NasModel { fake }
    await none.refresh([.titles, .week, .room, .trash, .decider])
    check("a NAS without a Trash has none of them", !none.canLeave && none.offloadable.isEmpty && none.roomToMake == nil && none.choices(film: true, leave: true).isEmpty
          && !none.canMakeRoom(fake.volumes[0]) && none.asksFirst == nil && none.needsOwner == 0
          && !none.jobs.contains { $0.lever == .runChoose })
    // Practising lets nothing leave, so it goes on without the Trash.
    fake.deciderNow = NasDecider(rows: fake.deciderNow.rows, choose: .init(stage: "paper", limit: "paper", running: false, next: "2026-12-27"), connection: fake.deciderNow.connection,
                                 tokens: fake.deciderNow.tokens)
    await none.refresh([.decider])
    check("while the AI only practises, the Trash doesn't matter", none.jobs.contains { $0.lever == .runChoose } && AIStage.shown(fake.deciderNow.choose, canLeave: false))
}
