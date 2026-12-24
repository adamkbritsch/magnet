import AppKit
import Foundation

/// The day the tests are on, and the owner's clock.
let testCalendar: Calendar = {
    var c = Calendar(identifier: .gregorian)
    c.timeZone = TimeZone(identifier: "America/New_York")!
    c.locale = Locale(identifier: "en_US_POSIX")
    return c
}()

func epoch(_ iso: String, hour: Int = 12) -> Double {
    let p = iso.split(separator: "-").map { Int($0)! }
    return testCalendar.date(from: DateComponents(year: p[0], month: p[1], day: p[2], hour: hour))!.timeIntervalSince1970
}

let testNow = Date(timeIntervalSince1970: epoch("2026-12-23"))

@MainActor func wordsTests() async {
    let movie = Made.title("Example Movie")
    func visiting(_ keep: NasKeep? = nil, since: Double? = nil) -> NasTitle { Made.title("Example Movie", stays: false, keep: keep, since: since) }
    func mark(_ t: NasTitle, _ line: NasLine? = nil, _ stage: String = "ask") -> Mark {
        let m = NasWords.mark(t, line: line, stage: stage, now: testNow, calendar: testCalendar)
        allTexts.append(m.text)
        return m
    }

    check("what stays", mark(movie) == Mark(text: "Stays", needsOwner: false))
    check("a question about one that stays", mark(movie, Made.line(1, of: movie, state: "asked", side: "ask")) == Mark(text: "Can it leave?", needsOwner: true))
    check("listed, and the owner is asked", mark(visiting(), Made.line(1, of: visiting())) == Mark(text: "Ready to leave", needsOwner: true))
    check("listed, and it goes by itself", mark(visiting(), Made.line(1, of: visiting(), due: epoch("2026-12-27")), "auto") == Mark(text: "Leaves on Sunday", needsOwner: true))
    check("a week away a weekday says too little", mark(visiting(), Made.line(1, of: visiting(), due: epoch("2026-12-30")), "auto").text == "Leaves on December 30")
    check("one that stays never leaves by itself", mark(movie, Made.line(1, of: movie, due: epoch("2026-12-27")), "auto").text == "Ready to leave")
    check("the day itself", mark(visiting(), Made.line(1, of: visiting(), due: epoch("2026-12-23", hour: 20)), "auto").text == "Leaves today")
    check("what the AI only practises isn't said", mark(visiting(), Made.line(1, of: visiting()), "paper").text == "Visiting")
    check("what the owner listed is, whatever the AI does", mark(visiting(), Made.line(1, of: visiting(), by: "you"), "off").text == "Ready to leave")
    check("on its way out", ["moving", "agreed", "going"].allSatisfy { mark(visiting(), Made.line(1, of: visiting(), state: $0)) == Mark(text: "Leaving now", needsOwner: false) })
    check("a queued move to Visiting", mark(Made.title("Example Movie", keep: NasKeep(why: "moved", until: "2027-01-22"))).text == "Moving to Visiting")
    check("one the owner moved", mark(visiting(NasKeep(why: "moved", until: "2027-01-22"))) == Mark(text: "Here until January 22", needsOwner: false))
    check("one that stays a while, in another year", mark(visiting(NasKeep(why: "watching", until: "2027-04-29"))).text == "Stays until April 29, 2027")
    check("one kept with no end", mark(visiting(NasKeep(why: "kept", until: ""))).text == "Stays" && mark(visiting(NasKeep(why: "kept", until: nil))).text == "Stays")
    check("since when it visits", mark(visiting(since: epoch("2026-12-21"))).text == "Since December 21")
    check("since when, in another year", mark(visiting(since: epoch("2025-03-02"))).text == "Since March 2, 2025")
    check("when nobody knows since when", mark(visiting()).text == "Visiting")
    check("late in the evening it is still the owner's day", NasWords.day(at: epoch("2026-12-21", hour: 23), now: testNow, calendar: testCalendar) == "December 21")

    check("sizes", [43_000_000_000, 1_440_000_000_000, 999_700_000_000, 2_000_000_000_000, 350_000_000, 10_000, 0].map(NasWords.bytes)
          == ["43 GB", "1.4 TB", "1 TB", "2 TB", "350 MB", "1 MB", "0 GB"], "\([43_000_000_000, 1_440_000_000_000, 999_700_000_000, 2_000_000_000_000, 350_000_000, 10_000, 0].map(NasWords.bytes))")
    check("a volume's name", NasWords.volume("/queue/Disk3") == "Disk3")

    func goal(_ size: Int64, _ free: Int64, _ episodes: Int64? = 0) -> (text: String, over: Bool) {
        let g = NasWords.goalLine(Made.disk(size: size, free: free, episodes: episodes))
        allTexts.append(g.text)
        return g
    }
    check("over the goal", goal(1000, 60) == ("4 points over your goal", true))
    check("one point", goal(1000, 90) == ("1 point over your goal", true))
    check("less than half a point is still over", goal(1000, 98) == ("Just over your goal", true))
    check("room left", goal(1_000_000_000_000, 500_000_000_000) == ("400 GB left before your goal", false))
    check("the coming month's episodes count", NasWords.needed(Made.disk(size: 1000, free: 100, episodes: 30)) == 30 && goal(1000, 100, 30).over)
    check("episodes not counted yet are none", NasWords.needed(Made.disk(size: 1000, free: 100, episodes: nil)) == 0)
    check("a volume that says nothing isn't over", NasWords.needed(Made.disk(size: 0, free: 0)) == 0)

    func heading(_ days: [String], _ stage: String) -> String {
        NasWords.leavingHeading(days.enumerated().map { Made.line($0.offset, of: movie, due: epoch($0.element)) }, stage: stage, calendar: testCalendar)
    }
    check("one day for all of them", heading(["2026-12-27", "2026-12-27"], "auto") == "Leaving Sunday")
    check("different days, the owner is asked, or none", [heading(["2026-12-27", "2026-12-28"], "auto"), heading(["2026-12-27"], "ask"), heading([], "auto")] == ["Leaving", "Leaving", "Leaving"])

    // What can be done about a line of the week's list.
    func levers(_ state: String, by: String = "ai", stays: Bool = false) -> [Lever] { NasWords.levers(Made.line(1, of: movie, state: state, by: by), stays: stays) }
    check("listed by the AI: Keep", levers("listed") == [.keep])
    check("put there by hand: off the list", levers("listed", by: "you") == [.takeOff])
    check("a question about one that stays", levers("asked") == [.letGo, .keepIt])
    check("listed, with a copy that stays: the owner's yes to that line", levers("listed", stays: true) == [.letGo, .keepIt])
    check("put there by hand, with a copy that stays", levers("listed", by: "you", stays: true) == [.letGo, .takeOff])
    check("agreed, not begun", levers("agreed") == [.stop])
    check("begun", levers("going").isEmpty && levers("moving").isEmpty)
    allTexts += Lever.allCases.map(\.title)

    // The pictures.
    check("the smallest picture that fills its place", [42, 160, 161, 296, 900].map(Posters.size) == [160, 160, 320, 320, 640])
    let fake = Fake(), posters = Posters { fake }
    let dot = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 2, pixelsHigh: 3, bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!.representation(using: .png, properties: [:])!
    fake.pictures = ["ab12": dot]
    async let one = posters.image("ab12", pixels: 100), two = posters.image("ab12", pixels: 120)
    let both = await (one, two)
    check("a picture asked for twice at once is fetched once", both.0 != nil && both.1 != nil && fake.reads["picture"] == 1, "\(fake.reads)")
    _ = await posters.image("ab12", pixels: 150)
    check("and then kept", fake.reads["picture"] == 1 && posters.kept("ab12", pixels: 150) != nil)
    let none = await posters.image("", pixels: 100)
    check("no key, no question", none == nil && fake.reads["picture"] == 1)
    let missing = await posters.image("cd34", pixels: 100)
    check("one that isn't there is no picture", missing == nil && posters.kept("cd34", pixels: 100) == nil)

    // The strip.
    let all: Set<NasPart> = [.titles, .room, .week]
    check("every page, with everything there", AutoPane.offered(all) == [.library, .departures, .storage, .activity, .following])
    check("an older NAS has only today's", AutoPane.offered([]) == [.activity, .following])
    check("every page reads what the strip needs", AutoPane.allCases.allSatisfy { NasModel.needs($0, title: false).isSuperset(of: NasModel.needs(nil, title: false)) })
    check("the week alone makes no page", AutoPane.offered([.week]) == [.activity, .following])
    let model = NasModel { fake }
    fake.titles = [movie, visiting()]
    fake.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: visiting()), Made.line(2, of: movie, state: "going")], asked: [Made.line(3, of: movie, state: "asked", side: "ask")])
    await model.refresh([.week])
    check("without the Trash nothing waits for the owner", model.needsOwner == 0)
    await model.refresh([.trash])
    check("the count is what needs the owner", model.needsOwner == 2)
    fake.weekNow = NasWeek(stage: "auto", leaving: [Made.line(1, of: visiting())], asked: [])
    await model.refresh([.week])
    check("what leaves by itself doesn't need the owner", model.needsOwner == 0)

    fake.trashNow = NasTrash(days: 30, off: "no", items: [])
    fake.titles = [movie]
    await model.refresh([.trash, .titles])
    check("without the Trash no lever lets it go", model.levers(Made.line(3, of: movie, state: "asked", side: "ask")) == [.keepIt])
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    check("with it one does, and what stays is known by its folder", model.levers(Made.line(3, of: movie)) == [.letGo, .keepIt])

    // One call, and what it touched.
    fake.refuses["goal"] = "a goal is between 50 and 95"
    let went = await model.change([.room], no: "The goal didn\u{2019}t change") { try await $0.setGoal("/queue/Disk3", 96) }
    check("a change that is refused says so", !went && model.said == .no("The goal didn\u{2019}t change: a goal is between 50 and 95"))
    fake.refuses = [:]
    let reads = fake.reads["room"] ?? 0
    let did = await model.change([.room], no: "") { try await $0.setGoal("/queue/Disk3", 91) }
    check("after a change its parts are read again", did && fake.reads["room"] == reads + 1 && fake.calls.last == "goal /queue/Disk3 91")
}
