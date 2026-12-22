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

print("\n1337x queries, links, rows, sizes, magnets")
let mirror = u("https://1337x.to/")
do {
    let a = LeetxQuery.clean("The Bloody Orchard 2029"), b = LeetxQuery.clean("Bloodline Harbor 2031")
    check("test_query_drops_blood", a == "The Orchard 2029" && b == "line Harbor 2031", "\(a) / \(b)")
    let c = LeetxQuery.clean("Night Desk S2024")
    check("test_query_daily_season_year", c == "Night Desk 2024", c)
    let d = LeetxURL.search(mirror: mirror, query: "Rock N/Roll & Kin 2030", target: .movie).absoluteString
    check("test_query_encodes_slash_and_ampersand",
          d == "https://1337x.to/category-search/Rock%20N%2FRoll%20%26%20Kin%202030/Movies/1/", d)
    let e = LeetxURL.search(mirror: mirror, query: "Night Desk S01", target: .season).absoluteString
    let f = LeetxURL.search(mirror: mirror, query: "Night Desk S01E02", target: .episode).absoluteString
    check("test_tv_targets_use_tv", e.hasSuffix("/TV/1/") && f.hasSuffix("/TV/1/"), "\(e) / \(f)")
    let g = LeetxURL.detail(mirror: u("https://x1337x.cc/"), href: "/torrent/5550001/x/")?.absoluteString
    check("test_detail_url_resolves_site_href", g == "https://x1337x.cc/torrent/5550001/x/", g ?? "nil")
    let bad = ["https://ads.example/torrent/1/", "//ads.example/torrent/1/", "/sub/76/0/"]
    check("test_detail_url_rejects_offsite_href", bad.allSatisfy { LeetxURL.detail(mirror: mirror, href: $0) == nil })
}
do {
    func r(_ n: String, _ s: Int?) -> ListRow { ListRow(name: n, href: "/torrent/1/\(n)/", sub: "76", seeders: s, leechers: 0, size: "1 GB") }
    let rows = [r("five", 5), r("many", 412), r("one", 1), r("nine", 9)]
    let two = RowPicker.pick(rows, minSeeders: 2, limit: 2).map(\.name)
    let ten = RowPicker.pick(rows, minSeeders: 10, limit: 2).map(\.name)
    check("test_pick_top_two_by_seeders", two == ["many", "nine"] && ten == ["many"], "\(two) / \(ten)")
    check("test_pick_skips_unknown_seeders", RowPicker.pick([r("unknown", nil)], minSeeders: 0, limit: 2).isEmpty)
}
check("test_size_text", SizeText.bytes("61.2 GB") == 65712999628 && SizeText.bytes("700.5 MB") == 734527488
      && SizeText.bytes("n/a") == nil, "\(String(describing: SizeText.bytes("61.2 GB")))")
check("test_size_tolerance", SizeText.tolerance("61.2 GB") == 53687091 && SizeText.tolerance("700.5 MB") == 52428
      && SizeText.tolerance("700 MB") == 524288 && SizeText.tolerance("1.25 GB") == 5368709 && SizeText.tolerance("n/a") == nil,
      "\(String(describing: SizeText.tolerance("61.2 GB")))")
do {
    let dn = MagnetText.displayName("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Harbor.of.Glass+2031%20REMUX")
    check("test_magnet_dn", dn == "Harbor.of.Glass 2031 REMUX", dn ?? "nil")
    let h = MagnetText.infohash(b32Magnet)
    check("test_infohash_base32", h == "0123456789abcdef0123456789abcdef01234567", h ?? "nil")
    check("test_infohash_hex_lowercased",
          MagnetText.infohash("magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567") == "0123456789abcdef0123456789abcdef01234567")
    let named = PageClassifier.classify(snap(magnet: hexMagnet + "&dn=Harbor.of.Glass.2031-FAKEGRP"), response: ok, expected: .detail)
    check("test_classifier_names_magnet_from_dn", named == .magnet(uri: hexMagnet + "&dn=Harbor.of.Glass.2031-FAKEGRP", name: "Harbor.of.Glass.2031-FAKEGRP"), "\(named)")
}

print("\nPacer")
let t0 = Date(timeIntervalSince1970: 1_900_000_000)
func stopUntil(_ v: Pacer.Verdict) -> Date? { if case .stop(let until, _) = v { return until }; return nil }
check("test_pacer_base_gap", Pacer().gap(now: t0) == 18)
do {
    var p = Pacer()
    let v = p.recordCheck(at: t0)
    check("test_pacer_doubles_after_check", v == .go(gap: 36) && p.gap(now: t0 + 60) == 36, "\(v) \(p.gap(now: t0 + 60))")
    let w = p.recordCheck(at: t0 + 1800)
    check("test_pacer_second_check_in_hour_stops", stopUntil(w) == t0 + 1800 + 3600, "\(w)")
}
do {
    var p = Pacer()
    _ = p.recordCheck(at: t0)
    let g = p.gap(now: t0 + 3601)
    let v = p.recordCheck(at: t0 + 4000)
    check("test_pacer_back_to_base_after_clean_hour", g == 18 && v == .go(gap: 36), "\(g) \(v)")
}
do {
    var p = Pacer(), q = Pacer()
    let long = p.recordRefusal(status: 429, retryAfter: 7200, at: t0)
    let short = q.recordRefusal(status: 429, retryAfter: 60, at: t0)
    check("test_pacer_429_uses_longer_of_retry_after_and_cooldown",
          stopUntil(long) == t0 + 7200 && stopUntil(short) == t0 + 3600, "\(long) / \(short)")
    var r = Pacer()
    check("test_pacer_403_stops", stopUntil(r.recordRefusal(status: 403, retryAfter: nil, at: t0)) == t0 + 3600)
}

print("\nNAS live types and outbox")
func json(_ s: String) -> Data { s.data(using: .utf8)! }
func object(_ e: some Encodable) -> [String: Any] {
    (try? JSONSerialization.jsonObject(with: JSONEncoder().encode(e))) as? [String: Any] ?? [:]
}
do {
    let n = try? JSONDecoder().decode(LiveNext.self,
        from: json(#"{"items":[{"id":"m1","query":"Harbor of Glass 2031","target":"movie","min_seeders":2}]}"#))
    let i = n?.items.first
    check("test_live_next_decodes_i3", i?.minSeeders == 2 && i?.target == .movie && i?.page == nil && n?.remaining == nil,
          "\(String(describing: n))")
    let p = try? JSONDecoder().decode(LiveNext.self, from: json(
        #"{"items":[{"id":"s1","query":"Night Desk S01","target":"season","min_seeders":2,"page":"https://1337x.to/torrent/5550002/x/"}],"remaining":412}"#))
    check("test_live_next_carries_page_and_remaining",
          p?.items.first?.page == "https://1337x.to/torrent/5550002/x/" && p?.remaining == 412, "\(String(describing: p))")
}
let entry = LiveResult.Entry(name: "Harbor.of.Glass.2031-FAKEGRP", magnet: hexMagnet, seeders: 412, leechers: 31,
                             size: 65712999628, sizeTol: 53687091, page: "https://1337x.to/torrent/5550001/x/")
do {
    let r = object(LiveResult(id: "m1", outcome: .results, results: [entry]))
    let e = (r["results"] as? [[String: Any]])?.first ?? [:]
    check("test_live_result_encodes_i3_keys",
          Set(r.keys) == ["id", "outcome", "results"] && r["outcome"] as? String == "results"
          && Set(e.keys) == ["name", "magnet", "seeders", "leechers", "size", "size_tol", "page"]
          && e["size_tol"] as? Int == 53687091, "\(r.keys) \(e.keys)")
    let none = object(LiveResult(id: "m2", outcome: .noResults, results: []))
    check("test_live_result_no_results_spelling", none["outcome"] as? String == "no-results", "\(none)")
    let unknownSize = LiveResult.Entry(name: "x", magnet: hexMagnet, seeders: 3, leechers: 0, size: nil, sizeTol: 0, page: "p")
    let u = object(unknownSize)
    check("test_live_result_unknown_size_is_null", u["size"] is NSNull && u["size_tol"] as? Int == 0, "\(u)")
}
do {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("livequeue-\(UUID().uuidString)")
    let file = dir.appendingPathComponent("live-queue/outbox.json")
    let one = LiveResult(id: "m1", outcome: .results, results: [entry])
    let two = LiveResult(id: "m2", outcome: .noResults, results: [])
    let box = LiveOutbox(file: file)
    box.add(one); box.add(two)
    check("test_outbox_survives_reload", LiveOutbox(file: file).pending.map(\.id) == ["m1", "m2"],
          "\(LiveOutbox(file: file).pending.map(\.id))")
    let newer = LiveResult(id: "m1", outcome: .noResults, results: [])
    box.add(newer)
    let after = LiveOutbox(file: file).pending
    check("test_outbox_one_entry_per_item", after.filter { $0.id == "m1" } == [newer] && after.count == 2, "\(after.map(\.id))")
    box.remove(id: "m1")
    check("test_outbox_remove_only_acknowledged", LiveOutbox(file: file).pending.map(\.id) == ["m2"])
    try? FileManager.default.removeItem(at: dir)
}

print(failures == 0 ? "\nALL PASS" : "\n\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
