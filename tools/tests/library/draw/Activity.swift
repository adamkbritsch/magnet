import SwiftUI

@MainActor func drawActivity() async {
    let now = Date()
    func iso(_ hours: Double) -> String { now.addingTimeInterval(hours * 3600).ISO8601Format() }
    let automatic = AutomaticModel()
    var id = 100
    func event(_ hoursAgo: Double, _ kind: String, _ message: String, series: String? = nil, episode: Int? = nil, formats: [String]? = nil) -> AutoActivity {
        id -= 1
        let cut = message.range(of: ": ")
        return AutoActivity(id: id, at: iso(-hoursAgo), kind: kind, hash: nil, message: message, detail: cut.map { String(message[$0.upperBound...]) } ?? message,
                            subject: cut.map { String(message[..<$0.lowerBound]) }, seriesId: series == nil ? nil : 7, series: series, season: series == nil ? nil : 1,
                            episode: episode, episodeTitle: nil, formats: formats, upgrade: nil)
    }
    let events = [
        event(20, "trash", "Old Example: in the Trash until 22 January 2027"),
        event(26, "transferred", "Example.Show.S01E05: on the NAS", series: "Example Show", episode: 5, formats: ["DV Boost", "2160p"]),
        event(27, "transfer", "Example.Show.S01E05: copying to the NAS", series: "Example Show", episode: 5),
        event(28, "approved", "Example.Show.S01E05: approved", series: "Example Show", episode: 5),
        event(50, "move", "Sample Night (2012): moved to Disk2"),
        event(52, "sort_failed", "A.Sample.With.A.Rather.Long.Name.2160p.WEB-DL.DV.HDR.H.265-EXAMPLE: the copy did not finish -- there is no room on Disk2 for it, "
              + "so it waits until something else has left"),
        event(75, "trash", "Placeholder: The Second Part: deleted for good"),
        event(300, "login", "seedbox login saved")]
    automatic.activity = AutoActivityFeed(events: events, latest: 100, attention: [])
    automatic.attention = [AutoAttention(key: "trash-1", title: "Old Example stays in the Trash", detail: "a file of it is open"),
                           AutoAttention(key: "split-1", title: "In Two Places lies in two folders", detail: "Movies on Disk3 and movies-automated on Disk2. Magnet describes it once one of them is gone.")]
    func overview(_ health: AutoHealth, paused: Bool = false) -> AutoOverview {
        AutoOverview(version: "1", paused: paused, following: [], upcoming: [], seedbox: AutoSeedbox(torrents: [], freeBytes: nil, minFreeBytes: nil, autoCopy: nil,
                     removeAfterCopy: nil), blocked: [], transfers: [], health: health, sources: nil, scout: nil)
    }
    automatic.overview = overview(AutoHealth(seedboxLogin: true, seedboxBlocked: false, seedboxError: nil, streaming: nil, lastPoll: nil, sonarr: true, sonarrError: nil,
                                             freeBytes: 400_000_000_000, quotaBytes: 1_000_000_000_000))

    let message = NasMessage(id: 4, at: now.timeIntervalSince1970 - 90_000, title: "Fewer long ones?", text: [
        "You\u{2019}ve started four long films since the beginning of the month and finished one of them. The short ones you all saw to the end.",
        "Should I put shorter ones first in your rows? See https://example.com for nothing at all."],
        titles: [.init(title: "Example Movie", year: 2009, kind: "movie"), .init(title: "The Long Example of a Much Longer Name", year: 2011, kind: "movie")],
        answers: ["Short Ones First", "Leave It"], seen: 1)
    let full = await stocked { fake in
        fake.writingNow = NasWriting(write: true, running: false, next: iso(90), message: message)
        fake.goneNow = [NasGone(title: "Placeholder: The Second Part", year: 2021, kind: "movie", at: now.timeIntervalSince1970 - 270_000, by: "you", why: "")]
        let d = fake.deciderNow
        fake.deciderNow = NasDecider(rows: .init(on: true, running: false, next: iso(10)), choose: d.choose, connection: d.connection, tokens: d.tokens)
    }
    await draw("activity", height: 1060) { ActivityView(model: full.model, automatic: automatic) {} }
    await draw("ask-message", height: 620) {
        ZStack {
            Theme.surface
            Color.black.opacity(0.4)
            MessageDialog(model: full.model, message: message) {}
        }
    }

    let quiet = await stocked { fake in
        fake.deciderNow = .off
        fake.writingNow = NasWriting(write: false, running: false, next: nil, message: nil)
        fake.trashNow = NasTrash(days: 30, off: "", items: [])
    }
    let away = AutomaticModel()
    away.activity = AutoActivityFeed(events: [], latest: 0, attention: [])
    away.overview = overview(AutoHealth(seedboxLogin: false, seedboxBlocked: false, seedboxError: nil, streaming: nil, lastPoll: nil, sonarr: false, sonarrError: nil,
                                        freeBytes: nil, quotaBytes: nil), paused: true)
    await draw("activity-empty", height: 480) { ActivityView(model: quiet.model, automatic: away) {} }
}
