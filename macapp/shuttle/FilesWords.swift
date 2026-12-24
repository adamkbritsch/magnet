import Foundation

/// A part of a folder's path, and where it leads.
struct Crumb: Equatable { let name: String, path: String }

/// Every line of text in Files that depends on a size, a date, a folder or a transfer. No drawing here.
enum FilesWords {
    // MARK: Sizes and dates

    /// "8.9 GB", "43 GB", "116 GB", "1.4 TB". In thousands, as Finder counts and as the pages about the NAS do.
    static func size(_ n: Int64) -> String {
        guard n > 0 else { return "0 KB" }
        let units = ["KB", "MB", "GB", "TB"]
        var v = Double(n) / 1000, unit = 0
        while v.rounded() >= 1000, unit < units.count - 1 { v /= 1000; unit += 1 }
        let tenths = (v * 10).rounded() / 10
        if unit == 0 || tenths >= 100 || tenths == tenths.rounded() { return "\(Int(max(1, v.rounded()))) \(units[unit])" }
        return "\(tenths) \(units[unit])"
    }

    private static var formatters: [String: DateFormatter] = [:]
    /// Kept: a list asks for one per row each time it is drawn.
    private static func format(_ date: Date, _ pattern: String, _ calendar: Calendar) -> String {
        let key = pattern + calendar.timeZone.identifier
        if let f = formatters[key] { return f.string(from: date) }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        (f.calendar, f.timeZone, f.dateFormat) = (calendar, calendar.timeZone, pattern)
        formatters[key] = f
        return f.string(from: date)
    }

    /// For the column: "7:48 PM" today, "Dec 20" this year, "Feb 2025" before.
    @MainActor static func changed(_ t: Double?, now: Date = Date(), calendar: Calendar = .current) -> String {
        guard let t else { return "" }
        let date = Date(timeIntervalSince1970: t)
        if calendar.isDate(date, inSameDayAs: now) { return format(date, "h:mm a", calendar) }
        return format(date, calendar.isDate(date, equalTo: now, toGranularity: .year) ? "MMM d" : "MMM yyyy", calendar)
    }

    /// For the tooltip: "December 22, 7:48 PM", with the year when it is another one.
    @MainActor static func changedInFull(_ t: Double?, now: Date = Date(), calendar: Calendar = .current) -> String {
        guard let t else { return "" }
        let date = Date(timeIntervalSince1970: t), this = calendar.isDate(date, equalTo: now, toGranularity: .year)
        return format(date, this ? "MMMM d, h:mm a" : "MMMM d, yyyy, h:mm a", calendar)
    }

    /// "3 minutes left"; nothing when it isn't known.
    static func left(_ seconds: Int) -> String {
        guard seconds > 0 else { return "" }
        guard seconds >= 60 else { return "less than a minute left" }
        let h = seconds / 3600, m = seconds / 60 % 60
        return [h > 0 ? count(h, "hour") : "", m > 0 ? count(m, "minute") : ""].filter { !$0.isEmpty }.joined(separator: " ") + " left"
    }

    static func count(_ n: Int, _ one: String) -> String { "\(n) \(one)\(n == 1 ? "" : "s")" }

    // MARK: Folders

    /// The parts of `path` under `root`, or all of them when it isn't under it.
    static func crumbs(_ path: String, root: String) -> [Crumb] {
        var at = path == root || path.hasPrefix(root + "/") ? root : ""
        if at == "/" { at = "" }
        return path.dropFirst(at.count).split(separator: "/").map { part in
            at += "/" + part
            return Crumb(name: String(part), path: at)
        }
    }

    /// "Media / Movies".
    static func place(_ path: String, root: String) -> String { crumbs(path, root: root).map(\.name).joined(separator: " / ") }

    /// The same for a path of any side, as the line over its list reads.
    static func place(_ path: String) -> String {
        let root = ["/queue", "/seedbox"].first { path == $0 || path.hasPrefix($0 + "/") }
        return place(path, root: root ?? (NSHomeDirectory() as NSString).deletingLastPathComponent)
    }

    /// For a sentence: "In Media / Movies.", and at the top of a side "In the seedbox."
    static func spot(_ path: String) -> String {
        let place = place(path)
        return !place.isEmpty ? place : path.hasPrefix("/seedbox") ? "the seedbox" : path.hasPrefix("/queue") ? "the NAS" : "this Mac"
    }

    // MARK: Under a list

    static func footer(folders: Int, files: Int, bytes: Int64) -> String {
        let parts = [folders > 0 ? count(folders, "folder") : "", files > 0 ? count(files, "file") : ""].filter { !$0.isEmpty }
        return parts.joined(separator: " and ") + (files > 0 ? ", " + size(bytes) : "")
    }

    /// A folder too long to list whole.
    static func cut(shown: Int, of total: Int) -> String {
        let english = IntegerFormatStyle<Int>(locale: Locale(identifier: "en_US"))
        return "The first \(shown.formatted(english)) of \(total.formatted(english))"
    }

    /// What a search found. `cutShort`: it stopped before it had been everywhere.
    static func found(_ total: Int, shown: Int, cutShort: Bool = false) -> String {
        if cutShort { return "\(total) found before it took too long" }
        return total == 0 ? "Nothing found" : total > shown ? cut(shown: shown, of: total) : "\(total) found"
    }

    static func chosen(_ items: [Entry]) -> String { "\(items.count) selected" + (sum(items).map { ", " + size($0) } ?? "") }

    /// What they take together; nil when one is a folder, whose size a list doesn't tell.
    private static func sum(_ items: [Entry]) -> Int64? {
        items.isEmpty || items.contains { $0.isDir || $0.size == nil } ? nil : items.reduce(0) { $0 + ($1.size ?? 0) }
    }

    // MARK: Between the two sides

    /// What is sent, and where. `ready`: the right side shows a folder things can go into.
    static func send(_ items: [Entry], into place: String, free: Int64?, ready: Bool) -> (title: String, detail: String) {
        let title = items.isEmpty ? "Select something on the left to send it" : items.count == 1 ? items[0].name : count(items.count, "item")
        guard ready else { return (title, "Open the folder it should go into on the right first") }
        return (title, ["into " + place, sum(items).map { "takes " + size($0) }, free.map { size($0) + " free" }].compactMap { $0 }
            .joined(separator: ", "))
    }
}
