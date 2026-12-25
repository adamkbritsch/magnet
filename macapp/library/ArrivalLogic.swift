import Foundation

/// How sure a title that left can return through what is left of its links.
enum ArrOdds {
    /// Under this and the chance is spoken of as low.
    static let safe = 90

    /// 97 to start; one off for every link already put aside, twelve off for every part left with fewer than two.
    static func certainty(links: [ArrLink], partLinkCounts: [String: Int]) -> Int {
        var n = 97
        n -= links.filter { !$0.removed.isEmpty }.count
        for count in partLinkCounts.values where count < 2 { n -= 12 }
        return max(0, min(100, n))
    }

    /// The same, from what GET /v1/nfo/links says: each unit's `order` already holds only its usable links.
    static func certainty(_ got: NasLinks) -> Int {
        var counts: [String: Int] = [:]
        for unit in got.units { counts["\(unit.unit)|\(unit.file)"] = unit.order.count }
        return certainty(links: got.links, partLinkCounts: counts)
    }
}

/// Where a part's quality bar sits; the NAS's bars.py, so the two never disagree.
enum ArrBars {
    static let movie = 90, season = 95, episode = 97
}

/// The last-legs reading, and the one action a title on its way gets.
enum ArrLever {
    /// What the last-legs rule comes to: one link left alive, under its bar, or its seeders gone for good.
    static func isLastLegs(linksLeft: Int, underBar: Bool, faded: Bool) -> Bool {
        linksLeft <= 1 || underBar || faded
    }

    /// The action a title gets by state: a new one is kept, one downloading or being looked for can only be stopped,
    /// one with nothing working gets looked for again, and one with links working gets fetched now.
    static func kinds(state: String, isNew: Bool, workingLinks: Int) -> [ArrLeverKind] {
        if isNew { return state == "new" ? [.keep] : [.stopKeeping] }
        if state == "downloading" || state == "looking" { return [.stop] }
        if workingLinks == 0 { return [.lookAgain, .stop] }
        return [.getItNow]
    }
}

/// The actions a title can be offered, in the order they are shown.
enum ArrLeverKind: Equatable { case keep, stopKeeping, stop, lookAgain, getItNow }