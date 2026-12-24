import AppKit
import Combine
import Foundation
import SwiftUI

// The review sheet for giving every film its own Title (Year) folder. The NAS service
// plans it and does the moves itself: on the drive each film is on, in batches, with a
// look in Plex after each. A library's films move only once they are approved here. The
// sheet then follows the run, and Undo puts its films back, those of earlier runs too.

struct OrganizeMove: Decodable, Hashable {
    let src: String
    let dst: String
    /// "video", or "sidecar" for what goes with one: subtitles, pictures, its .nfo.
    let role: String
}

struct OrganizeEntry: Decodable, Identifiable, Hashable {
    let id: String
    /// "move", or "hold": left where it is, for the reason in `detail`.
    let action: String
    let kind: String
    let title: String
    let year: Int?
    let namedFrom: String
    let folder: String
    /// The folder is there already.
    let join: Bool
    /// Visionary made (one of) its files.
    let master: Bool
    let files: [OrganizeMove]
    let reason: String?
    let detail: String
}

/// `GET /v1/organize/plan`: one library's.
struct OrganizePlan: Decodable, Identifiable, Equatable {
    struct Counts: Decodable, Equatable { let filmsToMove, filesToMove, held: Int }

    let id: String
    let root: String
    let builtAt: Double
    let counts: Counts
    let entries: [OrganizeEntry]

    var moves: [OrganizeEntry] { entries.filter { $0.action == "move" } }
    var held: [OrganizeEntry] { entries.filter { $0.action != "move" } }
}

/// `GET /v1/organize/run`.
struct OrganizeRun: Decodable, Equatable {
    struct Halt: Decodable, Equatable { let film, reason, detail: String }
    struct Held: Decodable, Equatable { let entry, title, reason, detail: String }
    struct Undo: Decodable, Equatable {
        struct Left: Decodable, Equatable { let path, why: String }
        let putBack: Int
        let left: [Left]
        let foldersLeft: [Left]
    }

    let id: String
    let plan: String
    /// The library's.
    let root: String
    /// queued, waiting, moving, checking, done, halted, undoing, undone.
    let state: String
    /// What it waits for.
    let note: String?
    let total: Int
    let filmsMoved: Int
    let batches: Int
    let batchesDone: Int
    let held: [Held]
    let halt: Halt?
    let undo: Undo?
    let startedAt: Double
    /// It ends after the batch that is moving.
    let stopping: Bool
    /// It has ended, and has films an Undo would put back.
    let canUndo: Bool
    /// Plex did not have everything after it. Until it is undone, or kept as it is, Plex's trash is not emptied and
    /// no other run starts.
    let unsettled: Bool

    /// The NAS is still working on it.
    var going: Bool { !["done", "halted", "undone"].contains(state) }
    var canStop: Bool { going && !stopping }
}

/// `GET /v1/organize`.
struct OrganizeOverview: Decodable, Equatable {
    struct Library: Decodable, Equatable {
        let root, state: String
        let plan: String?
        let moves, held: Int
    }

    let libraries: [Library]
    let run: OrganizeRun?
    let last: OrganizeRun?
    /// The ones that have ended and can be undone, or wait for an answer; the newest first.
    let runs: [OrganizeRun]

    /// The plans waiting for review.
    var offered: [String] { libraries.filter { $0.state == "offered" }.compactMap(\.plan) }
}

/// How the sheet reaches the NAS service.
struct OrganizeService {
    /// Whether the NAS has an organizer. Throws when it doesn't answer.
    var there: @MainActor () async throws -> Bool
    var overview: @MainActor () async throws -> OrganizeOverview
    var plan: @MainActor (String) async throws -> OrganizePlan
    /// The run's id, or nil when every film was left where it is.
    var approve: @MainActor (_ plan: String, _ exclude: [String]) async throws -> String?
    var run: @MainActor (String) async throws -> OrganizeRun
    var undo: @MainActor (String) async throws -> Void
    var stop: @MainActor (String) async throws -> OrganizeRun
    /// What Plex lost in a run stays lost, and Plex goes on emptying its trash.
    var keep: @MainActor (String) async throws -> Void
}

@MainActor
final class OrganizeReview: NSObject, ObservableObject, NSMenuDelegate {
    static let shared = OrganizeReview()
    /// Set once Automatic is set up; until then `open` does nothing.
    static var service: OrganizeService?

    @Published var showing = false
    @Published private(set) var loading = false
    @Published private(set) var working = false
    @Published private(set) var error: String?
    /// What is offered: nothing while a run is going, since there is one at a time.
    @Published private(set) var plans: [OrganizePlan] = []
    /// The run that is going, or the last one.
    @Published private(set) var run: OrganizeRun?
    /// The others that can still be undone, while none is going.
    @Published private(set) var earlier: [OrganizeRun] = []
    @Published private(set) var libraries: [OrganizeOverview.Library] = []
    /// The NAS has an organizer, by what it last said. One that is away for a moment still has it.
    @Published private(set) var offered = false
    /// By library, since a newer plan has the same films under the same ids.
    @Published private var unticked: [String: Set<String>] = [:]
    @Published private var poller: Task<Void, Never>?

    private let every: TimeInterval
    private var hiding: AnyCancellable?
    /// The menu, the banner and Files all ask, and a slow answer may come after that to a later question.
    private var looks = 0, taken = 0

    init(every: TimeInterval = 5) { self.every = every }

    var following: Bool { poller != nil }

    func open() async {
        guard Self.service != nil else { return }
        (error, run, plans, earlier, libraries, unticked) = (nil, nil, [], [], [], [:])
        showing = true
        loading = true
        await load()
        loading = false
    }

    /// The sheet is closing. A run goes on at the NAS without it.
    func close() {
        poller?.cancel()
        poller = nil
        showing = false
    }

    // MARK: The menu

    /// Asks the NAS whether it has an organizer.
    func look() async {
        looks += 1
        let look = looks
        guard let there = try? await Self.service?.there(), !Task.isCancelled, look > taken else { return }
        taken = look
        if there != offered { offered = there }
    }

    /// Hides `items` of this menu for as long as it has none, and asks again each time the menu opens.
    func showOnceOffered(_ items: [NSMenuItem], in menu: NSMenu) {
        menu.delegate = self
        hiding = $offered.sink { on in items.forEach { $0.isHidden = !on } }
    }

    func menuWillOpen(_ menu: NSMenu) { Task { await look() } }

    // MARK: Ticks

    func isTicked(_ entry: OrganizeEntry, in plan: OrganizePlan) -> Bool {
        entry.action == "move" && unticked[plan.root]?.contains(entry.id) != true
    }

    func toggle(_ entry: OrganizeEntry, in plan: OrganizePlan) {
        guard entry.action == "move" else { return }
        unticked[plan.root, default: []].formSymmetricDifference([entry.id])
    }

    func ticked(_ plan: OrganizePlan) -> Int { plan.moves.filter { isTicked($0, in: plan) }.count }

    // MARK: What the buttons do

    func approve(_ plan: OrganizePlan) async {
        guard plans.contains(plan) else { return }
        await ask { service in
            let left = plan.moves.filter { !self.isTicked($0, in: plan) }.map(\.id)
            guard let id = try await service.approve(plan.id, left) else { return await self.load() }
            await self.watch(id)
        }
    }

    func undo(_ run: OrganizeRun) async {
        guard run.canUndo else { return }
        await ask { service in
            try await service.undo(run.id)
            await self.watch(run.id)
        }
    }

    func keep(_ run: OrganizeRun) async {
        guard run.unsettled else { return }
        await ask { service in
            try await service.keep(run.id)
            await self.load()
        }
    }

    func stop() async {
        guard let run, run.canStop else { return }
        await ask { self.run = try await $0.stop(run.id) }
    }

    /// One thing at a time. A refusal is shown over what is so now: a newer plan, or a run that is going.
    private func ask(_ what: (OrganizeService) async throws -> Void) async {
        guard let service = Self.service, !working else { return }
        working = true
        defer { working = false }
        do {
            try await what(service)
        } catch {
            await load()
            self.error = error.localizedDescription
        }
    }

    // MARK: Asking the NAS

    /// What is going or offered now. `ended`: the run this sheet has just followed, shown whatever became of it.
    private func load(ended: OrganizeRun? = nil) async {
        guard let service = Self.service else { return }
        do {
            let now = try await service.overview()
            var offered: [OrganizePlan] = []
            if now.run == nil {
                for id in now.offered { offered.append(try await service.plan(id)) }
            }
            run = now.run ?? ended ?? (now.last?.state == "undone" ? nil : now.last)
            plans = offered
            earlier = now.run == nil ? now.runs.filter { $0.id != run?.id } : []
            libraries = now.libraries
            error = nil
            if let going = now.run, showing { follow(going.id) }
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func watch(_ id: String) async {
        error = nil
        (plans, earlier) = ([], [])
        if let service = Self.service, let now = try? await service.run(id) { run = now }
        if showing { follow(id) }
    }

    private func follow(_ id: String) {
        poller?.cancel()
        let wait = every
        poller = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(wait))
                guard let self, let service = Self.service, !Task.isCancelled else { return }
                do {
                    let now = try await service.run(id)
                    guard !Task.isCancelled else { return }
                    self.run = now
                    self.error = nil
                    if !now.going {
                        self.poller = nil
                        return await self.load(ended: now)
                    }
                } catch {
                    guard !Task.isCancelled else { return }
                    self.error = error.localizedDescription
                }
            }
        }
    }
}

/// What the sheet says.
@MainActor
enum OrganizeText {
    static func films(_ n: Int) -> String { "\(n.formatted()) \(n == 1 ? "film" : "films")" }

    static func confirm(_ n: Int) -> String {
        n == 0 ? "Leave Them All" : "Organize \(n.formatted()) \(n == 1 ? "Film" : "Films")"
    }

    static func library(_ plan: OrganizePlan) -> String { library(plan.root) }

    static func library(_ root: String) -> String {
        let parts = root.split(separator: "/").map(String.init)
        guard parts.first == "queue", parts.count > 2 else { return root }
        let category = FileTags.shared.library?.categories.first { $0.folders.contains(root) }
        return "\(category?.shown ?? parts.dropFirst(2).joined(separator: " \u{203A} ")) on \(parts[1])"
    }

    /// A path from its library down.
    static func below(_ root: String, _ path: String) -> String {
        (path.hasPrefix(root + "/") ? String(path.dropFirst(root.count + 1)) : path)
            .split(separator: "/").joined(separator: " \u{203A} ")
    }

    static func folder(_ entry: OrganizeEntry, in plan: OrganizePlan) -> String { below(plan.root, entry.folder) }

    static func name(_ entry: OrganizeEntry) -> String {
        entry.year.map { "\(entry.title) (\($0))" } ?? entry.title
    }

    static func mark(_ entry: OrganizeEntry) -> String? { entry.master ? "Visionary master" : nil }

    /// With nothing on offer and no run to show.
    static func nothing(_ libraries: [OrganizeOverview.Library]) -> String {
        guard !libraries.isEmpty else { return "The NAS has not looked at the Movies libraries yet." }
        let held = libraries.reduce(0) { $0 + $1.held }
        guard held > 0 else { return "Every film has a folder of its own." }
        return "Nothing to organize now. \(films(held)) \(held == 1 ? "has no folder of its own and is left where it is" : "have no folder of their own and are left where they are")."
    }

    static func earlier(_ r: OrganizeRun) -> String {
        "\(library(r.root)), \(films(r.filmsMoved)), "
            + Date(timeIntervalSince1970: r.startedAt).formatted(date: .abbreviated, time: .shortened)
    }

    static func askUndo(_ r: OrganizeRun) -> String {
        switch r.filmsMoved {
        case 0: return "Put this run\u{2019}s films back where they were?"
        case 1: return "Put the film of this run back where it was?"
        default: return "Put the \(films(r.filmsMoved)) of this run back where they were?"
        }
    }

    static func state(_ r: OrganizeRun) -> String { now(r) + (r.going && r.stopping ? " It stops after this batch." : "") }

    private static func now(_ r: OrganizeRun) -> String {
        let of = "\(r.filmsMoved.formatted()) of \(r.total.formatted())"
        switch r.state {
        case "queued": return "Starting"
        case "waiting": return "\(r.note ?? "Waiting"). \(of) films moved."
        case "moving": return "Moving films: \(of) moved."
        case "checking": return "Checking them in Plex: \(of) moved."
        case "done":
            return r.filmsMoved == 0 ? "Done. Nothing was moved."
                : "Done. \(films(r.filmsMoved)) \(r.filmsMoved == 1 ? "is in its own folder" : "are in their own folders")."
        case "halted": return (r.undo == nil ? "Stopped after \(of) films." : "Undo stopped.") + why(r.halt)
        case "undoing": return "Putting the films back." + (r.note.map { " \($0)." } ?? "")
        case "undone":
            return left(r).isEmpty ? "Undone. The films are back where they were." : "Undone, except for what is listed here."
        default: return r.state
        }
    }

    private static func why(_ halt: OrganizeRun.Halt?) -> String {
        guard let halt, !halt.detail.isEmpty else { return "" }
        if !halt.film.isEmpty { return " \(halt.film): \(halt.detail)." }
        return " \(halt.detail.prefix(1).uppercased())\(halt.detail.dropFirst())."
    }

    /// What a run, or its Undo, left where it is.
    static func left(_ r: OrganizeRun) -> [String] {
        if let undo = r.undo {
            return (undo.left + undo.foldersLeft).map { "\(($0.path as NSString).lastPathComponent): \($0.why)" }
        }
        return r.held.map { "\($0.title): \($0.detail)" }
    }
}

/// Puts the sheet on Magnet's window. Automatic's banner opens it.
struct OrganizeReviewPrompt: ViewModifier {
    @ObservedObject private var review = OrganizeReview.shared

    func body(content: Content) -> some View {
        content.sheet(isPresented: $review.showing) { OrganizeSheet(review: review) }
    }
}

struct OrganizeSheet: View {
    @ObservedObject var review: OrganizeReview
    @State private var opened: Set<String> = []
    @State private var askUndo: OrganizeRun?
    @State private var askKeep: OrganizeRun?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("Give films their own folders").font(.system(size: 15, weight: .semibold))
                Spacer(minLength: 8)
                Button(action: review.close) {
                    Image(systemName: "xmark").font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(.secondary)
                        .padding(4).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.cancelAction)
                .help("Close")
            }
            if let error = review.error {
                Text(error)
                    .font(.system(size: 11)).foregroundStyle(Theme.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let run = review.run { runBlock(run) }
            if !review.plans.isEmpty {
                offers
            } else if review.loading || (review.run == nil && review.following) {
                HStack { Spacer(); ProgressView().controlSize(.small); Spacer() }.frame(height: 80)
            } else if review.run == nil && review.error == nil {
                Text(OrganizeText.nothing(review.libraries))
                    .font(.system(size: 12)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !review.earlier.isEmpty { earlier }
        }
        .padding(18)
        .frame(width: 580)
        .confirmationDialog(askUndo.map(OrganizeText.askUndo) ?? "", isPresented: shown($askUndo), presenting: askUndo) { run in
            Button("Put Them Back") { Task { await review.undo(run) } }
            Button("Cancel", role: .cancel) {}
        }
        .confirmationDialog("Keep these films where they are?", isPresented: shown($askKeep), presenting: askKeep) { run in
            Button("Keep Them There") { Task { await review.keep(run) } }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("Plex empties its trash again. What it lost for these films, such as whether you watched them, can\u{2019}t come back after that.")
        }
        .onDisappear { review.close() }
    }

    private func shown(_ run: Binding<OrganizeRun?>) -> Binding<Bool> {
        Binding(get: { run.wrappedValue != nil }, set: { if !$0 { run.wrappedValue = nil } })
    }

    // MARK: The run

    @ViewBuilder private func runBlock(_ run: OrganizeRun) -> some View {
        let left = OrganizeText.left(run)
        VStack(alignment: .leading, spacing: 8) {
            if run.going && run.state != "undoing" && run.total > 0 {
                ProgressView(value: Double(min(run.filmsMoved, run.total)), total: Double(run.total))
                    .tint(ShuttleTheme.accent)
            }
            HStack(alignment: .firstTextBaseline) {
                Text(OrganizeText.state(run))
                    .font(.system(size: 12))
                    .foregroundStyle(run.state == "halted" ? Theme.orange : .primary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                if run.canStop {
                    Button("Stop") { Task { await review.stop() } }.disabled(review.working)
                        .help("Finishes the batch that is moving, then stops")
                }
                answers(run)
            }
            if run.going {
                Text("The NAS carries on if you close this.").font(.system(size: 10.5)).foregroundStyle(.tertiary)
            }
            if run.unsettled {
                Text("Until you undo this run or keep it as it is, Plex\u{2019}s trash is not emptied and no other run starts.")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !left.isEmpty {
                Text("Left where they are").font(.system(size: 11, weight: .semibold))
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 3) {
                        ForEach(Array(left.enumerated()), id: \.offset) { _, line in
                            Text(line).font(.system(size: 10.5)).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: min(CGFloat(left.count) * 18, 108))
            }
        }
    }

    @ViewBuilder private func answers(_ run: OrganizeRun) -> some View {
        if run.unsettled { Button("Keep\u{2026}") { askKeep = run }.disabled(review.working) }
        if run.canUndo { Button("Undo\u{2026}") { askUndo = run }.disabled(review.working) }
    }

    @ViewBuilder private var earlier: some View {
        Text("Earlier runs").font(.system(size: 11, weight: .semibold))
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 4) {
                ForEach(review.earlier, id: \.id) { run in
                    HStack {
                        Text(OrganizeText.earlier(run)).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                        Spacer(minLength: 8)
                        answers(run)
                    }
                    .controlSize(.small)
                }
            }
        }
        .frame(height: min(CGFloat(review.earlier.count) * 26, 104))
    }

    // MARK: What is offered

    @ViewBuilder private var offers: some View {
        Text("Each film goes into a Title (Year) folder on the drive it is on. Plex is checked after every batch, "
             + "and Undo puts them all back. A film you untick stays where it is and is not offered again until its "
             + "file changes.")
            .font(.system(size: 11)).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0, pinnedViews: [.sectionHeaders]) {
                ForEach(review.plans) { plan in
                    Section(header: header(plan)) {
                        ForEach(plan.moves) { move($0, in: plan) }
                        if !plan.held.isEmpty {
                            Text("Left where they are")
                                .font(.system(size: 11, weight: .semibold))
                                .padding(.horizontal, 10).padding(.top, 10).padding(.bottom, 3)
                            ForEach(plan.held) { held($0, in: plan) }
                        }
                        Color.clear.frame(height: 8)
                    }
                }
            }
        }
        .frame(height: 340)
        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(ShuttleTheme.listFill))
        .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(ShuttleTheme.hairline, lineWidth: 1))
    }

    private func header(_ plan: OrganizePlan) -> some View {
        HStack {
            Text(OrganizeText.library(plan)).font(.system(size: 12, weight: .semibold))
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Button(OrganizeText.confirm(review.ticked(plan))) { Task { await review.approve(plan) } }
                .buttonStyle(.borderedProminent)
                .tint(ShuttleTheme.accent)
                .controlSize(.small)
                .disabled(review.working)
        }
        .padding(.horizontal, 10).padding(.vertical, 6)
        .background(ShuttleTheme.headerFill)
    }

    private func move(_ entry: OrganizeEntry, in plan: OrganizePlan) -> some View {
        let key = plan.id + "/" + entry.id
        let isOpen = opened.contains(key)
        return VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 7) {
                Toggle("", isOn: Binding(get: { review.isTicked(entry, in: plan) },
                                         set: { _ in review.toggle(entry, in: plan) }))
                    .toggleStyle(.checkbox).labelsHidden()
                    .accessibilityLabel(OrganizeText.name(entry))
                Text(OrganizeText.folder(entry, in: plan)).font(.system(size: 12)).lineLimit(1).truncationMode(.middle)
                if let mark = OrganizeText.mark(entry) {
                    Text(mark)
                        .font(.system(size: 10, weight: .medium)).foregroundStyle(ShuttleTheme.accentIndigo)
                        .padding(.horizontal, 6).padding(.vertical, 1)
                        .background(Capsule().fill(ShuttleTheme.accentIndigo.opacity(0.13)))
                        .fixedSize()
                }
                Spacer(minLength: 4)
                Button { opened.formSymmetricDifference([key]) } label: {
                    HStack(spacing: 4) {
                        Text("\(entry.files.count) \(entry.files.count == 1 ? "file" : "files")").font(.system(size: 10.5))
                        Image(systemName: isOpen ? "chevron.down" : "chevron.right")
                            .font(.system(size: 8.5, weight: .semibold))
                    }
                    .foregroundStyle(.secondary)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help(isOpen ? "Hide its files" : "Show its files")
            }
            if isOpen {
                ForEach(entry.files, id: \.src) { file in
                    Text(OrganizeText.below(plan.root, file.src))
                        .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle)
                        .padding(.leading, 24)
                }
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 4)
    }

    private func held(_ entry: OrganizeEntry, in plan: OrganizePlan) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(entry.files.first.map { OrganizeText.below(plan.root, $0.src) } ?? OrganizeText.name(entry))
                .font(.system(size: 11.5)).lineLimit(1).truncationMode(.middle)
            Text(entry.detail)
                .font(.system(size: 10.5)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 10).padding(.vertical, 3)
    }
}
