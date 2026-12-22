import Foundation

// The live search queue's state machine. Events come in (a fetch reply, a page load finishing,
// what the page turned out to be, the owner's Pause/Resume/X); commands go out, and the runner
// (LiveQueue.swift) carries them out. Pure: no timers, no WebKit, so it is tested on its own.
//
// One item: its search page, then the detail pages of up to two rows with enough seeders, then
// one result posted to the NAS service. A bot check, or any page the rules don't recognise,
// pauses the queue until the owner presses Resume; nothing on such a page is ever touched.

enum PauseReason: Equatable {
    case check(String), unknown(String), stopped(until: Date, why: String), byOwner
    case notAnswering(String), noRoute

    /// Whether the owner has something to do: every pause with a notice. Their own Pause and a
    /// route that went away (it comes back by itself) have none.
    var needsOwner: Bool { notice != nil }

    /// The notification's text; the owner's own Pause has none.
    var notice: (title: String, body: String)? {
        switch self {
        case .check:
            return ("Search queue paused",
                    "1337x is showing a bot check. Open the Search queue tab, clear it, then press Resume.")
        case .unknown:
            return ("Search queue paused",
                    "1337x showed a page the queue doesn't recognise. Open the Search queue tab to look, then press Resume.")
        case .stopped(let until, let why):
            let f = DateFormatter()
            f.dateFormat = "HH:mm"
            return ("Search queue stopped", "1337x refused the queue (\(why)). Resume is back at \(f.string(from: until)).")
        case .notAnswering(let why):
            return ("Search queue paused",
                    "1337x is not answering (\(why)). Press Resume in the Search queue tab to try again.")
        case .byOwner, .noRoute:
            return nil
        }
    }
}

enum LiveCommand: Equatable {
    case fetch(limit: Int)                    // GET /v1/nfo/live/next now
    case load(URL, after: TimeInterval)       // wait, then load the URL in the queue tab
    case snapshot(after: TimeInterval)        // wait, then read the page and report classified(_:)
    case post(LiveResult)                     // to the outbox, then POST /v1/nfo/live/result
    case fetchAfter(TimeInterval)             // wait, then call start(now:)
    case beginActivity, endActivity           // the App Nap activity
    case notifyPause(PauseReason), clearPause // the notification and both badges
    case capturePage                          // keep the page's source for later fixtures
}

struct LiveQueueMachine {
    enum Phase: Equatable { case idle, fetching, working, paused(PauseReason), closed }

    private enum Step {
        case search(URL), detail(URL, ListRow?)
        var url: URL { switch self { case .search(let u), .detail(let u, _): return u } }
    }
    private enum Waiting { case none, load, snapshot }

    let mirror: URL
    let batchPages: Int
    private(set) var phase: Phase = .idle
    private(set) var done = 0
    /// Done this session plus what the service still had pending at the last fetch ("412 of 1,150").
    private(set) var total: Int?
    private(set) var current: LiveItem?

    private var pacer: Pacer
    private var queue: [LiveItem] = []
    private var step: Step?
    private var picks: [(url: URL, row: ListRow)] = []
    private var entries: [LiveResult.Entry] = []
    private var waiting: Waiting = .none
    private var tries = 0
    private var finished: Set<String> = []    // posted or skipped this session, by id
    private var skipped: Set<String> = []     // skipped this session, by key: they stay skipped under a new lease
    private var loadStarted = false           // the runner began the load the step asked for
    private var unknownPauses = 0             // pauses on this step for a page the rules don't know
    private var lastFailure: String?          // why the last load failed, for the notice
    private var pagesSinceRest = 0
    private var active = false

    /// What the page now loading should be, for the classifier; nil between steps.
    var expectedPage: ExpectedPage? {
        switch step {
        case .search?: return .search
        case .detail?: return .detail
        case nil: return nil
        }
    }

    init(mirror: URL, pacer: Pacer = Pacer(), batchPages: Int = LiveQueueConstants.batchSize) {
        self.mirror = mirror
        self.pacer = pacer
        self.batchPages = batchPages
    }

    // MARK: Events

    mutating func start(now: Date) -> [LiveCommand] {
        guard phase == .idle else { return [] }
        phase = .fetching
        return [.fetch(limit: LiveQueueConstants.fetchLimit)]
    }

    mutating func fetched(_ reply: LiveNext, now: Date) -> [LiveCommand] {
        guard phase == .fetching else { return [] }
        queue = reply.items.filter { !finished.contains($0.id) && !skipped.contains($0.key) }
        // W4's `remaining` is the free items left after this batch, so this batch counts on top.
        if let r = reply.remaining { total = done + queue.count + r }
        guard !queue.isEmpty else {
            phase = .idle
            return end() + [.fetchAfter(LiveQueueConstants.idleRecheck)]
        }
        phase = .working
        return begin() + nextItem(now: now)
    }

    mutating func fetchFailed(now: Date) -> [LiveCommand] {
        guard phase == .fetching else { return [] }
        phase = .idle
        return end() + [.fetchAfter(LiveQueueConstants.batchRest)]
    }

    /// Only loads the queue began count: a page the owner opened, a late finish or a script's navigation
    /// before or around the step's own load is not the step's page.
    mutating func pageEvent(_ e: LivePageEvent, now: Date) -> [LiveCommand] {
        guard phase == .working, waiting == .load, loadStarted else { return [] }
        loadStarted = false
        switch e {
        case .finished:
            waiting = .snapshot
            return [.snapshot(after: LiveQueueConstants.settleAfterFinish)]
        case .failed(let why):
            waiting = .none
            lastFailure = why
            return stepFailed(now: now)
        }
    }

    /// The runner calls this as it starts the load the last `.load` command asked for.
    mutating func loadBegan() -> [LiveCommand] {
        guard phase == .working, waiting == .load else { return [] }
        loadStarted = true
        return []
    }

    /// The route stopped being live: no page loads until it is back. Quiet (it comes back by itself).
    mutating func pauseForRoute() -> [LiveCommand] {
        guard phase == .working else { return [] }
        phase = .paused(.noRoute)
        waiting = .none
        loadStarted = false
        return end()
    }

    /// `url` is where the page ended up; content from any other page is not this step's.
    mutating func classified(_ s: PageState, url: URL? = nil, now: Date) -> [LiveCommand] {
        guard phase == .working, waiting == .snapshot, let step, let item = current else { return [] }
        waiting = .none
        var s = s
        switch s {
        case .results, .noResults, .badQuery, .magnet:
            if let url, !LeetxURL.samePage(url, step.url) { s = .unknown("the page moved to \(url.path)") }
        default:
            break
        }
        switch (s, step) {
        case (.challenge(let why), _):
            if case .stop(let until, let w) = pacer.recordCheck(at: now) { return pause(.stopped(until: until, why: w)) }
            return pause(.check(why))
        case (.rateLimited(let wait), _):
            return refusal(429, wait, now)
        case (.blocked, _):
            return refusal(403, nil, now)
        case (.serverError(let code), _):
            lastFailure = "the site answered \(code)"
            return stepFailed(now: now)
        case (.unknown(let why), _):
            return pause(.unknown(why))
        case (.noResults, .search), (.badQuery, .search):
            return finishItem(now: now)
        case (.results(let rows), .search):
            picks = RowPicker.pick(rows, minSeeders: item.minSeeders, limit: LiveQueueConstants.detailPagesPerItem)
                .compactMap { r in LeetxURL.detail(mirror: mirror, href: r.href).map { (url: $0, row: r) } }
            return nextDetail(now: now)
        case (.magnet(let uri, let name), .detail(let url, let row)):
            entries.append(entry(uri: uri, name: name, page: url, row: row))
            return nextDetail(now: now)
        default:
            return pause(.unknown("a page that doesn't fit this step"))
        }
    }

    /// The web view was replaced (route or filter change): whatever it was doing is lost, so redo the step.
    mutating func rebuilt(now: Date) -> [LiveCommand] {
        guard phase == .working, waiting != .none else { return [] }
        return reload(now: now)
    }

    mutating func pauseByOwner() -> [LiveCommand] {
        switch phase {
        case .idle, .fetching, .working:
            phase = .paused(.byOwner)
            waiting = .none
            return end()
        default:
            return []
        }
    }

    mutating func resume(now: Date) -> [LiveCommand] {
        guard case .paused(let reason) = phase else { return [] }
        if case .stopped(let until, _) = reason, now < until { return [] }
        let head: [LiveCommand] = [.clearPause] + begin()
        guard step != nil else {
            phase = .fetching
            return head + [.fetch(limit: LiveQueueConstants.fetchLimit)]
        }
        phase = .working
        // A page the rules didn't know, twice on this step: skip the item for the session, post nothing.
        if unknownPauses >= 2 { return head + skipItem(now: now) }
        // Back from a lost route: the last page was a moment ago, so keep the gap.
        if reason == .noRoute { return head + reload(now: now) }
        return head + reload(now: now, after: 0)
    }

    mutating func close() -> [LiveCommand] {
        guard phase != .closed else { return [] }
        phase = .closed
        waiting = .none
        return end() + [.clearPause]
    }

    // MARK: Steps

    private mutating func nextItem(now: Date) -> [LiveCommand] {
        guard !queue.isEmpty else { return batchDone() }
        let item = queue.removeFirst()
        current = item
        entries = []
        picks = []
        step = nil
        // The rest comes every batchPages pages, in the middle of a batch too (W4 takes late results).
        var after: TimeInterval?
        if pagesSinceRest >= batchPages {
            pagesSinceRest = 0
            after = LiveQueueConstants.batchRest
        }
        if let page = item.page, let path = URLComponents(string: page)?.percentEncodedPath,
           let url = LeetxURL.detail(mirror: mirror, href: path) {
            return go(.detail(url, nil), now: now, after: after)
        }
        // A query that cleans to nothing has nothing to search for: no results, without a page.
        guard !LeetxQuery.clean(item.query).isEmpty else { return finishItem(now: now) }
        return go(.search(LeetxURL.search(mirror: mirror, query: item.query, target: item.target)), now: now, after: after)
    }

    private mutating func nextDetail(now: Date) -> [LiveCommand] {
        guard !picks.isEmpty else { return finishItem(now: now) }
        let next = picks.removeFirst()
        return go(.detail(next.url, next.row), now: now)
    }

    private mutating func go(_ s: Step, now: Date, after: TimeInterval? = nil) -> [LiveCommand] {
        step = s
        tries = 0
        unknownPauses = 0
        return reload(now: now, after: after)
    }

    private mutating func reload(now: Date, after: TimeInterval? = nil) -> [LiveCommand] {
        guard let step else { return [] }
        waiting = .load
        loadStarted = false
        pagesSinceRest += 1
        return [.load(step.url, after: after ?? pacer.gap(now: now))]
    }

    private mutating func finishItem(now: Date) -> [LiveCommand] {
        guard let item = current else { return [] }
        let result = LiveResult(id: item.id, outcome: entries.isEmpty ? .noResults : .results, results: entries)
        finished.insert(item.id)
        done += 1
        current = nil
        step = nil
        return [.post(result)] + nextItem(now: now)
    }

    /// One retry of the same page after the gap. A second failure pauses the queue on the step: when the
    /// site is down, skipping item after item would spend every lease the NAS hands out (W4 drops an
    /// item after three leases with no result).
    private mutating func stepFailed(now: Date) -> [LiveCommand] {
        tries += 1
        if tries < 2 { return reload(now: now) }
        tries = 0
        return pause(.notAnswering(lastFailure ?? "no answer"))
    }

    private mutating func skipItem(now: Date) -> [LiveCommand] {
        if let item = current {
            finished.insert(item.id)
            skipped.insert(item.key)
        }
        current = nil
        step = nil
        return nextItem(now: now)
    }

    private mutating func batchDone() -> [LiveCommand] {
        if pagesSinceRest >= batchPages {
            pagesSinceRest = 0
            phase = .idle
            return [.fetchAfter(LiveQueueConstants.batchRest)]
        }
        phase = .fetching
        return [.fetch(limit: LiveQueueConstants.fetchLimit)]
    }

    private mutating func refusal(_ status: Int, _ wait: TimeInterval?, _ now: Date) -> [LiveCommand] {
        if case .stop(let until, let why) = pacer.recordRefusal(status: status, retryAfter: wait, at: now) {
            return pause(.stopped(until: until, why: why))
        }
        return pause(.unknown("refused"))
    }

    private mutating func pause(_ r: PauseReason) -> [LiveCommand] {
        phase = .paused(r)
        waiting = .none
        loadStarted = false
        if case .unknown = r { unknownPauses += 1 }
        return [.capturePage, .notifyPause(r)] + end()
    }

    private mutating func begin() -> [LiveCommand] {
        guard !active else { return [] }
        active = true
        return [.beginActivity]
    }

    private mutating func end() -> [LiveCommand] {
        guard active else { return [] }
        active = false
        return [.endActivity]
    }

    /// The list row gives seeders, leechers and size; the magnet's dn is the full name (list names are cut).
    private func entry(uri: String, name: String?, page: URL, row: ListRow?) -> LiveResult.Entry {
        let size = row.flatMap { SizeText.bytes($0.size) }
        return LiveResult.Entry(name: name ?? row?.name ?? "", magnet: uri, seeders: row?.seeders ?? 0,
                                leechers: row?.leechers ?? 0, size: size,
                                sizeTol: size == nil ? 0 : (row.flatMap { SizeText.tolerance($0.size) } ?? 0),
                                page: page.absoluteString)
    }
}
