import SwiftUI

/// A title of the NAS's library in Files: its page, and its two homes.
@MainActor func testFilesHomes() {
    func entry(_ path: String) -> Entry { Entry(name: (path as NSString).lastPathComponent, path: path, isDir: true, size: nil, mtime: nil) }
    func category(_ name: String, _ kind: String, _ folders: [String], automated: Bool = false, _ label: String) -> FileTags.Category {
        .init(name: name, kind: kind, folders: folders, removeAfter: false, automated: automated, label: label)
    }
    let staying = category("Movies", "movies", ["/queue/Disk3/Movies", "/queue/Disk2/Movies"], "Movies\u{00A0}- Staying")
    let visiting = category("movies-automated", "movies", ["/queue/Disk3/movies-automated"], automated: true, "Movies\u{00A0}- Visiting")
    let tv = category("TV", "tv", ["/queue/Disk3/TV"], "TV\u{00A0}- Staying")
    let tvVisiting = category("tv-automated", "tv", ["/queue/Disk3/tv-automated"], automated: true, "TV\u{00A0}- Visiting")

    // MARK: Behind it: the store of the Library page
    let nas = Fake()
    let guest = Made.title("Example Two", year: 2021, stays: false), owned = Made.title("Old Example", year: 2014)
    let away = Made.title("Far Example", year: 2011, volume: "/queue/Disk2")
    let show = Made.title("Quiet Bay", year: nil, film: false, stays: false)
    let split = Made.title("Glass Ferry", year: nil, film: false, stays: false, folders: ["/queue/Disk3/tv-automated/Glass Ferry", "/queue/Disk2/tv-automated/Glass Ferry"])
    let own = Made.title("Made Example", year: 2019, made: true)
    nas.titles = [guest, owned, away, show, split, own]
    for t in nas.titles { nas.pages[t.id] = NasPage(title: t, format: nil, seasons: [], move: NasWay(to: t.stays ? "automated" : "library", why: "")) }
    let kept = (FilesHooks.nasTitle, FilesHooks.showNasTitle, FilesHooks.canMoveNasTitle, FilesHooks.keepNasTitle, FileTags.shared.library)
    defer {
        (FilesHooks.nasTitle, FilesHooks.showNasTitle, FilesHooks.canMoveNasTitle, FilesHooks.keepNasTitle) = (kept.0, kept.1, kept.2, kept.3)
        FileTags.shared.setLibrary(kept.4)
        FileTags.sent = [:]
    }
    var closed = 0, reached = true
    let model = NasModel(service: { reached ? nas : nil })
    FilesHooks.connect(nas: model) { closed += 1 }
    check("before the store has read its titles there are none", FilesHooks.nasTitle?(guest.id) == nil)
    wait { await model.refresh([.titles]) }

    // MARK: Which way it moves
    let season = entry(show.id + "/Season 1")
    check("a title's folder moves by Keep, not by the relay", FileTags.way(for: entry(guest.id), to: staying) == .keep(true))
    check("into Visiting is Stop Keeping", FileTags.way(for: entry(owned.id), to: visiting) == .keep(false))
    check("a show's too", FileTags.way(for: entry(show.id), to: tv) == .keep(true))
    check("a season inside a title's folder is moved as before", FileTags.way(for: season, to: tv) == .relay)
    check("a film's folder into TV is moved as before", FileTags.way(for: entry(guest.id), to: tv) == .relay)
    check("so is one that is in that home already", FileTags.way(for: entry(owned.id), to: staying) == .relay)
    check("and one whose volume doesn't have the other home", FileTags.way(for: entry(away.id), to: visiting) == .relay)
    check("and a folder of a title that lies in several", FileTags.way(for: entry(split.id), to: tv) == .relay
          && FileTags.way(for: entry(split.folders[1]), to: tv) == .relay)
    let two = category("Movies", "movies", ["/queue/Disk3/Movies", "/queue/Disk3/Films"], "Movies")
    check("and one with two folders to choose from", FileTags.way(for: entry(guest.id), to: two) == .relay)
    reached = false
    check("without Automatic everything is as before, and nothing has a page", FileTags.way(for: entry(guest.id), to: staying) == .relay && FileTags.title(at: guest.id) == nil)
    reached = true

    // MARK: Whether it can go, which the NAS knows
    let nowhere = FakeRelay().store().nasBackend
    func settled(_ t: NasTitle, _ c: FileTags.Category) -> String {
        var got = ""
        wait {
            switch await FileTags.settled(FileTags.way(for: entry(t.id), to: c), for: entry(t.id), on: nowhere) {
            case .success(let way): got = "\(way)"
            case .failure(let no): got = no.message
            }
        }
        return got
    }
    func page(of t: NasTitle, _ move: NasWay?) { nas.pages[t.id] = NasPage(title: t, format: nil, seasons: [], move: move) }
    check("one that can go goes", settled(guest, staying) == "keep(true)", settled(guest, staying))
    page(of: guest, NasWay(to: "library", why: "a folder of that name is already where it would go"))
    check("one that can\u{2019}t says why before anything is asked", settled(guest, staying) == "Example Two (2021) can\u{2019}t move: a folder of that name is already where it would go", settled(guest, staying))
    page(of: guest, nil)
    check("a NAS that moves no titles leaves it to the relay", settled(guest, staying) == "relay", settled(guest, staying))
    nas.pages[guest.id] = nil
    check("so does one that doesn\u{2019}t know it any more", settled(guest, staying) == "relay", settled(guest, staying))
    nas.fails = ["page"]
    check("but one that doesn\u{2019}t answer moves nothing", settled(guest, staying) == "Example Two (2021) can\u{2019}t move: The NAS did not answer in time.", settled(guest, staying))
    nas.fails = []
    page(of: guest, NasWay(to: "library", why: ""))
    page(of: guest, NasWay(to: "library", why: "a move of it hasn\u{2019}t ended"))
    nas.trashNow = NasTrash(days: 30, off: "", items: [NasTrashed(title: guest.title, from: guest.id, folder: nil, state: "moving", at: 0, until: nil, why: "", bytes: 1)])
    wait { await model.refresh([.trash]) }
    check("one that waits for the Trash can still be kept", settled(guest, staying) == "keep(true)", settled(guest, staying))
    nas.trashNow = NasTrash(days: 30, off: "", items: [])
    wait { await model.refresh([.trash]) }
    page(of: guest, NasWay(to: "library", why: ""))
    check("one that was made here stays", settled(own, visiting) == "You made Made Example (2019), so it always stays", settled(own, visiting))

    let library = FileTags.Library(categories: [staying, visiting, tv, tvVisiting], shows: [
        .init(id: 7, title: "Quiet Bay", year: nil, folder: show.id, following: true),
        .init(id: 9, title: "Sky Hook", year: nil, folder: "/queue/Disk3/tv-automated/Sky Hook", following: true)], automatic: "tv-sonarr", free: [:], copies: [:])
    FileTags.shared.setLibrary(library)
    check("Move\u{2026} into the other home is the same", FileTags.way(for: entry(guest.id), into: "/queue/Disk3/Movies") == .keep(true))
    check("into a folder inside it is not, nor on another volume, nor anywhere else", ["/queue/Disk3/Movies/Box", "/queue/Disk2/Movies", "/queue/Disk3/Other"]
        .allSatisfy { FileTags.way(for: entry(guest.id), into: $0) == .relay })

    // MARK: What it says
    check("the question says for how long", FileTags.stay(true) == "It stays for good from then on."
          && FileTags.stay(false) == "From then on it\u{2019}s visiting, for at least a month.")
    check("also of several", FileTags.stay(true, 2) == "They stay for good from then on."
          && FileTags.stay(false, 2) == "From then on they\u{2019}re visiting, for at least a month.")
    let asked = RecategoryText.text(entry: entry(guest.id), plan: .init(moves: [.init(entry: entry(guest.id), dest: "/queue/Disk3/Movies")], show: nil),
                                    category: staying, folder: "/queue/Disk3/Movies", keeps: true)
    check("in the Category question, where the whole folder goes",
          asked == "It moves to Disk3\u{2019}s Movies folder, on the same volume, so nothing is copied. It stays for good from then on.", asked)
    func home(_ items: [Entry], _ to: String = "/queue/Disk3/Movies") -> FileTags.Home {
        var got = FileTags.Home()
        wait { got = await FileTags.home(items, into: to, on: nowhere) }
        return got
    }
    let note = FilesAsk.move([entry(guest.id)], to: "/queue/Disk3/Movies", from: "/queue/Disk3/movies-automated", sameVolume: true, home: home([entry(guest.id)]))
    check("and in Move\u{2026}", note == "Same volume, so nothing is copied. It stays for good from then on.", note)
    check("which says it of several only when it is true of all", home([entry(guest.id), entry("/queue/Disk3/movies-automated/loose.mkv")]) == FileTags.Home())
    let never = FilesAsk.move([entry(own.id)], to: "/queue/Disk3/movies-automated", from: "/queue/Disk3/Movies", sameVolume: true, home: home([entry(own.id)], "/queue/Disk3/movies-automated"))
    check("and why it can\u{2019}t be, instead", never == "You made Made Example (2019), so it always stays", never)

    // MARK: Its page
    check("the page's name", FileTags.pageLabel(film: true) == "Show Movie Page" && FileTags.pageLabel(film: false) == "Show Page")
    func page(_ path: String, _ kind: BackendKind = .nas) -> FileTags.Page? { FileTags.shared.page(for: entry(path), on: kind) }
    check("a film has a page", page(guest.id) == .title(guest.id, film: true))
    check("so has what is inside a title's folder", page(season.path) == .title(season.path, film: false))
    check("a followed show the store doesn't have opens the page it has today", page("/queue/Disk3/tv-automated/Sky Hook") == .show(9))
    check("anything else has none", page("/queue/Disk3/Movies") == nil && page("/queue/Disk3/Movies/Unknown (2000)") == nil && page("/queue/Disk3") == nil)
    check("a torrent of a show opens the same page", page("/seedbox/downloads/TV/Quiet.Bay.S01E01.1080p", .seedbox) == .title(show.id, film: false))
    model.said = .no("Old Example is busy now.")
    FilesHooks.showNasTitle?(season.path)
    check("it opens over a show's page, with a way back to Files, and says nothing about another title", model.open == NasOpen(id: show.id, back: "Files") && model.said == nil && closed == 1, "\(String(describing: model.open))")
    model.open = nil
    FilesHooks.showNasTitle?("/queue/Disk3/Movies/Unknown (2000)")
    check("and not for a title that is gone", model.open == nil)

    // MARK: What is offered
    let master = entry(own.id)
    check("a title that was made here isn't offered Visiting", FileTags.offered(library, for: master, current: staying, made: true) == [tv]
          && FileTags.offered(library, for: master, current: staying, made: false).contains(visiting))
    check("the store says which", FilesHooks.nasTitle?(own.id)?.made == true && FilesHooks.nasTitle?(guest.id)?.made == false)

    // MARK: The move itself
    func keep(_ path: String, _ stays: Bool) -> FilesHooks.NasKept? {
        var got: FilesHooks.NasKept?
        wait { got = await FilesHooks.keepNasTitle?(path, stays) }
        return got
    }
    nas.waits = "its move to your own folder is queued"
    let yes = keep(guest.id, true)
    check("the NAS is asked once, and its answer is said", nas.calls == ["keep Example Two true"] && yes?.done == true
          && yes?.said == "Example Two stays from now on: its move to your own folder is queued.", "\(nas.calls) \(String(describing: yes))")
    nas.refuses = ["keep": "it is being played"]
    let no = keep(owned.id, false)
    check("a no has its reason", no?.done == false && no?.said == "Old Example can\u{2019}t move: it is being played", "\(String(describing: no))")
    nas.refuses = [:]
    nas.forgetCalls()
    let gone = keep("/queue/Disk3/Movies/Unknown (2000)", true)
    check("a title that is gone meanwhile isn't asked for", nas.calls.isEmpty && gone?.done == false && gone?.said.isEmpty == false, "\(String(describing: gone))")
    reached = false
    check("nothing is asked while Automatic isn't set up", keep(guest.id, true)?.done == false && nas.calls.isEmpty)
    reached = true
    nas.holds = ["titles"]
    var late: FilesHooks.NasKept?
    let asking = Task { late = await FilesHooks.keepNasTitle?(guest.id, true) }
    wait { await nas.reached("titles") }
    model.said = .no("Old Example is busy now.")
    nas.letGo("titles")
    wait { await asking.value }
    check("what is said about another title meanwhile isn't its answer", late?.done == true && late?.said.hasPrefix("Example Two stays") == true, "\(String(describing: late))")

    // MARK: Once it is there
    let relay = FakeRelay()
    let backend = relay.store().nasBackend
    let homes = (from: "/queue/Disk3/movies-automated", to: "/queue/Disk3/Movies"), film = FakeRelay.Item(name: "Example Two (2021)", size: nil, mtime: nil)
    func arrives(_ pauses: [Double] = [0.01, 0.01], while going: @escaping @MainActor () -> Bool = { true }) -> Bool {
        var came = false
        wait { came = await FileTags.arrives(film.name, in: homes.to, from: homes.from, on: backend, after: pauses, while: going) }
        return came
    }
    relay.folders = [homes.from: [film], homes.to: []]
    check("the lists wait until the NAS has moved it, not longer than told", !arrives())
    relay.folders[homes.to] = [film]
    check("another one of that name isn't it, while its own is still there", !arrives())
    func back() -> FileTags.Way? {
        var way: FileTags.Way?
        FileTags.sent = [guest.id: homes.to + "/" + film.name]
        wait { way = try? await FileTags.settled(.keep(false), for: entry(homes.to + "/" + film.name), on: backend).get() }
        FileTags.sent = [:]
        return way
    }
    check("so sending that one on isn't about the title", back() == .relay, "\(String(describing: back()))")
    relay.folders[homes.from] = []
    check("then it is there", arrives())
    check("and sending it on is", back() == .keep(false), "\(String(describing: back()))")
    let before = relay.answers.count
    check("and nobody looks any more once it was sent back", !arrives(while: { false }) && relay.answers.count == before)

    // MARK: Several at once
    check("one answer is said as it is", FileTags.said(["A stays from now on."], stays: true) == "A stays from now on.")
    check("several are counted", FileTags.said(["A.", "B."], stays: true) == "2 titles stay from now on."
          && FileTags.said(["A.", "B."], stays: false) == "2 titles are moving to Visiting. They stay there for at least a month.")
    check("none says nothing", FileTags.said([], stays: true) == nil)

    // MARK: The whole way, in Files
    let s = Stage(right: homes.from) { r in
        r.folders["/queue/Disk3"] = [.init(name: "Movies", size: nil, mtime: nil), .init(name: "movies-automated", size: nil, mtime: nil)]
        r.folders[homes.from] = [film, .init(name: "Loose (2001)", size: nil, mtime: nil)]
        r.folders[homes.to] = [.init(name: "Old Example (2014)", size: nil, mtime: nil), .init(name: "Made Example (2019)", size: nil, mtime: nil)]
        for f in [homes.from + "/Example Two (2021)", homes.from + "/Loose (2001)", homes.to + "/Old Example (2014)", homes.to + "/Made Example (2019)", homes.to + "/Example Two (2021)", homes.from + "/Old Example (2014)"] { r.folders[f] = [] }
    }
    let files = ShuttleView(stores: s.stores, inTitlebar: false, gutter: false, paneAxis: .horizontal, onTogglePane: {}, onToggleShuttle: {}, onSettings: {})
    let loose = entry(homes.from + "/Loose (2001)")
    func move(_ items: [Entry], _ to: String) -> String {
        nas.forgetCalls()
        wait { await files.moveEach(items, into: to, pane: s.stores.dest, tree: s.stores.destTree) }
        return s.stores.store.toast?.text ?? ""
    }
    wait { await model.refresh([.titles]) }
    nas.waits = "its move to your own folder is queued"
    page(of: owned, NasWay(to: "automated", why: "it holds 2 subtitle tracks"))
    let none = move([loose, entry(owned.id)], homes.from)
    check("one of several that can't go is said before any of them moves", none == "Old Example (2014) can\u{2019}t move: it holds 2 subtitle tracks" && s.relay.moved.isEmpty && nas.calls.isEmpty,
          "\(none) \(s.relay.moved) \(nas.calls)")
    s.stores.favorites.addPath(guest.id)
    let both = move([loose, entry(guest.id)], homes.to)
    check("a title goes by the NAS and what isn't one by the relay, and both are said", s.relay.moved == [loose.path + " > " + homes.to] && nas.calls == ["keep Example Two true"]
          && both.contains("Moved") && both.hasSuffix("Example Two stays from now on: its move to your own folder is queued."), "\(both) \(s.relay.moved) \(nas.calls)")
    let there = entry(homes.to + "/" + film.name)
    check("nothing follows it before it is there", s.stores.favorites.contains(guest.id) && !s.stores.favorites.contains(there.path))
    s.relay.move(film.name, from: homes.from, to: homes.to)
    until { s.stores.favorites.contains(there.path) }
    check("then its favorite does", s.stores.favorites.contains(there.path) && !s.stores.favorites.contains(guest.id))

    // MARK: Sent back before the NAS's list has followed
    check("in its new folder it is the same title, with the other home", FileTags.title(at: there.path) == .init(id: there.path, film: true, stays: true, made: false, split: false),
          "\(String(describing: FileTags.title(at: there.path)))")
    check("and has its page", FileTags.shared.page(for: there, on: .nas) == .title(there.path, film: true))
    model.open = nil
    FileTags.shared.open(.title(there.path, film: true))
    check("which opens", model.open?.id == guest.id)
    nas.waits = ""
    nas.refuses = ["keep": "a move of it hasn\u{2019}t ended"]
    let soon = move([there], homes.from)
    check("whether that move has ended is for the NAS to say", soon == "Example Two can\u{2019}t move: a move of it hasn\u{2019}t ended" && s.relay.moved.count == 1 && FileTags.sent[guest.id] == there.path, "\(soon) \(nas.calls)")
    nas.refuses = [:]
    _ = move([there], homes.from)
    check("and once it has, the title goes back before the list has followed", nas.calls == ["keep Example Two false"] && s.relay.moved.count == 1 && FileTags.sent[guest.id] == guest.id, "\(nas.calls) \(FileTags.sent)")
    FileTags.sent = [guest.id: there.path]
    FileTags.took(there.path, film: true, stays: false)
    check("sent from where it came to, nothing of the first way is left", FileTags.sent == [there.path: guest.id], "\(FileTags.sent)")
    FileTags.sent = [guest.id: there.path]
    page(of: owned, NasWay(to: "automated", why: ""))
    let away2 = entry(homes.from + "/Old Example (2014)")
    s.stores.favorites.addPath(owned.id)
    _ = move([entry(owned.id)], homes.from)
    s.relay.move(away2.name, from: homes.to, to: homes.from)
    until { s.stores.favorites.contains(away2.path) }
    page(of: owned, NasWay(to: "automated", why: "a move of it hasn\u{2019}t ended"))
    _ = move([away2], homes.to)
    check("back from Visiting is the NAS's to do too, and at once", nas.calls == ["keep Old Example true"] && s.relay.moved.count == 1, "\(nas.calls) \(s.relay.moved)")
    check("and then it is where the list has it", FileTags.title(at: away2.path) == nil && FileTags.title(at: owned.id)?.stays == true, "\(FileTags.sent)")
    s.relay.move(away2.name, from: homes.from, to: homes.to)
    until { s.stores.favorites.contains(owned.id) }
    check("its favorite goes back too", s.stores.favorites.contains(owned.id) && !s.stores.favorites.contains(away2.path))
    // Asked again from its page this time, and the list follows before anybody looks.
    s.stores.favorites.rename(from: there.path, to: guest.id)
    FileTags.sent = [:]
    wait { await model.move(guest, stays: true) }
    check("asked from its page, Files knows it as well", FileTags.title(at: there.path)?.stays == true, "\(FileTags.sent)")
    s.relay.move(film.name, from: homes.to, to: homes.from)
    page(of: guest, NasWay(to: "library", why: ""))
    _ = move([entry(guest.id)], homes.to)
    s.relay.move(film.name, from: homes.from, to: homes.to)
    nas.titles[0] = Made.title("Example Two", year: 2021)
    wait { await model.refresh([.titles]) }
    check("once the list has it there, that is what counts", FileTags.title(at: there.path)?.stays == true && FileTags.listed(there.path) == there.path, "\(FileTags.sent)")
    until { s.stores.favorites.contains(there.path) }
    check("and its favorite still follows", s.stores.favorites.contains(there.path) && !s.stores.favorites.contains(guest.id))

    // MARK: No
    nas.refuses = ["keep": "it is being played"]
    page(of: owned, NasWay(to: "automated", why: ""))
    FileTags.sent = [:]
    let played = move([entry(owned.id)], homes.from)
    check("a no to the move itself is an error, and nothing waits for it", played == "Old Example can\u{2019}t move: it is being played" && s.stores.store.toast?.isError == true && FileTags.sent[owned.id] == nil, played)
    nas.refuses = [:]
    let made = move([entry(own.id)], homes.from)
    check("one that was made here isn't moved to Visiting from Move\u{2026} either", made == "You made Made Example (2019), so it always stays" && nas.calls.isEmpty && s.relay.moved.count == 1, made)
}
