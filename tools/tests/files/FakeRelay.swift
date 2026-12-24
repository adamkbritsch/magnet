import Foundation
import Network

/// A relay on this Mac that can stop answering, and that says "nothing changed" (304) as the real one does.
/// Its folders and their contents are made up.
final class FakeRelay {
    private let listener = try! NWListener(using: .tcp, on: .any)
    private let queue = DispatchQueue(label: "fake-relay")
    var away = false
    /// What is in each folder. One that is not here is refused.
    var folders: [String: [Item]] = [:]
    /// The transfers, as the relay's JSON.
    var active: [[String: Any]] = [], recent: [[String: Any]] = []
    var volumes: [(name: String, free: Int64)] = [("Media", 5)]
    /// Names that are already where things are sent, and what was asked to be sent. As the relay does, a policy means no question.
    var taken: Set<String> = []
    private(set) var sent: [[String: String]] = []
    /// What was moved, as "path > folder". A name that is taken there is asked about.
    private(set) var moved: [String] = []
    private(set) var answers: [String] = []
    var port: UInt16 { listener.port?.rawValue ?? 0 }

    struct Item { let name: String, size: Int64?, mtime: Double? }

    init() {
        listener.newConnectionHandler = { [weak self] c in
            guard let self else { return c.cancel() }
            c.start(queue: self.queue)
            self.read(c, Data())
        }
        listener.start(queue: queue)
        let deadline = Date().addingTimeInterval(5)
        while port == 0 && Date() < deadline { usleep(5000) }
    }

    @MainActor func store() -> RelayStore { RelayStore(api: RelayAPI(base: "http://127.0.0.1:\(port)", token: "t")) }

    /// Something is in another folder from now on.
    func move(_ name: String, from: String, to: String) {
        guard let i = folders[from]?.firstIndex(where: { $0.name == name }) else { return }
        folders[to, default: []].append(folders[from]!.remove(at: i))
    }

    private func read(_ c: NWConnection, _ soFar: Data) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, _ in
            guard let self else { return }
            let got = soFar + (data ?? Data())
            guard let ask = String(data: got, encoding: .utf8), ask.contains("\r\n\r\n") else {
                return done ? c.cancel() : self.read(c, got)
            }
            let head = got.range(of: Data("\r\n\r\n".utf8))!.upperBound, length = ask.lowercased().components(separatedBy: "content-length: ").dropFirst().first.map { Int($0.prefix { $0.isNumber }) ?? 0 } ?? 0
            if got.count - head < length { return self.read(c, got) }
            if self.away { self.answers.append("away"); return c.cancel() }
            let url = URLComponents(string: ask.split(separator: " ").dropFirst().first.map(String.init) ?? "")
            let known = ask.lowercased().contains("if-none-match: \"same\"") && self.active.isEmpty && self.recent.isEmpty
            let asked = url?.queryItems?.first { $0.name == "path" }?.value ?? ""
            var code = "200 OK", body: Any = [String: Any]()
            switch url?.path {
            case "/healthz": body = ["ok": true, "api": 1, "jobs_active": self.active.count]
            case "/v1/jobs" where ask.hasPrefix("POST"):
                let job = (try? JSONSerialization.jsonObject(with: got[head...])) as? [String: String] ?? [:], name = job["dest_name"] ?? ((job["src"] ?? "") as NSString).lastPathComponent
                self.sent.append(job)
                if job["on_conflict"] == nil, self.taken.contains(name) {
                    code = "409 Conflict"
                    body = ["dest_name": name, "truncated": false, "conflicts": [["path": name, "src_size": 2_000_000, "src_mtime": 0, "dest_size": 1_000_000, "dest_mtime": 0]]]
                }
            case "/v1/move":
                let ask = (try? JSONSerialization.jsonObject(with: got[head...])) as? [String: String] ?? [:]
                let path = (ask["path"] ?? "") as NSString, name = path.lastPathComponent, to = ask["dest_dir"] ?? "", from = path.deletingLastPathComponent
                if self.folders[to]?.contains(where: { $0.name == name }) == true {
                    (code, body) = ("409 Conflict", ["name": name, "existing": to + "/" + name])
                } else {
                    self.moved.append("\(path) > \(to)")
                    self.move(name, from: from, to: to)
                    body = ["moved": to + "/" + name]
                }
            case "/v1/jobs" where known: code = "304 Not Modified"
            case "/v1/jobs": body = ["active": self.active, "recent": self.recent, "rev": "same"]
            case "/v1/targets":
                body = ["targets": self.volumes.map { ["name": $0.name, "path": "/queue/" + $0.name, "free_bytes": $0.free, "is_test_target": false, "exists": true] }]
            case "/v1/settings": body = ["max_concurrent": 1, "max_concurrent_ceiling": 8]
            case "/v1/seedbox":
                body = ["protocol": "ftps", "host": "box.example", "port": 21, "user": "sam", "has_password": true, "root": "/", "configured": true]
            case "/v1/browse" where self.folders[asked] != nil:
                let entries = self.folders[asked]!.map { i in
                    ["name": i.name, "path": asked + "/" + i.name, "is_dir": i.size == nil, "size": i.size as Any? ?? NSNull(), "mtime": i.mtime as Any? ?? NSNull()]
                }
                body = ["path": asked, "parent": NSNull(), "entries": entries, "total": entries.count, "offset": 0, "limit": 5000, "truncated": false]
            case "/v1/search":
                let q = url?.queryItems?.first { $0.name == "q" }?.value?.lowercased() ?? ""
                let hits = self.folders.sorted { $0.key < $1.key }.flatMap { f in f.value.filter { f.key.hasPrefix("/queue") && $0.name.lowercased().contains(q) }.map { (f.key, $0) } }
                let entries = hits.map { ["name": $1.name, "path": $0 + "/" + $1.name, "is_dir": $1.size == nil, "size": $1.size as Any? ?? NSNull(), "mtime": NSNull()] }
                body = ["query": q, "entries": entries, "total": entries.count, "limit": 500, "truncated": false, "timed_out": false, "elapsed_ms": 1]
            case "/v1/browse": code = "404 Not Found"; body = ["error": "No such folder"]
            default: code = "404 Not Found"
            }
            self.answers.append("\(url?.path ?? "") \(code.prefix(3))")
            let data = code.hasPrefix("304") ? Data() : try! JSONSerialization.data(withJSONObject: body)
            let top = "HTTP/1.1 \(code)\r\nETag: \"same\"\r\nContent-Type: application/json\r\n"
                + "Content-Length: \(data.count)\r\nConnection: close\r\n\r\n"
            c.send(content: Data(top.utf8) + data, completion: .contentProcessed { _ in c.cancel() })
        }
    }

    /// Two sides with something of everything on them.
    func stock(now: Date = Date()) {
        let day = 86_400.0, t = now.timeIntervalSince1970
        func dir(_ n: String, _ days: Double) -> Item { Item(name: n, size: nil, mtime: t - days * day) }
        func file(_ n: String, _ gb: Double, _ days: Double) -> Item { Item(name: n, size: Int64(gb * 1e9), mtime: t - days * day) }
        volumes = [("Media", 1_400_000_000_000), ("Second", 3_900_000_000_000), ("Disk3", 12_000_000_000)]
        folders = [
            "/seedbox": [dir("downloads", 0.1)],
            "/seedbox/downloads": [dir("Audiobooks", 11), dir("Movies", 0.1), dir("TV", 0.3), dir("Videos", 20)],
            "/seedbox/downloads/Movies": [
                dir("Example.Movie.2018.2160p.WEB-DL.DV.H265", 0.05), dir("Sample.Night.2023.1080p.BluRay.x264", 2),
                file("Another.Example.2016.2160p.WEB-DL.DV.H265.mkv", 41.2, 1), file("Placeholder.2023.1080p.WEB-DL.H264.mkv", 8.9, 0.2),
                file("The.Long.Example.of.a.Much.Longer.Name.2023.2160p.WEB-DL.HDR.H265.mkv", 22.6, 3), file("A.Test.in.Paris.1957.1080p.BluRay.x264.mkv", 11.8, 500)],
            "/seedbox/downloads/TV": [],
            "/queue": [dir("Media", 0.1), dir("Second", 0.2), dir("Disk3", 0.4)],
            "/queue/Media": [dir("Archive", 200), dir("Movies", 0.4), dir("Odd", 9), dir("TV-Shows", 0.2), file("Notes.rtf", 0.0000083, 400)],
            "/queue/Media/Movies": [dir("Example Two (2021)", 80), dir("Old Example (2014)", 50), dir("Second Sample (2007)", 16), dir("The Sample (2010)", 73)],
            "/queue/Media/Odd": [], "/queue/Second": [dir("Movies", 1), dir("TV-Shows", 2)], "/queue/Second/Movies": [], "/queue/Disk3": [],
        ]
    }
}

/// Runs `work` while the run loop goes on, as in the app.
@MainActor func wait(_ work: @escaping @MainActor () async -> Void) {
    var done = false
    Task { @MainActor in await work(); done = true }
    let deadline = Date().addingTimeInterval(20)
    while !done && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
}

/// Until something is so, at most a few seconds, or as many turns on a busy Mac.
@MainActor func until(_ what: () -> Bool) {
    let deadline = Date().addingTimeInterval(6)
    var turns = 300
    while !what() && (Date() < deadline || turns > 0) {
        RunLoop.main.run(until: Date().addingTimeInterval(0.02))
        turns -= 1
    }
}
