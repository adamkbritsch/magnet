import Foundation

// The live search queue's rules: what a loaded page is (fail closed), the 1337x queries and
// links, the pacer, the NAS service's live types and outbox, and the queue's state machine.
// All titles, groups and hashes here are made up.

var failures = 0
func check(_ n: String, _ c: Bool, _ got: String = "") {
    if c { print("  PASS  \(n)") } else { failures += 1; print("  FAIL  \(n)   \(got)") }
}
func u(_ s: String) -> URL { URL(string: s)! }

func snap(url: String = "https://1337x.to/category-search/x/Movies/1/", title: String = "", text: String = "",
          markers: [String] = [], rows: [ListRow] = [], magnet: String? = nil, errorDetails: Bool = false) -> PageSnapshot {
    PageSnapshot(url: url, title: title, text: text, markers: markers, rows: rows, magnet: magnet, errorDetails: errorDetails)
}
func isChallenge(_ s: PageState) -> Bool { if case .challenge = s { return true }; return false }
func isBlocked(_ s: PageState) -> Bool { if case .blocked = s { return true }; return false }
func isUnknown(_ s: PageState) -> Bool { if case .unknown = s { return true }; return false }

let row = ListRow(name: "Harbor of Glass 2031 2160p UHD BluRay REMUX-FAKEGRP",
                  href: "/torrent/5550001/Harbor-of-Glass-2031-2160p-UHD-BluRay-REMUX/",
                  sub: "76", seeders: 412, leechers: 31, size: "61.2 GB")
let ok = MainResponse(status: 200, cfMitigated: nil, server: "cloudflare", retryAfter: nil)
// No dn= on purpose: the classifier's name comes from dn (Task 4), and these stay nil.
let hexMagnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&tr=udp%3A%2F%2Ftracker.example%3A1337"
let b32Magnet = "magnet:?xt=urn:btih:AERUKZ4JVPG66AJDIVTYTK6N54ASGRLH"

print("Page classifier")
check("test_cf_mitigated_header_is_challenge",
      isChallenge(PageClassifier.classify(snap(rows: [row]), response: MainResponse(status: 403, cfMitigated: "challenge", server: "cloudflare", retryAfter: nil), expected: .search)))
check("test_challenge_title_beats_rows",
      isChallenge(PageClassifier.classify(snap(title: "Just a moment...", rows: [row]), response: ok, expected: .search)))
check("test_challenge_marker_beats_rows",
      isChallenge(PageClassifier.classify(snap(markers: ["challenge-platform"], rows: [row]), response: ok, expected: .search)))
check("test_cf_chl_url_is_challenge",
      isChallenge(PageClassifier.classify(snap(url: "https://1337x.to/x?__cf_chl_rt_tk=1"), response: ok, expected: .search)))
do {
    let got = PageClassifier.classify(snap(), response: MainResponse(status: 429, cfMitigated: nil, server: nil, retryAfter: "120"), expected: .search)
    check("test_429_rate_limited", got == .rateLimited(retryAfter: 120), "\(got)")
}
check("test_403_error_details_blocked",
      isBlocked(PageClassifier.classify(snap(errorDetails: true), response: MainResponse(status: 403, cfMitigated: nil, server: "cloudflare", retryAfter: nil), expected: .search)))
check("test_403_with_rows_still_blocked",
      isBlocked(PageClassifier.classify(snap(rows: [row]), response: MainResponse(status: 403, cfMitigated: nil, server: "cloudflare", retryAfter: nil), expected: .search)))
do {
    let got = PageClassifier.classify(snap(), response: MainResponse(status: 503, cfMitigated: nil, server: nil, retryAfter: nil), expected: .search)
    check("test_503_server_error", got == .serverError(503), "\(got)")
}
check("test_bad_search_request", PageClassifier.classify(snap(text: "Bad search request."), response: ok, expected: .search) == .badQuery)
check("test_rows_are_results", PageClassifier.classify(snap(rows: [row]), response: ok, expected: .search) == .results([row]))
check("test_no_results_text",
      PageClassifier.classify(snap(text: "No results were returned. Please refine your search."), response: ok, expected: .search) == .noResults)
check("test_200_empty_is_unknown", isUnknown(PageClassifier.classify(snap(), response: ok, expected: .search)))
check("test_rows_on_detail_page_are_unknown", isUnknown(PageClassifier.classify(snap(rows: [row]), response: ok, expected: .detail)))
do {
    let got = PageClassifier.classify(snap(magnet: hexMagnet), response: ok, expected: .detail)
    check("test_detail_magnet_hex", got == .magnet(uri: hexMagnet, name: nil), "\(got)")
}
check("test_detail_magnet_base32",
      { if case .magnet = PageClassifier.classify(snap(magnet: b32Magnet), response: ok, expected: .detail) { return true }; return false }())
check("test_classifier_detail_bad_btih_unknown",
      isUnknown(PageClassifier.classify(snap(magnet: "magnet:?xt=urn:btih:xyz"), response: ok, expected: .detail)))
check("test_no_response_still_classifies_by_content",
      PageClassifier.classify(snap(rows: [row]), response: nil, expected: .search) == .results([row]))

print(failures == 0 ? "\nALL PASS" : "\n\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
