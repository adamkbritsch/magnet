import Combine
import Foundation

/// Fills Files' Category column from the NAS -- its categories, the shows Sonarr has and
/// where each seedbox copy stands (GET /v1/library) -- and Automatic's own seedbox rows
/// from the overview Automatic already polls. Also does what the column asks: look a
/// show up, follow it (in the very folder it was asked from), stop following it, open
/// its page beside Files, bring an episode to the NAS.
@MainActor
final class FileTagsFeed {
    static let shared = FileTagsFeed()

    private weak var automatic: AutomaticModel?
    private var poller: Task<Void, Never>?
    private var watch: AnyCancellable?

    private static func client() throws -> AutoClient {
        guard let c = AutoClient.current() else {
            throw AutoClientError(message: "Set up Automatic first (Settings \u{2192} Automatic)")
        }
        return c
    }

    func connect(automatic: AutomaticModel) {
        self.automatic = automatic
        FileTags.shared.actions = FileTags.Actions(
            lookup: { term in
                try await Self.client().search(term).compactMap { s in
                    s.tvdbId.map {
                        FileTags.Candidate(tvdbId: $0, title: s.title, year: s.year, network: s.network,
                                           overview: s.overview ?? "")
                    }
                }
            },
            follow: { tvdb, folder in try await Self.client().follow(tvdbId: tvdb, folder: folder).title },
            unfollow: { id in try await Self.client().unfollow(id: id) },
            openShow: { [weak automatic] id in
                automatic?.filesPane = nil
                automatic?.openShow(id)
            },
            refresh: { [weak self, weak automatic] in
                await self?.load()
                await automatic?.refresh()
            },
            bringToNAS: { h in try await Self.client().bringToNAS(hash: h) },
            place: { category, name, files, volume, dry in
                let got = try await Self.client().place(category: category, name: name,
                                                        files: files.map { ($0.path, $0.size ?? 0) },
                                                        volume: volume, dry: dry)
                // TV names the show's folder; Movies the film's own, unless it stays loose.
                return FileTags.Placement(show: got.show ?? (got.loose == true ? nil : got.folder),
                                          places: got.places.map { .init(path: $0.path, dest: $0.dest) })
            })
        watch = automatic.$overview.sink { o in FileTags.shared.setAutomaticRows(Self.rows(o)) }
        // Moves between the NAS's volumes: Automatic does them, since the relay cannot.
        RelayStore.nasMoves = NASMoveService(
            list: { try Wire.decoder.decode(NASMove.Page.self, from: await Self.client().movesJSON()) },
            enqueue: { src, dest, name, overwrite, keep in
                try NASMove.reply(await Self.client().move(src: src, destDir: dest, destName: name,
                                                          overwrite: overwrite, keep: keep))
            },
            act: { id, action in try await Self.client().moveAction(id, action) })
        // The folder organizer's review sheet: Automatic's service plans and moves, Files shows it.
        OrganizeReview.service = OrganizeService(
            there: { try await AutoClient.current()?.organizeThere() ?? false },
            overview: { try Wire.decoder.decode(OrganizeOverview.self, from: await Self.client().organizeJSON()) },
            plan: { try Wire.decoder.decode(OrganizePlan.self, from: await Self.client().organizePlanJSON($0)) },
            approve: { plan, exclude in
                struct Started: Decodable { let run: String? }
                let reply = try await Self.client().organizeApprove(plan: plan, exclude: exclude)
                return try Wire.decoder.decode(Started.self, from: reply).run
            },
            run: { try Wire.decoder.decode(OrganizeRun.self, from: await Self.client().organizeRunJSON($0)) },
            undo: { try await Self.client().organizeUndo($0) },
            stop: { try Wire.decoder.decode(OrganizeRun.self, from: await Self.client().organizeStop($0)) },
            keep: { try await Self.client().organizeKeep($0) })
        Task { await OrganizeReview.shared.look() }
    }

    /// Looks at the NAS every 20 seconds while Files is on screen.
    func setActive(_ on: Bool) {
        if on {
            guard poller == nil else { return }
            poller = Task { [weak self] in
                while !Task.isCancelled {
                    // At once: a NAS that is away lets each of them wait its 30 seconds.
                    async let looked: Void = OrganizeReview.shared.look()
                    await self?.load()
                    await looked
                    try? await Task.sleep(for: .seconds(20))
                }
            }
        } else {
            poller?.cancel()
            poller = nil
        }
    }

    func load() async {
        guard let client = AutoClient.current() else {
            FileTags.shared.setLibrary(nil)
            return
        }
        do {
            let lib = try await client.library()
            guard client.base == Config.automaticBase else { return }
            CategoryNames.shared.take(lib.categories)
            FileTags.shared.setLibrary(Self.library(lib))
        } catch is CancellationError {
        } catch {
            // The NAS not answering: the tags it gave last stay up; Automatic's own
            // health line says what is wrong.
        }
    }

    static func library(_ l: AutoLibrary) -> FileTags.Library {
        FileTags.Library(
            categories: l.categories.map {
                FileTags.Category(name: $0.name, kind: $0.kind, folders: $0.folders, removeAfter: $0.removeAfter,
                                  checkFiles: $0.checks, superseedSeconds: $0.superseedFor,
                                  automated: $0.automated ?? false, label: CategoryNames.shared.shown($0.name))
            },
            shows: l.shows.map {
                FileTags.Show(id: $0.id, title: $0.title, year: $0.year, folder: $0.folder, following: $0.following,
                              ended: $0.ended ?? false)
            },
            automatic: l.automatic,
            free: l.free,
            copies: l.torrents.reduce(into: [:]) { out, kv in
                if let status = kv.value.status { out[kv.key.lowercased()] = FileTags.Copy(status: status, why: kv.value.why) }
            })
    }

    /// Automatic's own torrents, by hash: which show, and where its copy stands.
    static func rows(_ o: AutoOverview?) -> [String: FileTags.AutoRow] {
        guard let o else { return [:] }
        var ids: [String: Int] = [:]
        for s in o.following { if let id = s.id, ids[s.title] == nil { ids[s.title] = id } }
        var out: [String: FileTags.AutoRow] = [:]
        for t in o.seedbox.torrents {
            let failed = o.transfers.first { $0.hash == t.hash && $0.status == "failed" }
            out[t.hash.lowercased()] = FileTags.AutoRow(showID: t.series.flatMap { ids[$0] },
                                                         status: status(t, failure: failed?.message),
                                                         canBring: t.canBringToNAS)
        }
        return out
    }

    static func status(_ t: AutoTorrent, failure: String?) -> String? {
        if t.verdict == "rejected" {
            return "Refused" + (t.reason.map { ": " + $0 } ?? "")
        }
        if t.onNAS || t.copyStatus == "done" { return "On the NAS" }
        if t.transferring || t.copyStatus == "running" { return "Copying to the NAS" }
        switch t.copyStatus {
        case "failed": return "Copy failed" + ((failure ?? t.copyMessage).map { ": " + $0 } ?? "")
        case "skipped": return "The library kept its own copy"
        case "waiting": return t.isComplete ? "Waiting to copy" + (failure != nil ? " (it tries again by itself)" : "") : nil
        default: return nil
        }
    }
}
