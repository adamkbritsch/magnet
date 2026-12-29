import Foundation

/// A part of what the NAS says, each from a route of its own.
enum NasPart: Hashable, CaseIterable { case titles, room, week, trash, departed, arrivals, decider, message }

/// The line that says what just happened: with Undo, or why it didn't.
struct NasSaid: Equatable {
    let text: String
    /// The title Undo is about, by the folder it was in.
    let undo: String?
    /// What Undo makes of it: whether it stays.
    let stays: Bool
    let bad: Bool

    static func no(_ text: String) -> NasSaid { NasSaid(text: text, undo: nil, stays: false, bad: true) }
    static func good(_ text: String) -> NasSaid { NasSaid(text: text, undo: nil, stays: false, bad: false) }
}

enum LibraryTab: String, CaseIterable { case all, staying, visiting, offloaded }

/// The title's page that is open, and the page its back link names. `gone`: the title left, and this is what the NAS remembers.
struct NasOpen: Equatable {
    let id: String, back: String
    var gone: NasGone?
}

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
    /// What the NAS is getting back from offload. nil until the NAS has answered once.
    @Published private(set) var arriving: [ArrItem]?
    /// The paths this app asked the NAS to fetch from offload, while the NAS's own list does not mark them yet.
    @Published var broughtBack: Set<String> = []
    @Published private(set) var decider: NasDecider?
    @Published private(set) var writing: NasWriting?
    /// What this NAS can answer. A page that needs a part it doesn't have isn't shown.
    @Published private(set) var has: Set<NasPart> = []
    /// What it said it doesn't have.
    @Published private(set) var without: Set<NasPart> = []

    /// What an action came to. Where there is nothing of that kind to say: why a part couldn't be read.
    var said: NasSaid? {
        get { did ?? unread.values.sorted().first.map(NasSaid.no) }
        set {
            did = newValue
            if newValue == nil, !unread.isEmpty { unread = [:] }
        }
    }
    @Published private var did: NasSaid?
    @Published private var unread: [NasPart: String] = [:]
    /// The titles something is being asked about, by id.
    @Published var busy: Set<String> = []
    @Published var open: NasOpen?
    /// The word chosen in Library, which is still chosen after a title's page.
    @Published var libraryTab = LibraryTab.all
    /// The one dialog that is open.
    @Published var asking: NasAsk? { didSet { settle() } }
    /// The open dialog has only just come. A second click was meant for what was there before, so it agrees to nothing.
    @Published private(set) var justAsked = false
    /// How long that is.
    var settles: Duration = .milliseconds(900)
    /// How long until a page that couldn't be read is asked for again.
    var again: Duration = .seconds(20)
    /// The AI's message that opened by itself, which it does once.
    var shownMessage: Int?

    let service: () -> NasService?
    private var tag: String?
    /// What each part last failed with, so that it is said once and not at every look.
    private var told: [NasPart: String] = [:]
    /// The title of the last move, which Undo is about, and those the owner said stay, perhaps after a move that isn't over.
    var lastMoved: NasTitle?
    private(set) var takenBack: [NasTitle] = []
    /// Those the owner wanted back without an answer from the NAS.
    private var askedBack: [NasTitle] = []
    /// Where titles went whose folder is gone, by their old ids, and those that are in no folder now.
    private var went: [String: String] = [:]
    private var lost: [NasTitle] = []
    /// The titles the owner said yes for and that haven't arrived in the Trash yet, by folder, and what was in it before that yes.
    private var sent: [String: (title: String, before: Set<String>)] = [:]
    /// The lines of the week's list the owner said yes to and that haven't left yet, with their titles.
    var agreed: [Int: String] = [:]
    /// An action whose answer got lost: what was said then, and what there is to say once a list shows that it happened.
    private var unclear: (said: NasSaid, happened: () -> NasSaid?)?
    /// How often something was read, the newest answer of each part that was taken, and how often a question about the Trash was asked for.
    private var looks = 0, taken: [NasPart: Int] = [:]
    var questions = 0
    /// How many questions the NAS is being asked now that will open a dialog.
    @Published var wondering = 0
    /// Which dialog is open: it counts them. And those that were closed with Cancel.
    private(set) var dialogs = 0
    private(set) var cancelled: Set<Int> = []
    private var poller: Task<Void, Never>?
    private(set) var watched: Set<NasPart> = []

    init(service: @escaping () -> NasService? = { AutoClient.current() }) {
        self.service = service
    }

    /// The Trash is there and takes titles. Without it nothing can leave.
    var canLeave: Bool { has.contains(.trash) && trash?.off == "" }

    /// What every page goes by when it says what leaves, and when: "" while nothing can.
    var stage: String { canLeave ? week?.stage ?? "off" : "" }

    /// Cancel, or the X. Of several titles the dialog's yes was for, those that haven't been sent yet stay.
    func cancel() {
        if asking != nil { cancelled.insert(dialogs) }
        asking = nil
    }

    private func settle() {
        dialogs += 1
        justAsked = asking != nil && settles > .zero
        guard justAsked else { return }
        let mine = dialogs
        Task {
            try? await Task.sleep(for: settles)
            if mine == dialogs { justAsked = false }
        }
    }

    /// Why a page that needs these parts can't be shown yet; nil while they are only being read.
    func missing(_ parts: Set<NasPart>) -> String? {
        for part in NasPart.allCases where parts.contains(part) && !has.contains(part) {
            if without.contains(part) { return NasWords.unread("your NAS doesn\u{2019}t have it yet") }
            if let why = told[part] { return NasWords.unread(why) }
        }
        return nil
    }

    func title(in path: String) -> NasTitle? {
        titles?.first { $0.folders.contains { path == $0 || path.hasPrefix($0 + "/") } }
    }

    /// The title that had this id once, wherever it lies by now. Another one of the same name isn't it.
    func title(from id: String) -> NasTitle? {
        guard let titles else { return nil }
        if let t = titles.first(where: { $0.id == id }) ?? titles.first(where: { $0.folders.contains(id) }) { return t }
        return went[id].flatMap(title(from:))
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

    /// Another page of the strip: what was open over the last one closes.
    func show(_ pane: AutoPane?, in automatic: AutomaticModel) {
        automatic.closeShow()
        questions += 1
        if open != nil { said = nil }
        turned(from: automatic.filesPane)
        (open, asking) = (nil, nil)
        automatic.filesPane = pane
        if pane == .activity { Task { await automatic.loadActivity() } }
    }

    /// Another page is on screen now. What the last one said is over, but Files and Following have no line for it, so what was
    /// found out there waits for a page that has one.
    func turned(from pane: AutoPane?) { if pane != nil, pane != .following { said = nil } }

    // MARK: Reading

    /// What has to be read while this page is on screen; nil is Files. The strip needs the first four everywhere, and a NAS
    /// without the titles has none of the pages that show the others.
    static func needs(_ pane: AutoPane?, title: Bool, has: Set<NasPart>) -> Set<NasPart> {
        var parts: Set<NasPart> = has.contains(.titles) || pane == .activity ? [.titles, .trash, .message] : [.titles]
        if has.contains(.titles) { parts.insert(.week) }
        if title { parts.formUnion([.room]) }
        switch pane {
        case .library: parts.formUnion([.room, .departed, .arrivals])
        case .departures: parts.formUnion([.room, .decider, .arrivals])
        case .storage: parts.formUnion([.room])
        case .activity: parts.formUnion([.decider, .departed])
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
        looks += 1
        let look = looks
        do {
            let take = try await ask(part, service)
            guard newest(part, look) else { return }
            take()
            if !has.contains(part) { has.insert(part) }
            if without.contains(part) { without.remove(part) }
            (told[part], unread[part]) = (nil, nil)
            clearUp()
            endDialog()
        } catch is CancellationError {
        } catch let error as AutoClientError where error.status == 404 {
            guard newest(part, look) else { return }
            has.remove(part)
            without.insert(part)
            if part == .trash { trash = nil }
            (told[part], unread[part]) = (nil, nil)
            endDialog()
        } catch {
            guard newest(part, look), told[part] != error.localizedDescription else { return }
            told[part] = error.localizedDescription
            unread[part] = error.localizedDescription
        }
    }

    /// How the AI stands, as a change to it was answered. Only a look says whether a key may be sent.
    func take(_ now: NasDecider) {
        looks += 1
        taken[.decider] = looks
        var now = now
        now.keys = now.keys ?? decider?.keys
        decider = now
    }

    /// Whether nothing newer has been taken: a slow answer may come after that of a later look.
    private func newest(_ part: NasPart, _ look: Int) -> Bool {
        guard look > taken[part, default: 0] else { return false }
        taken[part] = look
        return true
    }

    /// Asks for a part. What it answers is only taken by calling what this gives back.
    private func ask(_ part: NasPart, _ service: NasService) async throws -> () -> Void {
        switch part {
        case .titles:
            guard let (list, tag) = try await service.titles(since: titles == nil ? nil : tag), !list.reading else { return {} }
            return { (self.titles, self.tag) = (self.follow(list.titles), tag) }
        case .room:
            let room = try await service.room()
            return { if !room.reading { self.volumes = room.volumes } }
        case .week: return { [now = try await service.week()] in self.listed(now) }
        case .trash: return { [now = try await service.trash()] in self.arrived(now) }
        case .departed: return { [now = try await service.departed()] in self.gone = now }
        case .arrivals: return { [now = try await service.arrivals()] in self.arriving = now }
        case .decider: return { [now = try await service.decider()] in self.decider = now }
        case .message: return { [now = try await service.message()] in self.writing = now }
        }
    }

    private static func notGone(_ title: String, _ why: String) -> String { "\(title) didn\u{2019}t go to the Trash" + (why.isEmpty ? "." : ": \(why).") }

    /// The week's new list. One the owner said yes to and that the NAS refused after all is said once.
    private func listed(_ new: NasWeek) {
        var not: [String] = []
        for line in new.leaving + new.asked where ["refused", "gone", "off"].contains(line.state) {
            guard let title = agreed.removeValue(forKey: line.id), line.state == "refused" else { continue }
            not.append(Self.notGone(title, line.said))
        }
        if !not.isEmpty { said = .no(not.joined(separator: "\n")) }
        week = new
    }

    /// The Trash's new list. A title on its way there that didn't make it is said once.
    private func arrived(_ new: NasTrash) {
        var not: [String] = []
        for item in new.items where item.state != "moving" {
            guard let (title, before) = sent[item.from], !before.contains(item.id) else { continue }
            sent[item.from] = nil
            let line = Self.notGone(title, item.why)
            if item.state == "not moved", !not.contains(line) { not.append(line) }      // a title can lie in two folders
        }
        if !not.isEmpty { said = .no(not.joined(separator: "\n")) }
        trash = new
    }

    /// Closes a dialog there is nothing to do in any more: Make Room… once nothing can or has to leave there, though not while the NAS
    /// is being asked about what was ticked, and a message the NAS waits for no word about.
    private func endDialog() {
        switch asking {
        case .room(let v)?:
            guard wondering == 0, let now = volumes?.first(where: { $0.path == v.path }) else { return }
            if !canMakeRoom(now.with(goal: v.goal)) { asking = nil }
        case .message(let message)?:
            if writing != nil, !waits(message) { asking = nil }
        default: break
        }
    }

    /// Whether the action whose answer got lost has happened after all. Nothing any more once something else was said.
    private func clearUp() {
        guard let last = unclear else { return }
        if did != last.said { unclear = nil } else if let now = last.happened() { (did, unclear) = (now, nil) }
    }

    func isLost(_ error: Error) -> Bool { (error as? AutoClientError)?.status == nil }

    /// "The goal didn't change: ...". Without an answer that isn't certain.
    func why(_ no: String, _ error: Error) -> String { "\(no)\(isLost(error) ? ", as far as Magnet knows" : ""): \(error.localizedDescription)" }

    /// `not`: what was refused along with it, which is said before it, also once it is clear.
    func leaveOpen(_ what: String, after not: [String] = [], _ happened: @escaping () -> NasSaid?) -> NasSaid {
        let open = "The NAS didn\u{2019}t answer, so it isn\u{2019}t clear yet whether \(what)."
        return leaveOpen(as: .no((not + [open]).joined(separator: "\n"))) {
            happened().map { now in not.isEmpty ? now : .no((not + [now.text]).joined(separator: "\n")) }
        }
    }

    func leaveOpen(as said: NasSaid, _ happened: @escaping () -> NasSaid?) -> NasSaid {
        unclear = (said, happened)
        return said
    }

    /// Whether a list shows by now what is said not to be clear; nil when what is said now isn't that.
    var whetherHappened: (() -> NasSaid?)? { unclear.flatMap { $0.said == did ? $0.happened : nil } }

    /// Which title of a new list is which of the last one, by their folders. Only one that has just come can be one that has gone.
    private func trace(_ new: [NasTitle]) {
        let before = Set((titles ?? []).flatMap(\.folders)), ids = Set(new.map(\.id)), now = Set(new.flatMap(\.folders))
        for old in titles ?? [] where !ids.contains(old.id) {
            if now.isDisjoint(with: old.folders) { lost.append(old) } else if let same = new.first(where: { !Set($0.folders).isDisjoint(with: old.folders) }) { went[old.id] = same.id }
        }
        var came = new.filter { before.isDisjoint(with: $0.folders) }
        lost.removeAll { old in
            if ids.contains(old.id) { return true }
            guard let i = came.firstIndex(where: old.same) else { return false }
            went[old.id] = came.remove(at: i).id
            return true
        }
        for id in ids { went[id] = nil }
    }

    /// Follows the titles into a new list. One the owner sent to Visiting whose mark is gone while it still lies in the owner's
    /// own folder didn't make it.
    private func follow(_ new: [NasTitle]) -> [NasTitle] {
        trace(new)
        for old in titles ?? [] where old.stays && old.moved {
            guard let now = new.first(where: { $0.id == old.id }), now.stays, !now.moved else { continue }
            if (takenBack + askedBack).contains(where: old.same) {
                takenBack.removeAll(where: old.same)
                askedBack.removeAll(where: old.same)
            } else {
                said = NasSaid(text: "\(old.title) didn\u{2019}t move to Visiting. It still stays.", undo: nil, stays: true, bad: true)
            }
        }
        return new
    }

    /// One change, and then the parts it touched again. `no`: what didn't happen, said when it is refused. `open`: what isn't clear
    /// when the answer gets lost, and what there is to say once a list shows that it happened. False when it didn't, as far as is known.
    @discardableResult
    func change(_ parts: Set<NasPart>, no: String, open: (what: String, happened: () -> NasSaid?)? = nil, _ call: (NasService) async throws -> Void) async -> Bool {
        guard let service = service() else { return false }
        do { try await call(service) } catch {
            let lost = isLost(error), left = lost ? open.map { leaveOpen($0.what, $0.happened) } : nil
            said = left ?? .no(why(no, error))
            if lost { await refresh(parts) }
            return left != nil && did?.bad == false
        }
        await refresh(parts)
        return true
    }

    // MARK: Staying and Visiting

    /// Hears of every title the NAS took for its other home, and whether that is where it stays.
    var took: ((NasTitle, Bool) -> Void)?

    /// Gives what there is to say about it, which may be about something else on screen by then.
    @discardableResult
    func move(_ t: NasTitle, stays: Bool) async -> NasSaid? {
        guard let service = service() else { return nil }
        guard busy.insert(t.id).inserted else {
            said = isBusy(t)
            return isBusy(t)
        }
        defer { busy.remove(t.id) }
        func moved(_ waits: String) -> NasSaid {
            if stays { takenBack.append(t) } else { takenBack.removeAll(where: t.same) }
            lastMoved = t
            took?(t, stays)
            let text = stays ? "\(t.title) stays from now on" + (waits.isEmpty ? "." : ": \(waits).")
                : "\(t.title) \(waits.isEmpty ? "moved" : "is moving") to Visiting. It stays there for at least a month."
            return NasSaid(text: text, undo: t.id, stays: !stays, bad: false)
        }
        /// What it still waits for, once the list has it where it was to go.
        func there() -> String? {
            guard let now = title(from: t.id) else { return nil }
            if stays { return now.stays && !now.moved || now.keep?.why == "keeping" ? "" : nil }
            return now.moved || !now.stays && now.keep?.why != "keeping" ? (now.stays ? "it waits" : "") : nil
        }
        // A list that had it there before this was sent proves nothing until it has said something else.
        var proves = there() == nil
        askedBack.removeAll(where: t.same)
        let mine: NasSaid
        do {
            mine = moved(try await service.keep(t, stays))
        } catch where isLost(error) {
            if stays { askedBack.append(t) }
            mine = leaveOpen("\(t.title) moved") {
                guard let waits = there() else {
                    proves = true
                    return nil
                }
                return proves ? moved(waits) : nil
            }
        } catch {
            mine = NasSaid(text: "\(t.title) can\u{2019}t move: \(error.localizedDescription)", undo: nil, stays: t.stays, bad: true)
            said = mine
            return mine
        }
        said = mine
        await refresh(has.intersection([.titles, .room, .week]))
        // An answer that got lost can be clear by now.
        return mine.bad && said?.undo == t.id ? said : mine
    }

    private func isBusy(_ t: NasTitle) -> NasSaid { .no("\(t.title) is busy now. Try again in a moment.") }

    /// The last move the other way, wherever the title lies by now.
    func undo() async {
        guard let said, let undo = said.undo, let last = lastMoved, last.id == undo else { return }
        await move(title(from: last.id) ?? last, stays: said.stays)
    }

    // MARK: The Trash

    /// Asks the NAS about each title, and then the owner about all of them at once. The question takes the place of the dialog
    /// it was asked from, but not of one that opened meanwhile; and of two that are asked for, only the last one opens.
    func askTrash(_ titles: [NasTitle]) async {
        guard let service = service() else { return }
        questions += 1
        wondering += 1
        defer { wondering -= 1 }
        let from = asking, mine = questions
        var plan = OffloadPlan(titles: [], questions: [], lines: []), not: [String] = []
        for t in titles {
            guard busy.insert(t.id).inserted else {
                not.append(isBusy(t).text)
                continue
            }
            defer { busy.remove(t.id) }
            do {
                plan.questions.append(try await service.trashDo("in", t.id, confirm: nil))
                plan.titles.append(t)
            } catch where isLost(error) {
                not.append("The NAS didn\u{2019}t answer, so \(t.title) isn\u{2019}t going to the Trash.")
            } catch {
                not.append("\(t.title) can\u{2019}t leave: \(error.localizedDescription)")
            }
        }
        plan.not = not
        if !plan.titles.isEmpty, mine == questions, asking == from { asking = .trash(plan) } else if !not.isEmpty { said = .no(not.joined(separator: "\n")) }
    }

    /// The owner's yes to exactly what the open dialog shows. Whatever changed since is asked again.
    func sayYes() async {
        guard let service = service(), let asked = asking, !justAsked else { return }
        switch asked {
        case .trash(let plan):
            var again = OffloadPlan(titles: [], questions: [], lines: []), going: [String] = [], not: [String] = [], open: [NasTitle] = []
            let mine = dialogs, before = Set((trash?.items ?? []).map(\.id))
            for (t, question) in zip(plan.titles, plan.questions) where !cancelled.contains(mine) {
                do {
                    let got = try await service.trashDo("in", t.id, confirm: question.confirm)
                    if got.state == "ask" {
                        again.titles.append(t)
                        again.questions.append(got)
                    } else {
                        going.append(t.title)
                        expect(t, question, before)
                    }
                } catch where isLost(error) {
                    open.append(t)
                    expect(t, question, before)
                } catch { not.append("\(t.title) can\u{2019}t leave: \(error.localizedDescription)") }
            }
            finish(asked, again.titles.isEmpty ? nil : .trash(again))
            if !open.isEmpty {
                said = leaveOpen(onTheWay(open.map(\.title)), after: not) {
                    // Another copy may have gone there from the same folder long ago.
                    let there = Set((self.trash?.items ?? []).filter { $0.state != "not moved" && !before.contains($0.id) }.map(\.from))
                    return open.allSatisfy { !there.isDisjoint(with: $0.folders) } ? self.left(going + open.map(\.title)) : nil
                }
            } else if !not.isEmpty { said = .no(not.joined(separator: "\n")) } else if !going.isEmpty { said = left(going) }
            await refresh(has.intersection([.titles, .room, .week, .trash, .departed]))
        case .delete(let item, let question, _):
            do {
                let got = try await service.trashDo("now", item.folder ?? "", confirm: question.confirm)
                finish(asked, got.state == "ask" ? deletion(item, got, again: true) : nil)
            } catch where isLost(error) {
                finish(asked, nil)
                said = leaveOpen("\(item.title) was deleted") {
                    guard let trash = self.trash else { return nil }
                    guard let now = trash.items.first(where: { $0.id == item.id }) else { return .good("\(item.title) is deleted.") }
                    return now.state == "deleting" ? .good("\(item.title) is being deleted.") : nil
                }
            } catch {
                finish(asked, nil)
                said = .no("\(item.title) can\u{2019}t be deleted now: \(error.localizedDescription)")
            }
            await refresh(has.intersection([.room, .trash]))
        case .offload(let plan):
            finish(asked, nil)
            await offload(plan)
        case .keep, .room, .choose, .getTitle, .message:
            break
        }
    }

    /// Closes the dialog the owner's yes was for, or puts the next question in its place; not another that opened since.
    private func finish(_ asked: NasAsk, _ next: NasAsk?) {
        if asking == asked { asking = next }
    }

    private func expect(_ t: NasTitle, _ question: NasQuestion, _ before: Set<String>) {
        for folder in question.folders?.map(\.folder) ?? t.folders { sent[folder] = (t.title, before) }
    }

    private func onTheWay(_ titles: [String]) -> String {
        titles.count == 1 ? "\(titles[0]) is on its way to the Trash" : "\(titles.count) titles are on their way to the Trash"
    }

    private func left(_ titles: [String]) -> NasSaid { .good(onTheWay(titles) + ".") }
}

extension AutoPane {
    /// The pages this NAS can fill: without its list of titles there are only today's. `without`: what it said it doesn't have.
    static func offered(_ has: Set<NasPart>, without: Set<NasPart> = []) -> [AutoPane] {
        allCases.filter { pane in
            switch pane {
            case .library: return has.contains(.titles)
            case .storage: return has.contains(.titles) && !without.contains(.room)
            case .departures: return has.isSuperset(of: [.titles, .week])
            case .activity, .following: return true
            }
        }
    }
}
