import AppKit
import Foundation
import UserNotifications

/// The NAS side of the search queue: I3's two live calls.
protocol LiveQueueService {
    func liveNext(site: String, limit: Int) async throws -> LiveNext
    func liveResult(_ result: LiveResult) async throws -> LivePostAnswer
}

/// What the service made of a result. Every answer is final: only a failed request keeps it in the outbox.
enum LivePostAnswer: Equatable {
    case queued
    /// "unknown id" (an older lease, or already answered) or "bad result" (a malformed body): retrying
    /// would get the same answer, so the result is dropped.
    case dropped(String)

    /// The service's refusals that a retry would only repeat.
    static let finalErrors: Set<String> = ["unknown id", "bad result"]
}

/// I3 on the NAS's Automatic service.
extension AutoClient: LiveQueueService {
    private struct ErrorReply: Decodable { let error: String }

    func liveNext(site: String, limit: Int) async throws -> LiveNext {
        try decode(LiveNext.self, await request("GET", "v1/nfo/live/next",
                                                query: [.init(name: "site", value: site),
                                                        .init(name: "limit", value: String(limit))]))
    }

    func liveResult(_ result: LiveResult) async throws -> LivePostAnswer {
        let body = try JSONSerialization.jsonObject(with: JSONEncoder().encode(result)) as? [String: Any] ?? [:]
        do {
            let data = try await request("POST", "v1/nfo/live/result", body: body)
            // {"queued": 1}, or a refusal sent with a 200.
            if let reply = try? JSONDecoder().decode(ErrorReply.self, from: data) {
                guard LivePostAnswer.finalErrors.contains(reply.error) else { throw AutoClientError(message: reply.error) }
                return .dropped(reply.error)
            }
            return .queued
        } catch let e as AutoClientError where LivePostAnswer.finalErrors.contains(e.message) {
            return .dropped(e.message)
        }
    }
}

/// Runs the search queue: feeds the state machine its events and carries out its commands, in the
/// queue's own tab. It never brings Magnet to the front, never selects the tab and never makes a window
/// key: only a click on the pause notice shows the tab.
@MainActor
final class LiveQueue: ObservableObject {
    static let notificationID = "search-queue-paused"
    /// A page that neither finishes nor fails in this time counts as failed.
    static let loadTimeout: TimeInterval = 60
    static let pausesKept = 50

    @Published private(set) var phase: LiveQueueMachine.Phase = .idle
    @Published private(set) var done = 0
    @Published private(set) var remaining: Int?
    @Published private(set) var currentQuery: String?

    /// Paused on something only the owner can clear: a check, an unknown page, a refusal, or the site
    /// not answering.
    var needsOwner: Bool {
        if case .paused(let reason) = phase { return reason.needsOwner }
        return false
    }

    /// Posts the pause notice. The app sets it (the notifier lives in Automatic's file).
    var notify: ((_ id: String, _ title: String, _ body: String) -> Void)?

    private let tabs: TabStore
    /// Where the queue searches; nil while there is no live route, which keeps the queue from starting.
    private let mirror: () -> URL?
    private let service: () -> LiveQueueService?
    private var machine: LiveQueueMachine?
    private var closedThisSession = false
    private let outbox: LiveOutbox
    private var draining: Task<Void, Never>?
    private var activity: NSObjectProtocol?
    /// The one waiting command (a load, a read or a later start): the machine has at most one at a time.
    private var delayed: Task<Void, Never>?
    private var startPending = false
    private var loadTimer: Task<Void, Never>?
    private var loadToken = 0
    private var loadStarted: Date?
    private var hooked: WebController?
    private var lastSnapshot: PageSnapshot?
    private var recheck: Timer?

    static var folder: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/\(AppSettings.appName)/live-queue", isDirectory: true)
    }

    init(tabs: TabStore, mirror: @escaping () -> URL?,
         service: @escaping () -> LiveQueueService? = { AutoClient.current() }) {
        self.tabs = tabs
        self.mirror = mirror
        self.service = service
        outbox = LiveOutbox(file: Self.folder.appendingPathComponent("outbox.json"))
        tabs.onLiveQueueClosed = { [weak self] in self?.tabClosed() }
        // The one repeating recheck. Owned here, not in a view, so a rebuild can never double it.
        recheck = Timer.scheduledTimer(withTimeInterval: LiveQueueConstants.idleRecheck, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.startIfWork() }
        }
    }

    // MARK: What the app and the bar call

    /// Starts a fetch when the route is live, the tab wasn't closed this session, and the queue is idle
    /// with no rest or recheck already counting down.
    func startIfWork() {
        guard LiveQueueConstants.isOn, !closedThisSession, !startPending, service() != nil, let m = mirror() else { return }
        if machine == nil { machine = LiveQueueMachine(mirror: m) }
        // The route is live again after the queue paused for it: carry on where it stopped.
        if machine?.phase == .paused(.noRoute) { return apply { $0.resume(now: Date()) } }
        guard machine?.phase == .idle else { return }
        apply { $0.start(now: Date()) }
    }

    func pauseByOwner() { apply { $0.pauseByOwner() } }

    func resume() { apply { $0.resume(now: Date()) } }

    /// The bar's X: closes the tab, which stops the queue until the next launch.
    func closeTab() {
        if let id = tabs.liveQueueID { tabs.close(id) } else { tabClosed() }
    }

    // MARK: The machine

    private func apply(_ event: (inout LiveQueueMachine) -> [LiveCommand]) {
        guard var m = machine else { return }
        let commands = event(&m)
        machine = m
        switch m.phase {
        case .paused, .closed: cancelWaiting()
        default: break
        }
        publish()
        for command in commands { run(command) }
    }

    private func publish() {
        guard let m = machine else { return }
        phase = m.phase
        done = m.done
        remaining = m.total.map { max(0, $0 - m.done) }
        currentQuery = m.current?.query
        if tabs.liveQueueNeedsYou != needsOwner { tabs.liveQueueNeedsYou = needsOwner }
    }

    private func run(_ command: LiveCommand) {
        log(Self.describe(command))
        switch command {
        case .fetch(let limit):
            fetch(limit: limit)
        case .load(let url, let after):
            later(after) { [weak self] in self?.load(url) }
        case .snapshot(let after):
            later(after) { [weak self] in await self?.read() }
        case .post(let result):
            outbox.add(result)
            _ = drain()
        case .fetchAfter(let seconds):
            later(seconds) { [weak self] in
                self?.startPending = false
                self?.startIfWork()
            }
            startPending = true
        case .beginActivity:
            if activity == nil {
                activity = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep,
                                                                 reason: "Magnet search queue")
            }
        case .endActivity:
            if let a = activity { ProcessInfo.processInfo.endActivity(a) }
            activity = nil
        case .notifyPause(let reason):
            if let notice = reason.notice, let notify {
                // Automatic's notifier asks for permission only when one of its own notices is on.
                Task { @MainActor in
                    _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
                    notify(Self.notificationID, notice.title, notice.body)
                }
            }
            NSApp.dockTile.badgeLabel = "1"
        case .clearPause:
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [Self.notificationID])
            NSApp.dockTile.badgeLabel = nil
        case .capturePage:
            capture()
        }
    }

    /// Runs `work` after `seconds`, replacing whatever was waiting.
    private func later(_ seconds: TimeInterval, _ work: @escaping @MainActor () async -> Void) {
        delayed?.cancel()
        startPending = false
        delayed = Task { @MainActor in
            if seconds > 0 { try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000)) }
            guard !Task.isCancelled else { return }
            await work()
        }
    }

    private func cancelWaiting() {
        delayed?.cancel()
        delayed = nil
        startPending = false
        loadTimer?.cancel()
        loadTimer = nil
    }

    private func tabClosed() {
        closedThisSession = true
        apply { $0.close() }
        cancelWaiting()
        hooked = nil
        recheck?.invalidate()
        recheck = nil
    }

    // MARK: Commands

    private func fetch(limit: Int) {
        guard let service = service() else {
            apply { $0.fetchFailed(now: Date()) }
            return
        }
        Task { @MainActor [weak self] in
            // Results still waiting from earlier go first.
            await self?.drain().value
            do {
                let reply = try await service.liveNext(site: LiveQueueConstants.site, limit: limit)
                self?.log("fetched \(reply.items.count) items, remaining \(reply.remaining.map(String.init) ?? "?")")
                self?.apply { $0.fetched(reply, now: Date()) }
            } catch {
                self?.log("fetch failed: \(error.localizedDescription)")
                self?.apply { $0.fetchFailed(now: Date()) }
            }
        }
    }

    /// The queue's tab, opened behind on first use, with the page hooks set once per controller.
    private func queueWeb() -> WebController? {
        guard let web = tabs.openLiveQueue() else { return nil }
        if web !== hooked {
            hooked = web
            web.onPageEvent = { [weak self] event in self?.pageEvent(event) }
            web.onRebuilt = { [weak self] in self?.apply { $0.rebuilt(now: Date()) } }
        }
        return web
    }

    private func load(_ url: URL) {
        // No page loads while the route isn't live; the queue carries on when it is (startIfWork).
        guard mirror() != nil else { return apply { $0.pauseForRoute() } }
        guard let web = queueWeb() else {
            apply { $0.loadBegan() }
            apply { $0.pageEvent(.failed("no queue tab"), now: Date()) }
            return
        }
        loadToken += 1
        let token = loadToken
        loadStarted = Date()
        apply { $0.loadBegan() }
        web.load(url)
        loadTimer?.cancel()
        loadTimer = Task { @MainActor [weak self, weak web] in
            try? await Task.sleep(nanoseconds: UInt64(Self.loadTimeout * 1_000_000_000))
            guard !Task.isCancelled, let self, self.loadToken == token else { return }
            // Stop it, so a late finish can't land on the next step.
            web?.stop()
            self.pageEvent(.failed("timed out"))
        }
    }

    private func pageEvent(_ event: LivePageEvent) {
        loadTimer?.cancel()
        loadTimer = nil
        let took = loadStarted.map { Int(Date().timeIntervalSince($0) * 1000) }
        loadStarted = nil
        switch event {
        case .finished: log("page finished in \(took.map(String.init) ?? "?") ms")
        case .failed(let why): log("page failed (\(why)) after \(took.map(String.init) ?? "?") ms")
        }
        apply { $0.pageEvent(event, now: Date()) }
    }

    private func read() async {
        guard let web = queueWeb(), let expected = machine?.expectedPage else { return }
        let started = Date()
        let snapshot = await web.snapshot()
        // A pause, close or rebuild while the page was being read: this reading no longer counts.
        guard !Task.isCancelled else { return }
        lastSnapshot = snapshot
        let state = snapshot.map {
            PageClassifier.classify($0, response: web.lastMainResponse, expected: expected, commits: web.mainCommits)
        } ?? .unknown("no snapshot")
        log("read as \(Self.describe(state)) in \(Int(Date().timeIntervalSince(started) * 1000)) ms")
        apply { $0.classified(state, url: snapshot.flatMap { URL(string: $0.url) }, now: Date()) }
    }

    /// Sends the outbox in order, one at a time; stops at the first failure and keeps the rest, with the
    /// one that failed moved to the back.
    private func drain() -> Task<Void, Never> {
        if let running = draining { return running }
        let task = Task { @MainActor [weak self] in
            guard let self else { return }
            defer { self.draining = nil }
            guard let service = self.service() else { return }
            while let result = self.outbox.pending.first {
                do {
                    let answer = try await service.liveResult(result)
                    self.outbox.remove(id: result.id)
                    switch answer {
                    case .queued: self.log("posted a result")
                    case .dropped(let why): self.log("result dropped: \(why)")
                    }
                } catch {
                    self.log("post failed, kept for later: \(error.localizedDescription)")
                    self.outbox.moveToBack(id: result.id)
                    break
                }
            }
        }
        draining = task
        return task
    }

    /// Keeps the paused page and what the queue read from it, for later fixtures. Local only.
    private func capture() {
        guard let web = hooked else { return }
        let snapshot = lastSnapshot
        Task { @MainActor in
            let html = await web.pageSource()
            let dir = Self.folder.appendingPathComponent("pauses", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let stamp = ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "-")
            if let html {
                try? html.write(to: dir.appendingPathComponent(stamp + ".html"), atomically: true, encoding: .utf8)
            }
            if let snapshot, let data = try? JSONEncoder().encode(snapshot) {
                try? data.write(to: dir.appendingPathComponent(stamp + ".json"), options: .atomic)
            }
            Self.prune(dir)
        }
    }

    /// Keeps the newest `pausesKept` captures (a capture is a stamp's .html and .json).
    private static func prune(_ dir: URL) {
        let files = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
        let stamps = Set(files.map { $0.deletingPathExtension().lastPathComponent }).sorted()
        guard stamps.count > pausesKept else { return }
        let old = Set(stamps.prefix(stamps.count - pausesKept))
        for file in files where old.contains(file.deletingPathExtension().lastPathComponent) {
            try? FileManager.default.removeItem(at: file)
        }
    }

    // MARK: Log

    private func log(_ detail: String) { NavigationLog.write("queue", detail) }

    private static func describe(_ c: LiveCommand) -> String {
        switch c {
        case .fetch(let limit): return "fetch \(limit)"
        case .load(let url, let after): return "load \(NavigationLog.describe(url)) after \(Int(after)) s"
        case .snapshot(let after): return "read after \(after) s"
        case .post(let r): return "post \(r.outcome.rawValue), \(r.results.count) entries"
        case .fetchAfter(let s): return "fetch again after \(Int(s)) s"
        case .beginActivity: return "activity on"
        case .endActivity: return "activity off"
        case .notifyPause(let r): return "pause: \(r.notice?.title ?? "by owner")"
        case .clearPause: return "pause cleared"
        case .capturePage: return "capture page"
        }
    }

    private static func describe(_ s: PageState) -> String {
        switch s {
        case .results(let rows): return "results (\(rows.count) rows)"
        case .magnet: return "magnet"
        case .challenge(let why): return "check (\(why))"
        case .unknown(let why): return "unknown (\(why))"
        default: return "\(s)"
        }
    }
}
