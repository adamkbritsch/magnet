import Foundation

@MainActor func storeTests() async {
    func decode<T: Decodable>(_ type: T.Type, _ json: String) -> T? { try? JSONDecoder().decode(type, from: Data(json.utf8)) }

    // What the NAS answers, however sparse.
    let sparse = decode(NasTitle.self, #"{"id":"/queue/Disk3/Movies/Example Movie (2020)","folders":[],"kind":"movie","title":"Example Movie","home":"staying","volume":"/queue/Disk3","made":false}"#)
    check("a sparse title decodes", sparse?.stays == true && sparse?.size == nil && sparse?.keep == nil && sparse?.last == nil)
    let page = decode(NasPage.self, #"""
    {"id":"/queue/Disk3/TV/Example Show (2019)","folders":["/queue/Disk3/TV/Example Show (2019)"],"kind":"show","title":"Example Show","year":2019,"edition":"",
     "home":"staying","volume":"/queue/Disk3","size":90,"made":false,"keep":{"why":"watching","until":"2027-04-29"},"poster":"ab12","since":1766275200,"last":null,
     "format":"4K Dolby Vision","versions":[],"seasons":[{"number":1,"here":8,"of":10,"size":90,"format":"4K Dolby Vision"}],
     "next":null,"played":{"times":null,"seen":8,"of":8,"last":1766000000},"move":{"to":"automated","why":""},"reading":false}
    """#)
    check("a page is the title and more in one object", page?.title.title == "Example Show" && page?.title.keep?.why == "watching"
          && page?.seasons.first?.of == 10 && page?.move?.to == "automated")
    let week = decode(NasWeek.self, #"""
    {"stage":"ask","leaving":[{"id":4,"side":"leave","at":1,"guid":"plex://movie/1","folder":"/queue/Disk3/movies-automated/Example Movie (2020)","title":"Example Movie",
      "by":"ai","waits":"room","why":"You finished it in March","state":"listed","said":"","due":1766880000.5,"yes":"","files":[{"path":"/queue/a.mkv","size":43}],
      "bytes":43,"codes":[],"early":false}],"asked":[],"week":{"bytes":0,"units":0,"most_bytes":1,"most_units":1}}
    """#)
    check("a line of the week decodes with its files", week?.leaving.first?.files == [NasFile(path: "/queue/a.mkv", size: 43)] && week?.leaving.first?.due == 1766880000.5)
    let trash = decode(NasTrash.self, #"""
    {"days":30,"off":"","items":[{"title":"Example Movie (2020)","from":"/queue/Disk3/Movies/Example Movie (2020)","folder":null,"state":"moving","at":1766275200.1,"until":null,"why":"","files":2,"bytes":43}]}
    """#)
    check("an item on its way to the Trash decodes", trash?.items.first?.folder == nil && trash?.items.first?.state == "moving")
    let status = decode(NasDecider.self, #"""
    {"rows":{"on":true,"why_not":"","last":{"night":"2026-12-22","result":"ordered"},"by_hand":null,"running":false},
     "choose":{"stage":"off","limit":"off","why_not":"","running":false,"last":null,"by_hand":null,"next":"2026-12-27"},
     "connection":{"style":"openai","address":"http://ai.local:11434/v1","model":"example","home":true,"key":false,
       "test":{"running":false,"passed":true,"at":1766275200.5,"steps":{"answers":{"ok":true,"seconds":1.5,"why":""}},"month":"2026-12"}},
     "before":null,"tokens":{"month":"2026-12","used":12,"limit":0},"timezone":"America/New_York"}
    """#)
    check("the AI's status decodes", status?.rows.on == true && status?.rows.next == nil && status?.choose.next == "2026-12-27"
          && status?.connection?.test?.passed == true && status?.connection?.test?.steps?["answers"]?.ok == true)
    check("so does one without an AI", decode(NasDecider.self, #"{"rows":{"on":false,"running":false},"choose":{"stage":"off","limit":"off","running":false},"connection":null,"tokens":{"month":"2026-12","used":0,"limit":0}}"#)?.connection == nil)
    let writing = decode(NasWriting.self, #"""
    {"write":true,"running":false,"last":null,"by_hand":null,"models":[],"message":{"id":4,"at":1766275200.5,"title":"Fewer long ones?","text":["One.","Two."],
     "titles":[{"id":9,"imdb":"tt0000001","title":"Example Movie","year":2020,"kind":"movie"}],"answers":["Leave Them Out","Keep Them"],"seen":null}}
    """#)
    check("the AI's message decodes", writing?.message?.text == ["One.", "Two."] && writing?.message?.titles.first?.title == "Example Movie" && writing?.message?.seen == nil)

    let movie = Made.title("Example Movie"), visitor = Made.title("Example Show", year: 2019, film: false, stays: false)
    let fake = Fake()
    fake.titles = [movie, visitor]
    let model = NasModel { fake }

    // What the NAS has, and what it doesn't.
    fake.answers404 = ["departed"]
    await model.refresh([.titles, .departed])
    check("a part the NAS doesn't have isn't in has", model.has == [.titles])
    check("and nothing is said about it", model.said == nil)

    let fresh = NasModel { fake }
    fake.reading = true
    await fresh.refresh([.titles, .room])
    check("a first load waits for the whole list", fresh.titles == nil && fresh.volumes == nil && fresh.has == [.titles, .room])
    fake.titles.removeLast()
    await model.refresh([.titles])
    check("a half-read list never replaces a complete one", model.titles?.count == 2)
    fake.reading = false
    fake.titles = [movie, visitor]

    fake.fails = ["titles"]
    await model.refresh([.titles])
    check("an answer that fails keeps the last list", model.titles?.count == 2 && model.has.contains(.titles))
    check("and says so", model.said == NasSaid(text: "The NAS did not answer in time.", undo: nil, stays: false, bad: true))
    model.said = nil
    await model.refresh([.titles])
    check("but only once", model.said == nil)
    fake.fails = []
    await model.refresh([.titles])
    fake.fails = ["titles"]
    await model.refresh([.titles])
    check("until it answered again", model.said != nil)
    fake.fails = []
    await model.refresh([.titles])
    check("an answer takes the failure off the screen", model.said == nil)

    // Moving, and Undo.
    await model.move(movie, stays: false)
    check("a move says so, with Undo", model.said == NasSaid(text: "Example Movie moved to Visiting. It stays there for at least a month.", undo: movie.id, stays: true, bad: false))
    await model.undo()
    check("undo is the opposite move", fake.calls.suffix(2) == ["keep Example Movie false", "keep Example Movie true"])

    fake.waits = "its move to the automated folder is queued"
    await model.move(movie, stays: false)
    check("a queued move isn't called done", model.said?.text == "Example Movie is moving to Visiting. It stays there for at least a month.")
    fake.titles = [Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22")), visitor]
    await model.refresh([.titles])
    await model.undo()
    check("undo during a queued move asks for the title back", fake.calls.last == "keep Example Movie true")
    fake.titles = [movie, visitor]
    model.said = nil
    await model.refresh([.titles])
    check("a move the owner took back didn't fail", model.said == nil)

    fake.titles = [Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22")), visitor]
    await model.refresh([.titles])
    fake.titles = [movie, visitor]
    await model.refresh([.titles])
    check("a queued move that fails is said", model.said == NasSaid(text: "Example Movie didn\u{2019}t move to Visiting. It still stays.", undo: nil, stays: true, bad: true))

    await model.move(movie, stays: false)
    let there = Made.title("Example Movie", stays: false, keep: NasKeep(why: "moved", until: "2027-01-22"))
    fake.titles = [there, visitor]
    await model.refresh([.titles])
    check("undo still knows a title that lies in its new folder", model.said?.undo == movie.id)
    await model.undo()
    check("and asks for that folder", fake.calls.last == "keep Example Movie true" && fake.kept?.id == there.id)
    fake.titles = [movie, visitor]
    await model.refresh([.titles])

    fake.waits = "its move to your own folder is queued"
    await model.move(visitor, stays: true)
    check("kept at once, moved later", model.said?.text == "Example Show stays from now on: its move to your own folder is queued.")

    fake.refuses["keep"] = "it is being upscaled now"
    await model.move(movie, stays: false)
    check("an action that fails says why and changes nothing", model.said?.text == "Example Movie can\u{2019}t move: it is being upscaled now"
          && model.said?.undo == nil && model.said?.bad == true && model.titles!.first { $0.id == movie.id }!.stays)
    check("and nothing is busy after it", model.busy.isEmpty)
    fake.refuses = [:]

    // Whose folder is it.
    check("a path inside a title's folder finds it", model.title(in: movie.id + "/Example Movie.mkv")?.id == movie.id)
    check("the folder itself does too", model.title(in: movie.id)?.id == movie.id)
    check("a folder that only begins the same doesn't", model.title(in: movie.id + " II") == nil)

    // The Trash.
    fake.answers404 = ["trash"]
    await model.refresh([.trash])
    check("without the Trash nothing can leave", !model.canLeave)
    fake.answers404 = []
    fake.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder it is in", items: [])
    await model.refresh([.trash])
    check("nor while nothing may go into it", !model.canLeave && model.has.contains(.trash))
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    check("with it, it can", model.canLeave)

    model.settles = .zero
    fake.forgetCalls()
    await model.askTrash([movie])
    check("asking moves nothing", fake.calls == ["trash in Example Movie (2020)"])
    fake.trashAnswers = [.ask(confirm: "two", bytes: 9)]
    await model.sayYes()
    check("the yes carried what the dialog showed", fake.calls.last == "trash in Example Movie (2020) one")
    if case .trash(let plan)? = model.asking {
        check("a second question replaces the first", plan.questions.map(\.confirm) == ["two"] && plan.bytes == 9)
    } else { check("a second question replaces the first", false, "\(String(describing: model.asking))") }
    while model.justAsked { await Task.yield() }
    await model.sayYes()
    check("the owner's yes to that one closes the dialog", model.asking == nil && fake.calls.last == "trash in Example Movie (2020) two")
    check("and says where it goes", model.said?.text == "Example Movie is on its way to the Trash.")

    fake.refuses["trash in Example Movie (2020)"] = "it is on its way already"
    await model.askTrash([movie, visitor])
    if case .trash(let plan)? = model.asking {
        check("one that can't go is left out and named", plan.titles.map(\.title) == ["Example Show"]
              && model.said?.text == "Example Movie can\u{2019}t leave: it is on its way already")
    } else { check("one that can't go is left out and named", false) }
    model.asking = nil
    await model.askTrash([movie])
    check("with nothing left to ask there is no dialog", model.asking == nil)
}
