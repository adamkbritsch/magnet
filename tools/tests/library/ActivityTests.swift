import Foundation

@MainActor func activityTests() async {
    var newYork = Calendar(identifier: .gregorian)
    newYork.timeZone = TimeZone(identifier: "America/New_York")!
    newYork.locale = Locale(identifier: "en_US")
    func at(_ iso: String) -> Date { ISO8601DateFormatter().date(from: iso)! }
    /// The space macOS puts before AM and PM is a narrow one.
    func plain(_ s: String) -> String { s.replacingOccurrences(of: "\u{202F}", with: " ") }
    let now = at("2026-12-23T18:00:00Z")

    func event(_ id: Int, _ at: String, kind: String = "trash", _ message: String = "Example Movie: put back", series: String? = nil, season: Int? = nil,
               episode: Int? = nil, formats: [String]? = nil) -> AutoActivity {
        let cut = message.range(of: ": ")
        return AutoActivity(id: id, at: at, kind: kind, hash: nil, message: message, detail: cut.map { String(message[$0.upperBound...]) } ?? message,
                            subject: cut.map { String(message[..<$0.lowerBound]) }, seriesId: series == nil ? nil : 7, series: series, season: season,
                            episode: episode, episodeTitle: nil, formats: formats, upgrade: nil)
    }
    func days(_ events: [AutoActivity], _ titles: [NasTitle] = [], _ filter: ActivityFilter = .all) -> [(day: String, stories: [DayStory])] {
        ActivityDays.days(events, titles: titles, filter: filter, now: now, calendar: newYork)
    }

    // Whose line it is.
    let both = [Made.title("Example Show", year: 2019, film: false), Made.title("Example Show: The Second Part", year: 2021)]
    check("the longest known title wins", ActivityDays.name("Example Show: The Second Part: kept", titles: both)! == ("Example Show: The Second Part", "kept"))
    check("also with its year", ActivityDays.name("Example Show: The Second Part (2021): kept", titles: both)! == ("Example Show: The Second Part (2021)", "kept"))
    check("an unknown name is up to the first colon", ActivityDays.name("Other Movie: put back", titles: both)! == ("Other Movie", "put back"))
    check("a line without a colon has no name", ActivityDays.name("seedbox login saved", titles: both) == nil)

    // What happened, by day.
    check("a day is the owner's day, not UTC's", days([event(1, "2026-12-23T01:30:00Z")])[0].day == "Tuesday")
    check("an older one has its date", days([event(1, "2026-12-13T18:30:00Z")])[0].day == "December 13")
    let threeOfOneEpisode = [
        event(3, "2026-12-22T21:07:00Z", kind: "transferred", "Example.Show.S01E05: on the NAS", series: "Example Show", season: 1, episode: 5, formats: ["DV Boost", "2160p"]),
        event(2, "2026-12-22T20:58:00Z", kind: "transfer", "Example.Show.S01E05: copying to the NAS", series: "Example Show", season: 1, episode: 5),
        event(1, "2026-12-22T20:41:00Z", kind: "approved", "Example.Show.S01E05: approved", series: "Example Show", season: 1, episode: 5)]
    let episode = days(threeOfOneEpisode)[0].stories
    check("what belongs together is one story", episode.count == 1 && episode[0].name == "Example Show, S01E05" && episode[0].seriesId == 7)
    check("told from its beginning", episode[0].lines.map { plain($0.time) } == ["3:41 PM", "3:58 PM", "4:07 PM"], "\(episode[0].lines)")
    check("an arrival says in what format", episode[0].lines.last?.text == "In the library, Dolby Vision, 4K", episode[0].lines.last?.text ?? "")

    let trashed = days([event(5, "2026-12-22T21:00:00Z", "Example Show: The Second Part (2021): put back"),
                        event(4, "2026-12-22T20:00:00Z", "Example Show: The Second Part (2021): in the Trash until 22 January 2027"),
                        event(3, "2026-12-22T19:00:00Z", "Gone Example (1998): deleted for good"),
                        event(2, "2026-12-21T19:00:00Z", kind: "login", "seedbox login saved")], both)
    check("a title's own line opens its page", trashed[0].stories[0].titleID == both[1].id && trashed[0].stories[0].lines.map(\.text)
          == ["In the Trash until 22 January 2027", "Put back"], "\(trashed[0].stories)")
    check("one that isn't on the NAS opens nothing", trashed[0].stories[1].name == "Gone Example (1998)" && trashed[0].stories[1].titleID == nil)
    let moved = days([event(2, "2026-12-22T21:00:00Z", kind: "move", "Example Movie: not moved to Disk2 -- there is no room"),
                      event(1, "2026-12-22T20:00:00Z", kind: "move", "Example Movie: library move done -- you keep it")])[0].stories[0]
    check("a move says what became of it, not only why", moved.lines.map(\.text) == ["Library move done: you keep it", "Not moved to Disk2: there is no room"],
          "\(moved.lines)")
    check("days come newest first", trashed.map(\.day) == ["Tuesday", "Monday"])
    check("what is about no title is Automatic's", trashed[1].stories[0].name == "Automatic" && trashed[1].stories[0].lines[0].text == "Seedbox login saved")

    let mixed = threeOfOneEpisode + [event(8, "2026-12-21T19:00:00Z", kind: "refused", "Some.Release: not copied -- it is no video"),
                                     event(9, "2026-12-21T18:00:00Z", kind: "sort_failed", "Another.Release: the copy did not finish -- no room")]
    check("only what reached the library", days(mixed, [], .library).flatMap(\.stories).map(\.name) == ["Example Show, S01E05"])
    check("only what was refused", days(mixed, [], .refused).flatMap(\.stories).map(\.name) == ["Some.Release"])
    check("only the problems", days(mixed, [], .problems).flatMap(\.stories).map(\.name) == ["Another.Release"])

    // What runs next.
    func next(_ d: NasDecider?, _ w: NasWriting? = nil, _ t: NasTrash? = nil) -> [NextJob] { ActivityDays.next(d, w, t, now: now, calendar: newYork) }
    func ai(rows: String? = "2026-12-24T03:30:00-05:00", on: Bool = true, running: Bool = false, stage: String = "ask", passed: Bool? = true) -> NasDecider {
        NasDecider(rows: .init(on: on, running: running, next: rows), choose: .init(stage: stage, limit: "auto", running: false, next: "2026-12-27"),
                   connection: passed.map { .init(style: "openai", address: "http://ai.local", model: "example-model", home: true, key: false,
                                                  test: .init(running: false, passed: $0, at: at("2026-12-20T09:31:00Z").timeIntervalSince1970, steps: nil)) },
                   tokens: .init(month: "2026-12", used: 0, limit: 0))
    }
    func trash(until: String?, state: String = "in") -> NasTrash {
        NasTrash(days: 30, off: "", items: [NasTrashed(title: "Example Movie", from: "/queue/a", folder: "/queue/b", state: state, at: 0,
                                                       until: until.map { at($0 + "T17:00:00Z").timeIntervalSince1970 }, why: "", bytes: 1)])
    }
    check("only what is on is in Next", next(.off, NasWriting(write: false, running: false, next: nil, message: nil)).isEmpty)
    check("each with its time", next(ai(), NasWriting(write: true, running: false, next: "2026-12-27T04:45:00-05:00", message: nil)).map { plain($0.when) + " " + $0.what }
          == ["Tomorrow, 3:30 AM Orders your rows in Plex", "Sunday Chooses what may leave", "Sunday, 4:45 AM Writes to you when something stands out"],
          "\(next(ai()))")
    check("what the NAS won't run isn't there", next(ai(rows: nil, stage: "off")).isEmpty && next(ai(rows: nil, passed: nil)).isEmpty && next(ai(rows: nil, passed: false)).isEmpty)
    check("what runs now can't be started again", next(ai(rows: nil, running: true, stage: "off")) == [NextJob("Now", "Orders your rows in Plex", lever: nil)])
    check("the next to be deleted", next(nil, nil, trash(until: "2027-01-22")) == [NextJob("January 22", "Deletes Example Movie from the Trash for good", lever: nil)])
    check("one that only moves there isn't deleted yet", next(nil, nil, trash(until: nil, state: "moving")).isEmpty)

    // What Magnet is connected to.
    func health(sonarr: Bool = true, streaming: Bool = false, login: Bool = true, blocked: Bool = false, free: Int64? = nil, of quota: Int64? = nil) -> AutoHealth {
        AutoHealth(seedboxLogin: login, seedboxBlocked: blocked, seedboxError: nil, streaming: streaming, lastPoll: nil, sonarr: sonarr, sonarrError: nil,
                   freeBytes: free, quotaBytes: quota)
    }
    check("Sonarr's states", [health(), health(sonarr: false, streaming: true), health(sonarr: false)].map(NasWords.sonarr)
          == [Mark(text: "Working"), Mark(text: "Paused while Plex plays"), Mark(text: "Not answering", needsOwner: true)])
    check("the seedbox's states", [health(free: 400_000_000_000, of: 1_000_000_000_000), health(login: false), health(blocked: true)].map(NasWords.seedbox)
          == [Mark(text: "Signed in, 400 GB of 1 TB free"), Mark(text: "It needs your sign-in", needsOwner: true), Mark(text: "It refused the sign-in", needsOwner: true)])
    check("the NAS's states", NasWords.nas(error: nil, paused: false) == Mark(text: "Working")
          && NasWords.nas(error: nil, paused: true) == Mark(text: "Automatic is paused: nothing new is searched for, started or copied")
          && NasWords.nas(error: "It did not answer", paused: true) == Mark(text: "It did not answer", needsOwner: true))
    let states = [ai(), ai(passed: false), ai(passed: nil)].map { NasWords.ai($0, now: now, calendar: newYork) }
    check("the AI's states", states.map { plain($0.text) } == ["example-model, answered on Sunday at 4:31 AM", "example-model, didn\u{2019}t pass its test", "Not connected"]
          && states.map(\.needsOwner) == [false, true, false], "\(states)")

    // The AI's message.
    let fake = Fake(), model = NasModel { fake }
    let message = NasMessage(id: 4, at: 0, title: "Fewer long ones?", text: ["One.", "Two."], titles: [.init(title: "Example Show", year: 2019, kind: "show")],
                             answers: ["Leave Them Out", "Keep Them"], seen: nil)
    func written(seen: Double? = nil) -> NasWriting {
        NasWriting(write: true, running: false, next: nil, message: NasMessage(id: message.id, at: 0, title: message.title, text: message.text, titles: message.titles,
                                                                               answers: message.answers, seen: seen))
    }
    fake.titles = both
    fake.writingNow = written()
    await model.refresh([.titles, .message])
    model.asking = .keep(both[0])
    await model.openUnseen()
    check("a message doesn't open over another dialog", model.asking == .keep(both[0]) && fake.calls.isEmpty)
    model.asking = nil
    await model.openUnseen()
    check("it opens by itself, and the NAS hears that it was seen", model.asking == .message(message) && fake.calls == ["message seen 4"])
    check("its titles are found on the NAS", model.title(for: message.titles[0]) == both[0])
    model.asking = nil
    await model.openUnseen()
    check("once, also when the NAS didn't hear it", model.asking == nil && model.unseen == nil && fake.calls.count == 1)

    model.asking = .message(message)
    await model.close(message)
    check("closing it says so to the NAS", model.asking == nil && fake.calls.last == "message close 4")
    model.asking = .message(message)
    fake.refuses["message answer"] = "it is closed already"
    await model.answer(message, "Keep Them")
    check("an answer that didn't arrive leaves it open and says why", model.asking == .message(message) && model.said?.text == "Your answer didn\u{2019}t arrive: it is closed already")
    fake.refuses = [:]
    await model.answer(message, "Keep Them")
    check("an answer is the button's words", model.asking == nil && fake.calls.last == "message answer 4 Keep Them")

    fake.forgetCalls()
    for lever in [NextLever.runRows, .runChoose, .runMessage] { await model.run(lever) }
    check("Run Now asks for that job", fake.calls == ["run rows", "run choose", "message now"])
    fake.refuses["run rows"] = "it is running already"
    await model.run(.runRows)
    check("and says why it didn't", model.said == .no("The rows weren\u{2019}t ordered: it is running already"))

    allTexts += ActivityWords.all + states.map(\.text) + [model.said!.text]
    allTexts += next(ai(), written(), trash(until: "2027-01-22")).flatMap { [$0.when, $0.what] }
    allTexts += [health(), health(sonarr: false), health(sonarr: false, streaming: true)].map { NasWords.sonarr($0).text }
    allTexts += [health(), health(login: false), health(blocked: true)].map { NasWords.seedbox($0).text }
}
