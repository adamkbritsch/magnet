import SwiftUI

@MainActor func drawTitle() async {
    let day = 86_400.0, now = Date().timeIntervalSince1970
    func iso(_ days: Double) -> String { Date(timeIntervalSince1970: now + days * day).formatted(.iso8601.year().month().day()) }

    /// A link as GET /v1/nfo/links gives it, put aside when `removed` holds a day.
    func arrLink(_ removed: String = "") -> ArrLink {
        ArrLink(id: "made-up-id", infohash: "0102030405060708090a0b0c0d0e0f1020304050", name: "Example Movie (2020) [1080p]",
                size: 4_300_000_000, seeders: 5, checked: "", covers: "all", status: "alive", match: "exact",
                how: "original-download", used: true, chosen: "", removed: removed, list: "", place: 0, fake: "")
    }

    /// The page of this title in a list where nothing else has its name.
    func page(_ name: String, _ t: NasTitle, seasons: [NasSeason] = [], move: NasWay = NasWay(to: "", why: ""), following: Bool = false, height: CGFloat = 680,
              loads: Bool = true, said: NasSaid? = nil, _ change: (Fake) -> Void = { _ in }) async {
        let (_, model) = await stocked { fake in
            fake.titles = [t]
            fake.weekNow = NasWeek(stage: "ask", leaving: [], asked: [])
            fake.pages[t.id] = loads ? NasPage(title: t, format: "4K Dolby Vision", seasons: seasons, move: move) : nil
            change(fake)
        }
        model.said = said
        let automatic = AutomaticModel()
        if following {
            let show = #"{"id":7,"title":"\#(t.title)","path":"/tv/\#(NasWords.volume(t.id))"}"#
            automatic.overview = try! JSONDecoder().decode(AutoOverview.self, from: Data(#"""
            {"version":"1","following":[\#(show)],"upcoming":[],"seedbox":{"torrents":[]},"blocked":[],"transfers":[],
             "health":{"seedboxLogin":true,"seedboxBlocked":false,"sonarr":true}}
            """#.utf8))
        }
        await draw(name, height: height) { TitleView(model: model, automatic: automatic, open: NasOpen(id: t.id, back: "Library")) }
    }

    await page("title-film", Made.title("Example Movie", stays: false, keep: NasKeep(why: "moved", until: iso(30)), poster: "p0", since: now - 2 * day),
               said: NasSaid(text: "Example Movie moved to Visiting. It stays there for at least a month.", undo: "x", stays: true, bad: false)) {
        $0.linksNow = NasLinks(links: [arrLink(), arrLink(), arrLink("2026-12-01")],
                               units: [NasLinkUnit(unit: "", file: "", order: ["made-up-id", "made-up-id", "made-up-id"])])
    }
    let seasons = [(0, 2, 30), (1, 10, 10), (2, 8, 10), (3, 0, 10)].map { NasSeason(number: $0.0, here: $0.1, of: $0.2, size: Int64($0.1) * 4_300_000_000, format: nil) }
    await page("title-show", Made.title("Example Show", year: 2019, film: false, size: 86_000_000_000, poster: "p7"), seasons: seasons, following: true, height: 820) {
        $0.linksNow = NasLinks(links: [arrLink(), arrLink()],
                               units: [NasLinkUnit(unit: "", file: "", order: ["made-up-id", "made-up-id"]),
                                       NasLinkUnit(unit: "S01", file: "", order: ["made-up-id"])])
    }
    await page("title-made", Made.title("Sample Night", year: 2012, made: true, poster: "p3")) { $0.answers404 = ["links"] }
    let leaving = Made.title("Another Example", year: 2010, stays: false, poster: "p1", since: now - 40 * day)
    await page("title-leaves", leaving) {
        $0.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: leaving, said: "its files changed, so look at them again")], asked: [])
        $0.answers404 = ["links"]
    }
    let long = Made.title("The Long Example of a Much Longer Name", year: 2011, poster: "p2")
    await page("title-asked", long) {
        $0.weekNow = NasWeek(stage: "ask", leaving: [], asked: [Made.line(9, of: long, state: "asked", side: "ask", why: "Nobody has played it for two years")])
        $0.answers404 = ["links"]
    }
    let both = Made.title("Second Sample", year: 2015, size: 104_000_000_000, poster: "p6",
                          folders: ["/queue/Disk3/Movies/Second Sample (2015)", "/queue/Disk2/movies-automated/Second Sample (2015)"])
    await page("title-blocked", both, move: NasWay(to: "automated", why: "it lies in more than one folder")) {
        $0.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder the Trash is in, so what is in the Trash would still be shown", items: [])
        $0.answers404 = ["links"]
    }
    await page("title-unread", Made.title("Example Movie", poster: "p0"), loads: false)

    func ask(_ name: String, _ titles: [NasTitle], _ warnings: [[String]] = []) async {
        let (_, model) = await stocked()
        let plan = OffloadPlan(titles: titles, questions: titles.enumerated().map { i, t in
            .ask(confirm: "one", bytes: t.size ?? 0, title: t.title, warnings: i < warnings.count ? warnings[i] : [])
        }, lines: [])
        await draw(name, height: 420) {
            ZStack {
                Color.black.opacity(0.4)
                TrashDialog(model: model, plan: plan, onClose: {}).padding(24)
            }
        }
    }
    let movie = Made.title("Example Movie", poster: "p0"), upscale = "This is your own upscale. Once it's deleted, it has to be made again."
    await ask("ask-trash", [movie])
    await ask("ask-trash-two", [both], [[upscale]])
    let watched = Made.title("Test Kitchen Stories", year: 2019, film: false, stays: false, size: 78_000_000_000, keep: NasKeep(why: "watching", until: iso(100)), poster: "p10")
    await ask("ask-trash-many", [movie, both, watched], [[], [upscale]])
    await ask("ask-trash-long", (1...8).map { Made.title("Example Movie \($0)", poster: "p\($0)") })
}
