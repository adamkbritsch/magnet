import Foundation

extension NasModel {
    /// Whether the AI's choice of what may leave counts. Off, or while it only practises, it doesn't.
    var choosing: Bool { ["ask", "auto"].contains(week?.stage ?? "") }

    /// The week's list: what leaves, then what is only asked. Not what is over.
    private var openLines: [NasLine] {
        guard let week else { return [] }
        return (week.leaving + week.asked).filter { !["gone", "off", "refused"].contains($0.state) && NasWords.holds($0, stage: week.stage) }
    }

    func weekLines(film: Bool) -> [NasLine] {
        openLines.filter { (title(in: $0.folder)?.film ?? !$0.guid.contains("/show/")) == film }
    }

    // MARK: What lets a title leave. Without the Trash there is none of it.

    /// What the page's button offloads: every line that waits for a yes, but none of a title that stays or that isn't known.
    var offloadable: [NasLine] {
        guard canLeave else { return [] }
        let can = notLeaving.filter { !$0.stays }
        return openLines.filter { line in line.state == "listed" && can.contains { $0.folders.contains(line.folder) } }
    }

    /// The volume that lacks the most.
    var roomToMake: NasVolume? { volumes?.filter(canMakeRoom).max { need($0) < need($1) } }

    /// Why nothing can leave now; nil while something can, and on a NAS without a Trash.
    var shut: String? { has.contains(.trash) ? trash.flatMap(NasWords.shut).map { "\(NasWords.trashShut). \($0)." } : nil }

    /// Whether the owner is asked before anything leaves; nil where that can't be chosen.
    var asksFirst: Bool? {
        canLeave && choosing && decider?.choose.limit == "auto" ? week?.stage == "ask" : nil
    }

    /// What can be put on the list (`leave`), or moved to Visiting. The NAS does neither with one that lies in several folders.
    func choices(film: Bool, leave: Bool) -> [NasTitle] {
        guard canLeave || !leave else { return [] }
        return notLeaving.filter { $0.film == film && !$0.made && $0.folders.count < 2 && (leave ? !$0.stays && line(of: $0) == nil : $0.stays && !$0.moved) }
    }

    // MARK: New arrivals

    /// What Plex added within the last week, the newest first. What the owner moved to Visiting is in its own part of the page.
    func arrivals(film: Bool, now: Date = Date()) -> [NasTitle] {
        let day = 86_400.0, today = now.timeIntervalSince1970, week = today - 7 * day ... today + day     // the NAS's clock may be ahead
        return (titles ?? []).filter { $0.film == film && !$0.moved && week.contains($0.since ?? 0) }.sorted { ($1.since ?? 0, $0.title) < ($0.since ?? 0, $1.title) }
    }

    /// Whether it stays, for the owner to change, as the title's own page has it. Nothing while nothing can leave or while it is
    /// leaving, and the NAS moves none that lies in several folders.
    func arrivalLever(_ t: NasTitle) -> Lever? {
        guard canLeave, !isLeaving(t), t.folders.count < 2 else { return nil }
        let page = NasPage(title: t, format: nil, seasons: [], move: NasWay(to: "", why: ""))
        return facts(for: page, followed: false).flatMap(\.levers).first { $0 == .keep || $0 == .stopKeeping }
    }

    // MARK: Asking

    /// What a lever beside a line of the week's list does; used by its row and by the title's own page.
    func pull(_ lever: Lever, _ line: NasLine) async {
        switch lever {
        case .keep:
            if let t = title(in: line.folder) { await keep(t) } else { await takeOff(line) }
        case .keepIt, .takeOff: await takeOff(line)
        case .stop:
            await ask([(place(of: line), line.title, ["do": "take_back", "id": line.id])], no: "didn\u{2019}t stop", open: ("stopped leaving", "stopped leaving")) { _ in
                ["listed", "asked"].contains(self.line(line.id)?.state)
            }
        case .letGo: askOffload([line])
        case .stopKeeping, .again, .episodes, .trash, .lookAgain, .getItNow: break
        }
    }

    private func takeOff(_ line: NasLine) async {
        await ask([(place(of: line), line.title, ["do": "off", "id": line.id])], no: "didn\u{2019}t come off the list", open: ("came off the list", "came off the list")) { _ in
            self.week != nil && [nil, "off"].contains(self.line(line.id)?.state)
        }
    }

    /// Asks about everything the page's button is for.
    func offloadAll() { askOffload(offloadable) }

    private func askOffload(_ lines: [NasLine]) {
        guard canLeave, !lines.isEmpty else { return }
        asking = .offload(OffloadPlan(titles: lines.compactMap { title(in: $0.folder) }, questions: [], lines: lines))
    }

    /// The owner's yes to these lines of the week's list, each for its exact files.
    func offload(_ plan: OffloadPlan) async {
        await ask(plan.lines.map { line in
            (place(of: line), line.title, ["do": "yes", "id": line.id, "files": line.files.map { ["path": $0.path, "size": $0.size] as [String: Any] }])
        }, no: "didn\u{2019}t leave", open: ("is leaving", "are leaving"), yes: { self.agreed[plan.lines[$0].id] = plan.lines[$0].title }) { i in
            self.line(plan.lines[i].id).map { !["listed", "asked", "off", "refused"].contains($0.state) } == true
        }
    }

    func putOnList(_ titles: [NasTitle]) async {
        await ask(titles.map { ($0.id, $0.title, ["do": "add", "folder": $0.id]) }, no: "isn\u{2019}t on the list", open: ("is on the list", "are on the list")) { i in
            self.line(of: titles[i]) != nil
        }
    }

    private func line(_ id: Int) -> NasLine? { week.flatMap { w in (w.leaving + w.asked).first { $0.id == id } } }

    /// What a line is busy under: its title's id.
    func place(of line: NasLine) -> String { title(in: line.folder)?.id ?? line.folder }

    /// One change of the week's list after the other, until the dialog it was asked from is cancelled. One that is refused doesn't
    /// stop the others, and each of those is named. `open`: what isn't clear about one or about several when the answer gets lost,
    /// and `happened`: whether the list shows it after all. `yes`: what to note about one that wasn't refused.
    private func ask(_ changes: [(id: String, title: String, body: [String: Any])], no: String, open: (one: String, more: String),
                     yes: (Int) -> Void = { _ in }, _ happened: @escaping (Int) -> Bool) async {
        guard let service = service() else { return }
        let ids = Set(changes.map(\.id)).subtracting(busy), mine = dialogs
        busy.formUnion(ids)
        defer { busy.subtract(ids) }
        var not: [String] = [], lost: [Int] = []
        for (i, change) in changes.enumerated() where !cancelled.contains(mine) {
            do {
                try await service.weekDo(change.body)
                yes(i)
            } catch where isLost(error) {
                lost.append(i)
                yes(i)
            } catch { not.append(why("\(change.title) \(no)", error)) }
        }
        if lost.isEmpty { said = not.isEmpty ? nil : .no(not.joined(separator: "\n")) } else {
            let what = lost.count == 1 ? "\(changes[lost[0]].title) \(open.one)" : "\(lost.count) titles \(open.more)"
            said = leaveOpen(what, after: not) { lost.allSatisfy(happened) ? .good(what + ".") : nil }
        }
        await refresh(has.intersection([.week, .titles, .room]))
    }

    /// The yes of the dialog that chooses titles. It stays open until the NAS has answered for each of them.
    func choose(_ titles: [NasTitle], leave: Bool) async {
        let mine = dialogs
        if leave { await putOnList(titles) } else { await moveToVisiting(titles) }
        if mine == dialogs { asking = nil }
    }

    /// Several at once, until the dialog they were chosen in is cancelled. Undo can only be about the last one that moved, so the
    /// line says which that is.
    func moveToVisiting(_ titles: [NasTitle]) async {
        var tried: [(title: NasTitle, said: NasSaid, happened: (() -> NasSaid?)?)] = []
        let mine = dialogs
        for t in titles where !cancelled.contains(mine) {
            said = nil
            await move(t, stays: false)
            if let said { tried.append((t, said, whetherHappened)) }
        }
        guard tried.count > 1 else { return }
        /// nil while it still isn't clear about one of them.
        func clear() -> NasSaid? {
            var all: [(NasTitle, NasSaid)] = []
            let last = lastMoved
            for t in tried {
                guard let said = t.happened == nil ? t.said : t.happened?() else {
                    lastMoved = last
                    return nil
                }
                all.append((t.title, said))
            }
            return together(all)
        }
        said = clear() ?? leaveOpen(as: together(tried.map { ($0.title, $0.said) }), clear)
    }

    /// What became of several moves, in one line for all that went well.
    private func together(_ all: [(title: NasTitle, said: NasSaid)]) -> NasSaid {
        let moved = all.filter { $0.said.undo == $0.title.id }
        var text = all.filter { $0.said.undo != $0.title.id }.map(\.said.text)
        if moved.count > 1, let last = moved.last {
            text.append("\(moved.count) titles go to Visiting for at least a month. Undo is only for the last one, \(last.title.title).")
        } else if let one = moved.last { text.append(one.said.text) }
        if let last = moved.last { lastMoved = last.title }
        return NasSaid(text: text.joined(separator: "\n"), undo: moved.last?.title.id, stays: true, bad: moved.count < all.count)
    }

    func setAsk(_ on: Bool) async {
        await change([.week, .decider], no: "Magnet \(on ? "doesn\u{2019}t ask first yet" : "still asks first")", open: (on ? "Magnet asks first now" : "Magnet still asks first", {
            self.week?.stage != (on ? "ask" : "auto") ? nil : .good(on ? "Magnet asks first now." : "Magnet doesn\u{2019}t ask first any more.")
        })) { try await $0.setStage(on ? "ask" : "auto") }
    }
}
