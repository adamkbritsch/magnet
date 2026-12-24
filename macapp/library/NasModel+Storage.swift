import Combine
import Foundation

extension NasModel {
    // MARK: Room

    /// The lines of the week's list that mean something now.
    var roomLines: [NasLine] {
        week.map { w in (w.leaving + w.asked).filter { NasWords.holds($0, stage: w.stage) } } ?? []
    }

    /// Lines the owner or the NAS said yes to: their titles are leaving. At a stage that lets nothing of the AI's leave, a yes waits.
    private var going: [NasLine] {
        let may = ["ask", "auto"].contains(week?.stage)
        return roomLines.filter { ["going", "moving"].contains($0.state) || $0.state == "agreed" && (may || $0.by == "you") }
    }

    /// What can still be chosen to leave. Not what is on its way out or in the Trash already, nor what was just kept, whatever the
    /// list still says; but a copy that is newer than the one in the Trash can.
    var notLeaving: [NasTitle] {
        let items = (trash?.items ?? []).filter { $0.state != "not moved" }, out = Set(going.map(\.folder))
        return (titles ?? []).filter { t in
            out.isDisjoint(with: t.folders) && !items.contains { t.folders.contains($0.from) && (t.since ?? 0) <= $0.at }
                && (t.stays || !takenBack.contains(where: t.same))
        }
    }

    /// The bytes that leave a volume without another word. What is in the Trash fills it until it is deleted.
    func leaving(_ v: NasVolume) -> Int64 {
        let items = (trash?.items ?? []).filter { ["moving", "in", "deleting"].contains($0.state) }
        let soon = going.flatMap(\.files).filter { file in !items.contains { file.path.hasPrefix($0.from + "/") } }
        return (items.map { ($0.from, $0.bytes) } + soon.map { ($0.path, $0.size) }).filter { $0.0.hasPrefix(v.path + "/") }.reduce(0) { $0 + $1.1 }
    }

    /// The bytes that still have to be chosen before a volume reaches its goal.
    func need(_ v: NasVolume) -> Int64 { max(0, NasWords.needed(v) - leaving(v)) }

    /// Whether Make Room… has something to do there, wherever it is shown.
    func canMakeRoom(_ v: NasVolume) -> Bool { canLeave && need(v) > 0 }

    /// Closes Make Room… once nothing can or has to leave there any more, but not while the NAS is being asked about what was ticked.
    func endRoom() {
        guard wondering == 0, case .room(let v)? = asking, let now = volumes?.first(where: { $0.path == v.path }) else { return }
        if !canMakeRoom(now.with(goal: v.goal)) { asking = nil }
    }

    /// What can be ticked in Make Room…, as it is now.
    func offers(on v: NasVolume) -> (guests: [NasTitle], stayers: [NasTitle]) {
        MakeRoom.offers(notLeaving, on: v, need: need(v), lines: roomLines)
    }

    /// What is ticked when Make Room… opens.
    func ticks(on v: NasVolume) -> Set<String> {
        MakeRoom.ticked(offers(on: v).guests, on: v, need: need(v), lines: roomLines, stage: week?.stage ?? "off")
    }

    /// The ticked titles that can still be chosen: one that is gone by now isn't counted.
    func chosen(_ on: Set<String>, on v: NasVolume) -> [NasTitle] {
        let all = offers(on: v)
        return (all.guests + all.stayers).filter { on.contains($0.id) }
    }

    /// Closes the dialog once the NAS has the new goal.
    func raise(_ v: NasVolume, to goal: Int) async {
        let from = asking
        if await setGoal(v.path, goal), asking == from { asking = nil }
    }

    func setGoal(_ path: String, _ goal: Int) async -> Bool {
        await change([.room], no: "The goal didn\u{2019}t change", open: ("the goal changed", {
            self.volumes?.first { $0.path == path }?.goal == goal ? NasSaid(text: "The goal is \(goal)% now.", undo: nil, stays: false, bad: false) : nil
        })) { try await $0.setGoal(path, goal) }
    }

    // MARK: Keep

    func lastRoom(keeping t: NasTitle) -> (on: String, need: Int64, left: Int64)? {
        MakeRoom.lastRoom(keeping: t, all: notLeaving, volumes: (volumes ?? []).map { $0.with(free: $0.free + leaving($0)) })
    }

    /// Keep, from any page. When nothing would be left that can make the room, the owner is asked first.
    func keep(_ t: NasTitle) async {
        if canLeave, lastRoom(keeping: t) != nil { asking = .keep(t) } else { await move(t, stays: true) }
    }

    /// The Keep dialog's way on to Make Room…, once the title is kept.
    func keepAndMakeRoom(_ t: NasTitle) async {
        guard !busy.contains(t.id) else { return }
        let on = lastRoom(keeping: t)?.on ?? t.volume
        await move(t, stays: true)
        guard asking == .keep(t) else { return }
        let v = volumes?.first { $0.path == on }
        asking = said?.bad == false ? v.flatMap { canMakeRoom($0) ? .room($0) : nil } : nil
    }

    // MARK: The Trash

    func putBack(_ item: NasTrashed) async {
        guard let folder = item.folder, busy.insert(item.id).inserted else { return }
        defer { busy.remove(item.id) }
        await change(has.intersection([.titles, .room, .trash, .departed]), no: "\(item.title) can\u{2019}t be put back", open: ("\(item.title) is being put back", {
            func yes(_ text: String) -> NasSaid { NasSaid(text: text, undo: nil, stays: false, bad: false) }
            guard let now = self.trash?.items.first(where: { $0.id == item.id }) else { return self.title(in: item.from) == nil ? nil : yes("\(item.title) is back.") }
            return now.state == "going back" ? yes("\(item.title) is being put back.") : nil
        })) {
            _ = try await $0.trashDo("back", folder, confirm: nil)
        }
    }

    /// What opens for the NAS's question about a deletion. Nothing when it doesn't name every file, as the yes is to exactly those.
    func deletion(_ item: NasTrashed, _ question: NasQuestion, again: Bool = false) -> NasAsk? {
        if let folders = question.folders, !folders.isEmpty, folders.allSatisfy({ $0.list != nil }) { return .delete(item, question, again: again) }
        said = .no("\(item.title) can\u{2019}t be deleted now: your NAS doesn\u{2019}t say which files that would be")
        return nil
    }

    /// Delete Now…: what the NAS asks about it opens the dialog, unless the owner has gone on to something else.
    func askDelete(_ item: NasTrashed) async {
        guard let service = service(), let folder = item.folder, busy.insert(item.id).inserted else { return }
        questions += 1
        wondering += 1
        let from = asking, mine = questions
        defer {
            busy.remove(item.id)
            wondering -= 1
        }
        do {
            let question = try await service.trashDo("now", folder, confirm: nil)
            if mine == questions, asking == from, let next = deletion(item, question) { asking = next }
        } catch where isLost(error) {
            said = .no("The NAS didn\u{2019}t answer, so \(item.title) isn\u{2019}t deleted.")
        } catch {
            said = .no("\(item.title) can\u{2019}t be deleted now: \(error.localizedDescription)")
        }
    }
}

/// The owner's clicks on the goals' steps. A click shows at once and is sent a moment after the last one. Once it is sent, the
/// next number the NAS says counts again, whatever it is, and at once when it refuses.
@MainActor
final class GoalSteps: ObservableObject {
    private struct Wanted { let goal: Int, click: Int; var sent = false }

    private let model: NasModel
    private let wait: Duration
    @Published private var wanted: [String: Wanted] = [:]
    private var clicks = 0
    private var reads: AnyCancellable?

    init(_ model: NasModel, wait: Duration = .seconds(0.6)) {
        (self.model, self.wait) = (model, wait)
        reads = model.$volumes.sink { [weak self] _ in self?.settle() }
    }

    func shown(_ v: NasVolume) -> NasVolume { v.with(goal: wanted[v.path]?.goal) }

    /// nil when the goal can't go further.
    @discardableResult
    func step(_ v: NasVolume, _ by: Int) -> Task<Void, Never>? {
        let now = shown(v).goal, goal = MakeRoom.step(now, by)
        guard goal != now else { return nil }
        clicks += 1
        let click = clicks
        wanted[v.path] = Wanted(goal: goal, click: click)
        return Task {
            try? await Task.sleep(for: wait)
            guard wanted[v.path]?.click == click else { return }
            let went = await model.setGoal(v.path, goal)
            guard wanted[v.path]?.click == click else { return }
            // The room was read again already, unless the NAS was reading its library.
            if went, model.volumes?.first(where: { $0.path == v.path })?.goal != goal { wanted[v.path]?.sent = true } else { wanted[v.path] = nil }
        }
    }

    private func settle() {
        if wanted.values.contains(where: \.sent) { wanted = wanted.filter { !$0.value.sent } }
    }
}
