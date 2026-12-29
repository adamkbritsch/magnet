import Foundation

/// What comes late, twice, or not at all between the app and the NAS.
@MainActor func lateTests() async {
    let here = Made.title("Example Movie"), other = Made.title("Another Example"), visitor = Made.title("Example Show", year: 2019, film: false, stays: false)
    func start(_ titles: [NasTitle]) async -> (Fake, NasModel) {
        let fake = Fake(), model = NasModel { fake }
        fake.titles = titles
        model.settles = .zero
        await model.refresh([.titles, .week, .room, .trash])
        fake.forgetCalls()
        return (fake, model)
    }
    func item(_ t: NasTitle, _ state: String, why: String = "", at: Double = 5) -> NasTrashed {
        NasTrashed(title: "\(t.title) (2020)", from: t.id, folder: nil, state: state, at: at, until: nil, why: why, bytes: 43)
    }

    // Two titles of the same name and year.
    var fake: Fake, model: NasModel
    let twin = Made.title("Example Movie", volume: "/queue/Disk2")
    (fake, model) = await start([twin, here])
    await model.move(here, stays: false)
    let moved = Made.title("Example Movie", stays: false)
    await model.undo()
    check("Undo is about the title that moved, not one of the same name", fake.kept?.id == here.id, fake.kept?.id ?? "")
    await model.move(here, stays: false)
    fake.titles = [twin]
    await model.refresh([.titles])
    check("one on its way is in no folder, and that isn't the other one", model.title(from: here.id) == nil)
    fake.titles = [twin, moved]
    await model.refresh([.titles])
    check("then it is known by its new folder", model.title(from: here.id)?.id == moved.id && model.title(from: twin.id)?.id == twin.id)
    await model.undo()
    check("and Undo goes there", fake.kept?.id == moved.id)
    fake.titles = [here, twin]
    await model.refresh([.titles])
    check("back again it is itself", model.title(from: here.id)?.id == here.id && model.title(from: moved.id)?.id == here.id)
    fake.titles = [twin]
    await model.refresh([.titles])
    check("a title that is gone isn't the other one of its name", model.title(from: here.id) == nil)
    let both = Made.title("In Two Places", folders: ["/queue/Disk3/Movies/In Two Places (2020)", "/queue/Disk2/Movies/In Two Places (2020)"])
    (fake, model) = await start([both])
    fake.titles = [Made.title("In Two Places", folders: [both.folders[1]])]
    await model.refresh([.titles])
    check("a title that lost its first folder is still the same", model.title(from: both.id)?.id == both.folders[1])

    // A move to the Trash that fails after the yes.
    (fake, model) = await start([here, other])
    fake.trashNow = NasTrash(days: 30, off: "", items: [item(other, "not moved", why: "a file is open", at: 1)])
    await model.askTrash([here])
    await model.sayYes()
    check("an old failure of another title isn't news", model.said?.text == "Example Movie is on its way to the Trash.")
    fake.trashNow = NasTrash(days: 30, off: "", items: [item(here, "not moved", why: "a file is open")])
    await model.refresh([.trash])
    check("one that fails later is said, with why", model.said == .no("Example Movie didn\u{2019}t go to the Trash: a file is open."), model.said?.text ?? "nothing")
    // It is found while Files or Following is open, which have no line for it.
    let strip = AutomaticModel()
    strip.filesPane = .following
    model.turned(from: nil)
    model.show(.library, in: strip)
    model.turned(from: .following)
    check("it waits until a page has shown it", model.said == .no("Example Movie didn\u{2019}t go to the Trash: a file is open."), model.said?.text ?? "nothing")
    model.show(.storage, in: strip)
    check("and is over on the next page", model.said == nil, model.said?.text ?? "")
    model.said = .no("One more.")
    model.turned(from: .storage)
    check("however that one was opened", model.said == nil)
    strip.filesPane = nil
    (model.open, model.said) = (NasOpen(id: here.id, back: "Library"), .no("One more."))
    model.show(.library, in: strip)
    check("a title's page shows it too", model.said == nil)
    await model.refresh([.trash])
    check("once", model.said == nil)
    await model.askTrash([here])
    fake.trashNow = NasTrash(days: 30, off: "", items: [item(here, "moving", at: 9)])
    await model.sayYes()
    fake.trashNow = NasTrash(days: 30, off: "", items: [item(here, "in", at: 9)])
    await model.refresh([.trash])
    check("one that arrives needs no other word", model.said?.text == "Example Movie is on its way to the Trash.")

    // Two questions at once.
    (fake, model) = await start([here, other])
    fake.holds = ["trash Example Movie (2020)"]
    let slow = Task { await model.askTrash([here]) }
    await fake.reached("trash Example Movie (2020)")
    await model.askTrash([other])
    let open = model.asking
    fake.letGo("trash Example Movie (2020)")
    await slow.value
    if case .trash(let plan)? = open { check("the question asked last is the one that opens", plan.titles == [other] && model.asking == open) } else { check("the question asked last is the one that opens", false) }
    model.asking = nil
    fake.holds = ["trash Example Movie (2020)", "trash Another Example (2020)"]
    let one = Task { await model.askTrash([here]) }
    await fake.reached("trash Example Movie (2020)")
    let two = Task { await model.askTrash([other]) }
    await fake.reached("trash Another Example (2020)")
    fake.letGo("trash Example Movie (2020)")
    await one.value
    let early = model.asking
    fake.letGo("trash Another Example (2020)")
    await two.value
    if case .trash(let plan)? = model.asking { check("also when the older one is answered first", early == nil && plan.titles == [other]) } else { check("also when the older one is answered first", false) }
    model.asking = nil
    fake.holds = ["trash Example Movie (2020)"]
    let late = Task { await model.askTrash([here]) }
    await fake.reached("trash Example Movie (2020)")
    model.asking = .keep(visitor)
    fake.letGo("trash Example Movie (2020)")
    await late.value
    check("a question never takes the place of a dialog that opened meanwhile", model.asking == .keep(visitor))

    // A second click for a question that has changed.
    (fake, model) = await start([here])
    await model.askTrash([here])
    model.settles = .milliseconds(150)
    fake.trashAnswers = [.ask(confirm: "two", bytes: 9)]
    await model.sayYes()
    let calls = fake.calls
    await model.sayYes()
    check("a second click right after the question changed agrees to nothing", model.justAsked && fake.calls == calls && model.asking != nil)
    try? await Task.sleep(for: .milliseconds(400))
    await model.sayYes()
    check("a moment later it does", !model.justAsked && fake.calls.last == "trash in Example Movie (2020) two")

    // An answer that gets lost.
    (fake, model) = await start([here])
    fake.loses = ["trash in Example Movie (2020) one"]
    await model.askTrash([here])
    await model.sayYes()
    let unclear = "The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Example Movie is on its way to the Trash."
    check("a yes without an answer is neither", model.said == .no(unclear), model.said?.text ?? "nothing")
    fake.trashNow = NasTrash(days: 30, off: "", items: [item(here, "moving")])
    await model.refresh([.trash])
    check("until the Trash's list says", model.said == NasSaid(text: "Example Movie is on its way to the Trash.", undo: nil, stays: false, bad: false))
    (fake, model) = await start([here])
    fake.loses = ["trash in Example Movie (2020)"]
    await model.askTrash([here])
    check("a question without an answer is no refusal", model.asking == nil && model.said == .no("The NAS didn\u{2019}t answer, so Example Movie isn\u{2019}t going to the Trash."), model.said?.text ?? "nothing")
    allTexts.append(model.said?.text ?? "")

    // Another copy of the title went to the Trash long ago.
    let earlier = item(here, "in", at: 1)
    (fake, model) = await start([here])
    fake.trashNow = NasTrash(days: 30, off: "", items: [earlier])
    await model.refresh([.trash])
    fake.loses = ["trash in Example Movie (2020) one"]
    await model.askTrash([here])
    await model.sayYes()
    check("an older copy in the Trash doesn't say that the yes arrived", model.said == .no(unclear), model.said?.text ?? "nothing")
    fake.trashNow = NasTrash(days: 30, off: "", items: [earlier, item(here, "moving", at: 9)])
    await model.refresh([.trash])
    check("the new one does", model.said == .good("Example Movie is on its way to the Trash."), model.said?.text ?? "nothing")
    fake.trashNow = NasTrash(days: 30, off: "", items: [earlier, item(here, "not moved", why: "a file is open", at: 12)])
    await model.refresh([.trash])
    check("and when it doesn't make it after all, that is said", model.said == .no("Example Movie didn\u{2019}t go to the Trash: a file is open."), model.said?.text ?? "nothing")

    // One that is refused, and one whose answer gets lost.
    (fake, model) = await start([here, other])
    await model.askTrash([other, here])
    fake.refuses = ["trash in Another Example (2020) one": "it is playing now"]
    fake.loses = ["trash in Example Movie (2020) one"]
    await model.sayYes()
    let refusal = "Another Example can\u{2019}t leave: it is playing now"
    check("a refusal and a lost answer are both said", model.said == .no(refusal + "\n" + unclear), model.said?.text ?? "nothing")
    fake.trashNow = NasTrash(days: 30, off: "", items: [item(here, "moving")])
    await model.refresh([.trash])
    check("and the refusal stays once the other is clear", model.said == .no(refusal + "\nExample Movie is on its way to the Trash."), model.said?.text ?? "nothing")
    (fake, model) = await start([here])
    fake.loses = ["keep"]
    await model.move(here, stays: false)
    check("nor is a move", model.said == .no("The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Example Movie moved."), model.said?.text ?? "nothing")
    fake.titles = [Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22"))]
    await model.refresh([.titles])
    check("until the list says, and then there is Undo", model.said?.text == "Example Movie is moving to Visiting. It stays there for at least a month." && model.said?.undo == here.id)
    (fake, model) = await start([here])
    fake.loses = ["keep"]
    await model.move(here, stays: false)
    model.said = NasSaid(text: "Something else", undo: nil, stays: false, bad: false)
    fake.titles = [Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22"))]
    await model.refresh([.titles])
    check("what was said since stays", model.said?.text == "Something else")

    // A read that fails after an action.
    (fake, model) = await start([here])
    fake.fails = ["room"]
    await model.move(here, stays: false)
    check("a read that fails doesn\u{2019}t take the place of what happened", model.said?.undo == here.id)
    fake.fails = []
    await model.refresh([.room])
    check("nor does its end", model.said?.undo == here.id)
    fake.fails = ["room"]
    await model.refresh([.room])
    model.said = nil
    check("both are gone together", model.said == nil)

    // An older answer after a newer one.
    (fake, model) = await start([here, visitor])
    fake.holds = ["titles"]
    let poll = Task { await model.refresh([.titles]) }
    await fake.reached("titles")
    fake.holds = []
    fake.waits = "its move is queued"
    fake.titles = [Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22")), visitor]
    await model.move(here, stays: false)
    let said = model.said
    fake.letGo("titles")
    await poll.value
    check("an older list doesn\u{2019}t come back over a newer one", model.titles?.first?.moved == true && model.said == said && said?.undo == here.id, model.said?.text ?? "nothing")

    // Something is being asked already.
    (fake, model) = await start([here, other])
    fake.holds = ["keep Example Movie"]
    let first = Task { await model.move(here, stays: false) }
    await fake.reached("keep Example Movie")
    await model.askTrash([here])
    check("a title that is busy says so", model.said == .no("Example Movie is busy now. Try again in a moment.") && model.asking == nil)
    fake.letGo("keep Example Movie")
    await first.value

    // Several that are refused.
    fake.refuses = ["trash in Example Movie (2020)": "it is playing now", "trash in Another Example (2020)": "it is being copied"]
    await model.askTrash([here, other])
    check("every refusal is named", model.said?.text == "Example Movie can\u{2019}t leave: it is playing now\nAnother Example can\u{2019}t leave: it is being copied")
    fake.refuses = ["trash in Another Example (2020)": "it is being copied"]
    model.said = nil
    await model.askTrash([here, other])
    if case .trash(let plan)? = model.asking {
        check("one of several that is refused is named in the question", plan.titles == [here] && plan.not == ["Another Example can\u{2019}t leave: it is being copied"] && model.said == nil, "\(plan.not)")
    } else { check("one of several that is refused is named in the question", false) }

    // Another page of the strip.
    let automatic = AutomaticModel()
    automatic.filesPane = .activity
    automatic.openShow(7)
    (model.open, model.asking) = (NasOpen(id: here.id, back: "Activity"), .keep(visitor))
    model.show(.activity, in: automatic)
    check("what was open over the last page closes, also when the page is the same", automatic.filesPane == .activity && automatic.openShowID == nil
          && model.open == nil && model.asking == nil && model.said == nil)

    // Sonarr is off while Plex plays, and then follows nothing.
    func health(sonarr: Bool, streaming: Bool?, error: String? = nil) -> AutoHealth {
        AutoHealth(seedboxLogin: true, seedboxBlocked: false, seedboxError: nil, streaming: streaming, lastPoll: nil, sonarr: sonarr, sonarrError: error, freeBytes: nil, quotaBytes: nil)
    }
    check("nothing to say about a Sonarr that answers", health(sonarr: true, streaming: true).withoutSonarr == nil)
    check("one that is paused", health(sonarr: false, streaming: true, error: "Connection refused").withoutSonarr
          == "Sonarr is paused while something plays in Plex. The shows you follow are back when it ends.")
    check("one that doesn't answer", health(sonarr: false, streaming: false, error: "Connection refused").withoutSonarr == "Sonarr isn\u{2019}t answering: Connection refused"
          && health(sonarr: false, streaming: nil).withoutSonarr == "Sonarr isn\u{2019}t answering.")

    // A second click for a question that has just opened, wherever it came from.
    (fake, model) = await start([here, visitor])
    model.settles = .milliseconds(150)
    await model.askTrash([here])
    let opened = fake.calls
    await model.sayYes()
    check("a double click doesn't agree to a question nobody has read", model.justAsked && fake.calls == opened && model.asking != nil)
    try? await Task.sleep(for: .milliseconds(400))
    await model.sayYes()
    check("once it could be read, the yes counts", fake.calls.last == "trash in Example Movie (2020) one", fake.calls.last ?? "")
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: visitor)], asked: [])
    await model.refresh([.week])
    fake.forgetCalls()
    model.offloadAll()
    await model.sayYes()
    check("nor to the week's list", model.justAsked && fake.calls.isEmpty && model.asking != nil)
    model.asking = nil
    check("with nothing open there is nothing to wait for", !model.justAsked)

    // Cancel while the yes to several is under way.
    (fake, model) = await start([here, other, visitor])
    await model.askTrash([here, other, visitor])
    fake.forgetCalls()
    fake.holds = ["trash Example Movie (2020)"]
    var yes = Task { await model.sayYes() }
    await fake.reached("trash Example Movie (2020)")
    model.cancel()
    fake.letGo("trash Example Movie (2020)")
    await yes.value
    check("Cancel stops what hasn't gone yet", fake.calls == ["trash in Example Movie (2020) one"], "\(fake.calls)")
    check("and what went is said", model.said?.text == "Example Movie is on its way to the Trash." && model.asking == nil, model.said?.text ?? "nothing")
    (fake, model) = await start([here, other])
    await model.askTrash([here, other])
    fake.forgetCalls()
    fake.holds = ["trash Example Movie (2020)"]
    yes = Task { await model.sayYes() }
    await fake.reached("trash Example Movie (2020)")
    model.show(.storage, in: automatic)
    fake.letGo("trash Example Movie (2020)")
    await yes.value
    check("another page doesn't: the yes was given", fake.calls.count == 2, "\(fake.calls)")

    // That yes goes on, whatever is cancelled after it.
    (fake, model) = await start([here, other, visitor])
    await model.askTrash([here, other])
    fake.forgetCalls()
    fake.holds = ["trash Example Movie (2020)"]
    yes = Task { await model.sayYes() }
    await fake.reached("trash Example Movie (2020)")
    model.show(.storage, in: automatic)
    model.asking = .keep(visitor)
    model.cancel()
    fake.letGo("trash Example Movie (2020)")
    await yes.value
    check("Cancel in another dialog doesn't stop it", fake.calls.count == 2, "\(fake.calls)")

    // Cancel while titles are being chosen for a list.
    let guests = ["Example Movie", "Another Example"].map { Made.title($0, stays: false) }
    (fake, model) = await start(guests)
    model.asking = .choose(film: true, leave: true)
    fake.holds = ["add \(guests[0].id)"]
    yes = Task { await model.choose(guests, leave: true) }
    await fake.reached("add \(guests[0].id)")
    model.cancel()
    fake.letGo("add \(guests[0].id)")
    await yes.value
    check("Cancel stops what isn't on the list yet", fake.calls == ["add \(guests[0].id)"] && model.busy.isEmpty, "\(fake.calls)")
    (fake, model) = await start([here, other])
    model.asking = .choose(film: true, leave: false)
    fake.holds = ["keep Example Movie"]
    yes = Task { await model.choose([here, other], leave: false) }
    await fake.reached("keep Example Movie")
    model.cancel()
    model.asking = .choose(film: true, leave: false)
    fake.letGo("keep Example Movie")
    await yes.value
    check("and what hasn't moved yet", fake.calls == ["keep Example Movie false"], "\(fake.calls)")
    check("what did move is said, and nothing failed", model.said?.text == "Example Movie moved to Visiting. It stays there for at least a month." && model.said?.bad == false && model.said?.undo == here.id,
          model.said?.text ?? "nothing")
    check("a dialog that was opened since stays", model.asking == .choose(film: true, leave: false))
    model.asking = .choose(film: true, leave: false)
    await model.choose([other], leave: false)
    check("the one it was for closes when all is done", model.asking == nil)

    // Delete Now without an answer, and then the owner puts it back.
    (fake, model) = await start([])
    let held = NasTrashed(title: "Example Movie (2020)", from: here.id, folder: "/queue/Disk3/magnet-trash/Example Movie (2020) #1", state: "in", at: 5, until: nil, why: "", bytes: 43)
    fake.trashNow = NasTrash(days: 30, off: "", items: [held])
    await model.refresh([.trash])
    fake.loses = ["trash now Example Movie (2020) #1 one"]
    await model.askDelete(held)
    await model.sayYes()
    check("a deletion without an answer isn't clear", model.said?.text == "The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Example Movie (2020) was deleted.", model.said?.text ?? "nothing")
    fake.loses = []
    (fake.trashNow, fake.titles) = (NasTrash(days: 30, off: "", items: []), [here])
    await model.putBack(held)
    check("what was put back since isn't said to be deleted", fake.calls.last == "trash back Example Movie (2020) #1" && model.said == nil, model.said?.text ?? "nothing")

    // Stop Keeping without an answer, for one that visits.
    let keeps = Made.title("Example Movie", stays: false, keep: NasKeep(why: "keeping", until: nil))
    (fake, model) = await start([keeps])
    fake.loses = ["keep"]
    await model.move(keeps, stays: false)
    check("one that is still kept didn't move", model.said?.text == "The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Example Movie moved.", model.said?.text ?? "nothing")
    fake.titles = [Made.title("Example Movie", stays: false, keep: NasKeep(why: "moved", until: "2027-01-22"))]
    await model.refresh([.titles])
    check("until the list doesn't keep it any more", model.said?.text == "Example Movie moved to Visiting. It stays there for at least a month." && model.said?.undo == keeps.id, model.said?.text ?? "nothing")

    // Undo without an answer, while the list is still the one from before the move, and so says already what Undo is for.
    let visits = Made.title("Example Movie", stays: false)
    for (t, stays) in [(here, false), (visits, true)] {
        (fake, model) = await start([t])
        fake.fails = ["titles"]
        await model.move(t, stays: stays)
        fake.loses = ["keep"]
        await model.undo()
        let open = NasSaid.no("The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether Example Movie moved.")
        check("a list from before the move is no proof that \(stays ? "one is back in Visiting" : "one stays again")", model.said == open, model.said?.text ?? "nothing")
        fake.fails = []
        fake.titles = [stays ? Made.title("Example Movie", stays: false, keep: NasKeep(why: "keeping", until: nil))
                             : Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22"))]
        await model.refresh([.titles])
        check("nor is one that says it didn't happen", model.said == open, model.said?.text ?? "nothing")
        fake.titles = [t]
        await model.refresh([.titles])
        check("one that says it after that is", model.said?.bad == false && model.said?.undo == t.id, model.said?.text ?? "nothing")
    }

    // Three to Visiting, two without an answer, and only one of those is clear later.
    let third = Made.title("Placeholder")
    (fake, model) = await start([here, other, third])
    fake.loses = ["keep Example Movie", "keep Placeholder"]
    await model.moveToVisiting([here, other, third])
    fake.titles = [Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22")), other, third]
    await model.refresh([.titles])
    check("while one of them isn't clear, the line stays", model.said?.undo == other.id && model.said?.text.contains("Placeholder moved") == true, model.said?.text ?? "nothing")
    fake.forgetCalls()
    await model.undo()
    check("and its Undo is about the one it names", fake.calls == ["keep Another Example true"], "\(fake.calls)")

    // One yes for a title in two folders, and neither gets there.
    let twice = Made.title("Example Movie", folders: ["/queue/Disk3/Movies/Example Movie (2020)", "/queue/Disk2/Movies/Example Movie (2020)"])
    (fake, model) = await start([twice])
    await model.askTrash([twice])
    await model.sayYes()
    fake.trashNow = NasTrash(days: 30, off: "", items: twice.folders.enumerated().map { i, folder in
        NasTrashed(title: "Example Movie (2020)", from: folder, folder: nil, state: "not moved", at: 5 + Double(i), until: nil, why: "a file is open", bytes: 43)
    })
    await model.refresh([.trash])
    check("why it didn't go is said once", model.said == .no("Example Movie didn\u{2019}t go to the Trash: a file is open."), model.said?.text ?? "nothing")

    // The AI's message, while the NAS is still being asked something.
    (fake, model) = await start([here])
    fake.writingNow = NasWriting(write: true, running: false, next: nil,
                                 message: NasMessage(id: 4, at: 0, title: "Fewer long ones?", text: ["One."], titles: [], answers: [], seen: nil))
    await model.refresh([.message])
    fake.holds = ["trash Example Movie (2020)"]
    let question = Task { await model.askTrash([here]) }
    await fake.reached("trash Example Movie (2020)")
    await model.openUnseen()
    fake.letGo("trash Example Movie (2020)")
    await question.value
    if case .trash? = model.asking { check("a message waits for the question that was asked for", true) } else { check("a message waits for the question that was asked for", false) }
    model.cancel()
    check("and comes after it", model.unseen?.id == 4)

    // A NAS without the lists isn't asked for what only they need.
    check("without titles only what the page shows is read", NasModel.needs(.following, title: false, has: []) == [.titles]
          && NasModel.needs(nil, title: false, has: [.trash]) == [.titles] && NasModel.needs(.activity, title: false, has: []) == [.titles, .decider, .trash, .message, .departed])
}
