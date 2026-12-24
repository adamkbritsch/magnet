import Foundation

/// A part of what the NAS says, each from a route of its own.
enum NasPart: Hashable, CaseIterable { case titles, room, week, trash, departed, decider, message }

/// The line that says what just happened: with Undo, or why it didn't.
struct NasSaid: Equatable {
    let text: String
    /// The title Undo is about, by the folder it was in.
    let undo: String?
    /// What Undo makes of it: whether it stays.
    let stays: Bool
    let bad: Bool

    static func no(_ text: String) -> NasSaid { NasSaid(text: text, undo: nil, stays: false, bad: true) }
}

enum LibraryTab: String, CaseIterable { case all, staying, visiting, offloaded }

/// The title's page that is open, and the page its back link names.
struct NasOpen: Equatable { let id: String, back: String }

/// What the pages about the NAS show and ask. The NAS decides: every state here came from an answer of
/// its service, and every action is one call to it, after which the parts it touches are read again.
@MainActor
final class NasModel: ObservableObject {
    /// The last complete list; nil until there was one. While the NAS reads its library again, the last one stays.
    @Published private(set) var titles: [NasTitle]?
    @Published private(set) var volumes: [NasVolume]?
    @Published private(set) var week: NasWeek?
    @Published private(set) var trash: NasTrash?
    @Published private(set) var gone: [NasGone] = []
    @Published private(set) var decider: NasDecider?
    @Published private(set) var writing: NasWriting?
    /// What this NAS can answer. A page that needs a part it doesn't have isn't shown.
    @Published private(set) var has: Set<NasPart> = []

    @Published var said: NasSaid?
    /// The titles something is being asked about, by id.
    @Published var busy: Set<String> = []
    @Published var open: NasOpen?
    /// The word chosen in Library, which is still chosen after a title's page.
    @Published var libraryTab = LibraryTab.all
    /// The one dialog that is open.
    @Published var asking: NasAsk?

    let service: () -> NasService?
    private var tag: String?
    /// What each part last failed with, so that it is said once and not at every look.
    private var told: [NasPart: String] = [:]
    /// The title of the last move, which Undo is about, and those whose move the owner took back.
    private var lastMoved: NasTitle?
    private var takenBack: [NasTitle] = []
    private var poller: Task<Void, Never>?
    private var watched: Set<NasPart> = []

    init(service: @escaping () -> NasService? = { AutoClient.current() }) {
        self.service = service
    }

    /// The Trash is there and takes titles. Without it nothing can leave.
    var canLeave: Bool { has.contains(.trash) && trash?.off == "" }

    func title(in path: String) -> NasTitle? {
        titles?.first { $0.folders.contains { path == $0 || path.hasPrefix($0 + "/") } }
    }

    func line(of t: NasTitle) -> NasLine? {
        week.flatMap { w in (w.asked + w.leaving).first { t.folders.contains($0.folder) && !["gone", "off", "refused"].contains($0.state) } }
    }

    /// How many titles wait for the owner's word. Without the Trash nothing can leave, so nothing waits.
    var needsOwner: Int {
        guard canLeave, let week else { return 0 }
        return week.asked.filter { $0.state == "asked" }.count + week.leaving.filter { line in
            line.state == "listed" && NasWords.holds(line, stage: week.stage) && (week.stage != "auto" || line.by == "you" || title(in: line.folder)?.stays == true)
        }.count
    }

    // MARK: Reading

    /// What has to be read while this page is on screen; nil is Files. The strip needs the first four everywhere.
    static func needs(_ pane: AutoPane?, title: Bool) -> Set<NasPart> {
        var parts: Set<NasPart> = [.titles, .week, .trash, .message]
        if title { parts.formUnion([.room]) }
        switch pane {
        case .library: parts.formUnion([.room, .departed])
        case .departures: parts.formUnion([.room, .decider])
        case .storage: parts.formUnion([.room])
        case .activity: parts.formUnion([.decider])
        case .following, nil: break
        }
        return parts
    }

    /// The parts a page on screen needs, read every 20 seconds; none stops it.
    func watch(_ parts: Set<NasPart>) {
        guard parts != watched else { return }
        watched = parts
        poller?.cancel()
        poller = parts.isEmpty ? nil : Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh(parts)
                try? await Task.sleep(for: .seconds(20))
            }
        }
    }

    func refresh(_ parts: Set<NasPart>) async {
        guard let service = service() else { return }
        await withTaskGroup(of: Void.self) { group in
            for part in parts { group.addTask { await self.read(part, from: service) } }
        }
    }

    private func read(_ part: NasPart, from service: NasService) async {
        do {
            switch part {
            case .titles:
                if let (list, tag) = try await service.titles(since: titles == nil ? nil : tag), !list.reading {
                    take(list.titles)
                    self.tag = tag
                }
            case .room:
                let room = try await service.room()
                if !room.reading { volumes = room.volumes }
            case .week: week = try await service.week()
            case .trash: trash = try await service.trash()
            case .departed: gone = try await service.departed()
            case .decider: decider = try await service.decider()
            case .message: writing = try await service.message()
            }
            has.insert(part)
            if let last = told.removeValue(forKey: part), said == .no(last) { said = nil }
        } catch is CancellationError {
        } catch let error as AutoClientError where error.status == 404 {
            has.remove(part)
        } catch {
            guard told[part] != error.localizedDescription else { return }
            told[part] = error.localizedDescription
            said = .no(error.localizedDescription)
        }
    }

    /// A new list. A title the owner sent to Visiting whose mark is gone while it still lies in the owner's own
    /// folder didn't make it.
    private func take(_ new: [NasTitle]) {
        for old in titles ?? [] where old.stays && old.moved {
            guard let now = new.first(where: { $0.id == old.id }), now.stays, !now.moved else { continue }
            if takenBack.contains(where: old.same) {
                takenBack.removeAll(where: old.same)
            } else {
                said = NasSaid(text: "\(old.title) didn\u{2019}t move to Visiting. It still stays.", undo: nil, stays: true, bad: true)
            }
        }
        titles = new
    }

    /// One change, and then the parts it touched again. `no`: what didn't happen, said when it is refused.
    @discardableResult
    func change(_ parts: Set<NasPart>, no: String, _ call: (NasService) async throws -> Void) async -> Bool {
        guard let service = service() else { return false }
        do { try await call(service) } catch {
            said = .no("\(no): \(error.localizedDescription)")
            return false
        }
        await refresh(parts)
        return true
    }

    // MARK: Staying and Visiting

    func move(_ t: NasTitle, stays: Bool) async {
        guard let service = service(), busy.insert(t.id).inserted else { return }
        defer { busy.remove(t.id) }
        do {
            let waits = try await service.keep(t, stays)
            if stays { takenBack.append(t) } else { takenBack.removeAll(where: t.same) }
            lastMoved = t
            let text = stays ? "\(t.title) stays from now on" + (waits.isEmpty ? "." : ": \(waits).")
                : "\(t.title) \(waits.isEmpty ? "moved" : "is moving") to Visiting. It stays there for at least a month."
            said = NasSaid(text: text, undo: t.id, stays: !stays, bad: false)
            await refresh(has.intersection([.titles, .room, .week]))
        } catch {
            said = NasSaid(text: "\(t.title) can\u{2019}t move: \(error.localizedDescription)", undo: nil, stays: t.stays, bad: true)
        }
    }

    /// The last move the other way, wherever the title lies by now.
    func undo() async {
        guard let said, let undo = said.undo, let last = lastMoved, last.id == undo else { return }
        await move(titles?.first(where: last.same) ?? last, stays: said.stays)
    }

    // MARK: The Trash

    /// Asks the NAS about each title, and then the owner about all of them at once.
    func askTrash(_ titles: [NasTitle]) async {
        guard let service = service() else { return }
        var plan = OffloadPlan(titles: [], questions: [], lines: [])
        for t in titles where busy.insert(t.id).inserted {
            defer { busy.remove(t.id) }
            do {
                plan.questions.append(try await service.trashDo("in", t.id, confirm: nil))
                plan.titles.append(t)
            } catch {
                said = .no("\(t.title) can\u{2019}t leave: \(error.localizedDescription)")
            }
        }
        if !plan.titles.isEmpty { asking = .trash(plan) }
    }

    /// The owner's yes to exactly what the open dialog shows. Whatever changed since is asked again.
    func sayYes() async {
        guard let service = service(), let asked = asking else { return }
        switch asked {
        case .trash(let plan):
            var again = OffloadPlan(titles: [], questions: [], lines: []), going: [String] = [], not: [String] = []
            for (t, question) in zip(plan.titles, plan.questions) {
                do {
                    let got = try await service.trashDo("in", t.id, confirm: question.confirm)
                    if got.state == "ask" {
                        again.titles.append(t)
                        again.questions.append(got)
                    } else { going.append(t.title) }
                } catch { not.append("\(t.title) can\u{2019}t leave: \(error.localizedDescription)") }
            }
            finish(asked, again.titles.isEmpty ? nil : .trash(again))
            if let no = not.first { said = .no(no) } else if let first = going.first {
                said = NasSaid(text: going.count == 1 ? "\(first) is on its way to the Trash." : "\(going.count) titles are on their way to the Trash.",
                               undo: nil, stays: false, bad: false)
            }
            await refresh(has.intersection([.titles, .room, .week, .trash, .departed]))
        case .delete(let item, let question):
            do {
                let got = try await service.trashDo("now", item.folder ?? "", confirm: question.confirm)
                finish(asked, got.state == "ask" ? .delete(item, got) : nil)
            } catch {
                finish(asked, nil)
                said = .no("\(item.title) can\u{2019}t be deleted now: \(error.localizedDescription)")
            }
            await refresh(has.intersection([.room, .trash]))
        case .offload(let plan):
            finish(asked, nil)
            await offload(plan)
        case .keep, .room, .choose, .message:
            break
        }
    }

    /// Closes the dialog the owner's yes was for, or puts the next question in its place; not another that opened since.
    private func finish(_ asked: NasAsk, _ next: NasAsk?) {
        if asking == asked { asking = next }
    }
}

extension AutoPane {
    /// The pages this NAS can fill: without its list of titles there are only today's.
    static func offered(_ has: Set<NasPart>) -> [AutoPane] {
        allCases.filter { pane in
            switch pane {
            case .library, .storage: return has.contains(.titles)
            case .departures: return has.isSuperset(of: [.titles, .week])
            case .activity, .following: return true
            }
        }
    }
}
