import Foundation

// Transfers and categories to go with FakeRelay's made-up folders.

extension FakeRelay {
    /// A transfer as the relay tells it.
    static func job(_ id: Int, _ state: String, _ name: String, to folder: String = "/queue/Media/Movies", gb: Double = 43, percent: Double = 0,
                    speed: Double = 0, eta: Int = -1, files: (done: Int, of: Int) = (0, 1), error: String? = nil, more: [String: Any] = [:]) -> [String: Any] {
        let now = Date().timeIntervalSince1970
        var j: [String: Any] = [
            "id": id, "state": state, "is_dir": files.of > 1, "src": "/seedbox/downloads/Movies/" + name, "dest_dir": folder, "dest_name": name,
            "bytes_done": Int64(gb * 1e9 * (state == "done" ? 1 : percent / 100)), "bytes_total": Int64(gb * 1e9), "percent": percent, "speed": speed, "eta": eta,
            "files_done": files.done, "files_total": files.of, "dest_preexisted": false, "created_at": now - 600, "updated_at": now]
        if let error { j["error"] = error }
        if ["done", "failed", "cancelled"].contains(state) { j["finished_at"] = now + 60 }       // after the store began: this session's
        return j.merging(more) { $1 }
    }

    func stockTransfers() {
        active = [Self.job(41, "running", "Example.Movie.2018.2160p.WEB-DL.DV.H265", percent: 64, speed: 84e6, eta: 185),
                  Self.job(42, "queued", "Sample.Night.2023.1080p.BluRay.x264", gb: 12)]
        recent = [Self.job(40, "failed", "Placeholder.2023.1080p.WEB-DL.H264.mkv", gb: 8.9, percent: 31, error: "The seedbox closed the connection"),
                  Self.job(39, "done", "Another.Example.2016.2160p.WEB-DL.DV.H265.mkv", gb: 41.2, percent: 100),
                  Self.job(38, "done", "The.Example.Files.S01.1080p.WEB-DL", to: "/queue/Media/TV-Shows", gb: 18.4, percent: 100, files: (10, 10))]
    }
}

/// The categories the made-up folders are in, and where three of the torrents' copies stand.
@MainActor func stockCategories() {
    let films = FileTags.Category(name: "Movies", kind: "movies", folders: ["/queue/Media/Movies", "/queue/Second/Movies"], removeAfter: false, label: "Movies\u{00A0}- Staying")
    let shows = FileTags.Category(name: "TV", kind: "tv", folders: ["/queue/Media/TV-Shows", "/queue/Second/TV-Shows"], removeAfter: false, label: "TV\u{00A0}- Staying")
    let clips = FileTags.Category(name: "Videos", kind: "custom", folders: ["/queue/Media/Archive"], removeAfter: false)
    FileTags.shared.setLibrary(.init(categories: [films, shows, clips], shows: [], automatic: "TV", free: [:], copies: [
        "a": .init(status: "copying", why: nil), "b": .init(status: "done", why: nil), "c": .init(status: "failed", why: "the seedbox closed the connection")]))
    let at = "/seedbox/downloads/Movies/"
    SeedboxLink.shared.publish([], torrents: [("a", "Example.Movie.2018.2160p.WEB-DL.DV.H265"), ("b", "Another.Example.2016.2160p.WEB-DL.DV.H265.mkv"),
                                              ("c", "Placeholder.2023.1080p.WEB-DL.H264.mkv")].map { .init(hash: $0.0, name: $0.1, path: at + $0.1, finished: true) })
}
