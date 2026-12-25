import Foundation

/// What a volume's bar is made of, in the bar's and the legend's order.
enum VolumePart: CaseIterable {
    case movies, shows, other, visiting, episodes

    var title: String {
        switch self {
        case .movies: return "Movies"
        case .shows: return "TV shows"
        case .other: return "Everything else"
        case .visiting: return "Visiting"
        case .episodes: return "This month\u{2019}s new episodes"
        }
    }

    /// The parts to explain: new episodes only once a volume knows how much they need.
    static func legend(_ volumes: [NasVolume]) -> [VolumePart] { allCases.filter { $0 != .episodes || volumes.contains { $0.episodes != nil } } }

    func bytes(_ v: NasVolume) -> Int64 {
        switch self {
        case .movies: return v.movies
        case .shows: return v.shows
        case .other: return v.other
        case .visiting: return v.visiting
        case .episodes: return v.episodes ?? 0
        }
    }
}

/// What can be pressed in Storage and in its dialogs.
enum StorageButton: String, CaseIterable, Identifiable {
    case makeRoom = "Make Room\u{2026}", putBack = "Put Back", deleteNow = "Delete Now\u{2026}"
    case cancel = "Cancel", delete = "Delete", keepAndMakeRoom = "Keep It and Make Room\u{2026}", keep = "Keep It", notNow = "Not Now"

    var id: String { rawValue }

    /// What the owner can do now about something in the Trash. `lists`: the NAS names the files a deletion takes; without that nobody
    /// can agree to one.
    static func levers(_ item: NasTrashed, lists: Bool) -> [StorageButton] {
        guard item.folder != nil else { return [] }
        switch item.state {
        case "in", "stopped": return lists ? [.putBack, .deleteNow] : [.putBack]
        case "deleting" where !item.why.isEmpty: return [.putBack]       // it waits for something, so it isn't too late
        default: return []
        }
    }
}

extension NasWords {
    // MARK: A volume

    static func fullLine(_ v: NasVolume) -> String {
        guard v.size > 0 else { return "" }
        // It isn't 100% full while something is free.
        let used = min(v.free > 0 ? 99 : 100, Int((Double(v.size - v.free) / Double(v.size) * 100).rounded()))
        let line = "\(used)% full, \(bytes(v.free)) free"
        guard let new = v.episodes, new > 0 else { return line }
        return line + (new <= v.free ? ", \(bytes(new)) of it for new episodes" : ", and new episodes need \(bytes(new))")
    }

    /// `leaving`: what is in the Trash, which still fills the volume. It needs the owner while more than that has to leave.
    static func goalText(_ v: NasVolume, leaving: Int64) -> Mark {
        let line = goalLine(v)
        return Mark(text: line.text + (line.over && leaving > 0 ? ", with \(bytes(leaving)) in the Trash" : ""), needsOwner: needed(v) > leaving)
    }

    /// The bar for who can't see it.
    static func barText(_ v: NasVolume) -> String {
        (VolumePart.allCases.filter { $0.bytes(v) > 0 }.map { "\($0.title) \(bytes($0.bytes(v)))" } + ["your goal \(v.goal)%"]).joined(separator: ", ")
    }

    /// `free` is what the plan has left, or, without one, what the whole server has; nil while nobody knows.
    static func seedbox(free: Int64?, plan: Int64?) -> String? {
        free.map { free in plan.map { "\(bytes(max(0, $0 - free))) of \(bytes($0))" } ?? "\(bytes(free)) free on its server" }
    }

    // MARK: The Trash

    static func trashed(_ item: NasTrashed, now: Date = Date(), calendar: Calendar = .current) -> Mark {
        func why(_ text: String) -> String { item.why.isEmpty ? text : "\(text): \(item.why)" }
        switch item.state {
        case "in": return Mark(text: item.until.map { "Deleted for good on " + day(at: $0, now: now, calendar: calendar) } ?? "In the Trash")
        case "moving": return Mark(text: why("On its way"))
        case "going back": return Mark(text: why("Being put back"))
        case "deleting": return Mark(text: item.why.isEmpty ? "Being deleted" : "Waiting: \(item.why)")
        case "not moved": return Mark(text: why("It didn\u{2019}t go to the Trash"), needsOwner: true)
        default: return Mark(text: why("Stopped"), needsOwner: true)
        }
    }

    /// Whole days from now until a date, with none once it has passed.
    static func daysLeft(_ at: Double, now: Date = Date()) -> Int {
        max(0, Int(((at - now.timeIntervalSince1970) / 86_400).rounded(.up)))
    }

    static func trashNote(_ items: [NasTrashed]) -> String {
        let there = items.filter { $0.state != "not moved" }
        return there.isEmpty ? "" : "\(count(there.count, "title")), \(bytes(there.reduce(0) { $0 + $1.bytes }))"
    }

    /// What to know about all of them.
    static func trashSooner(_ items: [NasTrashed]) -> String? {
        items.contains { $0.state == "in" } ? "What was visiting goes sooner if its volume runs out of room." : nil
    }

    static func deleteHeading(_ question: NasQuestion) -> String { "Delete \(question.title) for good?" }

    static func deleteText(_ question: NasQuestion) -> String {
        (question.bytes.map { "That frees \(bytes($0)). " } ?? "") + "Once these files are deleted, that can\u{2019}t be undone."
    }

    static let deletedAgain = "The files changed since you were asked."

    /// Where a folder is: "Disk2/magnet-trash/Example Movie (2020) #1".
    static func place(_ folder: String) -> String { folder.split(separator: "/").dropFirst().joined(separator: "/") }

    /// The files in it, as they lie there.
    static func deleted(_ f: NasQuestion.Folder) -> [(name: String, size: Int64)] {
        (f.list ?? []).map { ($0.path.hasPrefix(f.folder + "/") ? String($0.path.dropFirst(f.folder.count + 1)) : $0.path, $0.size) }
    }

    // MARK: Keep

    static func keepHeading(_ title: String) -> String { "Keep \(title)?" }

    static func keepText(_ volume: String, need: Int64, left: Int64) -> String {
        "It takes \(bytes(need)) to reach your goal on \(volume), and "
            + (left > 0 ? "what else is visiting there makes only \(bytes(left))." : "nothing else is visiting there.")
            + " Everything else stays, so it only leaves if you say so."
    }

    static let staysNow = "Stays from now on"

    // MARK: Make Room

    static func roomHeading(_ volume: String, enough: Bool) -> String { enough ? "Make room on \(volume)" : "Too much is staying" }

    static func roomText(_ v: NasVolume, need: Int64, leaving: Int64, visiting: Int64, days: Int) -> String {
        guard need > 0 else { return "Nothing more has to leave for your goal of \(v.goal)%." }
        let first = leaving > 0 ? "\(bytes(leaving)) is in the Trash already, and it takes \(bytes(need)) more to reach your goal of \(v.goal)%."
            : "It takes \(bytes(need)) to reach your goal of \(v.goal)%."
        let rest = visiting >= need ? "" : visiting > 0 ? " What\u{2019}s visiting makes \(bytes(visiting)) of it, and the rest only leaves if you say so."
            : " Everything there stays, and only leaves if you say so."
        return first + rest + " What you offload waits in the Trash for \(count(days, "day")) before its room is free." + sooner(1, of: 2).after
    }

    static func roomTotal(got: Int64, need: Int64) -> Mark {
        got < need ? Mark(text: "\(bytes(need - got)) short", needsOwner: true) : Mark(text: "That\u{2019}s enough")
    }

    static func roomSum(got: Int64, need: Int64) -> String { "\(bytes(got)) of \(bytes(need))" }

    static let longest = "longest without a play first"

    static func played(_ t: NasTitle, now: Date = Date(), calendar: Calendar = .current) -> String {
        t.last.map { "Last played on " + day(at: $0, now: now, calendar: calendar) } ?? "Never played"
    }

    static func showAll(_ n: Int) -> String { "Show All \(number(n))" }
    static func raiseTitle(_ goal: Int) -> String { "Raise the Goal to \(goal)%" }
    static func offloadTitle(_ n: Int) -> String { "Offload \(count(n, "Title"))" }
}
