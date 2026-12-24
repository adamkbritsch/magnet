import Foundation

extension NasTitle {
    /// The show of these that this title is. Sonarr calls a folder by a path of its own, so what both sides have is the
    /// folder's name; where one of them has none, the title and the year.
    func followed(in shows: [AutoShow]) -> AutoShow? {
        guard !film else { return nil }
        let names = Set(folders.map(NasWords.volume))
        return shows.first { show in
            guard let path = show.path, !path.isEmpty, !names.isEmpty else { return show.title == title && show.year != nil && show.year == year }
            return names.contains(NasWords.volume(path)) && (show.year == nil || year == nil || show.year == year)
        }
    }
}

extension NasModel {
    /// The rows of a title's page, with the levers that can be used now. This is the one place that decides them:
    /// what lets a title leave is only there with `canLeave`.
    func facts(for page: NasPage, followed: Bool, now: Date = Date(), calendar: Calendar = .current) -> [Fact] {
        NasWords.facts(page, line: line(of: page.title), stage: week?.stage ?? "off", followed: followed, trash: has.contains(.trash) ? trash : nil,
                       now: now, calendar: calendar).map { fact in
            var fact = fact
            if !canLeave { fact.levers.removeAll { $0 == .letGo || $0 == .trash } }
            return fact
        }
    }

    /// Its line of the week's list, when that means something now.
    func lineNow(of t: NasTitle) -> NasLine? {
        line(of: t).flatMap { NasWords.holds($0, stage: week?.stage ?? "off") ? $0 : nil }
    }

    /// What a lever of a title's page does. One that its line of the week's list has is about that line.
    func pull(_ lever: Lever, of t: NasTitle) async {
        if let line = lineNow(of: t), levers(line).contains(lever) { return await pull(lever, line) }
        switch lever {
        case .keep: await keep(t)
        case .stopKeeping: await move(t, stays: false)
        case .again: await describeAgain(t)
        case .trash: await askTrash([t])
        case .letGo, .keepIt, .takeOff, .stop, .episodes: break
        }
    }

    private func describeAgain(_ t: NasTitle) async {
        guard busy.insert(t.id).inserted else { return }
        defer { busy.remove(t.id) }
        if await change([], no: "\(t.title) can\u{2019}t be described again", { try await $0.describeAgain(t.folders) }) {
            said = NasSaid(text: NasWords.again(t), undo: nil, stays: t.stays, bad: false)
        }
    }

    /// The title of an open page as the list has it now, which may be in another folder than when the page opened.
    /// `last`: how the page knew it last.
    func title(of open: NasOpen, last: NasTitle?) -> NasTitle? {
        titles?.first { $0.id == last?.id ?? open.id } ?? titles?.first { last?.same(as: $0) ?? $0.folders.contains(open.id) }
    }
}
