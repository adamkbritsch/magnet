import Foundation

/// The texts of Arrivals & Departures and its dialogs.
extension NasWords {
    private static func them(_ film: Bool) -> String { film ? "Movies" : "Shows" }

    // MARK: The lists

    static func inPlex(_ t: NasTitle) -> String { "In Plex" + (t.size.map { ", " + bytes($0) } ?? "") }

    static func nothingNew(film: Bool) -> String { "\(them(film)) show up here for a week once they\u{2019}re in Plex." }

    static func nothingMoved(film: Bool) -> String { "\(them(film)) you move to Visiting show up here for a month." }

    static func nothingLeaves(film: Bool, choosing: Bool, canLeave: Bool = true) -> String {
        choosing ? "Nothing leaves right now." + (canLeave ? " \(them(film)) Magnet wants to offload show up here first." : "")
            : "Magnet won\u{2019}t offload anything by itself." + (canLeave ? " \(them(film)) you choose to offload show up here." : "")
    }

    /// How a line of the list stands, unless its heading says it already.
    static func rowState(_ line: NasLine, of t: NasTitle?, stage: String, heading: String, now: Date = Date(), calendar: Calendar = .current) -> Mark? {
        guard holds(line, stage: stage) else { return nil }
        switch line.state {
        case "asked": return Mark(text: "Can it leave?", needsOwner: true)
        case "listed" where t?.stays == true: return Mark(text: "Can it leave?", needsOwner: true)
        case "listed":
            guard stage == "auto", heading == "Leaving", let t else { return nil }
            return mark(t, line: line, stage: stage, now: now, calendar: calendar)
        default: return Mark(text: "Leaving now")
        }
    }

    static func rowWhy(_ line: NasLine) -> String { line.why.isEmpty && line.by == "you" ? "You put it here" : line.why }

    /// What the NAS said about it. Once it is on its way out, that is only news.
    static func rowSaid(_ line: NasLine) -> Mark? {
        line.said.isEmpty ? nil : Mark(text: line.said.prefix(1).uppercased() + line.said.dropFirst(), needsOwner: ["listed", "asked"].contains(line.state))
    }

    // MARK: The zone at the bottom

    /// `lines`: what the page's button offloads. `leaving`: what is on its way out of a volume, or in the Trash, which counts as gone.
    /// Nothing while no volume says how full it is.
    static func zone(volumes: [NasVolume], lines: [NasLine], leaving: (NasVolume) -> Int64, days: Int) -> (head: String, sub: String, over: Bool) {
        func need(_ v: NasVolume) -> Int64 { max(0, needed(v) - leaving(v)) }
        let known = volumes.filter { $0.size > 0 }, over = known.filter { need($0) > 0 }
        if known.isEmpty { return ("", "", false) }
        if over.isEmpty {
            let waits = known.filter { needed($0) > 0 }.reduce(Int64(0)) { $0 + leaving($1) }
            if waits > 0 { return ("Enough is leaving", "Every volume is under its goal once the Trash has deleted \(bytes(waits))", false) }
            let counted = known.allSatisfy { $0.episodes != nil }
            return ("Every volume is under its goal", "This month\u{2019}s new episodes are\(counted ? "" : "n\u{2019}t") counted in\(counted ? "" : " yet")", false)
        }
        let files = lines.flatMap(\.files)
        let short = over.reduce(Int64(0)) { sum, v in
            sum + max(0, need(v) - files.filter { $0.path.hasPrefix(v.path + "/") }.reduce(0) { $0 + $1.size })
        }
        let names = over.map { volume($0.path) }.formatted(.list(type: .and).locale(Locale(identifier: "en_US")))
        let these = lines.count == 1 ? "this title" : "these \(lines.count) titles"
        let sub = lines.isEmpty ? "It takes \(bytes(short))\(over.contains { leaving($0) > 0 } ? " more" : "") to change that"
            : short > 0 ? "Offloading \(these) is still \(bytes(short)) short"
            : "Offload \(these) and " + (over.count == 1 ? "it\u{2019}s under it again" : "every volume is under its goal again") + " in \(count(days, "day"))"
        return (names + (over.count == 1 ? " is over your goal" : " are over your goals"), sub, true)
    }

    static func offloadButton(_ n: Int) -> String { "Offload " + count(n, "Title") }

    static func unasked(days: Int) -> String {
        "Titles that visit leave by themselves, and the Trash deletes them for good \(days) days later\(sooner(2, of: 2).within), even if you never looked. The ones that stay always need your yes."
    }

    // MARK: The question before anything leaves

    static func offloadHead(_ lines: [NasLine]) -> String {
        "Offload \(lines.count == 1 ? lines[0].title : count(lines.count, "title"))?"
    }

    /// `keeps`: the one title it is about is one that stays. `visiting`: how many of them the Trash may delete sooner.
    static func offloadText(_ lines: [NasLine], keeps: Bool, visiting: Int, days: Int) -> String {
        let size = bytes(lines.reduce(0) { $0 + $1.bytes }), sooner = sooner(visiting, of: lines.count)
        return lines.count == 1
            ? (keeps ? "You keep this one. " : "")
                + "It leaves Plex now, waits in the Trash for \(days) days, and is then deleted for good\(sooner.within). That frees \(size) once it\u{2019}s deleted."
            : "They leave Plex now, wait in the Trash for \(days) days, and are then deleted for good\(sooner.within).\(sooner.after) That frees \(size) once they\u{2019}re deleted."
    }

    static func everyCopy(_ folders: Int) -> String { "In \(folders) folders, and every copy goes" }

    // MARK: Choosing titles for a list

    static func chooseAction(film: Bool, leave: Bool) -> String { "\(leave ? "Offload" : "Move") a \(film ? "Movie" : "Show")\u{2026}" }

    static func chooseHead(film: Bool, leave: Bool) -> String { "\(leave ? "Offload" : "Move") a \(film ? "Movie" : "Show")\(leave ? "" : " to Visiting")" }

    /// `asked`: whether the owner is asked before anything leaves.
    static func chooseText(leave: Bool, asked: Bool = true, canLeave: Bool = true) -> String {
        leave && !asked ? "What you choose leaves by itself after a day. Until then you can take it off the list."
            : leave ? "What you choose joins the titles that are leaving. Until it leaves, you can take it off that list."
            : "What you choose visits from now on. It stays for at least a month" + (canLeave ? ", and may leave after that." : ".")
    }

    static func chooseButton(_ n: Int, leave: Bool) -> String {
        leave ? "Put \(n == 1 ? "It" : String(n)) on the List" : "Move " + count(n, "Title")
    }

    static func nothingToChoose(leave: Bool, find: String) -> String {
        find.isEmpty ? leave ? "Nothing here can go on the list now." : "Nothing here can move." : "Nothing here has \u{201C}\(find)\u{201D} in its name."
    }
}
