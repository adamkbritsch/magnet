import Foundation

/// What became of each torrent: on the NAS, in the library, or stopped, and why.
///
/// Three witnesses, each for what only it can see: the NAS's activity feed (copied,
/// imported, refused), qBittorrent itself (finished on the seedbox, or errored before
/// it could), and Magnet's own sends (a torrent that never reached qBittorrent).
/// Pure, so it can be tested; the window keeps one and saves it between launches.
struct TorrentHistoryLog: Codable, Equatable {
    enum Outcome: String, Codable { case done, failed, skipped }
    enum Source: String, Codable { case nas, qb, magnet }

    struct Entry: Codable, Equatable, Identifiable {
        /// The torrent's hash, or a failed send's own id.
        let id: String
        var name: String
        var outcome: Outcome?
        var text: String
        var at: Date
        /// A final word (copied, refused): later news replaces it only with another final word.
        var strong: Bool
        var source: Source
        /// The first NAS message about this torrent, so the next one shows where its name ends.
        var sample: String?
        /// The name was worked out from two NAS messages, not cut at the first ": ".
        var derived: Bool
        /// qBittorrent named it, which beats anything worked out from the NAS's messages.
        var nameFromQB: Bool
    }

    /// One NAS activity event, as much of it as the history needs.
    struct Event: Equatable {
        let id: Int
        let at: Date?
        let kind: String
        let hash: String?
        let message: String
        let subject: String?
        let detail: String
        let upgrade: Bool
        /// "Gravel Lane S29E06", when the NAS knows the episode.
        let show: String?
    }

    private(set) var entries: [String: Entry] = [:]
    /// The newest NAS event already read: the next look asks only for what came after.
    private(set) var latestEvent = 0

    static let keep = 150

    /// Newest first: only torrents with an outcome.
    var list: [Entry] {
        entries.values.filter { $0.outcome != nil }.sorted { $0.at == $1.at ? $0.id < $1.id : $0.at > $1.at }
    }

    /// The NAS started counting again (its store was reset): read it from the start.
    mutating func rebase() { latestEvent = 0 }

    mutating func absorb(_ events: [Event]) {
        for e in events.sorted(by: { $0.id < $1.id }) where e.id > latestEvent {
            latestEvent = e.id
            guard let h = e.hash?.lowercased(), !h.isEmpty else { continue }
            let at = e.at ?? Date()
            var entry = entries[h] ?? Entry(id: h, name: e.subject ?? e.message, outcome: nil, text: "", at: at,
                                            strong: false, source: .nas, sample: nil, derived: false,
                                            nameFromQB: false)
            if !entry.nameFromQB {
                if let sample = entry.sample, sample != e.message,
                   let found = Self.commonName(sample, e.message) {
                    // Every message starts "<name>: ", so the shortest name two of them
                    // share is the real one, colons and all.
                    entry.name = entry.derived && entry.name.count < found.count ? entry.name : found
                    entry.derived = true
                } else if !entry.derived {
                    entry.name = e.subject ?? e.message
                }
            }
            if entry.sample == nil { entry.sample = e.message }
            let detail = e.message.hasPrefix(entry.name + ": ")
                ? String(e.message.dropFirst(entry.name.count + 2)) : e.detail
            if let v = Self.verdict(kind: e.kind, detail: detail, upgrade: e.upgrade, show: e.show),
               v.strong || entry.outcome == nil || entry.source != .nas {
                entry.outcome = v.outcome
                entry.text = v.text
                entry.at = at
                entry.strong = v.strong
                entry.source = .nas
            }
            entries[h] = entry
        }
        trim()
    }

    /// qBittorrent's own view (sync/maindata's torrents, merged): names, finishes, and
    /// errors before a torrent finished. calling: what a category is called on screen. Returns
    /// whether anything changed.
    @discardableResult
    mutating func observe(qb torrents: [String: [String: Any]], now: Date,
                          calling: (String) -> String = { $0 }) -> Bool {
        let before = entries
        for (h0, f) in torrents {
            let h = h0.lowercased()
            let name = f["name"] as? String ?? ""
            let completed = (f["completion_on"] as? NSNumber)?.doubleValue ?? 0
            let state = f["state"] as? String ?? ""
            let category = f["category"] as? String ?? ""
            // The NAS's link checks fetch file lists in magnet-check and remove the torrent after:
            // nothing there was asked for, so none of it is news.
            if category == "magnet-check" { continue }
            let problem: String? = switch state {
            case "error": "qBittorrent stopped it with an error"
            case "missingFiles": "qBittorrent can't find its files"
            default: nil
            }
            var entry = entries[h]
            if var e = entry, !name.isEmpty, !e.nameFromQB || e.name != name {
                e.name = name
                e.nameFromQB = true
                entry = e
            }
            if completed > 0 {
                // Finished on the seedbox: the NAS's word, when it has one, says more.
                if entry?.outcome == nil || (entry?.source == .qb && entry?.outcome == .failed) {
                    var e = entry ?? Self.blank(h, name: name)
                    e.outcome = .done
                    // Seeding and Hidden are only where it waits or is out of sight, not where it belongs.
                    let place = category.isEmpty || ["Seeding", "Hidden"].contains(category) ? "" : " in \(calling(category))"
                    e.text = "Downloaded to the seedbox" + place
                    e.at = Date(timeIntervalSince1970: completed)
                    e.strong = false
                    e.source = .qb
                    entry = e
                }
            } else if let problem, entry?.outcome == nil || (entry?.source == .qb && entry?.text != problem) {
                var e = entry ?? Self.blank(h, name: name)
                e.outcome = .failed
                e.text = problem
                e.at = now
                e.strong = false
                e.source = .qb
                entry = e
            }
            if let entry { entries[h] = entry }
        }
        trim()
        return entries != before
    }

    /// A magnet or .torrent that never reached qBittorrent.
    mutating func sendFailed(id: String, name: String, why: String, at: Date) {
        entries[id] = Entry(id: id, name: name, outcome: .failed, text: "Never reached qBittorrent: " + why, at: at,
                            strong: true, source: .magnet, sample: nil, derived: false, nameFromQB: false)
        trim()
    }

    private static func blank(_ h: String, name: String) -> Entry {
        Entry(id: h, name: name.isEmpty ? h : name, outcome: nil, text: "", at: Date(), strong: false, source: .qb,
              sample: nil, derived: false, nameFromQB: !name.isEmpty)
    }

    private mutating func trim() {
        let listed = list
        if listed.count > Self.keep {
            for e in listed.dropFirst(Self.keep) { entries[e.id] = nil }
        }
        // Torrents still under way are kept only for their names; the oldest go first.
        let pending = entries.values.filter { $0.outcome == nil }.sorted { $0.at > $1.at }
        if pending.count > 300 {
            for e in pending.dropFirst(300) { entries[e.id] = nil }
        }
    }

    /// The name two messages about one torrent share: everything before the last ": "
    /// of what they have in common.
    static func commonName(_ a: String, _ b: String) -> String? {
        var end = a.startIndex
        var bi = b.startIndex
        while end < a.endIndex, bi < b.endIndex, a[end] == b[bi] {
            end = a.index(after: end)
            bi = b.index(after: bi)
        }
        let common = a[..<end]
        guard let r = common.range(of: ": ", options: .backwards), r.lowerBound > common.startIndex else { return nil }
        return String(common[..<r.lowerBound])
    }

    /// "/queue/<Volume>/Movies" -> "Movies": where on the NAS, without the volume.
    static func place(_ path: String) -> String {
        let trimmed = path.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("/queue/") else { return trimmed }
        let rest = trimmed.split(separator: "/", omittingEmptySubsequences: true).dropFirst(2)
        return rest.isEmpty ? trimmed : rest.joined(separator: "/")
    }

    /// What one NAS event says became of its torrent, or nil while it is still under way.
    static func verdict(kind: String, detail: String, upgrade: Bool,
                        show: String?) -> (outcome: Outcome, text: String, strong: Bool)? {
        let reason = detail.range(of: " -- ").map { String(detail[$0.upperBound...]) } ?? detail
        let lower = detail.lowercased()
        func cap(_ s: String) -> String { s.prefix(1).uppercased() + s.dropFirst() }
        let asShow = show.map { " as \($0)" } ?? ""
        switch kind {
        case "sorted":
            if let r = detail.range(of: "on the NAS in ") {
                return (.done, "On the NAS in " + place(String(detail[r.upperBound...])), true)
            }
            return (.done, cap(detail), true)
        case "transferred": return (.done, (upgrade ? "Upgraded in the library" : "In the library") + asShow, true)
        case "imported": return (.done, "In the library" + asShow, false)
        case "kept": return (.skipped, "Not used, the library's copy was kept: " + detail, true)
        case "superseded": return (.skipped, "Removed: a better copy finished first", false)
        case "rejected": return (.failed, "Refused: " + reason, true)
        case "refused": return (.failed, "Not copied to the NAS: " + reason, true)
        case "sort_failed": return (.failed, "The copy to the NAS didn't finish: " + reason, true)
        case "stalled": return (.failed, "Dropped: " + reason, true)
        case "stuck": return (.failed, cap(detail), true)
        case "transfer" where lower.contains("could not") || lower.contains("without importing")
                              || lower.contains("tba"):
            return (.failed, cap(detail.replacingOccurrences(of: " -- ", with: ": ")), true)
        case "blocklisted": return (.failed, "Sonarr blocklisted it and will look for another", false)
        default: return nil
        }
    }

    /// "Just now", "5m ago", "3h ago", "Yesterday", "Dec 4".
    static func when(_ d: Date, now: Date, calendar: Calendar = .current) -> String {
        let s = now.timeIntervalSince(d)
        if s < 60 { return "Just now" }
        if s < 3600 { return "\(Int(s / 60))m ago" }
        if s < 86400 { return "\(Int(s / 3600))h ago" }
        if calendar.isDate(d, inSameDayAs: now.addingTimeInterval(-86400)) { return "Yesterday" }
        let f = DateFormatter()
        f.calendar = calendar
        f.timeZone = calendar.timeZone
        f.setLocalizedDateFormatFromTemplate(calendar.isDate(d, equalTo: now, toGranularity: .year)
                                             ? "MMMd" : "MMMdyyyy")
        return f.string(from: d)
    }
}
