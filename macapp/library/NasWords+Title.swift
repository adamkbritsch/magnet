import Foundation

/// A row of a title's page: what it is about, how that is, and what can be done.
struct Fact: Equatable {
    let key: String
    let text: String
    let note: String
    let needsOwner: Bool
    var levers: [Lever]

    init(_ key: String, _ text: String, _ note: String, needsOwner: Bool = false, levers: [Lever] = []) {
        (self.key, self.text, self.note, self.needsOwner, self.levers) = (key, text, note, needsOwner, levers)
    }
}

extension NasWords {
    static func about(_ t: NasTitle) -> String { about(year: t.year, film: t.film) }
    static func about(_ gone: NasGone) -> String { about(year: gone.year, film: gone.kind == "movie") }

    private static func about(year: Int?, film: Bool) -> String {
        [year.map(String.init), film ? "Film" : "TV show"].compactMap { $0 }.joined(separator: " \u{00B7} ")
    }

    static func lead(_ p: NasPage) -> String {
        let regular = p.seasons.filter { $0.number > 0 }, seasons = regular.isEmpty ? p.seasons : regular
        let here = seasons.reduce(0) { $0 + $1.here }, of = seasons.reduce(0) { $0 + $1.of }
        if p.title.film || of == 0 { return "It\u{2019}s in Plex." }
        if here >= of { return of == 1 ? "Its one episode is in Plex." : "All \(of) episodes are in Plex." }
        return "\(here) of \(of) episodes \(here == 1 ? "is" : "are") in Plex."
    }

    /// The seasons that are here, specials last. A show's only season is what the lead speaks of already.
    static func seasons(_ p: NasPage) -> [Fact] {
        guard p.seasons.count > 1 else { return [] }
        return (p.seasons.filter { $0.number > 0 } + p.seasons.filter { $0.number == 0 }).filter { $0.here > 0 }.map {
            Fact($0.number == 0 ? "Specials" : "Season \($0.number)", "\($0.here) of \(count($0.of, "episode"))", bytes($0.size))
        }
    }

    // MARK: Its rows

    /// `trash`: nil when the NAS has none. Which levers can be used now is for `NasModel.facts` to say.
    static func facts(_ p: NasPage, line: NasLine?, stage: String, followed: Bool = false, trash: NasTrash? = nil,
                      now: Date = Date(), calendar: Calendar = .current) -> [Fact] {
        let t = p.title
        let going = trash?.items.contains { $0.state == "moving" && t.folders.contains($0.from) } == true
        let state = going ? Fact("Leaves", "Now", "It\u{2019}s on its way to the Trash")
            : line.flatMap { holds($0, stage: stage) ? leaves(t, $0, stage: stage, now: now, calendar: calendar) : nil }
            ?? stays(p, stage: stage, now: now, calendar: calendar)
        var facts = [state, space(t), Fact("Files", "Named and described", "", levers: [.again])]
        if followed { facts.append(Fact("Episodes", "New ones come in as they air", "", levers: [.episodes])) }
        if let trash, state.key != "Leaves" || state.needsOwner {
            facts.append(shut(trash).map { Fact("Trash", trashShut, $0) }
                ?? Fact("Trash", "For one you don\u{2019}t want any more", "The Trash deletes it for good after 30 days" + sooner(t.stays ? 0 : 1, of: 1).within, levers: [.trash]))
        }
        return facts
    }

    /// What its line of the week's list says; nil when that line is over.
    private static func leaves(_ t: NasTitle, _ line: NasLine, stage: String, now: Date, calendar: Calendar) -> Fact? {
        // What the NAS said since is shown before the owner's yes: a new rule that speaks against it, or other files.
        let why = sentences(line.why, line.said), levers = levers(line, stays: t.stays)
        switch line.state {
        case "asked": return Fact("Stays", "Can it leave?", sentences(why, "Without your yes it stays"), needsOwner: true, levers: levers)
        case "moving", "agreed", "going": return Fact("Leaves", "Now", why, levers: levers)
        case "listed":
            guard stage == "auto", !t.stays, line.due > 0 else { return Fact("Leaves", "When you say yes", why, needsOwner: true, levers: levers) }
            let due = Date(timeIntervalSince1970: line.due), today = calendar.startOfDay(for: due) <= calendar.startOfDay(for: now)
            return Fact("Leaves", today ? "Today" : weekday(at: line.due, calendar: calendar) + ", " + day(due, now: now, calendar: calendar), why,
                        needsOwner: true, levers: levers)
        default: return nil
        }
    }

    private static func stays(_ p: NasPage, stage: String, now: Date, calendar: Calendar) -> Fact {
        let t = p.title, nothing = "Nothing automatic takes it out"
        let ends = t.keep?.until?.isEmpty == false, since = t.since.map { "Since " + day(at: $0, now: now, calendar: calendar) } ?? "For now"
        // Until when something stays only means something while it can leave after that.
        let until = ends && !stage.isEmpty ? t.keep?.until.map { day($0, now: now, calendar: calendar) } : nil
        if t.made { return Fact("Stays", "For good", "You made this one, so it always stays") }
        if t.stays {
            // The mover says no to any other move while this one waits. Keep takes this one back.
            if t.moved { return Fact("Visiting", "On its way there", until.map { "It stays there until \($0) or longer" } ?? "", levers: [.keep]) }
            guard let move = p.move, move.why.isEmpty else { return Fact("Stays", "For good", sentences(nothing, cant(p, "Visiting"))) }
            return Fact("Stays", "For good", nothing, levers: [.stopKeeping])
        }
        if !t.moved, t.keep != nil, !ends { return Fact("Stays", "For good", nothing, levers: [.stopKeeping]) }
        let cant = cant(p, "Staying"), keep: [Lever] = cant.isEmpty ? [.keep] : []
        if t.moved {
            return Fact("Visiting", stage.isEmpty ? since : until.map { "Until \($0) or longer" } ?? "For a month or longer", sentences("You moved it here yourself", cant), levers: keep)
        }
        if ends {
            return Fact("Stays", until.map { "Until \($0)" } ?? "For now", sentences(t.keep?.why == "watching" ? "You\u{2019}re still watching it" : "", cant), levers: keep)
        }
        return Fact("Visiting", since,
                    sentences(stage.isEmpty ? "" : stage == "auto" ? "It can leave when Magnet needs the room" : "It only leaves when you say yes", cant), levers: keep)
    }

    private static func cant(_ p: NasPage, _ to: String) -> String {
        p.move.flatMap { $0.why.isEmpty ? nil : "It can\u{2019}t move to \(to): \($0.why)" } ?? ""
    }

    private static func space(_ t: NasTitle) -> Fact {
        var volumes: [String] = []
        for folder in t.folders.isEmpty ? [t.volume] : t.folders {
            let name = folder.split(separator: "/").dropFirst().first.map(String.init) ?? volume(t.volume)
            if !volumes.contains(name) { volumes.append(name) }
        }
        let on = "n " + volumes.joined(separator: " and ")
        return Fact("Space", t.size.map { bytes($0) + " o" + on } ?? "O" + on, t.folders.count > 1 ? "In \(t.folders.count) folders" : "")
    }

    /// Parts of a note, those that say something, each with a capital, and a full stop between them.
    private static func sentences(_ parts: String...) -> String {
        parts.filter { !$0.isEmpty }.map { $0.prefix(1).uppercased() + ($0.hasSuffix(".") ? $0.dropFirst().dropLast() : $0.dropFirst()) }.joined(separator: ". ")
    }

    static func unread(_ why: String) -> String { "This page can\u{2019}t be read now: \(why)" }

    static func again(_ t: NasTitle) -> String { "\(t.title)\u{2019}s files are being named and described again." }

    // MARK: The Trash's question

    static let keptByOwner = "You keep this one."
    static let trashShut = "Nothing can go into the Trash now"

    /// Why; nil while something can.
    static func shut(_ trash: NasTrash) -> String? { trash.off.isEmpty ? nil : sentences(trash.off) }

    /// Nothing automatic lets it go, and it isn't on its way to Visiting either.
    static func kept(_ t: NasTitle) -> Bool { t.stays ? !t.moved : t.keep.map { ($0.until ?? "").isEmpty && !t.moved } ?? false }

    static func trashAsk(_ titles: [NasTitle]) -> String {
        "Move \(titles.count == 1 ? titles[0].title : "these \(titles.count) titles") to the Trash?"
    }

    /// The Trash makes room for what is new, or where a volume has next to none, with what was visiting. What stayed has all its
    /// 30 days. `within`: for the sentence that has the 30 days, when it goes for all of them; `after`: behind it, when only some visit.
    static func sooner(_ visiting: Int, of all: Int) -> (within: String, after: String) {
        if visiting == 0 { return ("", "") }
        return visiting == all ? (", or sooner if \(all == 1 ? "its" : "their") volume runs out of room", "") : ("", " What visits goes sooner if its volume runs out of room.")
    }

    static func trashWhat(_ titles: [NasTitle]) -> String {
        let sooner = sooner(titles.filter { !$0.stays }.count, of: titles.count)
        let then = "files stay in the Trash for 30 days, then they\u{2019}re deleted for good\(sooner.within)." + sooner.after
        guard titles.count == 1 else { return "They leave Plex right away. Their " + then }
        return (kept(titles[0]) ? keptByOwner + " " : "") + "It leaves Plex right away. Its " + then
    }

    /// Over a question that took the place of the one the owner said yes to.
    static func askedAgain(_ titles: [NasTitle]) -> String {
        "\(titles.count == 1 ? "Its" : "Their") files changed just now, so here is the question again."
    }

    /// What to mind before a yes to this title. The NAS says which folders the yes is for; those the list has may be others.
    static func minds(_ t: NasTitle, _ q: NasQuestion) -> [String] {
        func place(_ folder: String) -> String { folder.split(separator: "/").dropFirst().joined(separator: "/") }
        let goes = q.folders?.map(\.folder) ?? t.folders, stays = t.folders.filter { !goes.contains($0) }
        return (t.keep?.why == "watching" ? ["You\u{2019}re still watching it."] : [])
            + (goes.count > 1 ? [stays.isEmpty ? "It\u{2019}s in \(goes.count) folders, and every copy goes." : "\(goes.count) of its folders go."] : [])
            + goes.filter { !t.folders.contains($0) }.map { "This folder has the same name and goes too: \(place($0))." }
            + stays.map { "Its copy in \(place($0)) stays." } + (q.warnings ?? [])
    }
}
