import Combine
import Foundation

extension NasModel {
    // MARK: Room

    /// The lines of the week's list that mean something now.
    var roomLines: [NasLine] {
        week.map { w in (w.leaving + w.asked).filter { NasWords.holds($0, stage: w.stage) } } ?? []
    }

    /// Lines the owner or the NAS said yes to: their titles are leaving.
    private var going: [NasLine] { roomLines.filter { ["agreed", "going", "moving"].contains($0.state) } }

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
        let soon = going.filter { line in !items.contains { $0.from == line.folder } }
        return (items.map { ($0.from, $0.bytes) } + soon.map { ($0.folder, $0.bytes) }).filter { $0.0.hasPrefix(v.path + "/") }.reduce(0) { $0 + $1.1 }
    }

    /// The bytes that still have to be chosen before a volume reaches its goal.
    func need(_ v: NasVolume) -> Int64 { max(0, NasWords.needed(v) - leaving(v)) }

    /// Whether Make Room… has something to do there, wherever it is shown.
    func canMakeRoom(_ v: NasVolume) -> Bool { canLeave && need(v) > 0 }

    /// What is ticked when Make Room… opens.
    func ticks(on v: NasVolume) -> Set<String> {
        MakeRoom.ticked(MakeRoom.visitors(notLeaving, on: v, lines: roomLines), need: need(v), lines: roomLines, stage: week?.stage ?? "off")
    }

    /// The ticked titles that can still be chosen: one that is gone by now isn't counted.
    func chosen(_ on: Set<String>, on v: NasVolume) -> [NasTitle] {
        (MakeRoom.visitors(notLeaving, on: v, lines: roomLines) + MakeRoom.stayers(notLeaving, on: v)).filter { on.contains($0.id) }
    }

    /// Closes the dialog once the NAS has the new goal.
    func raise(_ v: NasVolume, to goal: Int) async {
        let from = asking
        if await setGoal(v.path, goal), asking == from { asking = nil }
    }

    func setGoal(_ path: String, _ goal: Int) async -> Bool {
        await change([.room], no: "The goal didn\u{2019}t change") { try await $0.setGoal(path, goal) }
    }

    // MARK: Keep

    func lastRoom(keeping t: NasTitle) -> (need: Int64, left: Int64)? {
        MakeRoom.lastRoom(keeping: t, all: notLeaving, volumes: (volumes ?? []).map { $0.with(free: $0.free + leaving($0)) })
    }

    /// Keep, from any page. When nothing would be left that can make the room, the owner is asked first.
    func keep(_ t: NasTitle) async {
        if lastRoom(keeping: t) != nil { asking = .keep(t) } else { await move(t, stays: true) }
    }

    /// The Keep dialog's way on to Make Room…, once the title is kept.
    func keepAndMakeRoom(_ t: NasTitle) async {
        guard !busy.contains(t.id) else { return }
        await move(t, stays: true)
        guard asking == .keep(t) else { return }
        let v = volumes?.first { $0.path == t.volume }
        asking = said?.bad == false ? v.flatMap { canMakeRoom($0) ? .room($0) : nil } : nil
    }

    // MARK: The Trash

    func putBack(_ item: NasTrashed) async {
        guard let folder = item.folder, busy.insert(item.id).inserted else { return }
        defer { busy.remove(item.id) }
        await change(has.intersection([.titles, .room, .trash, .departed]), no: "\(item.title) can\u{2019}t be put back") {
            _ = try await $0.trashDo("back", folder, confirm: nil)
        }
    }

    /// Delete Now…: what the NAS asks about it opens the dialog.
    func askDelete(_ item: NasTrashed) async {
        guard let service = service(), let folder = item.folder, busy.insert(item.id).inserted else { return }
        wondering += 1
        defer {
            busy.remove(item.id)
            wondering -= 1
        }
        do {
            let question = try await service.trashDo("now", folder, confirm: nil)
            if asking == nil { asking = .delete(item, question) }
        } catch {
            said = .no("\(item.title) can\u{2019}t be deleted now: \(error.localizedDescription)")
        }
    }
}

/// The owner's clicks on the goals' steps. A click shows at once and is sent a moment after the last one; the NAS's number counts
/// again once it says the same, or when it refuses.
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
        reads = model.$volumes.sink { [weak self] in self?.settle($0) }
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
            if went {
                wanted[v.path]?.sent = true
                settle(model.volumes)
            } else {
                wanted[v.path] = nil
            }
        }
    }

    private func settle(_ volumes: [NasVolume]?) {
        for v in volumes ?? [] where wanted[v.path]?.sent == true && wanted[v.path]?.goal == v.goal { wanted[v.path] = nil }
    }
}
