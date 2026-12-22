import Foundation
import SwiftUI

// The review sheet for organizing a Movies library (design 7b, W7). When a library is
// not yet one film per folder, the NAS service plans it: each loose film gets its own
// Title (Year) folder where it is, and a folder holding several films gets one folder
// per film inside it. Nothing moves until this sheet's Approve. The service then does
// the moves itself (same volume only, in batches, checking Plex after each), so the
// sheet only shows its progress, and Undo puts everything back from its rollback.

/// `GET /v1/organize/plan`.
struct OrganizePlan: Decodable, Equatable {
    struct Film: Decodable, Equatable, Identifiable {
        let id: String
        let title: String
        let year: Int?
        /// The Movies folder it is in.
        let root: String
        let from: String
        let to: String
        /// "own_folder": a loose film gets its own folder where it is. "split": one of the
        /// films in a folder of several gets its own folder inside it.
        let action: String
        /// How many files go with it: versions, subtitles, pictures, extras.
        let files: Int
    }

    struct Left: Decodable, Equatable, Identifiable {
        let path: String
        /// "unknown", "visionary" or "skip". Anything else is shown as it is.
        let why: String
        var id: String { path }
    }

    struct Already: Decodable, Equatable {
        let films: Int
        let collections: Int
    }

    let id: String
    let films: [Film]
    let left: [Left]
    let already: Already
}

/// `GET /v1/organize/run`: the latest run.
struct OrganizeRun: Decodable, Equatable {
    struct Stop: Decodable, Equatable {
        let title: String
        let reason: String
    }

    let run: String
    /// running, paused (while Plex plays), stopped (a Plex check failed), done, undoing, undone.
    let state: String
    let done: Int
    let total: Int
    let why: String?
    let stoppedAt: Stop?
    let canUndo: Bool

    enum CodingKeys: String, CodingKey {
        case run, state, done, total, why
        case stoppedAt = "stopped_at"
        case canUndo = "can_undo"
    }

    /// The states the service is still working through.
    static let going: Set<String> = ["running", "paused", "undoing"]
}

/// How the sheet reaches the NAS service.
struct OrganizeService {
    var plan: @MainActor () async throws -> OrganizePlan
    /// The run's id, or nil when the plan is stale: the library changed since it was made.
    var approve: @MainActor (String) async throws -> String?
    var run: @MainActor () async throws -> OrganizeRun
    var undo: @MainActor (String) async throws -> Void
}

extension FilesHooks {
    /// Set once the NAS service has the organizer (W7); until then nothing opens the sheet.
    @MainActor static var organize: OrganizeService?
}

@MainActor
final class OrganizeReview: ObservableObject {
    enum Phase: Equatable {
        case loading
        case plan(OrganizePlan)
        case run(OrganizeRun)
    }

    @Published private(set) var phase: Phase = .loading
    /// Said over a plan that was made again because the last one went stale.
    @Published private(set) var note: String?
    @Published private(set) var error: String?
    @Published private(set) var working = false

    private let service: OrganizeService
    private let every: TimeInterval
    private var poller: Task<Void, Never>?

    init(service: OrganizeService, every: TimeInterval = 2) {
        self.service = service
        self.every = every
    }

    /// A run still going, or stopped and waiting on Undo, is shown first; otherwise the plan.
    func open() async {
        if let r = try? await service.run(), OrganizeRun.going.contains(r.state) || r.state == "stopped" {
            phase = .run(r)
            if OrganizeRun.going.contains(r.state) { follow() }
            return
        }
        await loadPlan()
    }

    func approve() async {
        guard case .plan(let plan) = phase, !working, !plan.films.isEmpty else { return }
        working = true
        defer { working = false }
        do {
            guard let run = try await service.approve(plan.id) else {
                await loadPlan()
                note = "The library changed since that plan was made. This is the new one."
                return
            }
            error = nil
            note = nil
            phase = .run(OrganizeRun(run: run, state: "running", done: 0, total: plan.films.count,
                                     why: nil, stoppedAt: nil, canUndo: false))
            follow()
        } catch {
            self.error = error.localizedDescription
        }
    }

    func undo() async {
        guard case .run(let r) = phase, r.canUndo, !OrganizeRun.going.contains(r.state), !working else { return }
        working = true
        defer { working = false }
        do {
            try await service.undo(r.run)
            error = nil
            phase = .run(OrganizeRun(run: r.run, state: "undoing", done: r.done, total: r.total,
                                     why: nil, stoppedAt: nil, canUndo: false))
            follow()
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// The sheet is closing. A run goes on at the NAS without it.
    func close() {
        poller?.cancel()
        poller = nil
    }

    private func loadPlan() async {
        do {
            phase = .plan(try await service.plan())
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func follow() {
        poller?.cancel()
        let wait = every
        poller = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(wait))
                guard let self, !Task.isCancelled else { return }
                do {
                    let r = try await self.service.run()
                    self.phase = .run(r)
                    self.error = nil
                    if !OrganizeRun.going.contains(r.state) {
                        self.poller = nil
                        return
                    }
                } catch {
                    self.error = "The NAS service did not answer: \(error.localizedDescription)"
                }
            }
        }
    }
}

/// What the sheet says.
@MainActor
enum OrganizeText {
    static func count(_ n: Int, _ one: String, _ many: String) -> String {
        "\(n.formatted()) \(n == 1 ? one : many)"
    }

    /// The same words as the attention item that opens the sheet.
    static func title(_ plan: OrganizePlan) -> String {
        plan.films.count == 1 ? "1 movie needs its own folder"
            : "\(plan.films.count.formatted()) movies need their own folders"
    }

    static func name(_ film: OrganizePlan.Film) -> String {
        film.year.map { "\(film.title) (\($0))" } ?? film.title
    }

    /// From and to, each from its Movies folder down.
    static func route(_ film: OrganizePlan.Film) -> String {
        "\(below(film.root, film.from))  \u{2192}  \(below(film.root, film.to))"
    }

    private static func below(_ root: String, _ path: String) -> String {
        let rest = path.hasPrefix(root + "/") ? String(path.dropFirst(root.count + 1)) : (path as NSString).lastPathComponent
        return ([(root as NSString).lastPathComponent] + rest.split(separator: "/").map(String.init))
            .joined(separator: " \u{203A} ")
    }

    /// A NAS path from its volume down.
    static func shown(_ path: String) -> String {
        let parts = path.split(separator: "/").map(String.init)
        return (parts.first == "queue" ? Array(parts.dropFirst()) : parts).joined(separator: " \u{203A} ")
    }

    static func why(_ left: OrganizePlan.Left) -> String {
        switch left.why {
        case "unknown": return "Can\u{2019}t tell which film this is"
        case "visionary": return "A Visionary master"
        case "skip": return "On the skip list"
        default: return left.why
        }
    }

    static func already(_ a: OrganizePlan.Already) -> String {
        count(a.films, "film already in its own folder", "films already in their own folders")
            + (a.collections > 0 ? " and \(count(a.collections, "collection folder", "collection folders"))" : "")
            + (a.films + a.collections == 1 ? " stays as it is." : " stay as they are.")
    }

    static func progress(_ r: OrganizeRun) -> String {
        let of = "\(r.done.formatted()) of \(r.total.formatted())"
        switch r.state {
        case "running": return "Moving \(of) films"
        case "paused": return "Paused while Plex is playing: \(of) moved"
        case "stopped":
            let lost = r.stoppedAt.map { ": Plex lost track of \($0.title) (\($0.reason))" } ?? ""
            return "Stopped after \(of)\(lost). Nothing more moves."
        case "done": return "Done: all \(count(r.total, "film is in its own folder", "films are in their own folders"))."
        case "undoing": return "Putting everything back"
        case "undone": return "Undone: everything is back where it was."
        default: return r.why ?? r.state
        }
    }
}

/// The review sheet, laid out like the Move sheet: what is planned, what is left alone
/// and why, then Approve; once approved, the run's progress and Undo.
struct OrganizeSheet: View {
    @ObservedObject var review: OrganizeReview
    let onClose: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text(heading)
                    .font(.system(size: 15, weight: .semibold))
                    .lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 8)
                Button(action: close) {
                    Image(systemName: "xmark").font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(.secondary)
                        .padding(4).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Close")
            }
            switch review.phase {
            case .loading:
                HStack { Spacer(); ProgressView().controlSize(.small); Spacer() }.frame(height: 80)
            case .plan(let plan):
                planBody(plan)
            case .run(let run):
                runBody(run)
            }
            if let error = review.error {
                Text(error)
                    .font(.system(size: 10.5)).foregroundStyle(Theme.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Spacer()
                buttons
            }
        }
        .padding(18)
        .frame(width: 560)
        .onExitCommand(perform: close)
        .onDisappear { review.close() }
    }

    private var heading: String {
        switch review.phase {
        case .loading: return "Organize Movies"
        case .plan(let plan): return OrganizeText.title(plan)
        case .run: return "Organizing Movies"
        }
    }

    private func close() {
        review.close()
        onClose()
    }

    @ViewBuilder private func planBody(_ plan: OrganizePlan) -> some View {
        if let note = review.note {
            Text(note).font(.system(size: 11)).foregroundStyle(Theme.orange)
        }
        Text("Each goes into a Title (Year) folder on its own volume, so nothing is copied. "
             + "Plex is checked as they move, and Undo puts them all back.")
            .font(.system(size: 11)).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if plan.films.isEmpty {
                    Text("Nothing needs a folder of its own.")
                        .font(.system(size: 11.5)).foregroundStyle(.tertiary)
                        .padding(.horizontal, 8).padding(.vertical, 6)
                }
                ForEach(plan.films) { film in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 7) {
                            Image(systemName: "folder.fill")
                                .font(.system(size: 10.5)).foregroundStyle(ShuttleTheme.folderGold)
                            Text(OrganizeText.name(film)).font(.system(size: 12)).lineLimit(1)
                            Spacer(minLength: 0)
                            Text(OrganizeText.count(film.files, "file", "files"))
                                .font(.system(size: 10.5)).foregroundStyle(.tertiary)
                        }
                        Text(OrganizeText.route(film))
                            .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(.secondary)
                            .lineLimit(1).truncationMode(.middle)
                            .padding(.leading, 18)
                    }
                    .padding(.horizontal, 8).padding(.vertical, 4)
                }
            }
        }
        .frame(height: 220)
        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(ShuttleTheme.listFill))
        .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(ShuttleTheme.hairline, lineWidth: 1))
        if !plan.left.isEmpty || plan.already.films + plan.already.collections > 0 {
            VStack(alignment: .leading, spacing: 4) {
                Text("Left alone").font(.system(size: 11, weight: .semibold))
                if plan.already.films + plan.already.collections > 0 {
                    Text(OrganizeText.already(plan.already))
                        .font(.system(size: 10.5)).foregroundStyle(.secondary)
                }
                ForEach(plan.left) { left in
                    HStack(spacing: 6) {
                        Text(OrganizeText.shown(left.path))
                            .font(.system(size: 10.5, design: .monospaced))
                            .lineLimit(1).truncationMode(.middle)
                        Spacer(minLength: 6)
                        Text(OrganizeText.why(left)).font(.system(size: 10.5)).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    @ViewBuilder private func runBody(_ run: OrganizeRun) -> some View {
        if run.total > 0 {
            ProgressView(value: Double(min(run.done, run.total)), total: Double(run.total))
                .tint(ShuttleTheme.accent)
        }
        Text(OrganizeText.progress(run))
            .font(.system(size: 12))
            .foregroundStyle(run.state == "stopped" ? Theme.orange : .primary)
            .fixedSize(horizontal: false, vertical: true)
        if OrganizeRun.going.contains(run.state) {
            Text("The NAS carries on if you close this.")
                .font(.system(size: 10.5)).foregroundStyle(.tertiary)
        }
    }

    @ViewBuilder private var buttons: some View {
        switch review.phase {
        case .plan(let plan) where !plan.films.isEmpty:
            Button("Cancel", action: close).keyboardShortcut(.cancelAction)
            Button("Approve") { Task { await review.approve() } }
                .buttonStyle(.borderedProminent)
                .tint(ShuttleTheme.accent)
                .disabled(review.working)
                .keyboardShortcut(.defaultAction)
        case .run(let run) where run.canUndo && !OrganizeRun.going.contains(run.state):
            Button("Undo") { Task { await review.undo() } }
                .disabled(review.working)
            Button("Close", action: close)
                .buttonStyle(.borderedProminent)
                .tint(ShuttleTheme.accent)
                .keyboardShortcut(.defaultAction)
        default:
            Button("Close", action: close).keyboardShortcut(.defaultAction)
        }
    }
}
