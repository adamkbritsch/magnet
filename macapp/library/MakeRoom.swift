import Foundation

/// What could leave a volume that is over its goal, and how much has to.
enum MakeRoom {
    /// What visits a volume: what is ready to leave first, then what nobody has touched for longest, and last what the owner moved
    /// there. Without what stays for a while, and without what was made here. `lines`: the week's list.
    static func visitors(_ all: [NasTitle], on v: NasVolume, lines: [NasLine]) -> [NasTitle] {
        let ready = ready(lines)
        return all.filter { $0.lies(on: v.path) && !$0.stays && !$0.made && ($0.keep == nil || $0.moved) }
            .map { t in (t, (ready(t) ? 0 : t.moved ? 2 : 1, t.last ?? t.since ?? .infinity, t.title)) }.sorted { $0.1 < $1.1 }.map(\.0)
    }

    /// What stays, longest without a play first. Not what was made here, not what is watched now, and not what is on its way to Visiting.
    static func stayers(_ all: [NasTitle], on v: NasVolume) -> [NasTitle] {
        func order(_ t: NasTitle) -> (Double, Double, String) { (t.last ?? 0, t.since ?? .infinity, t.title) }
        return all.filter { $0.lies(on: v.path) && $0.stays && !$0.made && !$0.moved && $0.keep?.why != "watching" }.sorted { order($0) < order($1) }
    }

    /// What is ticked before the owner has chosen anything: visitors, until they are enough. What the owner moved to Visiting only
    /// when it is on the list, and nothing while choosing is off.
    static func ticked(_ visitors: [NasTitle], on v: NasVolume, need: Int64, lines: [NasLine], stage: String) -> Set<String> {
        guard ["ask", "auto"].contains(stage) else { return [] }
        var on: Set<String> = [], got: Int64 = 0
        let ready = ready(lines)
        for t in visitors where got < need && !t.stays && !t.made && (!t.moved || ready(t)) {
            guard let size = t.size(on: v.path), size > 0 else { continue }
            on.insert(t.id)
            got += size
        }
        return on
    }

    /// The goal at which nothing more has to leave than `got`; nil when that is above 95, or when it isn't higher than now.
    static func raise(_ v: NasVolume, got: Int64) -> Int? {
        guard v.size > 0 else { return nil }
        let used: Int64 = v.size - v.free + (v.episodes ?? 0) - got
        let goal = Int((used * 100 + v.size - 1) / v.size)
        return goal > v.goal && goal <= 95 ? goal : nil
    }

    /// What can be ticked there. What stays only when what visits isn't enough.
    static func offers(_ all: [NasTitle], on v: NasVolume, need: Int64, lines: [NasLine]) -> (guests: [NasTitle], stayers: [NasTitle]) {
        let guests = visitors(all, on: v, lines: lines)
        return (guests, bytes(guests, on: v) >= need ? [] : stayers(all, on: v))
    }

    static func step(_ goal: Int, _ by: Int) -> Int { min(95, max(50, goal + by)) }

    /// When the visitors that are left without this title can't make the room one of its volumes needs: which, how much that is, and what they make.
    /// nil: nothing speaks against keeping it.
    static func lastRoom(keeping t: NasTitle, all: [NasTitle], volumes: [NasVolume]) -> (on: String, need: Int64, left: Int64)? {
        for v in volumes where t.lies(on: v.path) {
            let guests = visitors(all, on: v, lines: []), others = guests.filter { !$0.same(as: t) }
            let need = NasWords.needed(v), left = bytes(others, on: v)
            if others.count < guests.count, left < need { return (v.path, need, left) }
        }
        return nil
    }

    /// What they take there, as far as it is known.
    static func bytes(_ titles: [NasTitle], on v: NasVolume) -> Int64 { titles.reduce(0) { $0 + ($1.size(on: v.path) ?? 0) } }

    private static func ready(_ lines: [NasLine]) -> (NasTitle) -> Bool {
        let folders = Set(lines.filter { $0.state == "listed" }.map(\.folder))
        return { t in t.folders.contains(where: folders.contains) }
    }
}

extension NasVolume {
    func with(free: Int64? = nil, goal: Int? = nil) -> NasVolume {
        NasVolume(path: path, size: size, free: free ?? self.free, goal: goal ?? self.goal, episodes: episodes, movies: movies, shows: shows,
                  visiting: visiting, other: other)
    }
}
