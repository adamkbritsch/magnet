import Foundation

@MainActor func storageTests() async {
    func volume(size: Int64, free: Int64, goal: Int = 90, episodes: Int64? = 0) -> NasVolume { Made.disk("Disk2", size: size, free: free, goal: goal, episodes: episodes) }
    func over(by bytes: Int64) -> NasVolume { volume(size: 1000, free: 100 - bytes) }
    func title(_ name: String, stays: Bool = false, size: Int64? = 10, made: Bool = false, keep: NasKeep? = nil, since: Double? = nil, last: Double? = nil) -> NasTitle {
        Made.title(name, stays: stays, volume: "/queue/Disk2", size: size, made: made, keep: keep, since: since, last: last)
    }
    func trashed(_ name: String, _ state: String, volume: String = "/queue/Disk2", folder: Bool = true, until: Double? = nil, why: String = "", bytes: Int64 = 43_000_000_000) -> NasTrashed {
        NasTrashed(title: "\(name) (2020)", from: "\(volume)/movies-automated/\(name) (2020)", folder: folder ? "\(volume)/magnet-trash/\(name) (2020) #1" : nil,
                   state: state, at: 1, until: until, why: why, bytes: bytes)
    }
    let disk2 = over(by: 20), later = NasKeep(why: "moved", until: "2027-01-22")

    // What stays, and what visits.
    let watched = title("Watched", stays: true, keep: NasKeep(why: "watching", until: "2027-04-29"))
    let all = [title("Recent", stays: true, last: 900), title("Never", stays: true), title("Old", stays: true, last: 100), title("Made Here", stays: true, made: true),
               watched, title("Visitor"), title("Going", stays: true, keep: later), Made.title("Elsewhere", volume: "/queue/Disk3")]
    check("never played, then the oldest play", MakeRoom.stayers(all, on: disk2).map(\.title) == ["Never", "Old", "Recent"], "\(MakeRoom.stayers(all, on: disk2).map(\.title))")
    check("not one made here, not one that is being watched", !MakeRoom.stayers(all, on: disk2).contains { $0.made || $0.keep?.why == "watching" })
    check("of those never played, the one that is here longest", MakeRoom.stayers([title("New", stays: true, since: 900), title("Here Long", stays: true, since: 100)], on: disk2)
        .map(\.title) == ["Here Long", "New"])

    let ready = title("Ready", since: 900), byOwner = title("Moved", keep: later, since: 1), listed = [Made.line(1, of: ready)]
    let guests = [byOwner, title("New One", since: 800), title("Played", since: 100, last: 500), title("Forgotten", since: 200), ready, title("Finishing", keep: watched.keep), title("Stays", stays: true)]
    check("ready to leave first, what the owner moved last", MakeRoom.visitors(guests, on: disk2, lines: listed).map(\.title) == ["Ready", "Forgotten", "Played", "New One", "Moved"],
          "\(MakeRoom.visitors(guests, on: disk2, lines: listed).map(\.title))")

    // What was made here, and what lies on two volumes.
    let madeHere = title("Made Visitor", size: 90, made: true)
    check("one made here never makes room, also when it visits", MakeRoom.visitors([madeHere, ready], on: disk2, lines: []).map(\.title) == ["Ready"]
          && MakeRoom.ticked([madeHere], on: disk2, need: 40, lines: [Made.line(1, of: madeHere)], stage: "auto").isEmpty)
    let disk3 = Made.disk("Disk3", size: 1000, free: 70), halves = ["/queue/Disk2/movies-automated/Two Halves (2020)", "/queue/Disk3/movies-automated/Two Halves (2020)"]
    func split(_ sizes: [Int64?]?) -> NasTitle {
        var t = Made.title("Two Halves", stays: false, volume: "/queue/Disk2", size: 60, folders: halves)
        t.sizes = sizes
        return t
    }
    check("a title on two volumes is offered on both", [disk2, disk3].allSatisfy { MakeRoom.visitors([split(nil)], on: $0, lines: []).count == 1 })
    check("and makes room on each with what lies there", MakeRoom.bytes([split([25, 35])], on: disk2) == 25 && MakeRoom.bytes([split([25, 35])], on: disk3) == 35)
    check("which nobody knows from the total", MakeRoom.bytes([split(nil)], on: disk2) == 0 && MakeRoom.bytes([split([25, nil])], on: disk3) == 0
          && MakeRoom.bytes([split([25])], on: disk2) == 0)
    check("so it isn't ticked", MakeRoom.ticked([split(nil)], on: disk2, need: 20, lines: [], stage: "ask").isEmpty
          && MakeRoom.ticked([split([25, 35])], on: disk2, need: 20, lines: [], stage: "ask").count == 1)
    var pair = Made.title("Pair", stays: false, volume: "/queue/Disk2", size: 60, folders: ["/queue/Disk2/a/Pair (2020)", "/queue/Disk2/b/Pair (2020)"])
    check("two folders on one volume are all there", MakeRoom.bytes([pair], on: disk2) == 60)
    pair.sizes = [20, 30]
    check("whatever each of them takes", MakeRoom.bytes([pair], on: disk2) == 60)
    let toKeep = MakeRoom.lastRoom(keeping: split([25, 35]), all: [split([25, 35])], volumes: [volume(size: 1000, free: 500), disk3])
    check("keeping the last visitor asks on whichever of its volumes needs it", toKeep?.on == "/queue/Disk3" && toKeep?.need == 30 && toKeep?.left == 0)

    // What stays is only offered when what visits isn't enough.
    check("enough is visiting", MakeRoom.offers([title("Guest", size: 30), title("Resident", stays: true, size: 90)], on: disk2, need: 20, lines: []).stayers.isEmpty)
    check("too much is staying", MakeRoom.offers([title("Guest", size: 10), title("Resident", stays: true, size: 90)], on: disk2, need: 20, lines: []).stayers.map(\.title) == ["Resident"])

    // What is ticked ahead.
    let v30 = title("Thirty", size: 30), v20 = title("Twenty", size: 20), v10 = title("Ten", size: 10), stays = title("Stays", stays: true, size: 500)
    let moved = title("Moved", size: 50, keep: later)
    check("only visitors are ticked, until it is enough", MakeRoom.ticked([v30, v20, v10], on: disk2, need: 40, lines: [], stage: "ask") == [v30.id, v20.id])
    check("what the owner moved isn't ticked", !MakeRoom.ticked([moved], on: disk2, need: 40, lines: [], stage: "ask").contains(moved.id))
    check("unless the owner put it on the list", MakeRoom.ticked([moved], on: disk2, need: 40, lines: [Made.line(1, of: moved, by: "you")], stage: "ask") == [moved.id])
    check("one that stays never is", MakeRoom.ticked([stays, v10], on: disk2, need: 40, lines: [Made.line(1, of: stays)], stage: "auto") == [v10.id])
    check("nor one of unknown size", MakeRoom.ticked([title("Unknown", size: nil), v10], on: disk2, need: 5, lines: [], stage: "ask") == [v10.id])
    check("with choosing off nothing is ticked", MakeRoom.ticked([v30], on: disk2, need: 40, lines: [], stage: "off").isEmpty && MakeRoom.ticked([v30], on: disk2, need: 40, lines: [], stage: "paper").isEmpty)

    // The goal.
    check("the goal that would do", MakeRoom.raise(volume(size: 1000, free: 60), got: 0) == 94)
    check("less with what leaves already", MakeRoom.raise(volume(size: 1000, free: 60), got: 15) == 93)
    check("and it is enough", [Int64(1), 15, 27, 43].allSatisfy { got in
        let v = volume(size: 1003, free: 60, episodes: 7), goal = MakeRoom.raise(v, got: got)!
        return NasWords.needed(v.with(goal: goal)) <= got && NasWords.needed(v.with(goal: goal - 1)) > got
    })
    check("never above 95", MakeRoom.raise(volume(size: 1000, free: 30), got: 0) == nil)
    check("no higher goal when none is needed", MakeRoom.raise(volume(size: 1000, free: 60), got: 40) == nil && MakeRoom.raise(volume(size: 0, free: 0), got: 0) == nil)
    let steps = [(95, 1), (50, -1), (90, 1)].map { MakeRoom.step($0.0, $0.1) }
    check("a goal step is within 50 and 95", steps == [95, 50, 91])

    // Keeping the last one that could leave.
    check("keeping the last visitor asks", MakeRoom.lastRoom(keeping: v30, all: [v30, stays], volumes: [over(by: 20)])! == ("/queue/Disk2", 20, 0))
    check("keeping one of several doesn't", MakeRoom.lastRoom(keeping: v10, all: [v10, v30], volumes: [over(by: 20)]) == nil)
    check("what is left may be too little", MakeRoom.lastRoom(keeping: v30, all: [v30, v10], volumes: [over(by: 20)])! == ("/queue/Disk2", 20, 10))
    check("a volume under its goal doesn't ask", MakeRoom.lastRoom(keeping: v30, all: [v30], volumes: [volume(size: 1000, free: 500)]) == nil)
    check("nor does one that stays anyway", MakeRoom.lastRoom(keeping: stays, all: [stays], volumes: [over(by: 20)]) == nil)

    // The store: what can make room now.
    let fake = Fake(), model = NasModel { fake }
    model.settles = .zero
    fake.volumes = [over(by: 20)]
    fake.titles = [v30, v10, stays]
    fake.weekNow = NasWeek(stage: "ask", leaving: [], asked: [])
    await model.refresh([.titles, .room, .week, .trash])
    check("over its goal, room can be made", model.canMakeRoom(over(by: 20)) && !model.canMakeRoom(volume(size: 1000, free: 500)))
    fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder it is in", items: [])
    await model.refresh([.trash])
    check("with the Trash off it can't", !model.canMakeRoom(over(by: 20)))
    fake.answers404 = ["trash"]
    await model.refresh([.trash])
    check("nor without one", !model.canMakeRoom(over(by: 20)))
    fake.answers404 = []

    // What is in the Trash still fills the volume, but it leaves without another word.
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("In", "in", bytes: 5), trashed("Deleting", "deleting", bytes: 3), trashed("Stopped", "stopped", bytes: 100),
                                                        trashed("Not Moved", "not moved", bytes: 100), trashed("Back", "going back", bytes: 100), trashed("Other", "in", volume: "/queue/Disk3", bytes: 100)])
    await model.refresh([.trash])
    check("what the Trash deletes counts, what stopped doesn't", model.leaving(disk2) == 8 && model.need(disk2) == 12)
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("Thirty", "moving", folder: false, bytes: 30)])
    await model.refresh([.trash])
    check("once enough is in it there is nothing to ask", model.leaving(disk2) == 30 && model.need(disk2) == 0 && !model.canMakeRoom(disk2))
    check("one on its way there can't be offered again", model.notLeaving.map(\.title) == ["Ten", "Stays"])
    for state in ["in", "deleting", "stopped"] {
        fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("Thirty", state, bytes: 30)])
        await model.refresh([.trash])
        check("one already in the Trash isn't asked for a second time while the list still has it: \(state)", !model.notLeaving.contains(v30)
              && !model.ticks(on: disk2).contains(v30.id) && model.chosen([v30.id], on: disk2).isEmpty)
    }
    let again = title("Thirty", size: 30, since: 5)
    fake.titles = [again, v10, stays]
    await model.refresh([.titles])
    check("a new copy of one in the Trash can be chosen", model.notLeaving.contains(again))
    fake.titles = [v30, v10, stays]
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("Thirty", "not moved", folder: false, bytes: 30)])
    await model.refresh([.titles, .trash])
    check("so can one that never got there", model.notLeaving.contains(v30) && model.leaving(disk2) == 0)
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("Thirty", "moving", folder: false, bytes: 30)])
    await model.refresh([.trash])
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: v30, state: "going"), Made.line(2, of: v10, state: "agreed")], asked: [])
    await model.refresh([.week])
    check("nor one the week's yes sends there, and it counts once", model.notLeaving.map(\.title) == ["Stays"] && model.leaving(disk2) == 40)
    fake.weekNow = NasWeek(stage: "paper", leaving: [Made.line(1, of: v30)], asked: [])
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.week, .trash])
    check("what the AI only practises isn't on the list", model.roomLines.isEmpty && model.leaving(disk2) == 0)
    fake.weekNow = NasWeek(stage: "ask", leaving: [], asked: [])
    await model.refresh([.week])
    check("ticked when the dialog opens", model.ticks(on: disk2) == [v10.id, v30.id] && model.ticks(on: volume(size: 1000, free: 500)).isEmpty, "\(model.ticks(on: disk2))")

    let ticked: Set<String> = [v30.id, stays.id]
    check("what stays can't be ticked while enough is visiting", model.chosen(ticked, on: disk2).map(\.title) == ["Thirty"])
    fake.volumes = [over(by: 60)]
    await model.refresh([.room])
    check("what stays only counts once it is ticked", model.chosen(ticked, on: over(by: 60)).map(\.title) == ["Thirty", "Stays"])
    fake.titles = [v10, stays]
    await model.refresh([.titles])
    check("a ticked title that is gone isn't counted, and no other takes its place", model.chosen(ticked, on: over(by: 60)).map(\.title) == ["Stays"])
    fake.titles = [v30, v10, stays]
    fake.volumes = [over(by: 20)]
    await model.refresh([.titles, .room])

    // Keep, from any page.
    fake.forgetCalls()
    await model.keep(v30)
    check("keep asks when nothing else could make the room", model.asking == .keep(v30) && fake.calls.isEmpty)
    model.asking = nil
    await model.keep(v10)
    check("and moves at once when something could", model.asking == nil && fake.calls == ["keep Ten true"])
    fake.titles = [v30, v10, stays]
    await model.refresh([.titles])
    check("one that was just kept isn't offered, whatever the list still says", model.notLeaving.map(\.title) == ["Thirty", "Stays"])
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("In", "in", bytes: 25)])
    await model.refresh([.trash])
    await model.keep(v30)
    check("nor does it ask when the Trash makes the room", model.asking == nil && fake.calls.last == "keep Thirty true")

    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    await model.move(v30, stays: false)
    await model.keep(v30)
    await model.keepAndMakeRoom(v30)
    check("keep it and make room opens the other dialog", model.asking == .room(over(by: 20)) && fake.calls.last == "keep Thirty true")
    model.asking = .keep(v30)
    fake.refuses["keep"] = "it is being upscaled now"
    await model.keepAndMakeRoom(v30)
    check("a refused keep makes no room", model.asking == nil && model.said?.text == "Thirty can\u{2019}t move: it is being upscaled now")
    fake.refuses = [:]
    model.asking = .keep(v30)
    var closes = model.$busy.sink { if !$0.isEmpty { model.asking = nil } }
    await model.keepAndMakeRoom(v30)
    check("a dialog that was closed meanwhile stays closed", model.asking == nil && fake.calls.last == "keep Thirty true")
    closes.cancel()

    // Make Room and Keep, once nothing can or has to leave.
    model.asking = .room(over(by: 20))
    await model.refresh([.room, .trash])
    check("Make Room stays open while there is something to do", model.asking == .room(over(by: 20)))
    fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder it is in", items: [])
    await model.refresh([.trash])
    check("it closes when the Trash shuts", model.asking == nil)
    fake.titles = [v30]
    await model.refresh([.titles])
    fake.forgetCalls()
    model.asking = nil
    await model.keep(v30)
    check("then Keep doesn't ask about room either", model.asking == nil && fake.calls == ["keep Thirty true"])
    fake.titles = [v30, v10, stays]
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash, .titles])
    model.asking = .room(over(by: 20))
    fake.volumes = [volume(size: 1000, free: 500)]
    await model.refresh([.room])
    check("and when nothing more has to leave", model.asking == nil)
    fake.volumes = [over(by: 20)]
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("In", "in", bytes: 5)])
    await model.refresh([.room, .trash])
    fake.answers404 = ["trash"]
    await model.refresh([.trash])
    check("a Trash that is gone has no list and no buttons", model.trash == nil && model.leaving(disk2) == 0)
    fake.answers404 = []
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    fake.weekNow = NasWeek(stage: "paper", leaving: [Made.line(1, of: v30, state: "agreed"), Made.line(2, of: v10, state: "agreed", by: "you")], asked: [])
    await model.refresh([.week])
    check("a yes counts only at a stage that lets it leave, or when the owner put it there", model.leaving(disk2) == 10)
    let twoPlaces = split([25, 35])
    let files = zip(halves, [Int64(25), 35]).map { NasFile(path: $0 + "/Two Halves.mkv", size: $1) }
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: twoPlaces, state: "agreed", files: files)], asked: [])
    await model.refresh([.week])
    check("a yes to files on two volumes makes room on both", model.leaving(disk2) == 25 && model.leaving(disk3) == 35, "\(model.leaving(disk2)) \(model.leaving(disk3))")
    fake.trashNow = NasTrash(days: 30, off: "", items: [NasTrashed(title: "Two Halves (2020)", from: halves[1], folder: nil, state: "moving", at: 1, until: nil, why: "", bytes: 35)])
    await model.refresh([.trash])
    check("and counts once where they are on their way already", model.leaving(disk2) == 25 && model.leaving(disk3) == 35, "\(model.leaving(disk2)) \(model.leaving(disk3))")
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    fake.weekNow = NasWeek(stage: "ask", leaving: [], asked: [])
    await model.refresh([.week, .trash])

    // From Make Room to the Trash's question.
    model.asking = .room(disk2)
    await model.askTrash([v10])
    if case .trash(let plan)? = model.asking { check("the question takes the dialog's place", plan.titles == [v10]) } else { check("the question takes the dialog's place", false) }
    fake.refuses["trash in"] = "it is playing now"
    model.asking = .room(disk2)
    await model.askTrash([v10])
    check("without a question the dialog stays, with the reason", model.asking == .room(disk2) && model.said?.text == "Ten can\u{2019}t leave: it is playing now")
    fake.refuses = [:]
    model.asking = .room(disk2)
    closes = model.$busy.sink { if !$0.isEmpty { model.asking = nil } }
    await model.askTrash([v10])
    check("no question opens once the dialog it was asked from is closed", model.asking == nil)
    closes.cancel()
    await model.raise(disk2, to: 94)
    check("raising the goal", fake.calls.last == "goal /queue/Disk2 94")
    model.asking = .room(disk2)
    fake.refuses["goal"] = "the NAS is busy"
    await model.raise(disk2, to: 94)
    check("a refused goal leaves the dialog open", model.asking == .room(disk2) && model.said == .no("The goal didn\u{2019}t change: the NAS is busy"))
    fake.refuses = [:]
    await model.raise(disk2, to: 94)
    check("one that worked closes it", model.asking == nil)
    fake.forgetCalls()
    model.settles = .milliseconds(150)
    model.asking = .room(disk2)
    await model.raise(disk2, to: 94)
    model.asking = .keep(v30)
    await model.keepAndMakeRoom(v30)
    check("a double click on what opened the dialog neither raises the goal nor keeps the title", model.justAsked && fake.calls.isEmpty && model.asking == .keep(v30), "\(fake.calls)")
    model.settles = .zero
    model.asking = nil
    model.asking = .room(disk2)
    fake.loses = ["goal"]
    await model.raise(disk2, to: 94)
    check("one without an answer isn't clear yet", model.asking == .room(disk2) && model.said == .no("The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether the goal changed."), model.said?.text ?? "nothing")
    fake.volumes = [over(by: 20).with(goal: 89)]
    await model.raise(disk2, to: 89)
    check("until the NAS shows it", model.asking == nil && model.said == NasSaid(text: "The goal is 89% now.", undo: nil, stays: false, bad: false), model.said?.text ?? "nothing")
    fake.loses = []
    model.said = nil

    // The goal's steps.
    fake.volumes = [over(by: 20)]
    await model.refresh([.room])
    var goals: GoalSteps? = GoalSteps(model, wait: .milliseconds(40))
    func shown() -> Int { goals!.shown(model.volumes![0]).goal }
    fake.forgetCalls()
    goals!.step(model.volumes![0], 1)
    let sent = goals!.step(model.volumes![0], 1)
    check("a click shows at once", shown() == 92 && fake.calls.isEmpty)
    await model.refresh([.room])
    check("a poll in between doesn't make it jump", shown() == 92)
    fake.reading = true
    await sent?.value
    check("only the last click is sent", fake.calls == ["goal /queue/Disk2 92"])
    check("it stays while the NAS reads its library again", shown() == 92)
    fake.reading = false
    fake.volumes = [volume(size: 1000, free: 80, goal: 88)]
    await model.refresh([.room])
    check("and then the NAS's number counts, also when another Mac has changed it since", shown() == 88)
    fake.refuses["goal"] = "a goal is a whole number from 50 to 95"
    await goals!.step(model.volumes![0], -1)?.value
    check("a refused goal goes back to the NAS's", shown() == 88 && model.said == .no("The goal didn\u{2019}t change: a goal is a whole number from 50 to 95"))
    fake.refuses = [:]
    check("a step that changes nothing isn't sent", goals!.step(volume(size: 1000, free: 80, goal: 95), 1) == nil)
    let last = goals!.step(model.volumes![0], -1)
    goals = nil
    await last?.value
    check("a click is sent even when the page closes", fake.calls.last == "goal /queue/Disk2 87")

    // The Trash.
    let item = trashed("Example Movie", "in", until: epoch("2027-01-22"))
    fake.trashNow = NasTrash(days: 30, off: "", items: [item])
    await model.refresh([.trash])
    fake.forgetCalls()
    await model.putBack(item)
    check("Put Back", fake.calls == ["trash back Example Movie (2020) #1"] && model.busy.isEmpty)
    fake.refuses["trash back"] = "it is being deleted now"
    await model.putBack(item)
    check("Put Back that is refused says why", model.said == .no("Example Movie (2020) can\u{2019}t be put back: it is being deleted now"))
    fake.forgetCalls()
    fake.trashAnswers = [.ask(confirm: "one", bytes: 43_000_000_000)]
    await model.askDelete(item)
    check("no question that doesn't name its files", model.asking == nil && model.said == .no("Example Movie (2020) can\u{2019}t be deleted now: your NAS doesn\u{2019}t say which files that would be"),
          model.said?.text ?? "nothing")
    fake.forgetCalls()
    fake.trashAnswers = [.delete(confirm: "one", bytes: 43_000_000_000)]
    await model.askDelete(item)
    check("Delete Now only asks", model.asking == .delete(item, .delete(confirm: "one", bytes: 43_000_000_000)) && fake.calls == ["trash now Example Movie (2020) #1"])
    fake.trashAnswers = [.delete(confirm: "two", bytes: 9_000_000_000)]
    model.settles = .milliseconds(150)
    await model.sayYes()
    check("files that changed are asked about again", model.asking == .delete(item, .delete(confirm: "two", bytes: 9_000_000_000), again: true) && fake.calls.last == "trash now Example Movie (2020) #1 one")
    let asked = fake.calls.count
    await model.sayYes()
    check("a second click right after the question changed agrees to nothing", fake.calls.count == asked && model.asking != nil)
    while model.justAsked { try? await Task.sleep(for: .milliseconds(50)) }
    model.settles = .zero
    await model.sayYes()
    check("the yes is to what the dialog showed", model.asking == nil && fake.calls.last == "trash now Example Movie (2020) #1 two")
    fake.loses = ["trash now Example Movie (2020) #1 one"]
    fake.trashNow = NasTrash(days: 30, off: "", items: [item])
    await model.askDelete(item)
    await model.sayYes()
    check("a yes whose answer got lost is neither done nor refused", model.asking == nil
          && model.said == .no("The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Example Movie (2020) was deleted."), model.said?.text ?? "nothing")
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("Example Movie", "stopped", why: "it is playing now")])
    await model.refresh([.trash])
    check("one that is still there isn't deleted", model.said?.text.hasPrefix("The NAS didn\u{2019}t answer") == true, model.said?.text ?? "nothing")
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("Example Movie", "deleting")])
    await model.refresh([.trash])
    check("nor is one that is being deleted", model.said == .good("Example Movie (2020) is being deleted."), model.said?.text ?? "nothing")
    allTexts.append(model.said?.text ?? "")
    model.said = nil
    fake.trashNow = NasTrash(days: 30, off: "", items: [item])
    await model.refresh([.trash])
    await model.askDelete(item)
    await model.sayYes()
    fake.loses = []
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    check("until the Trash shows it", model.said == NasSaid(text: "Example Movie (2020) is deleted.", undo: nil, stays: false, bad: false), model.said?.text ?? "nothing")
    model.said = nil
    fake.refuses["trash now"] = "it is on its way back already"
    await model.askDelete(item)
    check("one that can't be deleted says why", model.asking == nil && model.said == .no("Example Movie (2020) can\u{2019}t be deleted now: it is on its way back already"))
    fake.refuses = [:]
    fake.fails = []
    fake.holds = ["trash Example Movie (2020) #1"]
    let late = Task { await model.askDelete(item) }
    await fake.reached("trash Example Movie (2020) #1")
    model.show(.library, in: AutomaticModel())
    fake.letGo("trash Example Movie (2020) #1")
    await late.value
    check("a question that comes after the owner left the page doesn't open", model.asking == nil)
    fake.loses = ["trash now Example Movie (2020) #1"]
    await model.askDelete(item)
    check("a question without an answer says that nothing was deleted", model.said == .no("The NAS didn\u{2019}t answer, so Example Movie (2020) isn\u{2019}t deleted."), model.said?.text ?? "nothing")
    fake.loses = ["trash back"]
    fake.trashNow = NasTrash(days: 30, off: "", items: [item])
    await model.refresh([.trash])
    await model.putBack(item)
    check("a Put Back without an answer is neither done nor refused", model.said == .no("The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Example Movie (2020) is being put back."),
          model.said?.text ?? "nothing")
    fake.trashNow = NasTrash(days: 30, off: "", items: [trashed("Example Movie", "going back")])
    await model.refresh([.trash])
    check("until the Trash's list says so", model.said == NasSaid(text: "Example Movie (2020) is being put back.", undo: nil, stays: false, bad: false), model.said?.text ?? "nothing")
    model.said = nil
    fake.trashNow = NasTrash(days: 30, off: "", items: [item])
    await model.refresh([.trash])
    await model.putBack(item)
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    fake.titles = [title("Example Movie")]
    await model.refresh([.titles, .trash])
    check("or the title is there again", model.said == NasSaid(text: "Example Movie (2020) is back.", undo: nil, stays: false, bad: false), model.said?.text ?? "nothing")
    fake.loses = []
    model.said = nil

    fake.forgetCalls()
    await model.putBack(trashed("Example Movie", "moving", folder: false))
    await model.askDelete(trashed("Example Movie", "moving", folder: false))
    check("one without a folder in the Trash isn't asked about", fake.calls.isEmpty)

    // The words.
    func say(_ s: String) -> String { allTexts.append(s); return s }
    let tera: Int64 = 1_000_000_000_000, giga: Int64 = 1_000_000_000
    func full(free: Int64, episodes: Int64?) -> String { say(NasWords.fullLine(volume(size: 24 * tera, free: free, episodes: episodes))) }
    check("how full it is", full(free: 1_440 * giga, episodes: 48 * giga) == "94% full, 1.4 TB free, 48 GB of it for new episodes")
    check("episodes that aren't counted, or none", full(free: 1_440 * giga, episodes: nil) == "94% full, 1.4 TB free" && full(free: 1_440 * giga, episodes: 0) == "94% full, 1.4 TB free")
    check("episodes that don't fit", full(free: 30 * giga, episodes: 48 * giga) == "99% full, 30 GB free, and new episodes need 48 GB")
    check("full is when nothing is free", full(free: 0, episodes: 0) == "100% full, 0 GB free")
    check("a volume that says nothing", NasWords.fullLine(volume(size: 0, free: 0)) == "")
    func goal(_ v: NasVolume, _ leaving: Int64) -> String { say(NasWords.goalText(v, leaving: leaving).text) }
    check("over the goal needs the owner only while more has to leave", NasWords.goalText(over(by: 20), leaving: 19).needsOwner
          && !NasWords.goalText(over(by: 20), leaving: 20).needsOwner && !NasWords.goalText(volume(size: 1000, free: 500), leaving: 0).needsOwner)
    check("over the goal, with something in the Trash", goal(volume(size: 1000 * giga, free: 60 * giga), 43 * giga) == "4 points over your goal, with 43 GB in the Trash")
    check("under it the Trash isn't mentioned", goal(volume(size: 1000 * giga, free: 500 * giga), 43 * giga) == "400 GB left before your goal"
          && goal(volume(size: 1000 * giga, free: 60 * giga), 0) == "4 points over your goal")
    let parts = Made.disk("Disk2", size: 16 * tera, free: tera, episodes: 48 * giga, movies: 9 * tera, shows: 4_600 * giga, visiting: 900 * giga, other: 500 * giga)
    check("the bar in words", say(NasWords.barText(parts)) == "Movies 9 TB, TV shows 4.6 TB, Everything else 500 GB, Visiting 900 GB, This month\u{2019}s new episodes 48 GB, your goal 90%")
    check("the legend has the bar's order", VolumePart.allCases.map(\.title) == ["Movies", "TV shows", "Everything else", "Visiting", "This month\u{2019}s new episodes"])
    check("and new episodes only where a volume knows them", VolumePart.legend([Made.disk(size: 1000, free: 500, episodes: nil)]) == [.movies, .shows, .other, .visiting]
          && VolumePart.legend([Made.disk(size: 1000, free: 500, episodes: nil), Made.disk(size: 1000, free: 500, episodes: 0)]) == VolumePart.allCases)
    allTexts += VolumePart.allCases.map(\.title) + StorageButton.allCases.map(\.rawValue)

    check("the seedbox with its plan", say(NasWords.seedbox(free: 599 * giga, plan: 750 * giga) ?? "") == "151 GB of 750 GB")
    check("without one, its server's room", say(NasWords.seedbox(free: 1_200 * giga, plan: nil) ?? "") == "1.2 TB free on its server")
    check("and nothing when nothing is known", NasWords.seedbox(free: nil, plan: 750 * giga) == nil)

    func trash(_ state: String, why: String = "") -> Mark {
        let m = NasWords.trashed(trashed("Example Movie", state, until: state == "in" ? epoch("2027-01-22") : nil, why: why), now: testNow, calendar: testCalendar)
        allTexts.append(m.text)
        return m
    }
    check("in the Trash", trash("in") == Mark(text: "Deleted for good on January 22"))
    check("on its way, and what it waits for", trash("moving") == Mark(text: "On its way") && trash("moving", why: "someone is watching on Plex").text == "On its way: someone is watching on Plex")
    check("being put back, and being deleted", trash("going back").text == "Being put back" && trash("deleting").text == "Being deleted"
          && trash("deleting", why: "its volume is not there now").text == "Waiting: its volume is not there now")
    check("one that stopped is orange, with its reason", trash("stopped", why: "a file changed") == Mark(text: "Stopped: a file changed", needsOwner: true))
    check("so is one that never got there", trash("not moved", why: "it is playing now") == Mark(text: "It didn\u{2019}t go to the Trash: it is playing now", needsOwner: true))
    func can(_ state: String, why: String = "", folder: Bool = true, lists: Bool = true) -> [StorageButton] { StorageButton.levers(trashed("Example Movie", state, folder: folder, why: why), lists: lists) }
    check("without a list of the files there is no Delete Now", can("in", lists: false) == [.putBack] && can("stopped", lists: false) == [.putBack])
    check("what can be done in the Trash", can("in") == [.putBack, .deleteNow] && can("stopped") == [.putBack, .deleteNow])
    check("nothing on its way, or not in it", can("moving", folder: false).isEmpty && can("going back").isEmpty && can("not moved", folder: false).isEmpty && can("deleting").isEmpty)
    check("a deletion that waits can still be taken back", can("deleting", why: "its volume is not there now") == [.putBack])
    check("how much is in it", say(NasWords.trashNote([trashed("A", "in"), trashed("B", "stopped", bytes: 12 * giga), trashed("C", "not moved", folder: false)])) == "2 titles, 55 GB"
          && say(NasWords.trashNote([trashed("A", "in")])) == "1 title, 43 GB" && NasWords.trashNote([trashed("C", "not moved", folder: false)]) == "")
    check("whole days it waits, rounded up, and none once past", NasWords.daysLeft(epoch("2027-01-22"), now: testNow) == 30
          && NasWords.daysLeft(epoch("2027-01-01"), now: testNow) == 9
          && NasWords.daysLeft(testNow.timeIntervalSince1970 - 86_400, now: testNow) == 0)

    check("deleting for good", say(NasWords.deleteText(.ask(confirm: "one", bytes: 43 * giga))) == "That frees 43 GB. Once these files are deleted, that can\u{2019}t be undone."
          && say(NasWords.deleteText(NasQuestion(state: "ask", title: "", bytes: nil, warnings: nil, confirm: "one"))) == "Once these files are deleted, that can\u{2019}t be undone."
          && say(NasWords.deleteHeading(.ask(confirm: "one", bytes: 1))) == "Delete Example Movie (2020) for good?")
    let two = NasQuestion.delete(confirm: "one", bytes: 44 * giga, files: ["Example Movie.mkv", "Subs/Example Movie.en.srt"])
    check("every file, as it lies in its folder", NasWords.deleted(two.folders![0]).map(\.name) == ["Example Movie.mkv", "Subs/Example Movie.en.srt"]
          && NasWords.deleted(two.folders![0]).map(\.size) == [22 * giga, 22 * giga], "\(NasWords.deleted(two.folders![0]))")
    check("and where that is", say(NasWords.place(two.folders![0].folder)) == "Disk2/magnet-trash/Example Movie (2020) #1")
    check("asked again, it says why", say(NasWords.deletedAgain) == "The files changed since you were asked.")
    check("keeping the last one", say(NasWords.keepText("Disk2", need: 40 * giga, left: 0))
          == "It takes 40 GB to reach your goal on Disk2, and nothing else is visiting there. Everything else stays, so it only leaves if you say so.")
    check("keeping one of the last", say(NasWords.keepText("Disk2", need: 40 * giga, left: 10 * giga))
          == "It takes 40 GB to reach your goal on Disk2, and what else is visiting there makes only 10 GB. Everything else stays, so it only leaves if you say so.")
    _ = say(NasWords.keepHeading("Example Movie"))

    func room(need: Int64, leaving: Int64 = 0, visiting: Int64) -> String { say(NasWords.roomText(volume(size: 1000 * giga, free: 60 * giga), need: need, leaving: leaving, visiting: visiting, days: 30)) }
    let wait = " What you offload waits in the Trash for 30 days before its room is free. What visits goes sooner if its volume runs out of room."
    check("the visitors are enough", room(need: 40 * giga, visiting: 43 * giga) == "It takes 40 GB to reach your goal of 90%." + wait)
    check("they are part of it", room(need: 40 * giga, visiting: 10 * giga)
          == "It takes 40 GB to reach your goal of 90%. What\u{2019}s visiting makes 10 GB of it, and the rest only leaves if you say so." + wait)
    check("nothing visits", room(need: 40 * giga, visiting: 0) == "It takes 40 GB to reach your goal of 90%. Everything there stays, and only leaves if you say so." + wait)
    check("with something in the Trash", room(need: 40 * giga, leaving: 5 * giga, visiting: 43 * giga)
          == "5 GB is in the Trash already, and it takes 40 GB more to reach your goal of 90%." + wait)
    check("the goal was reached meanwhile", room(need: 0, visiting: 43 * giga) == "Nothing more has to leave for your goal of 90%.")
    check("the Trash says what may go sooner", NasWords.trashSooner([trashed("a", "in", bytes: giga)]) == "What was visiting goes sooner if its volume runs out of room."
          && NasWords.trashSooner([trashed("a", "not moved", bytes: giga), trashed("b", "deleting", bytes: giga)]) == nil)
    allTexts.append(NasWords.trashSooner([trashed("a", "in", bytes: giga)]) ?? "")
    check("the dialog's two names", say(NasWords.roomHeading("Disk2", enough: true)) == "Make room on Disk2" && say(NasWords.roomHeading("Disk2", enough: false)) == "Too much is staying")
    check("the running total", NasWords.roomTotal(got: 13 * giga, need: 43 * giga) == Mark(text: "30 GB short", needsOwner: true)
          && NasWords.roomTotal(got: 43 * giga, need: 43 * giga) == Mark(text: "That\u{2019}s enough") && say(NasWords.roomSum(got: 13 * giga, need: 43 * giga)) == "13 GB of 43 GB")
    allTexts += [NasWords.roomTotal(got: 0, need: 1).text, NasWords.roomTotal(got: 1, need: 1).text]
    check("the solid button counts", say(NasWords.offloadTitle(1)) == "Offload 1 Title" && say(NasWords.offloadTitle(3)) == "Offload 3 Titles" && say(NasWords.raiseTitle(94)) == "Raise the Goal to 94%")
    check("when it was last played", say(NasWords.played(title("Old", last: epoch("2025-03-02")), now: testNow, calendar: testCalendar)) == "Last played on March 2, 2025"
          && say(NasWords.played(title("Never"), now: testNow, calendar: testCalendar)) == "Never played")
    allTexts += [NasWords.staysNow, NasWords.longest, NasWords.showAll(12)]
    check("large numbers can be read", NasWords.showAll(1234) == "Show All 1,234" && NasWords.trashNote((0..<1200).map { trashed("\($0)", "in", bytes: giga) }) == "1,200 titles, 1.2 TB")

    // The page itself, when something is missing.
    let bare = Fake(), first = NasModel { bare }
    check("before the first answer nothing is wrong", first.missing([.titles, .room]) == nil)
    bare.fails = ["room"]
    await first.refresh([.titles, .room])
    first.said = nil
    check("a first read that failed says why, also after another page", first.missing([.titles, .room]) == "This page can\u{2019}t be read now: The NAS did not answer in time.", first.missing([.titles, .room]) ?? "nothing")
    bare.fails = []
    await first.refresh([.room])
    check("until it is read", first.missing([.titles, .room]) == nil)
    check("both parts are there, and so is the page", AutoPane.offered(first.has, without: first.without).contains(.storage))
    let noRoom = NasModel { bare }
    bare.answers404 = ["room"]
    await noRoom.refresh([.titles, .room])
    check("a NAS that can't say how full it is has no Storage", !AutoPane.offered(noRoom.has, without: noRoom.without).contains(.storage)
          && noRoom.missing([.titles, .room]) == "This page can\u{2019}t be read now: your NAS doesn\u{2019}t have it yet", noRoom.missing([.titles, .room]) ?? "nothing")
    // The names of the page's parts, and what is said about an action that was refused.
    allTexts += ["Seedbox", "Trash", "Visiting", "Staying", "Goal 90%", "The goal didn\u{2019}t change: ", "Example Movie (2020) can\u{2019}t be put back: ",
                 "Example Movie (2020) can\u{2019}t be deleted now: "]
}
