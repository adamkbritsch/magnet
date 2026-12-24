import CoreGraphics
import Foundation

@MainActor func libraryTests() async {
    let cafe = Made.title("Example Caf\u{E9}"), staying = Made.title("Example Movie"), visiting = Made.title("Sample Night", stays: false)
    let show = Made.title("Example Show", year: 2019, film: false, stays: false), madeHere = Made.title("Second Sample", made: true)
    let onItsWay = Made.title("Placeholder", keep: NasKeep(why: "moved", until: "2027-01-22"))
    let all = [cafe, staying, visiting, show, madeHere, onItsWay]

    // The words, and what each one shows.
    func shelf(_ tab: LibraryTab, _ find: String = "") -> Shelf { LibraryLists.shelf(all, tab: tab, find: find) }
    check("films first, then shows, in the NAS's order", shelf(.all) == Shelf(films: [cafe, staying, visiting, madeHere, onItsWay], shows: [show]))
    check("what stays and what visits", shelf(.staying) == Shelf(films: [cafe, staying, madeHere, onItsWay], shows: []) && shelf(.visiting) == Shelf(films: [visiting], shows: [show]))
    check("find ignores case and accents", shelf(.all, "CAFE").films.map(\.title) == ["Example Caf\u{E9}"])
    check("find takes any part of a name, and the word still counts", shelf(.all, "mple s").shows == [show] && shelf(.staying, "mple s") == Shelf(films: [], shows: []))
    check("a space alone looks for nothing", shelf(.all, "  ") == shelf(.all))
    check("the counts", LibraryLists.counts(all, gone: 7) == [.all: 6, .staying: 4, .visiting: 2, .offloaded: 7])
    check("without what left there is no word for it", LibraryLists.words([.titles]) == [.all, .staying, .visiting] && LibraryLists.words([.titles, .departed]) == LibraryTab.allCases)

    // Where a title can go by hand.
    check("staying takes what visits", LibraryLists.takes(.staying, visiting) && !LibraryLists.takes(.staying, staying))
    check("visiting takes what stays, but not a film made here", LibraryLists.takes(.visiting, staying) && !LibraryLists.takes(.visiting, madeHere))
    check("all and offloaded take nothing", !LibraryLists.takes(.all, visiting) && !LibraryLists.takes(.offloaded, visiting))
    check("one that is on its way to Visiting goes nowhere", LibraryLists.way(onItsWay) == nil)
    check("nor one in two folders, which the NAS never moves", LibraryLists.way(Made.title("Example Movie", folders: ["/queue/Disk3/Movies/Example Movie (2020)", "/queue/Disk2/Movies/Example Movie (2020)"])) == nil)
    check("nor does one that is kept and still waits for its move", LibraryLists.way(Made.title("Example Movie", stays: false, keep: NasKeep(why: "keeping", until: ""))) == nil)
    check("one the owner moved there can stay after all", LibraryLists.way(Made.title("Example Movie", stays: false, keep: NasKeep(why: "moved", until: "2027-01-22"))) == .staying)
    check("what is leaving now goes nowhere", ["agreed", "moving", "going"].allSatisfy { LibraryLists.way(visiting, line: Made.line(1, of: visiting, state: $0)) == nil })
    check("what may leave can be kept", ["listed", "asked"].allSatisfy { LibraryLists.way(visiting, line: Made.line(1, of: visiting, state: $0)) == .staying })

    // The line under a title.
    func under(_ t: NasTitle, _ tab: LibraryTab, _ line: NasLine? = nil) -> Mark {
        NasWords.under(t, tab: tab, line: line, stage: "ask", now: testNow, calendar: testCalendar)
    }
    check("in Staying the year stands for what goes without saying", under(staying, .staying) == Mark(text: "2020") && under(staying, .all) == Mark(text: "Stays"))
    check("but not for what needs the owner or is on its way", under(staying, .staying, Made.line(1, of: staying, state: "asked", side: "ask")) == Mark(text: "Can it leave?", needsOwner: true)
          && under(onItsWay, .staying).text == "Moving to Visiting")
    check("nobody knows the year", under(Made.title("Example Movie", year: nil), .staying).text == "Stays")

    // What left.
    let gone = [NasGone(title: "Old Example", year: 1998, kind: "movie", at: epoch("2026-12-13"), by: "you", why: "You offloaded it"),
                NasGone(title: "Sample Season", year: nil, kind: "show", at: epoch("2025-11-02"), by: "week", why: "You finished it in March")]
    check("when it left", gone.map { NasWords.left($0, now: testNow, calendar: testCalendar) } == ["Left December 13", "Left November 2, 2025"])
    check("its page says so too", gone.map { NasWords.offloaded($0, now: testNow, calendar: testCalendar) } == ["Offloaded on December 13.", "Offloaded on November 2, 2025."])
    func why(_ by: String, _ why: String) -> String { NasWords.because(NasGone(title: "Old Example", year: nil, kind: "movie", at: 0, by: by, why: why)) }
    check("and why, also when the NAS has no words for it", [why("week", "You finished it in March"), why("you", ""), why("week", "")] == ["You finished it in March", "You moved it to the Trash", "It was on the week\u{2019}s list"])
    func sized(_ bytes: Int64?...) -> [NasGone] { bytes.map { NasGone(title: "Old Example", year: nil, kind: "movie", at: 0, by: "you", why: "", bytes: $0) } }
    check("how much they freed together", NasWords.freed(sized(43_000_000_000, 8_400_000_000)) == "51.4 GB")
    check("only when each size is known", NasWords.freed(sized(43_000_000_000, nil)) == "" && NasWords.freed(sized(nil)) == "" && NasWords.freed([]) == "")
    let answer = #"[{"title":"Old Example","year":null,"kind":"movie","at":1800000120.0,"by":"you","why":""},{"title":"Old Example","year":1998,"kind":"movie","at":1800000120.0,"by":"you","why":"","bytes":null},{"title":"Old Example","year":1998,"kind":"movie","at":1800000120.0,"by":"you","why":"","bytes":43000000000}]"#
    check("a NAS that doesn't know the size yet can be read", (try? JSONDecoder().decode([NasGone].self, from: Data(answer.utf8)))?.map(\.bytes) == [nil, nil, 43_000_000_000])
    check("find looks there too", LibraryLists.gone(gone, find: "SEASON") == [gone[1]] && LibraryLists.gone(gone, find: "") == gone)

    // The texts.
    check("what each word means", [LibraryTab.all, .staying, .visiting, .offloaded].map { NasWords.library($0) } == [nil, "They never leave without your yes. Drag one onto Visiting to let it leave.",
          "Here for now: they can leave when Magnet needs the room. The ones you move here yourself stay for at least a month.", "What left the NAS, the newest first."])
    check("nothing there", NasWords.libraryEmpty(.offloaded, find: "") == "Nothing left yet."
          && NasWords.libraryEmpty(.visiting, find: " ") == "Nothing is visiting. Drag a title here from Staying to let it leave.")
    check("nothing found", NasWords.libraryEmpty(.visiting, find: " xyz ") == "Nothing here has \u{201C}xyz\u{201D} in its name.")
    allTexts += LibraryTab.allCases.flatMap { [$0.title, $0.moveHere, NasWords.library($0) ?? "", NasWords.libraryEmpty($0, find: "")] }
    allTexts += [NasWords.libraryEmpty(.all, find: "xyz"), NasWords.libraryMade, NasWords.libraryFind, NasWords.libraryFilms, NasWords.libraryShows] + gone.map { NasWords.left($0, now: testNow, calendar: testCalendar) }

    // When the action under a title is out.
    let frames = ["a": CGRect(x: 0, y: 0, width: 100, height: 200), "b": CGRect(x: 200, y: 0, width: 100, height: 200)]
    var c = Creep()
    check("over a title it comes out", c.mouse(CGPoint(x: 50, y: 50), over: frames, at: 0) == "a")
    check("34 points away it stays out", c.mouse(CGPoint(x: 100 + 34, y: 50), over: frames, at: 1) == "a" && !c.waits)
    check("farther away it waits half a second", c.mouse(CGPoint(x: 100 + 60, y: 50), over: frames, at: 1.4) == "a" && c.waits && c.mouse(CGPoint(x: 160, y: 50), over: frames, at: 1.91) == nil)
    check("then there is nothing to wait for", !c.waits)
    check("another title takes over at once", c.mouse(CGPoint(x: 50, y: 50), over: frames, at: 2) == "a" && c.mouse(CGPoint(x: 250, y: 50), over: frames, at: 2) == "b")
    check("coming near again starts the wait anew", c.mouse(nil, over: frames, at: 3) == "b" && c.mouse(CGPoint(x: 190, y: 50), over: frames, at: 3.4) == "b"
          && c.mouse(nil, over: frames, at: 3.6) == "b" && c.mouse(nil, over: frames, at: 4) == "b" && c.mouse(nil, over: frames, at: 4.2) == nil)
    check("over none, none comes out", c.mouse(CGPoint(x: 150, y: 50), over: frames, at: 5) == nil && !c.waits)
    _ = c.mouse(CGPoint(x: 50, y: 50), over: frames, at: 6)
    check("one that is gone from the wall goes in too", c.mouse(CGPoint(x: 50, y: 50), over: [:], at: 7) == "a" && c.mouse(CGPoint(x: 50, y: 50), over: [:], at: 7.6) == nil)

    let mouse = WallMouse()
    mouse.places = frames
    mouse.moved(to: CGPoint(x: 50, y: 50))
    mouse.moved(to: nil)
    check("a mouse that left and rests is waited for", mouse.out == "a")
    try? await Task.sleep(for: .seconds(0.8))
    check("and then it goes in without another move", mouse.out == nil)

    // Dragging.
    var pressed = true
    let drag = TitleDrag(pressed: { pressed })
    drag.begin(visiting)
    drag.look()
    check("held while the button is down", drag.held == visiting)
    pressed = false
    drag.look()
    check("a drag that ends nowhere ends", drag.held == nil)
    pressed = true
    drag.begin(staying)
    async let followed: Void = drag.follow()
    try? await Task.sleep(for: .seconds(0.25))
    check("followed while the button is down", drag.held == staying)
    pressed = false
    try? await Task.sleep(for: .seconds(0.15))
    check("the drop, which comes after the button, still finds it", drag.drop() == staying && drag.held == nil)
    await followed
    drag.begin(staying)
    await drag.follow()
    check("let go beside the words it ends by itself", drag.held == nil && drag.drop() == nil)

    // What a drop and the action under a title do.
    let fake = Fake()
    fake.titles = [staying, visiting]
    let model = NasModel { fake }
    await model.refresh([.titles])
    await model.send(staying, to: .visiting)
    await model.send(visiting, to: .staying)
    check("each word asks for its own move", fake.calls == ["keep Example Movie false", "keep Sample Night true"])
    fake.forgetCalls()
    await model.send(staying, to: .offloaded)
    await model.send(staying, to: .all)
    check("the other words ask for nothing", fake.calls.isEmpty)
    fake.refuses["keep"] = "it is being upscaled now"
    await model.send(staying, to: .visiting)
    check("a drop the NAS refuses says why", model.said == NasSaid(text: "Example Movie can\u{2019}t move: it is being upscaled now", undo: nil, stays: true, bad: true) && model.busy.isEmpty)
}
