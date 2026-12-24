import Foundation

enum NextLever { case runRows, runChoose, runMessage }

/// Something Magnet will do by itself, and what starts it now.
struct NextJob: Equatable {
    let when: String
    let what: String
    let lever: NextLever?

    init(_ when: String, _ what: String, lever: NextLever?) { (self.when, self.what, self.lever) = (when, what, lever) }
}

struct DayLine: Equatable { let time: String, text: String }

/// What happened on one day to one episode or title.
struct DayStory: Equatable, Identifiable {
    let id: String
    let name: String
    /// The show whose page its name opens, or the title.
    let seriesId: Int?
    let titleID: String?
    let lines: [DayLine]
}

enum ActivityFilter: String, CaseIterable {
    case all = "All", library = "In the library", refused = "Refused", problems = "Problems"

    /// `events`: one episode's or one title's, the newest first.
    func takes(_ events: [AutoActivity]) -> Bool {
        switch self {
        case .all: return true
        case .library: return events[0].seriesId != nil && (events[0].category == .library || events.contains { $0.kind == "transferred" })
        case .refused: return events.contains { $0.category == .refused }
        case .problems: return events.contains { $0.category == .problem || ActivityDays.wentWrong($0) }
        }
    }
}

enum ActivityDays {
    /// The titles by how the NAS's lines name them, a folder's own name included, and by their folders, so that not every line
    /// is compared with every title.
    private struct Names {
        private var named: [String: NasTitle] = [:], folders: [String: NasTitle] = [:]
        /// The names that fit more than one title, and those of what has left.
        private var unsure: Set<String> = [], left: Set<String> = []

        init(_ titles: [NasTitle], gone: [NasGone] = []) {
            left = Set(gone.flatMap { [$0.title, Self.full($0.title, $0.year)] })
            for t in titles {
                for folder in t.folders { folders[folder] = t }
                for name in Set([t.title, Self.full(t.title, t.year)] + t.folders.map(Self.last)) {
                    if let other = named.updateValue(t, forKey: name), other.id != t.id { unsure.insert(name) }
                }
            }
        }

        func knows(_ name: String) -> Bool { named[name] != nil || left.contains(name) }
        func fitsSeveral(_ name: String) -> Bool { unsure.contains(name) }

        /// The title a line is about. Its folder says which, and then no other of that name is meant.
        func title(_ e: AutoActivity, named name: String) -> NasTitle? {
            if let folder = e.folder { return folders[folder] }
            if name.hasPrefix("/") { return holding(name) }
            return fitsSeveral(name) ? nil : named[name]
        }

        /// The title in whose folder a path is.
        private func holding(_ path: String) -> NasTitle? {
            var path = path
            while let cut = path.lastIndex(of: "/") {
                if let t = folders[path] { return t }
                path = String(path[..<cut])
            }
            return nil
        }

        /// What a title is called on the page: as it's called elsewhere in the app, and never by a path.
        func shown(_ name: String, _ t: NasTitle?) -> String { t.map { name == $0.title ? name : Self.full($0.title, $0.year) } ?? (name.hasPrefix("/") ? Self.last(name) : name) }

        /// Whether a line's folder is that of this name: a folder's has a dash for a colon, and leaves out what can't be in one.
        static func fits(_ name: String, _ folder: String) -> Bool {
            func plain(_ s: String) -> String { s.lowercased().filter { $0.isLetter || $0.isNumber } }
            let folder = last(folder), year = folder.range(of: " \\(\\d{4}\\)$", options: .regularExpression)
            return [folder, year.map { String(folder[..<$0.lowerBound]) } ?? folder].map(plain).contains(plain(name))
        }

        private static func full(_ title: String, _ year: Int?) -> String { year.map { "\(title) (\($0))" } ?? title }
        static func last(_ path: String) -> String { path.split(separator: "/").last.map(String.init) ?? path }
    }

    // MARK: What happened

    /// `events`: the newest first, as the NAS gives them. So are the days and what is in them, but a story is told from its beginning.
    static func days(_ events: [AutoActivity], titles: [NasTitle], gone: [NasGone] = [], filter: ActivityFilter = .all, now: Date = Date(),
                     calendar: Calendar = .current) -> [(day: String, stories: [DayStory])] {
        let names = Names(titles, gone: gone)
        var order: [Date] = [], keys: [Date: [String]] = [:], stories: [String: [AutoActivity]] = [:]
        for e in events where !unsaid.contains(e.kind) {
            guard let date = e.date else { continue }
            let day = calendar.startOfDay(for: date), key = "\(day.timeIntervalSince1970) \(about(e, names))"
            if keys[day] == nil { order.append(day) }
            if stories[key] == nil { keys[day, default: []].append(key) }
            stories[key, default: []].append(e)
        }
        return order.compactMap { day in
            let shown = keys[day]!.filter { filter.takes(stories[$0]!) }.map { story($0, stories[$0]!, names, calendar) }
            return shown.isEmpty ? nil : (self.day(day, now: now, calendar: calendar), shown)
        }
    }

    /// The episode or the title an event is about. While nobody can say which title it is, it belongs to no other event.
    private static func about(_ e: AutoActivity, _ names: Names) -> String {
        if let show = e.seriesId, let season = e.season { return "s\(show)-\(season)-\(e.episode ?? 0)" }
        guard let name = line(e, names)?.name else { return e.folder ?? "" }
        return names.title(e, named: name)?.id ?? e.folder ?? (names.fitsSeveral(name) ? "\(name) \(e.id)" : name)
    }

    private static func story(_ id: String, _ events: [AutoActivity], _ names: Names, _ calendar: Calendar) -> DayStory {
        let e = events[0], episode = e.seriesId != nil && e.season != nil
        let name = episode ? [e.series ?? "", e.code ?? ""].filter { !$0.isEmpty }.joined(separator: ", ") : line(e, names)?.name
        let title = episode ? nil : name.flatMap { names.title(e, named: $0) }
        var lines: [DayLine] = []
        for e in events.reversed() {
            let line = DayLine(time: time(e.date!, calendar), text: text(e, episode ? Names([]) : names))
            // The NAS looks at its descriptions every hour, and notes each time what still stands.
            if e.kind.hasPrefix("nfo_") { lines.removeAll { $0.text == line.text } }
            lines.append(line)
        }
        return DayStory(id: id, name: name.map { episode ? $0 : names.shown($0, title) } ?? "Automatic", seriesId: episode ? e.seriesId : nil,
                        titleID: title?.id, lines: lines)
    }

    private static func text(_ e: AutoActivity, _ names: Names) -> String {
        if e.kind == "transferred", !e.badges.isEmpty { return ([e.text] + e.badges.map(\.text)).joined(separator: ", ") }
        // The NAS cuts at the first colon, which may be one in the title. And of a move, e.text has only the reason.
        guard let (name, rest) = line(e, names) ?? following(e), name != e.subject || e.kind == "move" else { return e.text }
        return rest.replacingOccurrences(of: " -- ", with: ": ")
    }

    /// Notes the NAS writes for whoever works on it.
    private static let unsaid: Set<String> = ["nfo_note_unused", "nfo_evidence_dropped"]

    static func capital(_ s: some StringProtocol) -> String { s.prefix(1).uppercased() + s.dropFirst() }

    /// Which shows Magnet follows is about Magnet, whatever is in their names. Where the NAS puts them says nothing to the owner.
    private static func following(_ e: AutoActivity) -> (name: String, rest: String)? {
        guard e.kind == "follow" || e.kind == "unfollow" else { return nil }
        return ("", capital(e.message.range(of: " in /", options: .backwards).map { e.message[..<$0.lowerBound] } ?? e.message[...]))
    }

    /// A move that didn't come about, a title that didn't get to the Trash, or a deletion that stopped. The NAS marks none of
    /// them, so of the Trash it is whatever isn't one of its steps.
    static func wentWrong(_ e: AutoActivity) -> Bool {
        func says(_ pattern: String) -> Bool { e.message.range(of: ": (\(pattern))", options: .regularExpression) != nil }
        switch e.kind {
        case "move": return says("(library move|new names for its files|move to the Trash|way back from the Trash) (failed|rolled back|refused)|not (copied|moved) to ")
        case "trash": return !says("in the Trash|on its way|put back|back in|to be deleted|deleting|deleted")
        default: return false
        }
    }

    /// What the NAS says of a move that went well, and how that is said here.
    private static let moves = ["new names for its files moved": "Its files have new names", "library move moved": "Moved in the library",
                                "move to the Trash moved": "Moved to the Trash", "way back from the Trash moved": "Back from the Trash"]

    /// Whom an event is about and what it says of it, in the owner's words where the NAS has only its own; nil when it's about Automatic itself.
    private static func line(_ e: AutoActivity, _ names: Names) -> (name: String, rest: String)? {
        switch e.kind {
        case "follow", "unfollow": return nil
        // These are nothing but a path.
        case "nfo_held_split": return (e.message, "In more than one folder, so it isn\u{2019}t described yet")
        case "nfo_missing": return (home(e.message), "\(Names.last(e.message)) isn\u{2019}t on the NAS any more")
        case "nfo_no_plex": return (home(e.message), "Plex didn\u{2019}t list \(Names.last(e.message)) in time")
        case "nfo_name":
            guard let cut = e.message.range(of: " has its name already") ?? e.message.range(of: " keeps its name") else { break }
            let path = String(e.message[..<cut.lowerBound])
            return (home(path), Names.last(path) + e.message[cut.lowerBound...])
        case "move":
            guard let (name, rest) = name(e.message, names, folder: e.folder), let (words, text) = moves.first(where: { rest.hasPrefix($0.key) }) else { break }
            return (name, text + rest.dropFirst(words.count))
        default: break
        }
        return name(e.message, names, folder: e.folder).map { ($0.name.hasPrefix("/") ? home($0.name) : $0.name, capital($0.rest)) }
    }

    /// The endings of a title's files. A folder's name can have a dot in it too, so only these make one a file.
    private static let endings: Set<String> = ["mkv", "mp4", "m4v", "avi", "mov", "ts", "m2ts", "webm", "wmv",
                                               "srt", "ass", "ssa", "sub", "idx", "sup", "vtt", "nfo", "jpg", "jpeg", "png"]

    /// The title's folder that a file is in. A show's are in one for each season.
    private static func home(_ path: String) -> String {
        var parts = path.split(separator: "/")
        if let file = parts.last, let dot = file.lastIndex(of: "."), endings.contains(file[file.index(after: dot)...].lowercased()) { parts.removeLast() }
        if let season = parts.last, season.range(of: "^(Season \\d+|Specials)$", options: .regularExpression) != nil { parts.removeLast() }
        return parts.isEmpty ? path : "/" + parts.joined(separator: "/")
    }

    /// Whom a line of the NAS's is about, and the rest of it. A title may have a colon of its own, so the one that its folder is
    /// named after counts, or the longest that is known; without one it is what stands before the first colon.
    static func name(_ message: String, titles: [NasTitle]) -> (name: String, rest: String)? { name(message, Names(titles)) }

    private static func name(_ message: String, _ names: Names, folder: String? = nil) -> (name: String, rest: String)? {
        var cuts: [Range<String.Index>] = [], from = message.startIndex
        while let cut = message.range(of: ": ", range: from..<message.endIndex) {
            cuts.append(cut)
            from = cut.upperBound
        }
        func last(_ fits: (String) -> Bool) -> Range<String.Index>? { cuts.last { fits(String(message[..<$0.lowerBound])) } }
        guard let cut = folder.flatMap({ folder in last { Names.fits($0, folder) } }) ?? last(names.knows) ?? cuts.first else { return nil }
        return (String(message[..<cut.lowerBound]), String(message[cut.upperBound...]))
    }

    // MARK: What runs next

    /// Only what is on and what the NAS would really run, the soonest first. Pause is about downloads and stops none of these.
    static func next(_ d: NasDecider?, _ w: NasWriting?, _ trash: NasTrash?, canLeave: Bool = true, now: Date = Date(), calendar: Calendar = .current) -> [NextJob] {
        var jobs: [(at: Date, job: NextJob)] = []
        func add(_ running: Bool, _ next: String?, _ what: String, _ lever: NextLever) {
            if running {
                jobs.append((.distantPast, NextJob("Now", what, lever: nil)))
            } else if let next {
                jobs.append((date(next, calendar) ?? .distantFuture, NextJob(moment(next, now: now, calendar: calendar), what, lever: lever)))
            }
        }
        if let rows = d?.rows, rows.on { add(rows.running, rows.next, "Orders your rows in Plex", .runRows) }
        // This one names its next day also while it couldn't run.
        if let d, d.choose.stage != "off", canLeave || d.choose.practises, d.connection?.test?.passed == true {
            add(d.choose.running, d.choose.next, "Chooses what may leave", .runChoose)
        }
        if let w, w.write { add(w.running, w.next, "Writes to you when something stands out", .runMessage) }
        let coming = trash?.items.compactMap { item in item.state == "in" ? item.until.map { (item.title, $0) } : nil }.min { $0.1 < $1.1 }
        if let (title, until) = coming {
            let date = Date(timeIntervalSince1970: until)
            jobs.append((date, NextJob(day(date, now: now, calendar: calendar), "Deletes \(title) from the Trash for good", lever: nil)))
        }
        return jobs.enumerated().sorted { ($0.element.at, $0.offset) < ($1.element.at, $1.offset) }.map(\.element.job)
    }

    // MARK: Times

    /// A day without a time is its beginning.
    private static func date(_ iso: String, _ calendar: Calendar) -> Date? {
        AutoDate.parse(iso) ?? NasWords.date(iso, calendar: calendar).map(calendar.startOfDay)
    }

    /// "Tomorrow, 3:30 AM"; for a day without a time only the day.
    private static func moment(_ iso: String, now: Date, calendar: Calendar) -> String {
        if let date = AutoDate.parse(iso) { return "\(day(date, now: now, calendar: calendar)), \(time(date, calendar))" }
        return NasWords.date(iso, calendar: calendar).map { day($0, now: now, calendar: calendar) } ?? iso
    }

    /// "Today", "Tomorrow", a weekday within six days either way, or "January 22".
    static func day(_ date: Date, now: Date, calendar: Calendar) -> String {
        let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: now), to: calendar.startOfDay(for: date)).day ?? 0
        switch days {
        case 0: return "Today"
        case 1: return "Tomorrow"
        case -6...6: return NasWords.weekday(at: date.timeIntervalSince1970, calendar: calendar)
        default: return NasWords.day(date, now: now, calendar: calendar)
        }
    }

    static func time(_ date: Date, _ calendar: Calendar) -> String {
        var style = Date.FormatStyle.dateTime.hour().minute()
        style.timeZone = calendar.timeZone
        style.locale = calendar.locale ?? .current
        return date.formatted(style)
    }
}

/// The page's texts that depend on nothing.
enum ActivityWords {
    static let nothingNext = "Nothing is planned."
    static let nothingDone = "Nothing has happened yet. What Magnet does shows up here."
    static let nothingLikeIt = "Nothing like that so far."
    static let reading = "Reading what happened\u{2026}"
    static let wrote = "wrote to you"
    static let writes = "Your AI writes"
    static let settings = "AI Settings\u{2026}"
    static let run = "Run Now"
    static let all = [nothingNext, nothingDone, nothingLikeIt, reading, wrote, writes, settings, run] + ActivityFilter.allCases.map(\.rawValue)
}

extension NasWords {
    static func sonarr(_ h: AutoHealth) -> Mark {
        if h.sonarr { return Mark(text: "Working") }
        return h.streaming == true ? Mark(text: "Paused while Plex plays") : Mark(text: "Not answering", needsOwner: true)
    }

    static func seedbox(_ h: AutoHealth) -> Mark {
        if h.seedboxBlocked { return Mark(text: "It refused the sign-in", needsOwner: true) }
        guard h.seedboxLogin else { return Mark(text: "It needs your sign-in", needsOwner: true) }
        guard let free = h.freeBytes else { return Mark(text: "Signed in") }
        return Mark(text: "Signed in, \(bytes(free))" + (h.quotaBytes.map { " of \(bytes($0))" } ?? "") + " free")
    }

    static func nas(error: String?, paused: Bool) -> Mark {
        if let error { return Mark(text: error, needsOwner: true) }
        return Mark(text: paused ? "Automatic is paused: nothing new is searched for, started or copied" : "Working")
    }

    static func ai(_ d: NasDecider, now: Date = Date(), calendar: Calendar = .current) -> Mark {
        guard let c = d.connection else { return Mark(text: "Not connected") }
        guard let test = c.test, !test.running, let passed = test.passed else {
            return Mark(text: "\(c.model), " + (c.test?.running == true ? "being tested now" : "not tested yet"))
        }
        guard passed else { return Mark(text: "\(c.model), didn\u{2019}t pass its test", needsOwner: true) }
        guard let at = test.at.map({ Date(timeIntervalSince1970: $0) }) else { return Mark(text: "\(c.model), passed its test") }
        let day = ActivityDays.day(at, now: now, calendar: calendar)
        return Mark(text: "\(c.model), answered \(day == "Today" ? "today" : "on \(day)") at \(ActivityDays.time(at, calendar))")
    }
}
