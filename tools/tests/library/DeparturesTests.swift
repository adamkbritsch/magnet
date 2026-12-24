import Foundation

@MainActor func departuresTests() async {
    let gb: Int64 = 1_000_000_000

    // The zone at the bottom.
    func over(by n: Int64, _ name: String = "Disk2") -> NasVolume { Made.disk(name, size: 1000 * gb, free: (100 - n) * gb) }
    func leaves(_ n: Int64, from name: String = "Disk2") -> NasLine {
        Made.line(Int(n), of: Made.title("Example Movie", stays: false, volume: "/queue/\(name)", size: n * gb))
    }
    func zone(_ volumes: [NasVolume], _ lines: [NasLine] = [], leaving: [String: Int64] = [:]) -> (head: String, sub: String, over: Bool) {
        let z = NasWords.zone(volumes: volumes, lines: lines, leaving: { leaving[$0.path, default: 0] }, days: 30)
        allTexts += [z.head, z.sub]
        return z
    }
    let under = Made.disk("Media", size: 1000 * gb, free: 500 * gb)
    check("enough", zone([over(by: 40)], [leaves(50)]) == ("Disk2 is over your goal", "Offload this title and it\u{2019}s under it again in 30 days", true))
    check("several that are enough", zone([over(by: 40)], [leaves(20), leaves(30)]).sub == "Offload these 2 titles and it\u{2019}s under it again in 30 days")
    check("not enough", zone([over(by: 40)], [leaves(10)]).sub == "Offloading this title is still 30 GB short")
    check("several that aren't", zone([over(by: 40)], [leaves(10), leaves(20)]).sub == "Offloading these 2 titles is still 10 GB short")
    check("what leaves another volume makes no room on this one", zone([over(by: 40), under], [leaves(50, from: "Disk20")]).sub == "Offloading this title is still 40 GB short")
    check("nothing listed", zone([over(by: 40)]).sub == "It takes 40 GB to change that")
    check("two over their goals", zone([over(by: 40), under, over(by: 10, "Disk3")], [leaves(50)]) == ("Disk2 and Disk3 are over your goals", "Offloading this title is still 10 GB short", true))
    check("enough for both", zone([over(by: 40), over(by: 10, "Disk3")], [leaves(50), leaves(10, from: "Disk3")]).sub
          == "Offload these 2 titles and every volume is under its goal again in 30 days")
    check("nothing to do", zone([under]) == ("Every volume is under its goal", "This month\u{2019}s new episodes are counted in", false))
    check("episodes that weren't counted aren't said to be", zone([under, Made.disk(size: 1000, free: 500, episodes: nil)]).sub == "This month\u{2019}s new episodes aren\u{2019}t counted in yet")
    let two40 = [over(by: 40), over(by: 40, "Disk3")]
    check("what is in the Trash counts as gone", zone(two40, leaving: ["/queue/Disk2": 40 * gb]) == ("Disk3 is over your goal", "It takes 40 GB to change that", true))
    check("and only what is missing beyond it is asked for", zone([over(by: 40)], [leaves(10)], leaving: ["/queue/Disk2": 25 * gb]).sub == "Offloading this title is still 5 GB short"
          && zone([over(by: 40)], leaving: ["/queue/Disk2": 25 * gb]).sub == "It takes 15 GB more to change that")
    check("once enough is in it, that is what it says", zone([over(by: 40), under], leaving: ["/queue/Disk2": 43 * gb, "/queue/Media": 5 * gb])
          == ("Enough is leaving", "Every volume is under its goal once the Trash has deleted 43 GB", false))
    check("with no volume known it says nothing", zone([]).head == "" && zone([Made.disk(size: 0, free: 0)]).head == "")

    // A row of the list.
    let film = Made.title("Example Movie", stays: false), own = Made.title("Sample Night")
    func state(_ line: NasLine, _ t: NasTitle?, _ stage: String = "ask", heading: String = "Leaving") -> Mark? {
        let m = NasWords.rowState(line, of: t, stage: stage, heading: heading, now: testNow, calendar: testCalendar)
        allTexts += [m?.text].compactMap { $0 }
        return m
    }
    let sunday = epoch("2026-12-27")
    check("under Leaving a row needn't say it again", state(Made.line(1, of: film), film) == nil)
    check("nor the day, when the heading has it", state(Made.line(1, of: film, due: sunday), film, "auto", heading: "Leaving Sunday") == nil)
    check("without one day for all, each has its own", state(Made.line(1, of: film, due: sunday), film, "auto") == Mark(text: "Leaves on Sunday", needsOwner: true))
    check("one that stays is a question", state(Made.line(1, of: own, state: "asked"), own) == Mark(text: "Can it leave?", needsOwner: true))
    check("listed, with a copy that stays, it is one too", state(Made.line(1, of: own), own, "auto", heading: "Leaving Sunday") == Mark(text: "Can it leave?", needsOwner: true))
    check("on its way out it needs nobody", state(Made.line(1, of: film, state: "agreed"), film) == Mark(text: "Leaving now") && state(Made.line(1, of: film, state: "going"), nil) == Mark(text: "Leaving now"))
    check("why it is there", NasWords.rowWhy(Made.line(1, of: film)) == "You finished it in March")
    check("one the owner put there has no reason of the AI's", NasWords.rowWhy(Made.line(1, of: film, by: "you", why: "")) == "You put it here")
    check("what the NAS said, as a sentence", NasWords.rowSaid(Made.line(1, of: film, said: "its files changed, so look at them again")) == Mark(text: "Its files changed, so look at them again", needsOwner: true))
    check("what it says on the way out isn't for the owner", NasWords.rowSaid(Made.line(1, of: film, state: "going", said: "waiting for a quiet moment"))?.needsOwner == false)
    check("nothing said, no line", NasWords.rowSaid(Made.line(1, of: film)) == nil)
    allTexts += ["You put it here", "Movies", "TV Shows", "Moved to Visiting", "Move to Staying", "Ask me before offloading", "Make Room\u{2026}", "Find a title", "Cancel", "Offload"]

    // The other texts.
    check("empty lists say what belongs there", NasWords.nothingMoved(film: true) == "Movies you move to Visiting show up here for a month."
          && NasWords.nothingLeaves(film: false, choosing: true) == "Nothing leaves right now. Shows Magnet wants to offload show up here first."
          && NasWords.nothingLeaves(film: true, choosing: false) == "Magnet won\u{2019}t offload anything by itself. Movies you choose to offload show up here.")
    check("without the Trash there is nothing to choose either", NasWords.nothingLeaves(film: true, choosing: false, canLeave: false) == "Magnet won\u{2019}t offload anything by itself."
          && NasWords.nothingLeaves(film: true, choosing: true, canLeave: false) == "Nothing leaves right now.")
    check("while nobody is asked, the chooser says when it leaves", NasWords.chooseText(leave: true, asked: false)
          == "What you choose leaves by itself after a day. Until then you can take it off the list." && NasWords.chooseText(leave: false, asked: false) == NasWords.chooseText(leave: false))
    allTexts += [NasWords.chooseText(leave: true, asked: false), NasWords.nothingLeaves(film: true, choosing: true, canLeave: false)]
    for film in [true, false] {
        allTexts += [NasWords.nothingMoved(film: film), NasWords.nothingLeaves(film: film, choosing: true), NasWords.nothingLeaves(film: film, choosing: false)]
        for leave in [true, false] {
            allTexts += [NasWords.chooseAction(film: film, leave: leave), NasWords.chooseHead(film: film, leave: leave), NasWords.chooseText(leave: leave),
                         NasWords.nothingToChoose(leave: leave, find: ""), NasWords.nothingToChoose(leave: leave, find: "xyz"),
                         NasWords.chooseButton(1, leave: leave), NasWords.chooseButton(3, leave: leave)]
        }
    }
    check("what adds to a list", [NasWords.chooseAction(film: true, leave: true), NasWords.chooseAction(film: false, leave: false)] == ["Offload a Movie\u{2026}", "Move a Show\u{2026}"])
    let two = [leaves(20), leaves(30)]
    check("the question about one", NasWords.offloadHead([leaves(43)]) == "Offload Example Movie?"
          && NasWords.offloadText([leaves(43)], keeps: false, visiting: 1, days: 30)
          == "It leaves Plex now, waits in the Trash for 30 days, and is then deleted for good, or sooner if its volume runs out of room. That frees 43 GB once it\u{2019}s deleted.")
    check("about one that stays", NasWords.offloadText([leaves(43)], keeps: true, visiting: 0, days: 30)
          == "You keep this one. It leaves Plex now, waits in the Trash for 30 days, and is then deleted for good. That frees 43 GB once it\u{2019}s deleted.")
    check("about several", NasWords.offloadHead(two) == "Offload 2 titles?"
          && NasWords.offloadText(two, keeps: false, visiting: 2, days: 30)
          == "They leave Plex now, wait in the Trash for 30 days, and are then deleted for good, or sooner if their volume runs out of room. That frees 50 GB once they\u{2019}re deleted.")
    check("where only some visit, those go sooner", NasWords.offloadText(two, keeps: false, visiting: 1, days: 30) == "They leave Plex now, wait in the Trash for 30 days, and are then deleted for good. "
          + "What visits goes sooner if its volume runs out of room. That frees 50 GB once they\u{2019}re deleted.")
    check("the button counts", [1, 3].map(NasWords.offloadButton) == ["Offload 1 Title", "Offload 3 Titles"])
    check("what it means not to be asked", NasWords.unasked(days: 30) == "Titles that visit leave by themselves, and the Trash deletes them for good 30 days later, or sooner if their volume runs out of room, even if you never looked. The ones that stay always need your yes.")
    allTexts += [NasWords.offloadHead(two), NasWords.offloadText(two, keeps: false, visiting: 1, days: 30), NasWords.offloadText([leaves(43)], keeps: true, visiting: 0, days: 30),
                 NasWords.offloadButton(3), NasWords.unasked(days: 30), NasWords.everyCopy(2)]

    // What the page lists, and what it offers.
    func visitor(_ name: String, film: Bool = true, size: Int64 = 10) -> NasTitle { Made.title(name, film: film, stays: false, volume: "/queue/Disk2", size: size * gb) }
    let a = visitor("Example Movie"), show = visitor("Example Show", film: false), c = visitor("Another Example"), free = visitor("Placeholder")
    let kept = Made.title("Second Sample"), made = Made.title("Sample Night", made: true), moving = Made.title("A Test in Paris", keep: NasKeep(why: "moved", until: "2027-01-22"))
    let both = Made.title("In Two Places", folders: ["/queue/Disk3/Movies/In Two Places (2020)", "/queue/Disk2/movies-automated/In Two Places (2020)"])
    let lines = [Made.line(1, of: a), Made.line(2, of: show), Made.line(3, of: c, by: "you"), Made.line(4, of: a, state: "gone"), Made.line(5, of: c, state: "refused"),
                 Made.line(8, of: both), Made.line(7, of: Made.title("Not Listed Yet", stays: false))]
    let fake = Fake()
    fake.titles = [a, show, c, free, kept, made, moving, both]
    fake.volumes = [under, over(by: 10, "Disk3"), over(by: 40)]
    fake.weekNow = NasWeek(stage: "ask", leaving: lines, asked: [Made.line(9, of: kept, state: "asked", side: "ask")])
    fake.deciderNow = .choosing("ask", limit: "auto")
    let model = NasModel { fake }
    model.settles = .zero
    await model.refresh([.titles, .week, .room, .trash, .decider])

    check("films with the questions last, and not what is over", model.weekLines(film: true).map(\.id) == [1, 3, 8, 7, 9])
    check("shows", model.weekLines(film: false).map(\.id) == [2])
    check("the button is for what is listed and has no copy that stays", model.offloadable.map(\.id) == [1, 2, 3])
    check("room is made where it lacks most", model.roomToMake?.path == "/queue/Disk2")
    check("what visits and isn't on the list can be put there", model.choices(film: true, leave: true) == [free])
    check("what stays can move, but not one made here, one on its way or one in two folders, which the NAS never moves", model.choices(film: true, leave: false) == [kept])
    check("the switch is on while the owner is asked", model.asksFirst == true)

    // The button asks, and the yes is for what the dialog shows.
    fake.forgetCalls()
    model.offloadAll()
    check("the button only opens the question", fake.calls.isEmpty && model.asking == .offload(OffloadPlan(titles: [a, show, c], questions: [], lines: Array(lines[0...2]))))
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: a, files: [NasFile(path: a.id + "/New.mkv", size: 5)]), lines[1], lines[2], Made.line(6, of: free)], asked: [])
    await model.refresh([.week])
    fake.refuses["yes 2"] = "it is playing now"
    var reads = fake.reads
    await model.sayYes()
    check("one refusal doesn't stop the others and is named", fake.calls == ["yes 1", "yes 2", "yes 3"] && model.said == .no("Example Show didn\u{2019}t leave: it is playing now"), "\(fake.calls) \(model.said?.text ?? "")")
    check("a yes is for the files the list showed", fake.files["yes 1"] == lines[0].files && fake.files["yes 3"] == lines[2].files)
    check("neither a question about one that stays nor one with a copy that stays is in the big button", !fake.calls.contains("yes 9") && !fake.calls.contains("yes 8"))
    check("nor one that came while the dialog was open", !fake.calls.contains("yes 6"))
    check("then the dialog is gone, and nothing is busy", model.asking == nil && model.busy.isEmpty)
    check("and the list, the titles and the room are read again", ["week", "titles", "room"].allSatisfy { fake.reads[$0] == (reads[$0] ?? 0) + 1 })
    fake.refuses = ["yes 1": "its files changed, so look at them again", "yes 2": "it is playing now"]
    model.offloadAll()
    await model.sayYes()
    check("every one that didn't leave is named", model.said?.text == "Example Movie didn\u{2019}t leave: its files changed, so look at them again\nExample Show didn\u{2019}t leave: it is playing now")
    allTexts.append(model.said?.text ?? "")
    fake.refuses = [:]

    // A yes that comes to nothing later.
    let twoLines = fake.weekNow
    model.offloadAll()
    await model.sayYes()
    check("at first there is nothing to say", model.said == nil, model.said?.text ?? "")
    func week(_ states: [(NasTitle, Int, String, String)]) -> NasWeek { NasWeek(stage: "ask", leaving: states.map { Made.line($0.1, of: $0.0, state: $0.2, said: $0.3) }, asked: []) }
    fake.weekNow = week([(a, 1, "moving", ""), (show, 2, "agreed", ""), (c, 3, "gone", ""), (free, 16, "refused", "it is playing now")])
    await model.refresh([.week])
    check("nor while they leave, nor about one the owner didn't say yes to", model.said == nil, model.said?.text ?? "")
    fake.weekNow = week([(a, 1, "refused", "a file is open"), (show, 2, "refused", ""), (c, 3, "refused", "a file is open")])
    await model.refresh([.week])
    check("one the NAS refuses later is said, with why, but none that has left", model.said == .no("Example Movie didn\u{2019}t go to the Trash: a file is open.\nExample Show didn\u{2019}t go to the Trash."),
          model.said?.text ?? "nothing")
    model.said = nil
    await model.refresh([.week])
    check("and only once", model.said == nil, model.said?.text ?? "")
    fake.weekNow = twoLines
    await model.refresh([.week])

    fake.loses = ["yes 1"]
    model.offloadAll()
    await model.sayYes()
    func unclear(_ what: String) -> NasSaid { .no("The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether \(what).") }
    check("one whose answer got lost may have left", model.said == unclear("Example Movie is leaving"), model.said?.text ?? "nothing")
    let asked = fake.weekNow
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: a, state: "agreed")] + asked.leaving.dropFirst(), asked: [])
    await model.refresh([.week])
    check("until the list shows it", model.said == .good("Example Movie is leaving."), model.said?.text ?? "nothing")
    fake.weekNow = asked
    await model.refresh([.week])
    fake.loses = ["yes 1", "yes 2"]
    fake.refuses = ["yes 3": "it is playing now"]
    model.offloadAll()
    await model.sayYes()
    check("several, and one that was refused", model.said == .no("Another Example didn\u{2019}t leave: it is playing now\n" + unclear("2 titles are leaving").text), model.said?.text ?? "nothing")
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: a, state: "agreed")] + asked.leaving.dropFirst(), asked: [])
    await model.refresh([.week])
    check("one of the two isn't both", model.said?.text.contains("isn\u{2019}t clear yet") == true, model.said?.text ?? "nothing")
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: a, state: "agreed"), Made.line(2, of: show, state: "going")] + asked.leaving.dropFirst(2), asked: [])
    await model.refresh([.week])
    check("both are, and the refusal stays", model.said == .no("Another Example didn\u{2019}t leave: it is playing now\n2 titles are leaving."), model.said?.text ?? "nothing")
    allTexts += [unclear("2 titles are leaving").text, "2 titles are leaving."]
    model.said = nil
    fake.weekNow = asked
    await model.refresh([.week])
    (fake.loses, fake.refuses) = ([], [:])

    // The levers beside a line.
    fake.weekNow = NasWeek(stage: "ask", leaving: lines, asked: [Made.line(9, of: kept, state: "asked", side: "ask")])
    await model.refresh([.week])
    func pull(_ lever: Lever, _ line: NasLine) async -> [String] {
        fake.forgetCalls()
        reads = fake.reads
        await model.pull(lever, line)
        return fake.calls
    }
    let asks = await pull(.keep, lines[0])
    check("Keep asks first when what else visits there can\u{2019}t make the room", asks.isEmpty && model.asking == .keep(a))
    model.asking = nil
    let full = fake.volumes
    fake.volumes = [under]
    await model.refresh([.room])
    let keeps = await pull(.keep, lines[0])
    check("Keep keeps the title", keeps == ["keep Example Movie true"] && model.said?.undo == a.id)
    fake.volumes = full
    await model.refresh([.room])
    let strange = await pull(.keep, lines[6])
    check("one the list of titles doesn't have yet is taken off", strange == ["off 7"])
    let keepsIt = await pull(.keepIt, Made.line(9, of: kept, state: "asked"))
    check("Keep It is the owner's no", keepsIt == ["off 9"])
    check("and then the list is read again", ["week", "titles", "room"].allSatisfy { fake.reads[$0] == (reads[$0] ?? 0) + 1 })
    let off = await pull(.takeOff, lines[2])
    check("off the list", off == ["off 3"] && model.said == nil)
    let stop = await pull(.stop, Made.line(1, of: a, state: "agreed"))
    check("Stop takes the yes back", stop == ["take_back 1"])
    let let9 = await pull(.letGo, Made.line(9, of: kept, state: "asked"))
    check("Let It Leave asks first, about that one", let9.isEmpty && model.asking == .offload(OffloadPlan(titles: [kept], questions: [], lines: [Made.line(9, of: kept, state: "asked")])))
    await model.sayYes()
    check("and the owner's yes there sends its files", fake.calls == ["yes 9"] && fake.files["yes 9"] == Made.line(9, of: kept).files)
    fake.refuses = ["off": "it has begun", "take_back": "it has begun"]
    _ = await pull(.takeOff, lines[2])
    check("a lever that is refused says which and why", model.said == .no("Another Example didn\u{2019}t come off the list: it has begun"))
    allTexts.append(model.said?.text ?? "")
    _ = await pull(.stop, lines[0])
    check("Stop too", model.said == .no("Example Movie didn\u{2019}t stop: it has begun"))
    allTexts.append(model.said?.text ?? "")
    fake.refuses = [:]
    _ = await pull(.takeOff, lines[2])
    check("what works takes the old refusal off the screen", model.said == nil)

    // Answers that get lost.
    let week = fake.weekNow
    func settled(_ now: NasWeek) async -> NasSaid? {
        fake.weekNow = now
        await model.refresh([.week])
        defer { model.said = nil }
        return model.said
    }
    fake.loses = ["off", "take_back", "add", "stage"]
    _ = await pull(.takeOff, lines[2])
    check("one that may have come off the list", model.said == unclear("Another Example came off the list"), model.said?.text ?? "nothing")
    var after = await settled(NasWeek(stage: "ask", leaving: lines.filter { $0.id != 3 }, asked: week.asked))
    check("until it isn't there any more", after == .good("Another Example came off the list."), after?.text ?? "nothing")
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: a, state: "agreed")] + lines.dropFirst(), asked: week.asked)
    await model.refresh([.week])
    _ = await pull(.stop, Made.line(1, of: a, state: "agreed"))
    check("one that may have stopped", model.said == unclear("Example Movie stopped leaving"), model.said?.text ?? "nothing")
    after = await settled(week)
    check("until it waits for a yes again", after == .good("Example Movie stopped leaving."), after?.text ?? "nothing")
    await model.putOnList([free])
    check("one that may be on the list", model.said == unclear("Placeholder is on the list"), model.said?.text ?? "nothing")
    after = await settled(NasWeek(stage: "ask", leaving: lines + [Made.line(6, of: free, by: "you")], asked: week.asked))
    check("until it is there", after == .good("Placeholder is on the list."), after?.text ?? "nothing")
    fake.weekNow = week
    await model.refresh([.week])
    await model.setAsk(false)
    check("whether it still asks", model.said == unclear("Magnet still asks first"), model.said?.text ?? "nothing")
    after = await settled(NasWeek(stage: "auto", leaving: lines, asked: week.asked))
    check("is what the list goes by", after == .good("Magnet doesn\u{2019}t ask first any more."), after?.text ?? "nothing")
    await model.setAsk(true)
    check("and the other way", model.said == unclear("Magnet asks first now"), model.said?.text ?? "nothing")
    after = await settled(week)
    check("too", after == .good("Magnet asks first now."), after?.text ?? "nothing")
    allTexts += ["Another Example came off the list.", "Example Movie stopped leaving.", "Placeholder is on the list.", "Magnet doesn\u{2019}t ask first any more.", "Magnet asks first now.",
                 unclear("Magnet still asks first").text, unclear("Example Movie stopped leaving").text]
    fake.loses = []

    // New arrivals: what Plex added within a week.
    let day = 86_400.0, today = testNow.timeIntervalSince1970
    func new(_ name: String, _ days: Double?, film: Bool = true, stays: Bool = false, made: Bool = false, keep: NasKeep? = nil, size: Int64? = 41 * gb) -> NasTitle {
        Made.title(name, film: film, stays: stays, size: size, made: made, keep: keep, since: days.map { today - $0 * day })
    }
    let early = new("Example Movie", 6.9), late = new("Another Example", 0.1), old = new("Placeholder", 7.1), unknown = new("Sample Night", nil), ahead = new("Night of Samples", -40), series = new("Example Show", 2, film: false)
    let sent = new("Second Sample", 1, keep: NasKeep(why: "moved", until: "2027-01-22")), dropped = new("A Test in Paris", 3, stays: true), mine = new("In Two Places", 4, stays: true, made: true)
    let keeping = new("Example Movie Two", 5, keep: NasKeep(why: "keeping", until: nil))
    fake.titles = [early, late, old, unknown, ahead, series, sent, dropped, mine, keeping]
    await model.refresh([.titles])
    check("the newest first, and none from before that week", model.arrivals(film: true, now: testNow) == [late, dropped, mine, keeping, early], "\(model.arrivals(film: true, now: testNow).map(\.title))")
    check("a day that is still to come is a mistake of Plex's, and nothing is new for good", !model.arrivals(film: true, now: testNow).contains(ahead))
    check("what the owner moved to Visiting is in its own part", !model.arrivals(film: true, now: testNow).contains(sent))
    check("shows by themselves", model.arrivals(film: false, now: testNow) == [series])
    check("each says that it is in Plex, and how large it is", NasWords.inPlex(late) == "In Plex, 41 GB" && NasWords.inPlex(new("Example Movie", 1, size: nil)) == "In Plex")
    check("one that visits can be kept", model.arrivalLever(late) == .keep)
    check("one that stays can stop that", model.arrivalLever(dropped) == .stopKeeping && model.arrivalLever(keeping) == .stopKeeping)
    check("one made here stays anyway", model.arrivalLever(mine) == nil)
    let split = Made.title("In Two Places", stays: false, since: today - day, folders: ["/queue/Disk3/movies-automated/In Two Places (2020)", "/queue/Disk2/movies-automated/In Two Places (2020)"])
    check("the NAS moves none that lies in several folders", model.arrivalLever(split) == nil)
    func lever(_ t: NasTitle, _ line: NasLine, stage: String = "ask") async -> Lever? {
        fake.weekNow = NasWeek(stage: stage, leaving: line.side == "leave" ? [line] : [], asked: line.side == "ask" ? [line] : [])
        await model.refresh([.week])
        return model.arrivalLever(t)
    }
    var now = await lever(late, Made.line(1, of: late))
    check("one the AI listed can be kept, as on its page", now == .keep)
    now = await lever(late, Made.line(1, of: late, by: "you"))
    check("one the owner listed is taken off the list instead", now == nil)
    now = await lever(late, Made.line(1, of: late, state: "agreed"))
    check("one the owner said yes to is stopped instead", now == nil)
    now = await lever(dropped, Made.line(1, of: dropped, state: "asked", side: "ask"))
    check("and one the AI asks about is answered there", now == nil)
    fake.weekNow = week
    await model.refresh([.week])
    await model.pull(.keep, of: late)
    fake.titles = fake.titles.map { $0.id == late.id ? new("Another Example", 0.1, keep: NasKeep(why: "keeping", until: nil)) : $0 }
    await model.refresh([.titles])
    check("once it is kept, that can be taken back", model.arrivals(film: true, now: testNow).first.flatMap(model.arrivalLever) == .stopKeeping)
    await model.pull(.stopKeeping, of: late)
    fake.titles = fake.titles.map { $0.id == late.id ? late : $0 }
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: late, state: "going")], asked: [])
    await model.refresh([.week, .titles])
    check("one on its way out has nothing to keep", model.arrivalLever(late) == nil && model.arrivalLever(early) == .keep)
    let columns = ThreeParts.widths(860)
    check("the part in the middle is 1.7 times as wide as the two beside it", columns.count == 3 && columns[0] == columns[2] && abs(columns[1] - columns[0] * 1.7) < 0.01 && abs(columns.reduce(0, +) + 56 - 860) < 0.01, "\(columns)")
    check("a week without any says what belongs there", NasWords.nothingNew(film: true) == "Movies show up here for a week once they\u{2019}re in Plex."
          && NasWords.nothingNew(film: false) == "Shows show up here for a week once they\u{2019}re in Plex.")
    allTexts += ["New arrivals", "in Plex this week", NasWords.inPlex(late), NasWords.nothingNew(film: true), NasWords.nothingNew(film: false)]
    fake.weekNow = week
    fake.titles = [a, show, c, free, kept, made, moving, both]
    await model.refresh([.titles, .week])

    // What was made here never leaves.
    let film3 = Made.title("Example Movie Two", stays: false, made: true), all = fake.titles
    fake.titles = all + [film3]
    await model.refresh([.titles])
    check("a film of the owner's own isn't offered for the list", model.choices(film: true, leave: true) == [free], "\(model.choices(film: true, leave: true).map(\.title))")
    fake.titles = all
    await model.refresh([.titles])

    // Putting titles on the list.
    fake.forgetCalls()
    fake.refuses["add \(c.id)"] = "it is on the list already"
    await model.putOnList([c, free])
    check("each is put there, and one that isn't is named", fake.calls == ["add \(c.id)", "add \(free.id)"] && model.said == .no("Another Example isn\u{2019}t on the list: it is on the list already"))
    fake.refuses = [:]

    // Moving several to Visiting.
    model.said = nil
    fake.forgetCalls()
    fake.loses = ["keep"]
    await model.moveToVisiting([kept])
    let open = model.said
    check("one move whose answer got lost is open", open?.text.hasPrefix("The NAS didn\u{2019}t answer") == true)
    let list = fake.titles
    fake.loses = []
    fake.titles = list.map { $0.id == kept.id ? Made.title(kept.title, year: kept.year, film: kept.film, keep: NasKeep(why: "moved", until: "2027-01-22")) : $0 }
    await model.refresh([.titles])
    check("until the list shows it", model.said?.undo == kept.id, model.said?.text ?? "nothing")
    fake.titles = list
    await model.refresh([.titles])
    model.said = nil
    fake.loses = ["keep Second Sample"]
    await model.moveToVisiting([kept, both])
    check("of several, one whose answer got lost is open too", model.said?.text == "The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Second Sample moved.\n"
          + "In Two Places moved to Visiting. It stays there for at least a month." && model.said?.undo == both.id && model.said?.bad == true, model.said?.text ?? "nothing")
    fake.titles = list.map { $0.id == kept.id ? Made.title(kept.title, year: kept.year, film: kept.film, keep: NasKeep(why: "moved", until: "2027-01-22")) : $0 }
    await model.refresh([.titles])
    check("until the list shows it as well", model.said == NasSaid(text: "2 titles go to Visiting for at least a month. Undo is only for the last one, In Two Places.", undo: both.id, stays: true, bad: false),
          model.said?.text ?? "nothing")
    fake.forgetCalls()
    await model.undo()
    check("and then Undo is about the one it names", fake.calls == ["keep In Two Places true"], "\(fake.calls)")
    fake.loses = []
    fake.titles = list
    await model.refresh([.titles])
    model.said = nil
    await model.moveToVisiting([kept])
    check("one alone is said as everywhere", model.said?.text == "Second Sample moved to Visiting. It stays there for at least a month." && model.said?.undo == kept.id)
    await model.moveToVisiting([kept, both])
    check("Undo says it is only for the last", model.said == NasSaid(text: "2 titles go to Visiting for at least a month. Undo is only for the last one, In Two Places.", undo: both.id, stays: true, bad: false))
    allTexts.append(model.said?.text ?? "")
    await model.undo()
    check("and it is", fake.calls.last == "keep In Two Places true")
    fake.refuses["keep In Two Places"] = "it is being upscaled now"
    await model.moveToVisiting([kept, both])
    check("one that can't move is named, and Undo is for the one that did", model.said?.text
          == "In Two Places can\u{2019}t move: it is being upscaled now\nSecond Sample moved to Visiting. It stays there for at least a month." && model.said?.undo == kept.id && model.said?.bad == true)
    fake.refuses["keep"] = "it is being upscaled now"
    await model.moveToVisiting([kept, both])
    check("when none moved there is nothing to undo", model.said?.undo == nil && model.said?.bad == true && model.said?.text.contains("Second Sample can\u{2019}t move") == true)
    fake.refuses = [:]

    // Whether the owner is asked.
    fake.forgetCalls()
    await model.setAsk(false)
    await model.setAsk(true)
    check("the switch is the stage", fake.calls == ["stage auto", "stage ask"])
    fake.refuses["stage"] = "it can\u{2019}t go further than ask here"
    await model.setAsk(false)
    check("a stage that is refused says so", model.said == .no("Magnet still asks first: it can\u{2019}t go further than ask here"))
    allTexts.append(model.said?.text ?? "")
    await model.setAsk(true)
    check("the other way too", model.said?.text == "Magnet doesn\u{2019}t ask first yet: it can\u{2019}t go further than ask here")
    allTexts.append(model.said?.text ?? "")
    fake.refuses = [:]
    func stage(_ stage: String, limit: String = "auto") async {
        fake.weekNow = NasWeek(stage: stage, leaving: lines, asked: [])
        fake.deciderNow = .choosing(stage, limit: limit)
        await model.refresh([.week, .decider])
    }
    await stage("auto")
    check("the switch is off while it goes by itself", model.asksFirst == false && model.choosing)
    await stage("ask", limit: "ask")
    check("where it can only ask, there is no switch", model.asksFirst == nil)
    await stage("off")
    check("nor with choosing off", model.asksFirst == nil && !model.choosing)
    check("then only what the owner put there is listed", model.weekLines(film: true).map(\.id) == [3] && model.offloadable.map(\.id) == [3])
    await stage("paper")
    check("nor what the AI only practises", model.weekLines(film: true).map(\.id) == [3] && !model.choosing)
    fake.answers404 = ["decider"]
    let older = NasModel { fake }
    await older.refresh([.titles, .week, .room, .trash, .decider])
    check("a NAS without the AI's status has no switch", older.asksFirst == nil && older.offloadable.map(\.id) == [3])
    fake.answers404 = []

    // What is in the Trash already, while the lists still have it.
    await stage("ask")
    fake.trashNow = NasTrash(days: 30, off: "", items: [a, free].map {
        NasTrashed(title: $0.title, from: $0.id, folder: "/queue/Disk2/magnet-trash/\($0.title) #1", state: "in", at: 1, until: 2, why: "", bytes: 21 * gb)
    })
    await model.refresh([.trash])
    check("isn't offloaded or chosen a second time", model.offloadable.map(\.id) == [2, 3] && !model.choices(film: true, leave: true).contains(free))
    check("and room is made where it still lacks", model.roomToMake?.path == "/queue/Disk3", model.roomToMake?.path ?? "none")

    // Without a working Trash.
    fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder it is in", items: [])
    model.asking = nil
    await model.refresh([.trash])
    check("without the Trash nothing is offered that lets a title leave", model.offloadable.isEmpty && model.roomToMake == nil && model.asksFirst == nil
          && model.choices(film: true, leave: true).isEmpty && model.choices(film: false, leave: true).isEmpty && !model.weekLines(film: true).flatMap(model.levers).contains(.letGo))
    check("and the page says why", model.shut == "Nothing can go into the Trash now. A Plex library reads the folder it is in.")
    allTexts.append(model.shut ?? "")
    check("the list still says what would", model.weekLines(film: true).map(\.id) == [1, 3, 8, 7])
    check("and moving between Staying and Visiting goes on", model.choices(film: true, leave: false) == [kept])
    fake.forgetCalls()
    model.offloadAll()
    await model.pull(.letGo, lines[5])
    check("nor does any lever ask", model.asking == nil && fake.calls.isEmpty)
    fake.volumes = [under]
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash, .room])
    check("with every volume under its goal there is no room to make", model.roomToMake == nil)
    check("a Trash that works needs no words", model.shut == nil)
    fake.answers404 = ["trash"]
    let none = NasModel { fake }
    await none.refresh([.titles, .week, .room, .trash, .decider])
    check("nor does a NAS that has none", none.shut == nil && !none.canLeave)
}

extension NasDecider {
    static func choosing(_ stage: String, limit: String) -> NasDecider {
        NasDecider(rows: .init(on: true, running: false, next: nil), choose: .init(stage: stage, limit: limit, running: false, next: nil),
                   connection: nil, tokens: .init(month: "2026-12", used: 0, limit: 0))
    }
}
