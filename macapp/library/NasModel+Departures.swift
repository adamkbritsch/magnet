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

    /// What can be put on the list (`leave`), or moved to Visiting.
    func choices(film: Bool, leave: Bool) -> [NasTitle] {
        guard canLeave || !leave else { return [] }
        return notLeaving.filter { $0.film == film && (leave ? !$0.stays && line(of: $0) == nil : $0.stays && !$0.made && !$0.moved) }
    }

    // MARK: Asking

    /// What a lever beside a line of the week's list does; used by its row and by the title's own page.
    func pull(_ lever: Lever, _ line: NasLine) async {
        switch lever {
        case .keep:
            if let t = title(in: line.folder) { await keep(t) } else { await takeOff(line) }
        case .keepIt, .takeOff: await takeOff(line)
        case .stop: await ask([(place(of: line), ["do": "take_back", "id": line.id], "\(line.title) didn\u{2019}t stop")])
        case .letGo: askOffload([line])
        case .stopKeeping, .again, .episodes, .trash: break
        }
    }

    private func takeOff(_ line: NasLine) async {
        await ask([(place(of: line), ["do": "off", "id": line.id], "\(line.title) didn\u{2019}t come off the list")])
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
            (place(of: line), ["do": "yes", "id": line.id, "files": line.files.map { ["path": $0.path, "size": $0.size] as [String: Any] }],
             "\(line.title) didn\u{2019}t leave")
        })
    }

    func putOnList(_ titles: [NasTitle]) async {
        await ask(titles.map { ($0.id, ["do": "add", "folder": $0.id], "\($0.title) isn\u{2019}t on the list") })
    }

    /// What a line is busy under: its title's id.
    func place(of line: NasLine) -> String { title(in: line.folder)?.id ?? line.folder }

    /// One change of the week's list after the other. One that is refused doesn't stop the others, and each of those is named.
    private func ask(_ changes: [(id: String, body: [String: Any], no: String)]) async {
        guard let service = service() else { return }
        let ids = Set(changes.map(\.id)).subtracting(busy)
        busy.formUnion(ids)
        defer { busy.subtract(ids) }
        var not: [String] = []
        for change in changes {
            do { try await service.weekDo(change.body) } catch { not.append("\(change.no): \(error.localizedDescription)") }
        }
        said = not.isEmpty ? nil : .no(not.joined(separator: "\n"))
        await refresh(has.intersection([.week, .titles, .room]))
    }

    /// Several at once. Undo can only be about the last one that moved, so the line says which that is.
    func moveToVisiting(_ titles: [NasTitle]) async {
        var last: NasSaid?, moved: [NasTitle] = [], text: [String] = []
        for t in titles {
            said = nil
            await move(t, stays: false)
            if let said, said.undo == t.id { (last, moved) = (said, moved + [t]) } else {
                text.append(said?.text ?? "\(t.title) can\u{2019}t move: it is busy now")
            }
        }
        guard titles.count > 1 || last == nil else { return }
        if moved.count > 1, let name = moved.last?.title {
            text.append("\(moved.count) titles go to Visiting for at least a month. Undo is only for the last one, \(name).")
        } else if let last { text.append(last.text) }
        said = NasSaid(text: text.joined(separator: "\n"), undo: last?.undo, stays: true, bad: moved.count < titles.count)
    }

    func setAsk(_ on: Bool) async {
        await change([.week, .decider], no: "Magnet \(on ? "doesn\u{2019}t ask first yet" : "still asks first")") { try await $0.setStage(on ? "ask" : "auto") }
    }
}
