import AppKit
import SwiftUI

@MainActor func titleTests() async {
    func page(_ t: NasTitle, seasons: [NasSeason] = [], move: NasWay? = NasWay(to: "", why: "")) -> NasPage {
        NasPage(title: t, format: nil, seasons: seasons, move: move)
    }
    func season(_ number: Int, _ here: Int, _ of: Int) -> NasSeason { NasSeason(number: number, here: here, of: of, size: 43_000_000_000, format: nil) }
    func show(here: Int, of: Int) -> NasPage { page(Made.title("Example Show", year: 2019, film: false), seasons: [season(1, here, of)]) }
    func lead(_ p: NasPage) -> String {
        allTexts.append(NasWords.lead(p))
        return NasWords.lead(p)
    }
    func note(_ facts: [Fact]) -> [Fact] {
        allTexts += facts.flatMap { [$0.key, $0.text, $0.note] }
        return facts
    }
    func facts(_ p: NasPage, line: NasLine?, stage: String, followed: Bool = false, trash: NasTrash? = nil) -> [Fact] {
        note(NasWords.facts(p, line: line, stage: stage, followed: followed, trash: trash, now: testNow, calendar: testCalendar))
    }

    // Under its name.
    let movie = Made.title("Example Movie"), film = page(movie)
    check("a film", lead(film) == "It\u{2019}s in Plex.")
    check("a whole show", lead(show(here: 20, of: 20)) == "All 20 episodes are in Plex.")
    check("a show with gaps", lead(show(here: 18, of: 20)) == "18 of 20 episodes are in Plex.")
    check("one episode", lead(show(here: 1, of: 20)) == "1 of 20 episodes is in Plex." && lead(show(here: 1, of: 1)) == "Its one episode is in Plex.")
    let specials = page(Made.title("Example Show", film: false), seasons: [season(0, 2, 30), season(1, 10, 10), season(2, 0, 8), season(3, 8, 8)])
    check("specials aren't missed", lead(specials) == "18 of 26 episodes are in Plex.")
    check("a show whose episodes aren't known", lead(page(Made.title("Example Show", film: false))) == "It\u{2019}s in Plex.")
    check("the line under its name", NasWords.about(movie) == "2020 \u{00B7} Film" && NasWords.about(Made.title("Example Show", year: nil, film: false)) == "TV show")
    check("the seasons that are here", note(NasWords.seasons(specials)) == [Fact("Season 1", "10 of 10 episodes", "43 GB"), Fact("Season 3", "8 of 8 episodes", "43 GB"),
                                                                            Fact("Specials", "2 of 30 episodes", "43 GB")])
    check("one season says no more than the lead", NasWords.seasons(show(here: 18, of: 20)).isEmpty)

    // Whether it stays.
    let staying = film, made = page(Made.title("Example Movie", made: true))
    func visiting(_ keep: NasKeep? = nil, since: Double? = nil) -> NasTitle { Made.title("Example Movie", stays: false, keep: keep, since: since) }
    let moved = page(visiting(NasKeep(why: "moved", until: "2027-01-22")))
    check("what stays", facts(staying, line: nil, stage: "ask").first == Fact("Stays", "For good", "Nothing automatic takes it out", levers: [.stopKeeping]))
    check("one made here", facts(made, line: nil, stage: "ask").first == Fact("Stays", "For good", "You made this one, so it always stays", levers: []))
    check("one the owner moved", facts(moved, line: nil, stage: "ask").first == Fact("Visiting", "Until January 22 or longer", "You moved it here yourself", levers: [.keep]))
    check("one that visits", facts(page(visiting(since: epoch("2026-12-21"))), line: nil, stage: "auto").first
          == Fact("Visiting", "Since December 21", "It can leave when Magnet needs the room", levers: [.keep]))
    check("while nothing leaves by itself", facts(page(visiting()), line: nil, stage: "ask").first == Fact("Visiting", "For now", "It only leaves when you say yes", levers: [.keep]))
    check("one the owner is watching", facts(page(visiting(NasKeep(why: "watching", until: "2027-04-29"))), line: nil, stage: "auto").first
          == Fact("Stays", "Until April 29, 2027", "You\u{2019}re still watching it", levers: [.keep]))
    check("one kept with no end", facts(page(visiting(NasKeep(why: "kept", until: ""))), line: nil, stage: "auto").first
          == Fact("Stays", "For good", "Nothing automatic takes it out", levers: [.stopKeeping]))

    // A move that can't be.
    let two = "it lies in more than one folder"
    check("one that can't move to Visiting says why, without the lever", facts(page(movie, move: NasWay(to: "automated", why: two)), line: nil, stage: "ask").first
          == Fact("Stays", "For good", "Nothing automatic takes it out. It can\u{2019}t move to Visiting: it lies in more than one folder", levers: []))
    check("nor one that can't move to Staying", facts(page(visiting(), move: NasWay(to: "library", why: two)), line: nil, stage: "auto").first
          == Fact("Visiting", "For now", "It can leave when Magnet needs the room. It can\u{2019}t move to Staying: it lies in more than one folder", levers: []))
    check("a NAS that moves nothing offers no move out of the owner's folder", facts(page(movie, move: nil), line: nil, stage: "ask").first
          == Fact("Stays", "For good", "Nothing automatic takes it out", levers: []))
    check("but Keep needs no move", facts(page(visiting(), move: nil), line: nil, stage: "ask").first?.levers == [.keep])
    let queued = Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22"))
    check("a queued move can be taken back, though nothing else moves it now",
          facts(page(queued, move: NasWay(to: "automated", why: "a library move of it is not finished")), line: nil, stage: "ask").first
          == Fact("Visiting", "On its way there", "It stays there until January 22 or longer", levers: [.keep]))

    // On the week's list.
    let finished = page(visiting()), listed = Made.line(1, of: finished.title)
    check("one that waits for the owner's yes", facts(finished, line: listed, stage: "ask").first == Fact("Leaves", "When you say yes", "You finished it in March", needsOwner: true, levers: [.keep]))
    check("one that leaves by itself", facts(finished, line: Made.line(1, of: finished.title, due: epoch("2026-12-27")), stage: "auto").first
          == Fact("Leaves", "Sunday, December 27", "You finished it in March", needsOwner: true, levers: [.keep]))
    check("on the day itself", facts(finished, line: Made.line(1, of: finished.title, due: epoch("2026-12-23", hour: 20)), stage: "auto").first?.text == "Today")
    check("one that stays never leaves by itself", facts(staying, line: Made.line(1, of: movie, due: epoch("2026-12-27")), stage: "auto").first?.text == "When you say yes")
    check("a question about one that stays", facts(staying, line: Made.line(1, of: movie, state: "asked", side: "ask", why: "Nobody has played it for two years"), stage: "ask").first
          == Fact("Stays", "Can it leave?", "Nobody has played it for two years. Without your yes it stays", needsOwner: true, levers: [.letGo, .keepIt]))
    check("what the NAS said about it since is there too, before the owner's yes", facts(finished, line: Made.line(1, of: finished.title, said: "its files changed, so look at them again"), stage: "ask").first?.note
          == "You finished it in March. Its files changed, so look at them again")
    let leaving = facts(finished, line: Made.line(1, of: finished.title, state: "agreed"), stage: "ask", trash: Fake().trashNow)
    check("agreed, not begun", leaving.first == Fact("Leaves", "Now", "You finished it in March", levers: [.stop]) && !leaving.contains { $0.key == "Trash" })
    check("what the AI only practises isn't said", facts(finished, line: listed, stage: "paper").first?.key == "Visiting")

    // The other rows.
    func row(_ key: String, _ list: [Fact]) -> Fact? { list.first { $0.key == key } }
    check("the room it takes", row("Space", facts(film, line: nil, stage: "ask")) == Fact("Space", "43 GB on Disk3", "", levers: []))
    let folders = ["/queue/Disk3/Movies/Example Movie (2020)", "/queue/Disk2/movies-automated/Example Movie (2020)"]
    let inTwoFolders = Made.title("Example Movie", folders: folders)
    check("on two volumes", row("Space", facts(page(inTwoFolders), line: nil, stage: "ask")) == Fact("Space", "43 GB on Disk3 and Disk2", "In 2 folders", levers: []))
    check("a size nobody knows yet", row("Space", facts(page(Made.title("Example Movie", size: nil)), line: nil, stage: "ask"))?.text == "On Disk3")
    check("its files", row("Files", facts(film, line: nil, stage: "ask")) == Fact("Files", "Named and described", "", levers: [.again]))
    let series = show(here: 20, of: 20)
    check("a followed show has its episodes", row("Episodes", facts(series, line: nil, stage: "ask", followed: true)) == Fact("Episodes", "New ones come in as they air", "", levers: [.episodes]))
    check("another doesn't", row("Episodes", facts(series, line: nil, stage: "ask")) == nil)
    check("the Trash", facts(film, line: nil, stage: "ask", trash: NasTrash(days: 30, off: "", items: [])).last
          == Fact("Trash", "For one you don\u{2019}t want any more", "The Trash deletes it for good after 30 days", levers: [.trash]))
    check("which may be sooner for one that visits", facts(page(visiting()), line: nil, stage: "ask", trash: NasTrash(days: 30, off: "", items: [])).last?.note
          == "The Trash deletes it for good after 30 days, or sooner if its volume runs out of room")
    check("a NAS without the Trash says nothing about it", row("Trash", facts(film, line: nil, stage: "ask")) == nil)
    let going = NasTrashed(title: "Example Movie (2020)", from: movie.id, folder: nil, state: "moving", at: epoch("2026-12-23"), until: nil, why: "", bytes: 43)
    let onItsWay = facts(film, line: nil, stage: "ask", trash: NasTrash(days: 30, off: "", items: [going]))
    check("one on its way to the Trash", onItsWay.first == Fact("Leaves", "Now", "It\u{2019}s on its way to the Trash", levers: []) && row("Trash", onItsWay) == nil)

    // What the Trash's question adds.
    func minds(_ t: NasTitle, _ q: NasQuestion) -> [String] {
        allTexts += NasWords.minds(t, q)
        return NasWords.minds(t, q)
    }
    let question = NasQuestion.ask(confirm: "one", bytes: 43, warnings: ["This is your own upscale. Once it's deleted, it has to be made again."])
    check("one in two folders", minds(inTwoFolders, question).first == "It\u{2019}s in 2 folders, and every copy goes.")
    func named(_ folders: [String]) -> NasQuestion {
        NasQuestion(state: "ask", title: "Example Movie (2020)", bytes: 43, warnings: nil, confirm: "one", folders: folders.map { .init(folder: $0, bytes: 1) })
    }
    check("the NAS's own folders count", minds(inTwoFolders, named(inTwoFolders.folders)) == ["It\u{2019}s in 2 folders, and every copy goes."])
    check("a folder the list doesn't have with it is named", minds(movie, named(movie.folders + ["/queue/Disk2/Movies/Example Movie (2020)"]))
          == ["It\u{2019}s in 2 folders, and every copy goes.", "This folder has the same name and goes too: Disk2/Movies/Example Movie (2020)."])
    check("so is a copy that stays", minds(inTwoFolders, named([inTwoFolders.folders[0]])) == ["Its copy in \(inTwoFolders.folders[1].dropFirst(7)) stays."])
    check("then what the NAS warns of", minds(inTwoFolders, question).last == question.warnings?.last && minds(inTwoFolders, question).count == 2)
    check("one the owner is watching, first", minds(visiting(NasKeep(why: "watching", until: "2027-04-29")), question).first == "You\u{2019}re still watching it.")
    check("an ordinary one", minds(movie, .ask(confirm: "one", bytes: 43)).isEmpty)
    func asks(_ titles: [NasTitle]) -> [String] {
        let texts = [NasWords.trashAsk(titles), NasWords.trashWhat(titles), NasWords.askedAgain(titles)]
        allTexts += texts
        return texts
    }
    check("the question", Array(asks([movie]).prefix(2)) == ["Move Example Movie to the Trash?",
          "You keep this one. It leaves Plex right away. Its files stay in the Trash for 30 days, then they\u{2019}re deleted for good."])
    check("about one that visits", asks([visiting()])[1]
          == "It leaves Plex right away. Its files stay in the Trash for 30 days, then they\u{2019}re deleted for good, or sooner if its volume runs out of room.")
    check("one on its way to Visiting isn't kept", asks([queued])[1].hasPrefix("It leaves Plex right away."))
    check("about several", Array(asks([movie, visiting(), series.title]).prefix(2)) == ["Move these 3 titles to the Trash?",
          "They leave Plex right away. Their files stay in the Trash for 30 days, then they\u{2019}re deleted for good. What visits goes sooner if its volume runs out of room."])
    check("several that stay have their 30 days", asks([movie, series.title])[1] == "They leave Plex right away. Their files stay in the Trash for 30 days, then they\u{2019}re deleted for good.")
    check("several that visit don't", asks([visiting(), visiting()])[1].hasSuffix("deleted for good, or sooner if their volume runs out of room."))
    allTexts += [NasWords.keptByOwner, NasWords.trashShut]

    // The show the app follows.
    func followed(_ title: String, _ year: Int?, _ path: String?) -> AutoShow {
        var fields: [String: Any] = ["id": 7, "title": title]
        if let year { fields["year"] = year }
        if let path { fields["path"] = path }
        return try! JSONDecoder().decode(AutoShow.self, from: JSONSerialization.data(withJSONObject: fields))
    }
    let one = series.title
    check("a followed show is known by its folder's name", one.followed(in: [followed("Example Show (US)", 2019, "/tv/Example Show (2019)/")])?.id == 7)
    check("not by its title when the folder is another's", one.followed(in: [followed("Example Show", 2019, "/tv/Example Show Two (2019)")]) == nil)
    check("nor by a folder's name alone when the years differ",
          Made.title("Example Show", year: 2019, film: false, folders: ["/queue/Disk3/TV/Example Show"]).followed(in: [followed("Example Show", 1998, "/tv/Example Show")]) == nil)
    check("without a folder both title and year have to be the same", one.followed(in: [followed("Example Show", 2019, nil)])?.id == 7
          && one.followed(in: [followed("Example Show", 1998, nil)]) == nil && one.followed(in: [followed("Example Show", nil, nil)]) == nil)
    check("a film is no show", Made.title("Example Show", year: 2019).followed(in: [followed("Example Show", 2019, nil)]) == nil)

    // The page against the NAS.
    let fake = Fake(), model = NasModel { fake }
    fake.titles = [movie, visiting(), series.title]
    fake.weekNow = NasWeek(stage: "ask", leaving: [], asked: [Made.line(3, of: movie, state: "asked", side: "ask")])
    await model.refresh([.titles, .week, .trash])
    func levers(_ p: NasPage) -> Set<Lever> { Set(note(model.facts(for: p, followed: true, now: testNow, calendar: testCalendar)).flatMap(\.levers)) }
    check("with the Trash everything can be done", levers(film) == [.letGo, .keepIt, .again, .episodes, .trash])
    fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder the Trash is in", items: [])
    await model.refresh([.trash])
    check("with the Trash off nothing lets it leave, nor asks", !model.canLeave && levers(film) == [.stopKeeping, .again, .episodes], "\(levers(film))")
    check("and its row says why", model.facts(for: film, followed: false, now: testNow, calendar: testCalendar).last
          == Fact("Trash", "Nothing can go into the Trash now", "A Plex library reads the folder the Trash is in", levers: []))
    fake.answers404 = ["trash"]
    await model.refresh([.trash])
    check("nor without one", levers(film) == [.stopKeeping, .again, .episodes] && !model.facts(for: film, followed: false).contains { $0.key == "Trash" })
    fake.answers404 = []
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])

    // Its levers.
    check("a question is a line of the week's list", model.lineNow(of: movie)?.id == 3)
    fake.weekNow = NasWeek(stage: "paper", leaving: [Made.line(1, of: visiting())], asked: [])
    await model.refresh([.week])
    check("what the AI only practises isn't one", model.lineNow(of: visiting()) == nil)
    fake.forgetCalls()
    await model.pull(.keep, of: visiting())
    check("Keep", fake.calls == ["keep Example Movie true"])
    await model.pull(.stopKeeping, of: movie)
    check("Stop Keeping", fake.calls.last == "keep Example Movie false")
    await model.pull(.trash, of: movie)
    if case .trash(let plan)? = model.asking { check("Move to Trash only asks", plan.titles == [movie] && fake.calls.last == "trash in Example Movie (2020)") }
    else { check("Move to Trash only asks", false) }
    model.asking = nil
    await model.pull(.again, of: inTwoFolders)
    check("Do It Again names every folder", fake.calls.last == "describe Example Movie (2020), Example Movie (2020)")
    check("and says so", model.said == NasSaid(text: "Example Movie\u{2019}s files are being named and described again.", undo: nil, stays: true, bad: false) && model.busy.isEmpty)
    fake.refuses["describe"] = "the files are being moved now"
    await model.pull(.again, of: movie)
    check("or why not", model.said == .no("Example Movie can\u{2019}t be described again: the files are being moved now") && model.busy.isEmpty)
    allTexts += [model.said?.text ?? "", NasWords.again(movie), NasWords.unread("the NAS has no such title")]

    // Where the title of an open page is now.
    let open = NasOpen(id: movie.id, back: "Library")
    fake.titles = [movie, series.title]
    await model.refresh([.titles])
    check("the open title", model.title(from: open.id)?.id == movie.id)
    let there = Made.title("Example Movie", stays: false, keep: NasKeep(why: "moved", until: "2027-01-22"))
    fake.titles = [there]
    await model.refresh([.titles])
    check("one that moved is found in its new folder", model.title(from: open.id)?.id == there.id)
    let twin = Made.title("Example Movie", volume: "/queue/Disk2")
    fake.titles = [twin, there]
    await model.refresh([.titles])
    check("its own folder comes before another title of that name", model.title(from: open.id)?.id == there.id)
    fake.titles = []
    await model.refresh([.titles])
    check("one that left is in the list no more", model.titles != nil && model.title(from: open.id) == nil)

    // The page itself, in a window that is never on screen.
    let live = NasModel { fake }
    var windows: [NSWindow] = []
    func show(_ model: NasModel) {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 880, height: 680), styleMask: .borderless, backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: TitleView(model: model, automatic: AutomaticModel(), open: open))
        windows.append(window)
    }
    /// Lets the page do what it does: until `done`, or for as long as it could still do something it shouldn't.
    func settle(_ done: () -> Bool = { false }) async {
        for _ in 0..<40 where !done() {
            windows.last?.contentView?.layoutSubtreeIfNeeded()
            try? await Task.sleep(for: .milliseconds(25))
        }
    }
    func reads() -> Int { fake.reads["page"] ?? 0 }
    fake.pages = [movie.id: film, there.id: page(there)]
    live.open = open
    show(live)
    await settle { reads() == 1 }
    check("before there is a list the page is read and stays open", reads() == 1 && live.open == open)
    fake.titles = [movie]
    await live.refresh([.titles])
    await settle { reads() == 2 }
    await live.refresh([.titles])
    await settle()
    check("the same list again reads nothing", reads() == 2, "\(reads())")
    fake.titles = [Made.title("Example Movie", last: epoch("2026-12-23"))]
    await live.refresh([.titles])
    await settle { reads() == 3 }
    check("a change to the title reads its page again", reads() == 3)
    fake.titles = [there]
    await live.refresh([.titles])
    await settle { reads() == 4 }
    await settle()
    check("a title that moved keeps its page", reads() == 4 && live.open == open)
    fake.fails = ["page"]
    live.again = .milliseconds(50)
    live.watch([.titles])
    fake.titles = [Made.title("Example Movie", stays: false, last: epoch("2026-12-24"))]
    await live.refresh([.titles])
    await settle { reads() >= 7 }
    let tried = reads()
    check("a page that couldn't be read tries again by itself", tried >= 7, "\(tried)")
    fake.fails = []
    await settle { reads() > tried }
    await settle()
    let after = reads()
    await settle()
    check("until it can be read", after > tried && reads() == after)
    live.watch([])
    fake.titles = []
    fake.reading = true
    await live.refresh([.titles])
    await settle()
    check("a half-read list closes nothing", live.open == open)
    fake.reading = false
    await live.refresh([.titles])
    await settle { live.open == nil }
    check("one that left closes its page", live.open == nil)
}
