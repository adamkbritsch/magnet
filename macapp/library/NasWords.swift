import Foundation

/// The line under a title, and whether it is one that needs the owner (then it is orange).
struct Mark: Equatable {
    let text: String
    let needsOwner: Bool

    init(text: String, needsOwner: Bool = false) { (self.text, self.needsOwner) = (text, needsOwner) }
}

/// Every line of text on the pages about the NAS that depends on a state. Nothing here says or hints that a
/// title is there again once it left.
enum NasWords {
    private static let months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                                 "November", "December"]
    private static let weekdays = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

    // MARK: Days, sizes and names

    /// "January 22"; with the year when it is another one and more than three months away.
    static func day(_ date: Date, now: Date, calendar: Calendar) -> String {
        let d = calendar.dateComponents([.year, .month, .day], from: date), month = (d.month ?? 1) - 1
        let near = calendar.date(byAdding: .month, value: 3, to: now).map { date > now && date < $0 } ?? false
        let year = near || d.year == calendar.component(.year, from: now) ? "" : ", \(d.year ?? 0)"
        return "\(months[month]) \(d.day ?? 1)\(year)"
    }

    static func day(at seconds: Double, now: Date, calendar: Calendar) -> String {
        day(Date(timeIntervalSince1970: seconds), now: now, calendar: calendar)
    }

    /// A day as the NAS writes it, "2027-01-22".
    static func day(_ iso: String, now: Date, calendar: Calendar) -> String {
        date(iso, calendar: calendar).map { day($0, now: now, calendar: calendar) } ?? iso
    }

    static func date(_ iso: String, calendar: Calendar) -> Date? {
        let p = iso.prefix(10).split(separator: "-").compactMap { Int($0) }
        guard p.count == 3 else { return nil }
        return calendar.date(from: DateComponents(year: p[0], month: p[1], day: p[2], hour: 12))
    }

    static func weekday(at seconds: Double, calendar: Calendar) -> String {
        weekdays[calendar.component(.weekday, from: Date(timeIntervalSince1970: seconds)) - 1]
    }

    /// "8.9 GB", "43 GB", "116 GB", "1.4 TB", here and in Files. In thousands, as Finder counts.
    static func size(_ n: Int64) -> String {
        guard n > 0 else { return "0 KB" }
        let units = ["KB", "MB", "GB", "TB"]
        var v = Double(n) / 1000, unit = 0
        while v.rounded() >= 1000, unit < units.count - 1 { v /= 1000; unit += 1 }
        let tenths = (v * 10).rounded() / 10
        if unit == 0 || tenths >= 100 || tenths == tenths.rounded() { return "\(Int(max(1, v.rounded()))) \(units[unit])" }
        return "\(tenths) \(units[unit])"
    }

    /// The room something takes on a volume, where less than 1 MB makes no difference.
    static func bytes(_ n: Int64) -> String { n > 0 ? size(max(n, 1_000_000)) : "0 GB" }

    static func volume(_ path: String) -> String { (path as NSString).lastPathComponent }

    /// "1,234"
    static func number(_ n: Int) -> String { n.formatted(.number.locale(Locale(identifier: "en_US"))) }

    static func count(_ n: Int, _ one: String, _ many: String? = nil) -> String { "\(number(n)) \(n == 1 ? one : many ?? one + "s")" }

    // MARK: A title

    /// Whether this line means something for the title now. While the AI only practises, what it lists doesn't, and without the Trash
    /// (`stage` "") nothing that only waits does.
    static func holds(_ line: NasLine, stage: String) -> Bool {
        !["listed", "asked"].contains(line.state) || line.by == "you" && !stage.isEmpty || ["ask", "auto"].contains(stage)
    }

    static func mark(_ t: NasTitle, line: NasLine?, stage: String, now: Date = Date(), calendar: Calendar = .current) -> Mark {
        if let line, holds(line, stage: stage) {
            switch line.state {
            case "asked": return Mark(text: "Can it leave?", needsOwner: true)
            case "moving", "agreed", "going": return Mark(text: "Leaving now")
            case "listed":
                guard stage == "auto", !t.stays, line.due > 0 else { return Mark(text: "Ready to leave", needsOwner: true) }
                let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: now),
                                                   to: calendar.startOfDay(for: Date(timeIntervalSince1970: line.due))).day ?? 0
                return Mark(text: days <= 0 ? "Leaves today" : "Leaves on " + (days < 7 ? weekday(at: line.due, calendar: calendar)
                                                                              : day(at: line.due, now: now, calendar: calendar)), needsOwner: true)
            default: break
            }
        }
        if t.stays { return Mark(text: t.moved ? "Moving to Visiting" : "Stays") }
        // Until when something stays only means something while it can leave after that.
        if let keep = t.keep, !stage.isEmpty || !t.moved {
            guard !stage.isEmpty, let until = keep.until, !until.isEmpty else { return Mark(text: "Stays") }
            return Mark(text: (t.moved ? "Here until " : "Stays until ") + day(until, now: now, calendar: calendar))
        }
        return Mark(text: t.since.map { "Since " + day(at: $0, now: now, calendar: calendar) } ?? "Visiting")
    }

    /// "Leaving Sunday" when everything on the list leaves by itself on one day.
    static func leavingHeading(_ lines: [NasLine], stage: String, calendar: Calendar = .current) -> String {
        let days = Set(lines.map { calendar.startOfDay(for: Date(timeIntervalSince1970: $0.due)) })
        guard stage == "auto", days.count == 1, let due = lines.first?.due, due > 0 else { return "Leaving" }
        return "Leaving " + weekday(at: due, calendar: calendar)
    }

    // MARK: A volume

    /// The bytes that must leave before the volume is at its goal, with the coming month's episodes counted in.
    static func needed(_ v: NasVolume) -> Int64 {
        guard v.size > 0 else { return 0 }
        return max(0, v.size - v.free + (v.episodes ?? 0) - v.size / 100 * Int64(v.goal) - v.size % 100 * Int64(v.goal) / 100)
    }

    static func goalLine(_ v: NasVolume) -> (text: String, over: Bool) {
        guard v.size > 0 else { return ("Your NAS says nothing about it now", false) }
        let over = needed(v), used = v.size - v.free + (v.episodes ?? 0)
        guard over > 0 else { return ("\(bytes(Int64(Double(v.size) * Double(v.goal) / 100) - used)) left before your goal", false) }
        let points = Int((Double(over) / Double(v.size) * 100).rounded())
        return (points == 0 ? "Just over your goal" : "\(count(points, "point")) over your goal", true)
    }
}

extension AutoHealth {
    /// Why nothing that Sonarr knows is there now; nil while it answers. It is off while Plex plays, and then follows no show.
    var withoutSonarr: String? {
        if sonarr { return nil }
        if streaming == true { return "Sonarr is paused while something plays in Plex. The shows you follow are back when it ends." }
        return "Sonarr isn\u{2019}t answering" + ((sonarrError ?? "").isEmpty ? "." : ": \(sonarrError!)")
    }
}
