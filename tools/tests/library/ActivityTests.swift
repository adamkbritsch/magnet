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
               episode: Int? = nil, formats: [String]? = nil, folder: String? = nil) -> AutoActivity {
        let cut = message.range(of: ": ")
        return AutoActivity(id: id, at: at, kind: kind, hash: nil, message: message, detail: cut.map { String(message[$0.upperBound...]) } ?? message,
                            subject: cut.map { String(message[..<$0.lowerBound]) }, seriesId: series == nil ? nil : 7, series: series, season: season,
                            episode: episode, episodeTitle: nil, formats: formats, upgrade: nil, folder: folder)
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
    // Two titles of one name.
    let twins = [Made.title("Twice Told", year: 1990), Made.title("Twice Told", year: 2020)]
    let unsure = days([event(3, "2026-12-22T21:00:00Z", "Twice Told: put back"), event(2, "2026-12-22T20:00:00Z", "Twice Told: in the Trash until 22 January 2027"),
                       event(1, "2026-12-22T19:00:00Z", kind: "move", "Twice Told (1990): moved to Disk2")], twins)[0].stories
    check("a name that fits two titles opens neither and isn't one story", unsure.map(\.name) == ["Twice Told", "Twice Told", "Twice Told (1990)"]
          && unsure.map(\.titleID) == [nil, nil, twins[0].id] && unsure[0].lines.map(\.text) == ["Put back"], "\(unsure)")
    let sure = days([event(4, "2026-12-22T22:00:00Z", "Twice Told: put back", folder: twins[1].id), event(3, "2026-12-22T21:00:00Z", "Twice Told: put back", folder: twins[0].id),
                     event(2, "2026-12-22T20:00:00Z", "Twice Told: in the Trash until 22 January 2027", folder: twins[1].id)], twins)[0].stories
    check("the title's folder says which", sure.map(\.titleID) == [twins[1].id, twins[0].id] && sure[0].lines.count == 2, "\(sure)")
    let left = days([event(2, "2026-12-22T21:00:00Z", "Example Show: The Second Part: deleted for good", folder: "/queue/Disk2/Movies/Example Show The Second Part (1999)"),
                     event(1, "2026-12-22T20:00:00Z", "Example Show: The Second Part: put back")], both)[0].stories
    check("one in a folder that is gone isn't another of its name", left.map(\.titleID) == [nil, both[1].id], "\(left)")
    let old = days([event(2, "2026-12-22T21:00:00Z", "Example Show: The Second Part: put back", folder: both[1].id),
                    event(1, "2026-12-22T20:00:00Z", "Example Show: The Second Part (2021): moved to Disk2")], both)[0].stories
    check("a line from before the folders belongs to the same story", old.count == 1 && old[0].titleID == both[1].id && old[0].lines.count == 2, "\(old)")
    // The NAS names a title by its folder, where a dash stands for a colon.
    let dashed = Made.title("Example Voyage: Home", year: 1994, folders: ["/queue/Media/Movies/Example Voyage - Home (1994)"])
    let byFolder = days([event(2, "2026-12-22T21:00:00Z", kind: "move", "Example Voyage - Home (1994): moved to Media"),
                         event(1, "2026-12-22T20:00:00Z", "Example Voyage: Home: put back")], [dashed] + both)[0].stories
    check("a title goes by its folder's name too, and has its own", byFolder.count == 1 && byFolder[0].titleID == dashed.id
          && byFolder[0].name == "Example Voyage: Home (1994)" && byFolder[0].lines.count == 2, "\(byFolder)")
    let twice = [Made.title("One Example", year: 1990, folders: ["/queue/Media/Movies/One (1990)"]), Made.title("Another Example", year: 1990, folders: ["/queue/Disk2/Movies/One (1990)"])]
    check("a folder's name that two titles have opens neither", days([event(1, "2026-12-22T21:00:00Z", "One (1990): put back")], twice)[0].stories.map(\.titleID) == [nil])
    let paths = days([event(3, "2026-12-22T21:00:00Z", kind: "nfo_mismatch", "\(dashed.id)/Example Voyage - Home (1994) [1080p].mkv: the name says WEB; the .nfo says BluRay"),
                      event(2, "2026-12-22T20:00:00Z", kind: "nfo_needs_folder", "/queue/Media/Movies/Example Shorts: holds several films"),
                      event(1, "2026-12-22T19:00:00Z", "/queue/Media/magnet-trash/Gone Example (1998): deleted for good")], [dashed])[0].stories
    check("a title is never called by a path", paths.map(\.name) == ["Example Voyage: Home (1994)", "Example Shorts", "Gone Example (1998)"]
          && paths.map(\.titleID) == [dashed.id, nil, nil] && paths[0].lines.map(\.text) == ["The name says WEB; the .nfo says BluRay"], "\(paths)")

    // Lines the NAS writes for itself.
    func said(_ kind: String, _ message: String) -> String { days([event(1, "2026-12-22T21:00:00Z", kind: kind, message)], [dashed])[0].stories.map { "\($0.name): \($0.lines.map(\.text))" }.joined() }
    for (words, text) in [("new names for its files moved", "Its files have new names"), ("library move moved", "Moved in the library"),
                          ("move to the Trash moved", "Moved to the Trash"), ("way back from the Trash moved", "Back from the Trash"),
                          ("library move moved -- its pictures may not be yours", "Moved in the library: its pictures may not be yours"),
                          ("new names for its files refused -- it is playing", "New names for its files refused: it is playing"), ("moved to Disk2", "Moved to Disk2")] {
        let line = said("move", "Example Movie: \(words)")
        check("what became of a move: \(text)", line == "Example Movie: [\"\(text)\"]", line)
    }
    // One that has left is in no list of titles any more.
    let hasLeft = event(2, "2026-12-22T21:00:00Z", "Example Show: The Second Part: deleted for good", folder: "/queue/Disk2/Movies/Example Show - The Second Part (2021)")
    let since = days([hasLeft], [both[0]])[0].stories
    check("one that has left is named as its folder is", since.map(\.name) == ["Example Show: The Second Part"] && since[0].titleID == nil && since[0].lines.map(\.text) == ["Deleted for good"], "\(since)")
    let departed = [NasGone(title: "Example Show: The Second Part", year: 2021, kind: "movie", at: 1, by: "you", why: "")]
    func told(_ message: String, _ gone: [NasGone]) -> [DayStory] {
        ActivityDays.days([event(1, "2026-12-22T21:00:00Z", message)], titles: [both[0]], gone: gone, now: now, calendar: newYork)[0].stories
    }
    let one = told("Example Show: The Second Part (2021): deleted for good", departed)
    check("or as Offloaded has it", one.map(\.name) == ["Example Show: The Second Part (2021)"] && one[0].titleID == nil && one[0].lines.map(\.text) == ["Deleted for good"], "\(one)")
    let here = told("Example Show: put back", [NasGone(title: "Example Show", year: 2019, kind: "show", at: 1, by: "you", why: "")])
    check("one of that name that is on the NAS still opens", here[0].titleID == both[0].id)

    let split = days((1...3).map { event($0, "2026-12-22T2\($0):00:00Z", kind: "nfo_held_split", dashed.id) }.reversed(), [dashed])[0].stories
    check("what the NAS notes every hour is said once, with its last time", split.count == 1 && split[0].name == "Example Voyage: Home (1994)" && split[0].titleID == dashed.id
          && split[0].lines == [DayLine(time: ActivityDays.time(at("2026-12-22T23:00:00Z"), newYork), text: "In more than one folder, so it isn\u{2019}t described yet")], "\(split)")
    check("a name that stays", said("nfo_name", "\(dashed.id)/Example Voyage - Home (1994).mkv has its name already") == "Example Voyage: Home (1994): [\"Example Voyage - Home (1994).mkv has its name already\"]"
          && said("nfo_name", "\(dashed.id)/a.mkv keeps its name: nothing says what it is") == "Example Voyage: Home (1994): [\"a.mkv keeps its name: nothing says what it is\"]",
          said("nfo_name", "\(dashed.id)/a.mkv keeps its name: nothing says what it is"))
    check("a file that is gone", said("nfo_missing", "\(dashed.id)/a.mkv") == "Example Voyage: Home (1994): [\"a.mkv isn\u{2019}t on the NAS any more\"]", said("nfo_missing", "\(dashed.id)/a.mkv"))
    let leftFolder = "/queue/Media/Movies/Gone Example (1998)"
    check("a subtitle or a description of one that has left", ["a.en.srt", "a.idx", "a.nfo"].allSatisfy { said("nfo_missing", "\(leftFolder)/\($0)") == "Gone Example (1998): [\"\($0) isn\u{2019}t on the NAS any more\"]" },
          said("nfo_missing", "\(leftFolder)/a.en.srt"))
    check("a folder with a dot in its name is no file", said("nfo_held_split", "/queue/Media/Movies/Example Inc. Vol.2") == "Example Inc. Vol.2: [\"In more than one folder, so it isn\u{2019}t described yet\"]",
          said("nfo_held_split", "/queue/Media/Movies/Example Inc. Vol.2"))
    check("of one that has left too", said("nfo_missing", "\(leftFolder)/b.mkv") == "Gone Example (1998): [\"b.mkv isn\u{2019}t on the NAS any more\"]", said("nfo_missing", "\(leftFolder)/b.mkv"))
    let files = days([4, 3, 2, 1].map { event($0, "2026-12-22T2\($0 % 3):0\($0):00Z", kind: "nfo_missing", "\(dashed.id)/\($0 % 2 == 0 ? "a" : "b").mkv") }, [dashed]).flatMap(\.stories)
    check("each file has its line, and each line is there once", files.count == 1 && Set(files[0].lines.map(\.text)) == ["a.mkv isn\u{2019}t on the NAS any more", "b.mkv isn\u{2019}t on the NAS any more"]
          && files[0].lines.count == 2, "\(files)")
    check("what the NAS only notes for itself isn't there", days([event(2, "2026-12-22T21:00:00Z", kind: "nfo_note_unused", "a move note queued nothing: /a to /b"),
                                                                  event(1, "2026-12-22T20:00:00Z", kind: "nfo_evidence_dropped", "\(dashed.id): no link 0123 for its finding")], [dashed]).isEmpty)
    check("following a show isn't cut at its colon", said("follow", "following Example Trek: New Worlds (new episodes only) in /tv3/Example Trek - New Worlds (2022)")
          == "Automatic: [\"Following Example Trek: New Worlds (new episodes only)\"]", said("follow", "following Example Trek: New Worlds (new episodes only)"))
    let again = days([event(2, "2026-12-22T21:00:00Z", kind: "move", "Example Movie: library move moved"), event(1, "2026-12-22T20:00:00Z", kind: "move", "Example Movie: library move moved")])[0].stories
    check("two moves are two lines", again[0].lines.count == 2)
    check("days come newest first", trashed.map(\.day) == ["Tuesday", "Monday"])
    check("what is about no title is Automatic's", trashed[1].stories[0].name == "Automatic" && trashed[1].stories[0].lines[0].text == "Seedbox login saved")

    let mixed = threeOfOneEpisode + [event(8, "2026-12-21T19:00:00Z", kind: "refused", "Some.Release: not copied -- it is no video"),
                                     event(9, "2026-12-21T18:00:00Z", kind: "sort_failed", "Another.Release: the copy did not finish -- no room")]
    check("only what reached the library", days(mixed, [], .library).flatMap(\.stories).map(\.name) == ["Example Show, S01E05"])
    check("only what was refused", days(mixed, [], .refused).flatMap(\.stories).map(\.name) == ["Some.Release"])
    check("only the problems", days(mixed, [], .problems).flatMap(\.stories).map(\.name) == ["Another.Release"])
    func problem(_ kind: String, _ message: String) -> Bool { !days([event(1, "2026-12-22T21:00:00Z", kind: kind, message)], [], .problems).isEmpty }
    let wrong = [("move", "Example: Movie: library move failed -- a file is open"), ("move", "Example Movie: new names for its files rolled back -- Plex lost it"),
                 ("move", "Example Movie: move to the Trash refused -- it is playing"), ("move", "Example Movie: not moved to Disk2 -- there is no room"),
                 ("trash", "Example Movie: a file is open"), ("trash", "Disk2 has less than 50 GB free, and nothing that is still in its Trash can be deleted early")]
    let fine = [("move", "Example: Movie: library move moved"), ("move", "Example Movie: moved to Disk2"), ("move", "Example Movie: copy to Disk2 stopped"), ("trash", "Example: Movie: put back"),
                ("trash", "Example Movie: in the Trash until 22 January 2027"), ("trash", "Example Movie: deleted from the Trash early to make room for Another Example"), ("trash", "Example Movie: deleted for good")]
    check("a move, a way to the Trash or a deletion that failed is one", wrong.allSatisfy(problem), "\(wrong.filter { !problem($0.0, $0.1) })")
    check("one that went well isn't", !fine.contains(where: problem), "\(fine.filter(problem))")
    let notes = ["copy-1", "organize-review", "library-move-3", "nfo-split-1"].map { AutoAttention(key: $0, title: "", detail: "") }
    check("the notes that no other page has are in Activity", AutoAttention.onlyInActivity(notes).map(\.key) == ["library-move-3", "nfo-split-1"])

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
    let sorted = next(ai(), NasWriting(write: true, running: true, next: nil, message: nil), trash(until: "2026-12-25"))
    check("the soonest comes first", sorted.map { plain($0.when) } == ["Now", "Tomorrow, 3:30 AM", "Friday", "Sunday"], "\(sorted)")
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
    let second = Made.title(both[0].title, year: both[0].year, film: both[0].film, volume: "/queue/Media")
    fake.titles = [second] + both
    await model.refresh([.titles])
    check("of two with the same name and year, neither is the one it means", model.title(for: message.titles[0]) == nil)
    check("but either has its picture", model.picture(for: message.titles[0]) == second)
    fake.titles = both
    await model.refresh([.titles])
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

    // Answers that get lost, and those that came too late.
    func start(_ call: String) async {
        fake.writingNow = written(seen: 1)
        await model.refresh([.message])
        (model.said, model.asking, fake.loses) = (nil, .message(message), [call])
    }
    func unclear(_ what: String) -> NasSaid { .no("The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether \(what).") }
    await start("message answer")
    await model.answer(message, "Keep Them")
    check("an answer whose own answer got lost isn't clear yet", model.asking == .message(message) && model.said == unclear("your answer arrived"), model.said?.text ?? "nothing")
    fake.writingNow = NasWriting(write: true, running: false, next: nil, message: nil)
    await model.refresh([.message])
    check("once the NAS doesn't wait for one any more, the message closes", model.asking == nil && model.said == .good("Your answer arrived."), model.said?.text ?? "nothing")
    await start("message close")
    await model.close(message)
    check("nor is a Close", model.asking == nil && model.said == unclear("your AI\u{2019}s message is closed"), model.said?.text ?? "nothing")
    fake.writingNow = NasWriting(write: true, running: false, next: nil, message: nil)
    await model.refresh([.message])
    check("until it is gone", model.said == .good("Your AI\u{2019}s message is closed."), model.said?.text ?? "nothing")
    await start("")
    fake.refuses["message answer"] = "it is answered already"
    await model.answer(message, "Keep Them")
    check("one that is answered already is no failure", model.asking == nil && model.said == nil, model.said?.text ?? "nothing")
    for why in ["it is answered already", "it is closed already"] {
        await start("")
        fake.refuses["message close"] = why
        await model.close(message)
        check("nor one that needs no Close any more: \(why)", model.asking == nil && model.said == nil, model.said?.text ?? "nothing")
    }
    await start("")
    fake.writingNow = NasWriting(write: true, running: false, next: nil, message: nil)
    await model.refresh([.message])
    check("a message that was answered on another Mac closes here too", model.asking == nil)
    fake.refuses = [:]
    fake.deciderNow = ai()
    await model.refresh([.decider])
    fake.loses = ["run rows"]
    await model.run(.runRows)
    check("a Run Now without an answer isn't clear yet", model.said == unclear("your rows are being ordered"), model.said?.text ?? "nothing")
    fake.deciderNow = ai(running: true)
    await model.refresh([.decider])
    check("until it runs", model.said == .good("Your rows are being ordered."), model.said?.text ?? "nothing")
    (fake.loses, fake.writingNow, model.said) = ([], written(seen: 1), nil)
    await model.refresh([.message])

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
