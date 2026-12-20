import Foundation

/// A move (or copy) between two of the NAS's volumes. The relay renames within one
/// volume and copies only from the seedbox, so these are done by Automatic on the NAS,
/// which has every volume mounted at its relay path: a copy, every file's size checked,
/// a rename into place, and only then the original deleted (`keep` leaves it).
struct NASMove: Decodable, Equatable, Identifiable {
    let id: Int
    let state: String
    let isDir: Bool
    let src: String
    let destDir: String
    let destName: String
    let keep: Bool
    let bytesDone: Int64
    let bytesTotal: Int64
    let percent: Double
    let speed: Double
    let eta: Int
    let filesDone: Int
    let filesTotal: Int
    let error: String?
    /// Something worth knowing about a move that went: "waiting for Plex to finish
    /// streaming", or why the original was kept.
    let note: String?
    let createdAt: Double?
    let updatedAt: Double?
    let finishedAt: Double?

    /// Shown in Transfers as a `Job` whose id is this far up, so the pane's row
    /// actions can tell a NAS move from a relay job (positive, small) and a transfer
    /// onto this Mac (negative).
    static let idBase = 1_000_000_000

    var isActive: Bool { state == "queued" || state == "running" }

    /// The answer to a move asked for: queued, or the name is taken there.
    enum Reply { case queued(NASMove), clash(ConflictReport) }

    /// Automatic's reply to POST v1/moves: `{"job": ...}` or `{"conflict": ...}`, the
    /// conflict in the relay's own report (decoded with its explicit keys, as the
    /// relay's is).
    static func reply(_ data: Data) throws -> Reply {
        struct Queued: Decodable { let job: NASMove? }
        struct Clash: Decodable { let conflict: ConflictReport? }
        if let job = try Wire.decoder.decode(Queued.self, from: data).job { return .queued(job) }
        if let clash = try JSONDecoder().decode(Clash.self, from: data).conflict { return .clash(clash) }
        throw DecodingError.dataCorrupted(.init(codingPath: [], debugDescription: "neither a move nor a conflict"))
    }

    struct Page: Decodable, Equatable {
        let enabled: Bool
        let jobs: [NASMove]
    }
}

/// What Files needs from Automatic for these. Filled in when Automatic is set up
/// (`FileTagsFeed.connect`), which holds the client; nil until then.
struct NASMoveService {
    var list: () async throws -> NASMove.Page
    var enqueue: (_ src: String, _ destDir: String, _ destName: String?, _ overwrite: Bool,
                  _ keep: Bool) async throws -> NASMove.Reply
    var act: (_ id: Int, _ action: String) async throws -> Void
}

extension Job {
    /// A NAS move, presented as a `Job` so the Transfers pane renders it unchanged.
    init(_ m: NASMove) {
        id = NASMove.idBase + m.id
        state = m.state
        isDir = m.isDir
        src = m.src
        destDir = m.destDir
        destName = m.destName
        bytesDone = m.bytesDone
        bytesTotal = m.bytesTotal
        percent = m.percent
        speed = m.speed
        eta = m.eta
        filesDone = m.filesDone
        filesTotal = m.filesTotal
        error = m.error
        destPreexisted = false
        replacePath = nil
        createdAt = m.createdAt
        updatedAt = m.updatedAt
        finishedAt = m.finishedAt
        notBefore = nil
        holds = nil
        nasNote = m.note
        nasKeep = m.keep
    }

    /// True for a move between NAS volumes, done by Automatic. See `init(_ NASMove)`.
    var isNASMove: Bool { id >= NASMove.idBase }
    /// The move's own id on the NAS.
    var nasMoveID: Int { id - NASMove.idBase }
    /// A relay job: the only kind with an rclone log and a verify.
    var isRelay: Bool { id > 0 && id < NASMove.idBase }
}
