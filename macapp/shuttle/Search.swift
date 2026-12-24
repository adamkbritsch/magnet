import SwiftUI

/// Whole-NAS search: state and the results list.
///
/// Deliberately its own store rather than fields on `BrowseStore`. Two reasons.
/// `BrowseStore` is about ONE directory and this is about all of them, and — the
/// trap that decided it — `BrowseStore.filter` is cleared by every successful
/// `reload()`, so anything living beside it would be wiped by the very navigation
/// a search result triggers.
///
/// `BrowsePane` takes this as an OPTIONAL and gets nil for the seedbox side, so
/// that pane's code path is provably unchanged: the seedbox is rclone over FTP,
/// where this walk would be thousands of round trips instead of one.
@MainActor
final class SearchStore: ObservableObject {
    @Published var query = ""
    @Published private(set) var results: [Entry] = []
    @Published private(set) var total = 0
    @Published private(set) var truncated = false
    @Published private(set) var timedOut = false
    @Published private(set) var running = false
    @Published private(set) var error: String?
    /// A search has actually completed, so "no results" can be told apart from
    /// "nothing has been searched for yet".
    @Published private(set) var ran = false
    /// Whether the pane is in search mode. Separate from `query.isEmpty` so ⌘F can
    /// open an empty field.
    @Published var active = false

    /// Matches the relay's own minimum. Enforced here too so a stray keystroke
    /// never spends a walk.
    static let minQuery = 2

    /// The filesystem being searched. All three are searchable, but they are
    /// entirely different operations underneath: the NAS is a local walk on the
    /// relay (~0.45s warm), the seedbox is one rclone recursive listing over FTP
    /// (~19s, never warm), and the Mac is a Spotlight query (milliseconds).
    private(set) var backend: FileBackend
    /// Same idiom as `BrowseStore.reload()`: an answer that arrives after a newer
    /// query started is dropped rather than published. With a cold walk measured
    /// past 25s, out-of-order answers are ordinary rather than theoretical.
    private var generation = 0

    init(backend: FileBackend) { self.backend = backend }

    /// Point the search at a different filesystem. Results describe the old one,
    /// so they go with it.
    func switchTo(_ next: FileBackend) {
        guard next.kind != backend.kind else { return }
        backend = next
        clear()
        active = false
    }

    var isSeedbox: Bool { backend.kind == .seedbox }
    /// "all volumes" only fits the NAS, where the walk really does span every drop
    /// target. The others describe themselves.
    var scopeLabel: String { backend.kind == .nas ? "all volumes" : backend.label }
    var trimmed: String { query.trimmingCharacters(in: .whitespaces) }
    var canRun: Bool { trimmed.count >= SearchStore.minQuery }

    /// Runs on submit, never per keystroke. The walk is ~0.45s warm but has been
    /// measured past 25s cold, so firing one from a debounce timer would spend
    /// half a minute on a query the user never finished typing.
    func run() async {
        let q = trimmed
        guard q.count >= SearchStore.minQuery else { return }
        generation &+= 1
        let mine = generation
        running = true
        error = nil

        let outcome = await backend.search(q, limit: nil)
        guard mine == generation else { return }   // a newer search owns the pane
        running = false

        switch outcome {
        case .results(let r):
            results = r.entries
            total = r.total
            truncated = r.truncated
            timedOut = r.timedOut
            ran = true
        case .busy:
            // Not a failure. A previous search is still draining on the relay;
            // keep whatever is on screen rather than blanking it.
            error = "A search is already running — try again in a moment"
        case .refused(let why):   fail(why)
        case .unauthorized:       fail("Token rejected")
        case .unreachable(let why): fail(why)
        }
    }

    private func fail(_ why: String) {
        error = why
        results = []
        total = 0
        truncated = false
        timedOut = false
        ran = true
    }

    /// Leaves search mode but KEEPS the results, so jumping to a result and
    /// pressing ⌘F again does not pay for a second walk.
    func dismiss() { active = false }

    func clear() {
        query = ""
        results = []
        total = 0
        truncated = false
        timedOut = false
        error = nil
        ran = false
        generation &+= 1        // abandon anything in flight
    }

    /// What the line under the results says.
    var statusText: String {
        if running { return "Searching \(scopeLabel)\u{2026}" }
        if let error { return error }
        return ran ? FilesWords.found(total, shown: results.count, cutShort: timedOut) : ""
    }
}

/// The results, or what there is instead of them.
///
/// Not `FileTable`: that derives five separate things from `browse.path` — the synthesised `..` row, the New
/// Folder/Rename/Delete gate, the background menu, the empty state, and selection resolution. Results come from all
/// over the tree, so every one of those would be describing the wrong folder. The gate is the dangerous one: it
/// would enable Delete on a result using the depth of whatever folder the pane happened to be showing.
///
/// Takes the store, not its values: SwiftUI treats an unchanged class REFERENCE as "nothing changed", so a parent
/// holding the store as a plain property never re-renders when only its contents change.
struct SearchPane: View {
    @ObservedObject var search: SearchStore
    let left: Bool
    let onPick: (Entry) -> Void

    var body: some View {
        if search.running && search.results.isEmpty {
            PaneNote("Searching \(search.scopeLabel)\u{2026}")
        } else if !search.canRun {
            PaneNote("Type at least \(SearchStore.minQuery) characters, then press Return.")
        } else if search.results.isEmpty, let error = search.error {
            PaneNote(error, needsOwner: true)
        } else if search.results.isEmpty, search.ran {
            search.timedOut ? PaneNote("The search took too long.", "Press Return to try again: the second one is usually faster.")
                : PaneNote("Nothing has \u{201C}\(search.trimmed)\u{201D} in its name.")
        } else if search.results.isEmpty {
            PaneNote("Press Return to search \(search.scopeLabel).")
        } else {
            LocationList(entries: search.results, root: PaneHead.top(of: search.backend), left: left, onPick: onPick)
        }
    }
}

struct SearchStatusLine: View {
    @ObservedObject var search: SearchStore
    let left: Bool
    var body: some View { PaneFooter(text: search.statusText, left: left) }
}
