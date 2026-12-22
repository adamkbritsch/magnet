import Foundation
import WebKit

// The live queue's page reader on saved pages, in a real WebKit view: what the snapshot script
// reads, then what the classifier makes of it. The synthetic pages in tools/fixtures/livequeue
// use made-up titles. LIVEQUEUE_PRIVATE_FIXTURES may name a folder holding the owner's own
// saved 1337x pages (search.html, detail.html, no-results.html), which never enter the repo.
//
// Nothing leaves this Mac: the pages load from strings under .invalid addresses, page scripts
// are off, and a content rule blocks every subresource. The whole run ends within 120 s.

var failures = 0
func check(_ n: String, _ c: Bool, _ got: String = "") {
    if c { print("  PASS  \(n)") } else { failures += 1; print("  FAIL  \(n)   \(got)") }
}
let started = Date()
let suiteLimit: TimeInterval = 120
func wait(until done: () -> Bool, seconds: TimeInterval) {
    let deadline = Date().addingTimeInterval(seconds)
    while !done() && Date() < deadline {
        if Date().timeIntervalSince(started) > suiteLimit {
            print("  FAIL  the suite ran past \(Int(suiteLimit)) s")
            exit(1)
        }
        RunLoop.current.run(mode: .default, before: Date().addingTimeInterval(0.05))
    }
}

let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let fixtures = here.appendingPathComponent("../../fixtures/livequeue").standardized
let searchBase = "https://1337x.invalid/category-search/x/Movies/1/"
let detailBase = "https://1337x.invalid/torrent/5550001/x/"

// Block every subresource so no saved page can reach a server.
let ruleStore = WKContentRuleListStore(url: FileManager.default.temporaryDirectory
    .appendingPathComponent("livequeuepages-\(UUID().uuidString)"))!
var blockAll: WKContentRuleList?
var compiled = false
ruleStore.compileContentRuleList(forIdentifier: "block-all",
                                 encodedContentRuleList: #"[{"trigger":{"url-filter":".*"},"action":{"type":"block"}}]"#) {
    list, _ in blockAll = list; compiled = true
}
wait(until: { compiled }, seconds: 10)
guard let blockAll else { print("  FAIL  could not compile the block-all rule"); exit(1) }

let config = WKWebViewConfiguration()
config.defaultWebpagePreferences.allowsContentJavaScript = false
config.userContentController.add(blockAll)
config.websiteDataStore = .nonPersistent()
let view = WKWebView(frame: .init(x: 0, y: 0, width: 1200, height: 800), configuration: config)

final class Reader: NSObject, WKNavigationDelegate {
    var finished = false
    var failed = false
    func webView(_ w: WKWebView, didFinish n: WKNavigation!) { finished = true }
    func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { failed = true }
    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { failed = true }
}

/// Loads the page, runs the queue's snapshot script in its private world, and decodes the result.
func read(_ html: String, base: String) -> PageSnapshot? {
    let reader = Reader()
    view.navigationDelegate = reader
    view.loadHTMLString(html, baseURL: URL(string: base))
    wait(until: { reader.finished || reader.failed }, seconds: 20)
    guard reader.finished else { return nil }
    var value: Any?
    var done = false
    view.callAsyncJavaScript(PageSnapshot.script, arguments: [:], in: nil, in: .world(name: "magnet-queue")) { result in
        if case .success(let v) = result { value = v }
        done = true
    }
    wait(until: { done }, seconds: 20)
    return PageSnapshot.decode(value)
}

func fixture(_ name: String, in dir: URL = fixtures) -> String? { try? String(contentsOf: dir.appendingPathComponent(name), encoding: .utf8) }
func isChallenge(_ s: PageState) -> Bool { if case .challenge = s { return true }; return false }
func isBlocked(_ s: PageState) -> Bool { if case .blocked = s { return true }; return false }
func isUnknown(_ s: PageState) -> Bool { if case .unknown = s { return true }; return false }

let ok = MainResponse(status: 200, cfMitigated: nil, server: "cloudflare", retryAfter: nil)
let challenge403 = MainResponse(status: 403, cfMitigated: "challenge", server: "cloudflare", retryAfter: nil)
let block403 = MainResponse(status: 403, cfMitigated: nil, server: "cloudflare", retryAfter: nil)

let table: [(test: String, file: String, expected: ExpectedPage, response: MainResponse?, ok: (PageState) -> Bool)] = [
    ("test_fixture_results", "results.html", .search, ok, {
        guard case .results(let r) = $0, r.count == 3 else { return false }
        return r[0].name == "Harbor of Glass 2031 2160p UHD BluRay REMUX DV HDR10 TrueHD 7.1 Atmos-FAKEGRP"
            && r[0].seeders == 412 && r[0].leechers == 31 && r[0].size == "61.2 GB" && r[0].sub == "76"
            && r[0].href.hasPrefix("/torrent/5550001/") && r[1].name.hasSuffix("...") && r[2].size == "700.5 MB"
    }),
    ("test_cf_jsd_script_is_not_a_check", "results-with-cf-jsd.html", .search, ok, { if case .results = $0 { return true }; return false }),
    ("test_fixture_no_results", "no-results.html", .search, ok, { $0 == .noResults }),
    ("test_fixture_detail", "detail.html", .detail, ok, {
        guard case .magnet(let uri, let name) = $0 else { return false }
        return uri.contains("0123456789abcdef0123456789abcdef01234567") && name == "Harbor.of.Glass.2031.2160p.UHD.BluRay.REMUX-FAKEGRP"
    }),
    ("test_fixture_detail_no_magnet", "detail-no-magnet.html", .detail, ok, isUnknown),
    ("test_fixture_challenge", "challenge.html", .search, challenge403, isChallenge),
    ("test_challenge_page_without_header", "challenge.html", .search, ok, isChallenge),
    ("test_challenge_shell_beats_rows", "challenge-shell.html", .search, ok, isChallenge),
    ("test_block_page_with_attention_title_is_blocked", "block.html", .search, block403, isBlocked),
    ("test_block_page_without_response_is_blocked", "block.html", .search, nil, isBlocked),
    ("test_fixture_bad_search", "bad-search.html", .search, ok, { $0 == .badQuery }),
    ("test_classifier_unknown_page_pauses", "blank.html", .search, ok, isUnknown),
    ("test_classifier_unknown_page_pauses_on_layout_change", "unknown-layout.html", .search, ok, isUnknown),
]

print("Synthetic pages")
for t in table {
    guard let html = fixture(t.file) else { check(t.test, false, "missing \(t.file)"); continue }
    let snap = read(html, base: t.expected == .search ? searchBase : detailBase)
    let state = snap.map { PageClassifier.classify($0, response: t.response, expected: t.expected) }
    check(t.test, state.map(t.ok) ?? false, state.map { "\($0)" } ?? "no snapshot")
}

if let dir = ProcessInfo.processInfo.environment["LIVEQUEUE_PRIVATE_FIXTURES"] {
    print("\nThe owner's saved pages")
    let folder = URL(fileURLWithPath: dir)
    // Only counts and kinds are printed: real titles stay out of the output.
    let real: [(String, String, ExpectedPage, (PageState) -> Bool)] = [
        ("private_search_reads_as_results", "search.html", .search, {
            guard case .results(let r) = $0, !r.isEmpty else { return false }
            return r.allSatisfy { $0.seeders != nil && $0.leechers != nil && $0.href.hasPrefix("/torrent/") && !$0.size.isEmpty }
        }),
        ("private_detail_reads_as_magnet", "detail.html", .detail, { if case .magnet = $0 { return true }; return false }),
        ("private_no_results_reads_as_no_results", "no-results.html", .search, { $0 == .noResults }),
    ]
    for (name, file, expected, good) in real {
        guard let html = fixture(file, in: folder) else { check(name, false, "missing \(file)"); continue }
        let snap = read(html, base: expected == .search ? searchBase : detailBase)
        let state = snap.map { PageClassifier.classify($0, response: ok, expected: expected) }
        let kind: String = {
            guard let state else { return "no snapshot" }
            switch state {
            case .results(let r): return "results (\(r.count) rows)"
            case .magnet: return "magnet"
            case .challenge(let why): return "challenge (\(why))"
            case .unknown(let why): return "unknown (\(why))"
            default: return "\(state)"
            }
        }()
        check(name, state.map(good) ?? false, kind)
        if let snap { print("        markers: \(snap.markers), rows: \(snap.rows.count), magnet: \(snap.magnet != nil)") }
    }
}

print(failures == 0 ? "\nALL PASS" : "\n\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
