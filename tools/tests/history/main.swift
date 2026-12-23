import Foundation

// The torrent history behind the bell: what became of each torrent, from the NAS's
// activity feed, qBittorrent itself, and sends that never reached qBittorrent.

var failures = 0
func check(_ name: String, _ cond: Bool, _ detail: @autoclosure () -> String = "") {
    if cond { print("  PASS  \(name)") } else { failures += 1; print("  FAIL  \(name)   \(detail())") }
}

let t0 = Date(timeIntervalSince1970: 1_800_000_000)
func ev(_ id: Int, _ kind: String, _ hash: String?, _ message: String, at: Double = 0, upgrade: Bool = false,
        show: String? = nil) -> TorrentHistoryLog.Event {
    // The NAS cuts a message at its first ": ", as the real feed does.
    let parts = message.split(separator: ":", maxSplits: 1)
    let cut = message.range(of: ": ")
    return .init(id: id, at: t0.addingTimeInterval(at), kind: kind, hash: hash, message: message,
                 subject: cut.map { String(message[..<$0.lowerBound]) },
                 detail: cut.map { String(message[$0.upperBound...]) } ?? String(parts.last ?? ""),
                 upgrade: upgrade, show: show)
}
func entry(_ log: TorrentHistoryLog, _ id: String) -> TorrentHistoryLog.Entry? { log.entries[id] }

// MARK: - The NAS's word

var log = TorrentHistoryLog()
log.absorb([
    ev(1, "superseeding", "aa", "The Fires of December - Brandon Sanderson: superseeding for 1 week", at: 0),
    ev(2, "sorting", "aa", "The Fires of December - Brandon Sanderson: copying to /queue/Vol3/plexify-imports", at: 5),
    ev(3, "sorted", "aa", "The Fires of December - Brandon Sanderson: on the NAS in /queue/Vol3/plexify-imports", at: 30),
])
check("a sorted torrent went through", entry(log, "aa")?.outcome == .done)
check("and says where it went, without the volume",
      entry(log, "aa")?.text == "On the NAS in plexify-imports", entry(log, "aa")?.text ?? "nil")
check("dated when it was sorted", entry(log, "aa")?.at == t0.addingTimeInterval(30))
check("the NAS's newest event is remembered", log.latestEvent == 3)

log.absorb([
    ev(4, "superseeding", "bb", "In the Ruins of Neoliberalism: The Rise of the West - Wendy Brown: superseeding for 1 week"),
    ev(5, "sorted", "bb", "In the Ruins of Neoliberalism: The Rise of the West - Wendy Brown: on the NAS in /queue/Vol3/Books"),
])
check("a name with a colon in it is kept whole",
      entry(log, "bb")?.name == "In the Ruins of Neoliberalism: The Rise of the West - Wendy Brown",
      entry(log, "bb")?.name ?? "nil")
check("and its outcome read past the colon", entry(log, "bb")?.text == "On the NAS in Books", entry(log, "bb")?.text ?? "nil")

log.absorb([ev(5, "rejected", "bb", "x: rejected -- nope")])
check("an event already read is not read again", entry(log, "bb")?.outcome == .done)

// Refused, then blocklisted: the reason is what matters.
log.absorb([
    ev(6, "held", "cc", "Gravel Lane S29E06 [1080p]: held -- waiting for the file list", at: 0),
    ev(7, "rejected", "cc", "Gravel Lane S29E06 [1080p]: rejected -- contains an executable (.exe)", at: 5),
    ev(8, "blocklisted", "cc", "Gravel Lane S29E06 [1080p]: Sonarr blocklisted it and will look for another", at: 5),
])
check("a refused torrent failed", entry(log, "cc")?.outcome == .failed)
check("with the reason, not the blocklisting after it",
      entry(log, "cc")?.text == "Refused: contains an executable (.exe)", entry(log, "cc")?.text ?? "nil")

// Failed, then tried again and imported: the last word wins.
log.absorb([
    ev(9, "transfer", "dd", "Gravel Lane S29E01: Sonarr finished without importing it", at: 0),
])
check("Sonarr finishing without importing is a failure", entry(log, "dd")?.outcome == .failed)
log.absorb([
    ev(10, "transfer", "dd", "Gravel Lane S29E01: copying to the NAS", at: 100),
    ev(11, "transferred", "dd", "Gravel Lane S29E01: on the NAS", at: 160, upgrade: true, show: "Gravel Lane S29E01"),
    ev(12, "imported", "dd", "Gravel Lane S29E01: imported -- on the NAS; removed from the seedbox", at: 160),
])
check("a later import replaces the failure", entry(log, "dd")?.outcome == .done)
check("and the upgrade is not lost to the import after it",
      entry(log, "dd")?.text == "Upgraded in the library as Gravel Lane S29E01", entry(log, "dd")?.text ?? "nil")

log.absorb([ev(13, "held", "ee", "Something: held -- waiting for the file list")])
check("a torrent still under way is not listed", !log.list.contains { $0.id == "ee" })
log.absorb([ev(14, "category", nil, "Sonarr's downloads now go to TV")])
check("events about no torrent are skipped", log.list.count == 4, "\(log.list.count)")
check("the list is newest first", log.list.first?.id == "dd", log.list.map(\.id).joined(separator: ","))

// MARK: - qBittorrent's word

func qb(_ name: String, state: String = "uploading", completed: Double = 0, category: String = "") -> [String: Any] {
    ["name": name, "state": state, "completion_on": NSNumber(value: completed), "category": category]
}
var q = TorrentHistoryLog()
check("a finished torrent is noticed",
      q.observe(qb: ["11": qb("Some App", completed: 1_800_000_500, category: "Apps")], now: t0))
check("as downloaded, in its category", entry(q, "11")?.text == "Downloaded to the seedbox in Apps", entry(q, "11")?.text ?? "nil")
var named = TorrentHistoryLog()
named.observe(qb: ["12": qb("Some Film", completed: 1_800_000_500, category: "Movies")], now: t0) { $0 + " - Staying" }
check("a category goes by the name it is shown with",
      entry(named, "12")?.text == "Downloaded to the seedbox in Movies - Staying", entry(named, "12")?.text ?? "nil")
check("dated when it finished", entry(q, "11")?.at == Date(timeIntervalSince1970: 1_800_000_500))
check("nothing changed is nothing changed",
      !q.observe(qb: ["11": qb("Some App", completed: 1_800_000_500, category: "Apps")], now: t0))
q.observe(qb: ["mc": qb("Example Check", completed: 1_800_000_600, category: "magnet-check"),
              "md": qb("Example Check 2", state: "error", category: "magnet-check")], now: t0)
check("a magnet-check torrent never enters the bell", entry(q, "mc") == nil && entry(q, "md") == nil)
q.observe(qb: ["22": qb("Broken", state: "error")], now: t0)
check("an error before it finished is a failure", entry(q, "22")?.outcome == .failed)
check("saying qBittorrent stopped it", entry(q, "22")?.text == "qBittorrent stopped it with an error")
q.observe(qb: ["33": qb("Busy", state: "downloading")], now: t0)
check("a torrent still downloading is not listed", entry(q, "33") == nil)
q.observe(qb: ["22": qb("Broken", completed: 1_800_000_900)], now: t0)
check("an errored torrent that then finishes went through", entry(q, "22")?.outcome == .done)

// The NAS's word beats a finish on the seedbox; a finish does not undo the NAS's word.
q.absorb([ev(20, "sorted", "11", "Some App: on the NAS in /queue/Vol1/Apps", at: 900)])
check("the NAS copy replaces 'downloaded'", entry(q, "11")?.text == "On the NAS in Apps", entry(q, "11")?.text ?? "nil")
q.observe(qb: ["11": qb("Some App", completed: 1_800_000_500, category: "Apps")], now: t0)
check("and stays", entry(q, "11")?.text == "On the NAS in Apps")
q.observe(qb: ["11": qb("Some App", state: "missingFiles", completed: 1_800_000_500)], now: t0)
check("files gone after it went through do not make it a failure", entry(q, "11")?.outcome == .done)

// qBittorrent's name is the real one.
var n = TorrentHistoryLog()
n.absorb([ev(1, "sorted", "ff", "Title: Subtitle: on the NAS in /queue/V/Movies")])
check("with one message, the name is cut where the NAS cut it", entry(n, "ff")?.name == "Title")
n.observe(qb: ["FF": qb("Title: Subtitle", completed: 1)], now: t0)
check("qBittorrent's name replaces it", entry(n, "ff")?.name == "Title: Subtitle", entry(n, "ff")?.name ?? "nil")

// MARK: - Sends that never arrived

var s = TorrentHistoryLog()
s.sendFailed(id: "send-1", name: "Big Movie", why: "qBittorrent refused the sign-in", at: t0)
check("a failed send is listed as failed", entry(s, "send-1")?.outcome == .failed)
check("with why", entry(s, "send-1")?.text == "Never reached qBittorrent: qBittorrent refused the sign-in")

// MARK: - Odds and ends

check("the shared name of two messages", TorrentHistoryLog.commonName("A: b: c", "A: b: d") == "A: b")
check("no shared name when they differ from the start", TorrentHistoryLog.commonName("A: x", "B: x") == nil)
check("a path off the queue keeps its folders",
      TorrentHistoryLog.place("/queue/Vol2/TV-Shows/Show (2018)/Season 2") == "TV-Shows/Show (2018)/Season 2")
check("a path elsewhere is left alone", TorrentHistoryLog.place("/somewhere/else") == "/somewhere/else")
check("no outcome while still copying",
      TorrentHistoryLog.verdict(kind: "transfer", detail: "copying to the NAS", upgrade: false, show: nil) == nil)
check("a copy that could not finish says why",
      TorrentHistoryLog.verdict(kind: "transfer", detail: "could not copy it to the NAS -- disk full", upgrade: false,
                                show: nil)?.text == "Could not copy it to the NAS: disk full")

var cal = Calendar(identifier: .gregorian)
cal.timeZone = TimeZone(identifier: "UTC")!
let now = Date(timeIntervalSince1970: 1_800_000_000)
check("just now", TorrentHistoryLog.when(now.addingTimeInterval(-20), now: now, calendar: cal) == "Just now")
check("minutes", TorrentHistoryLog.when(now.addingTimeInterval(-300), now: now, calendar: cal) == "5m ago")
check("hours", TorrentHistoryLog.when(now.addingTimeInterval(-7200), now: now, calendar: cal) == "2h ago")
check("older is a date", !TorrentHistoryLog.when(now.addingTimeInterval(-10 * 86400), now: now, calendar: cal)
        .contains("ago"))

var big = TorrentHistoryLog()
big.absorb((1...200).map { ev($0, "sorted", "h\($0)", "T\($0): on the NAS in /queue/V/Movies", at: Double($0)) })
check("only the newest are kept", big.list.count == TorrentHistoryLog.keep, "\(big.list.count)")
check("the newest", big.list.first?.id == "h200")

let saved = try! JSONEncoder().encode(log)
check("it survives a relaunch", (try? JSONDecoder().decode(TorrentHistoryLog.self, from: saved)) == log)

print(failures == 0 ? "history: all passed" : "history: \(failures) FAILED")
exit(failures == 0 ? 0 : 1)
