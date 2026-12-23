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

// Everything below is about a queue that runs. In the app it doesn't: nobody wants these searches now.
check("test_the_queue_is_switched_off", LiveQueueConstants.isOn == false)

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
check("test_block_page_titled_attention_required_is_blocked",
      isBlocked(PageClassifier.classify(snap(title: "Attention Required! | Cloudflare", errorDetails: true),
                                        response: MainResponse(status: 403, cfMitigated: nil, server: "cloudflare", retryAfter: nil), expected: .search)))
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
    // A result the NAS keeps refusing must not hold back the ones behind it.
    box.add(one)
    box.moveToBack(id: "m2")
    check("test_outbox_failed_entry_goes_to_the_back", LiveOutbox(file: file).pending.map(\.id) == ["m1", "m2"],
          "\(LiveOutbox(file: file).pending.map(\.id))")
    try? FileManager.default.removeItem(at: dir)
}

print("\nQueue state machine")
let limit = LiveQueueConstants.fetchLimit
// W4 leases each item for 1800 s (hub ruling, option (a)): a whole batch at the most pages per
// item (search + details) must finish inside the lease.
check("test_fetch_limit_fits_the_lease", limit == 25 && Double(limit * (1 + LiveQueueConstants.detailPagesPerItem))
      * LiveQueueConstants.pageGap <= 1800, "\(limit)")
func item(_ id: String, _ q: String = "Harbor of Glass 2031", _ t: LiveItem.Target = .movie, min: Int = 2, page: String? = nil) -> LiveItem {
    LiveItem(id: id, query: q, target: t, minSeeders: min, page: page)
}
func lrow(_ id: Int, _ seeds: Int) -> ListRow {
    ListRow(name: "Harbor of Glass 2031 Cut \(id)-FAKEGRP", href: "/torrent/\(id)/Harbor-of-Glass-\(id)/", sub: "76",
            seeders: seeds, leechers: id % 7, size: "61.2 GB")
}
func detailURL(_ id: Int) -> URL { u("https://1337x.to/torrent/\(id)/Harbor-of-Glass-\(id)/") }
func posts(_ cs: [LiveCommand]) -> [LiveResult] { cs.compactMap { if case .post(let r) = $0 { return r }; return nil } }
func loads(_ cs: [LiveCommand]) -> [URL] { cs.compactMap { if case .load(let url, _) = $0 { return url }; return nil } }
func notifies(_ cs: [LiveCommand]) -> Int { cs.filter { if case .notifyPause = $0 { return true }; return false }.count }
let searchURL = LeetxURL.search(mirror: mirror, query: "Harbor of Glass 2031", target: .movie)
/// A machine that has fetched `items` and is waiting on the first page load.
func started(_ items: [LiveItem], batchPages: Int = LiveQueueConstants.batchSize) -> LiveQueueMachine {
    var m = LiveQueueMachine(mirror: mirror, batchPages: batchPages)
    _ = m.start(now: t0)
    _ = m.fetched(LiveNext(items: items, remaining: 10), now: t0)
    return m
}
/// Finishes the current load and hands the machine what the page turned out to be.
func page(_ m: inout LiveQueueMachine, _ s: PageState, at now: Date = t0) -> [LiveCommand] {
    _ = m.loadBegan()
    _ = m.pageEvent(.finished, now: now)
    return m.classified(s, now: now)
}
let m1 = hexMagnet + "&dn=Harbor.of.Glass.2031.Cut.412-FAKEGRP"
let m2 = "magnet:?xt=urn:btih:89abcdef0123456789abcdef0123456789abcdef"

do {
    var m = LiveQueueMachine(mirror: mirror)
    let s = m.start(now: t0)
    let f = m.fetched(LiveNext(items: [item("m1")], remaining: 10), now: t0)
    _ = m.loadBegan()
    let fin = m.pageEvent(.finished, now: t0)
    let list = m.classified(.results([lrow(1, 5), lrow(412, 412), lrow(3, 1), lrow(9, 9)]), now: t0)
    let d1 = page(&m, .magnet(uri: m1, name: "Harbor.of.Glass.2031.Cut.412-FAKEGRP"))
    let d2 = page(&m, .magnet(uri: m2, name: nil))
    let p = posts(d2)
    let e = p.first?.results ?? []
    let ok = s == [.fetch(limit: limit)] && f == [.beginActivity, .load(searchURL, after: 18)]
        && fin == [.snapshot(after: 1.5)] && list == [.load(detailURL(412), after: 18)]
        && d1 == [.load(detailURL(9), after: 18)] && p.count == 1 && p[0].outcome == .results && e.count == 2
        && e[0] == LiveResult.Entry(name: "Harbor.of.Glass.2031.Cut.412-FAKEGRP", magnet: m1, seeders: 412, leechers: 412 % 7,
                                    size: 65712999628, sizeTol: 53687091, page: detailURL(412).absoluteString)
        && e[1].name == "Harbor of Glass 2031 Cut 9-FAKEGRP" && e[1].seeders == 9 && e[1].magnet == m2
        && m.done == 1 && m.total == 11 && d2.last == .fetch(limit: limit)
    check("test_machine_search_then_two_details_then_post", ok, "\(s) \(f) \(fin) \(list) \(d1) \(d2)")
}
do {
    var m = started([item("m1", min: 2)])
    let c = page(&m, .results([lrow(1, 1), lrow(2, 0)]))
    check("test_machine_low_seed_rows_skip_detail",
          loads(c).isEmpty && posts(c) == [LiveResult(id: "m1", outcome: .noResults, results: [])], "\(c)")
    var n = started([item("m1")])
    check("test_machine_no_results_posts_no_results", posts(page(&n, .noResults)).map(\.outcome) == [.noResults])
    var b = started([item("m1")])
    check("test_machine_bad_query_posts_no_results", posts(page(&b, .badQuery)).map(\.outcome) == [.noResults])
}
do {
    var m = started([item("m1")])
    let c = page(&m, .unknown("no rows"))
    check("test_machine_unknown_pauses_and_posts_nothing",
          m.phase == .paused(.unknown("no rows")) && c.contains(.capturePage) && c.contains(.notifyPause(.unknown("no rows")))
          && c.contains(.endActivity) && posts(c).isEmpty, "\(m.phase) \(c)")
    let later = page(&m, .unknown("again")) + m.classified(.unknown("again"), now: t0) + m.pageEvent(.finished, now: t0)
    check("test_machine_notifies_once_per_pause", notifies(c) + notifies(later) == 1, "\(later)")
}
do {
    var m = started([item("m1")])
    _ = page(&m, .results([lrow(412, 412)]))
    let c = page(&m, .challenge("title: just a moment"))
    let r = m.resume(now: t0 + 300)
    check("test_machine_pauses_on_challenge_then_resume_reruns_step",
          m.phase == .working && c.contains(.notifyPause(.check("title: just a moment")))
          && r == [.clearPause, .beginActivity, .load(detailURL(412), after: 0)], "\(c) \(r)")
    let again = page(&m, .challenge("marker: cf-turnstile"), at: t0 + 600)
    let early = m.resume(now: t0 + 700)
    let stoppedUntil: Date? = { if case .paused(.stopped(let until, _)) = m.phase { return until }; return nil }()
    let late = m.resume(now: t0 + 4300)
    check("test_machine_second_check_in_hour_stops",
          stoppedUntil == t0 + 600 + 3600 && notifies(again) == 1 && early == [] && loads(late) == [detailURL(412)],
          "\(String(describing: stoppedUntil)) \(early) \(late)")
}
do {
    var m = started([item("m1")])
    _ = page(&m, .rateLimited(retryAfter: nil))
    check("test_machine_429_stops", { if case .paused(.stopped(let until, _)) = m.phase { return until == t0 + 3600 }; return false }(),
          "\(m.phase)")
}
do {
    var m = started([item("m1")])
    _ = m.loadBegan()
    _ = m.pageEvent(.finished, now: t0)
    let r = m.rebuilt(now: t0)
    let stale = m.classified(.results([lrow(412, 412)]), now: t0)
    check("test_machine_rebuild_reruns_current_step", r == [.load(searchURL, after: 18)] && stale == [], "\(r) \(stale)")
}
do {
    var m = started([item("m1")])
    let c = page(&m, .noResults)
    let dup = m.pageEvent(.finished, now: t0) + m.classified(.noResults, now: t0)
    check("test_machine_posts_once_per_item", posts(c).count == 1 && posts(dup).isEmpty, "\(dup)")
}
do {
    var m = started([item("m1"), item("m2", "Night Desk S01", .season)])
    let first = page(&m, .serverError(503))
    let second = page(&m, .serverError(503))
    // An outage must not burn the NAS's leases item by item: the queue pauses on the step instead.
    check("test_machine_server_error_retries_once_then_pauses",
          first == [.load(searchURL, after: 18)] && posts(second).isEmpty && loads(second).isEmpty
          && notifies(second) == 1 && { if case .paused(.notAnswering) = m.phase { return true }; return false }(),
          "\(first) \(second) \(m.phase)")
    let again = m.resume(now: t0 + 60)
    check("test_machine_resume_after_outage_reruns_step", loads(again) == [searchURL], "\(again)")
    var f = started([item("m1")])
    _ = f.loadBegan()
    let failed = f.pageEvent(.failed("timed out"), now: t0)
    check("test_machine_failed_load_retries", failed == [.load(searchURL, after: 18)], "\(failed)")
}
do {
    var m = started([item("m1")])
    let c = page(&m, .noResults)
    let empty = m.fetched(LiveNext(items: [], remaining: 0), now: t0)
    check("test_machine_empty_reply_idles", c.last == .fetch(limit: limit) && empty == [.endActivity, .fetchAfter(1800)]
          && m.phase == .idle, "\(empty)")
    var fresh = LiveQueueMachine(mirror: mirror)
    _ = fresh.start(now: t0)
    check("test_machine_fetch_failure_waits", fresh.fetchFailed(now: t0) == [.fetchAfter(300)] && fresh.phase == .idle)
}
do {
    var m = started([item("m1")], batchPages: 1)
    let c = page(&m, .noResults)
    check("test_machine_rests_after_a_batch", c.last == .fetchAfter(300), "\(c)")
}
do {
    var m = started([item("m1")])
    _ = page(&m, .noResults)
    let again = m.fetched(LiveNext(items: [item("m1"), item("m3", "Rock Kin 2030")], remaining: 8), now: t0)
    check("test_machine_skips_items_done_this_session",
          loads(again) == [LeetxURL.search(mirror: mirror, query: "Rock Kin 2030", target: .movie)], "\(again)")
}
do {
    var m = started([item("m1")])
    let p = m.pauseByOwner()
    let r = m.resume(now: t0)
    check("test_machine_owner_pause_and_resume",
          p == [.endActivity] && r == [.clearPause, .beginActivity, .load(searchURL, after: 0)], "\(p) \(r)")
}
do {
    var m = started([item("m1")])
    let c = m.close()
    let after = m.pageEvent(.finished, now: t0) + m.classified(.noResults, now: t0) + m.resume(now: t0) + m.start(now: t0)
        + m.fetched(LiveNext(items: [item("m9")], remaining: 1), now: t0)
    check("test_machine_close_ignores_later_events", c == [.endActivity, .clearPause] && after == [] && m.phase == .closed,
          "\(c) \(after)")
}
do {
    var m = LiveQueueMachine(mirror: mirror)
    _ = m.start(now: t0)
    let c = m.fetched(LiveNext(items: [item("s1", "Night Desk S01", .season, page: "https://x1337x.ws/torrent/5550002/Night-Desk-S01/")],
                               remaining: 1), now: t0)
    check("test_machine_page_item_skips_search",
          loads(c) == [u("https://1337x.to/torrent/5550002/Night-Desk-S01/")], "\(c)")
}
// Review fixes (2026-12-21).
do {
    // A page load the queue didn't start (the owner clicking, a late load, a script) is not the step's page.
    var m = started([item("m1"), item("m2", "Rock Kin 2030")])
    _ = page(&m, .noResults)
    let stray = m.pageEvent(.finished, now: t0) + m.classified(.noResults, now: t0)
    _ = m.loadBegan()
    let real = m.pageEvent(.finished, now: t0)
    check("test_machine_ignores_page_events_before_its_load",
          stray == [] && real == [.snapshot(after: 1.5)] && m.expectedPage == .search, "\(stray) \(real)")
}
do {
    var m = started([item("m1")])
    _ = m.loadBegan()
    _ = m.pageEvent(.finished, now: t0)
    let moved = m.classified(.results([lrow(412, 412)]), url: u("https://1337x.to/home/"), now: t0)
    check("test_machine_page_moved_reads_unknown",
          loads(moved).isEmpty && { if case .paused(.unknown) = m.phase { return true }; return false }(), "\(moved) \(m.phase)")
    var n = started([item("m1")])
    _ = n.loadBegan()
    _ = n.pageEvent(.finished, now: t0)
    let mirrored = n.classified(.results([lrow(412, 412)]),
                                url: u("https://x1337x.ws/category-search/Harbor%20of%20Glass%202031/Movies/1/"), now: t0)
    check("test_machine_same_page_on_another_mirror_counts", loads(mirrored) == [detailURL(412)], "\(mirrored)")
}
check("test_same_page_detail_by_id",
      LeetxURL.samePage(u("https://1337x.to/torrent/412/Other-Slug/"), u("https://1337x.to/torrent/412/Harbor-of-Glass-412/"))
      && !LeetxURL.samePage(u("https://1337x.to/torrent/413/Harbor-of-Glass-412/"), detailURL(412)))
check("test_same_page_search_ignores_encoding",
      LeetxURL.samePage(u("https://1337x.to/category-search/Harbor%20of%20Glass%202031/Movies/1"), searchURL)
      && !LeetxURL.samePage(u("https://1337x.to/home/"), searchURL))
// A check page that passed by itself inside the settle: the page reloaded, or the first answer was a check.
check("test_classifier_page_that_navigated_itself_is_unknown",
      isUnknown(PageClassifier.classify(snap(rows: [lrow(1, 5)]), response: ok, expected: .search, commits: 2)))
check("test_challenge_response_sticks",
      MainResponse.keeping(MainResponse(status: 403, cfMitigated: "challenge", server: "cloudflare", retryAfter: nil), ok).cfMitigated == "challenge"
      && MainResponse.keeping(MainResponse(status: 301, cfMitigated: nil, server: nil, retryAfter: nil), ok).status == 200
      && MainResponse.keeping(nil, ok).status == 200)
// Cloudflare's own rate-limit and origin-down pages carry the same error box as its block page.
check("test_cloudflare_429_page_is_rate_limited",
      PageClassifier.classify(snap(errorDetails: true), response: MainResponse(status: 429, cfMitigated: nil, server: "cloudflare", retryAfter: "7200"),
                              expected: .search) == .rateLimited(retryAfter: 7200))
check("test_cloudflare_5xx_page_is_server_error",
      PageClassifier.classify(snap(errorDetails: true), response: MainResponse(status: 522, cfMitigated: nil, server: "cloudflare", retryAfter: nil),
                              expected: .search) == .serverError(522))
do {
    // A page that is always unknown must not trap the queue on one item: the second pause on a step skips it.
    var m = started([item("m1"), item("m2", "Rock Kin 2030")])
    _ = page(&m, .unknown("no rows"))
    let r1 = m.resume(now: t0 + 60)
    _ = page(&m, .unknown("no rows"), at: t0 + 120)
    let r2 = m.resume(now: t0 + 180)
    check("test_machine_second_strike_skips_on_resume",
          loads(r1) == [searchURL] && posts(r2).isEmpty
          && loads(r2) == [LeetxURL.search(mirror: mirror, query: "Rock Kin 2030", target: .movie)], "\(r1) \(r2)")
}
do {
    // A skipped item comes back under a new lease id (W4: key plus lease number); it stays skipped.
    var m = started([item("L7.1")])
    _ = page(&m, .unknown("no rows"))
    _ = m.resume(now: t0 + 60)
    _ = page(&m, .unknown("no rows"), at: t0 + 120)
    _ = m.resume(now: t0 + 180)
    _ = m.start(now: t0 + 200)
    let again = m.fetched(LiveNext(items: [item("L7.2"), item("L9.1", "Rock Kin 2030")], remaining: 0), now: t0 + 200)
    check("test_machine_skipped_item_stays_skipped_under_a_new_lease",
          loads(again) == [LeetxURL.search(mirror: mirror, query: "Rock Kin 2030", target: .movie)], "\(again)")
}
do {
    var m = LiveQueueMachine(mirror: mirror)
    _ = m.start(now: t0)
    let c = m.fetched(LiveNext(items: [item("b1", "Bloody"), item("m2", "Rock Kin 2030")], remaining: 0), now: t0)
    check("test_machine_empty_query_posts_no_results",
          posts(c).map(\.id) == ["b1"] && posts(c).first?.outcome == .noResults
          && loads(c) == [LeetxURL.search(mirror: mirror, query: "Rock Kin 2030", target: .movie)], "\(c)")
}
do {
    // The 5-minute rest comes every batchPages pages, in the middle of a batch too.
    var m = started([item("a"), item("b"), item("c")], batchPages: 2)
    _ = page(&m, .noResults)
    let toC = page(&m, .noResults)
    let afters = toC.compactMap { if case .load(_, let after) = $0 { return after }; return nil }
    check("test_machine_rests_mid_batch", afters == [300], "\(toC)")
}
do {
    var m = started([item("m1")])
    let c = m.pauseForRoute()
    let r = m.resume(now: t0)
    check("test_machine_route_lost_pauses_quietly",
          notifies(c) == 0 && c.contains(.endActivity) && !PauseReason.noRoute.needsOwner && PauseReason.check("x").needsOwner
          && !PauseReason.byOwner.needsOwner && loads(r) == [searchURL], "\(c) \(r)")
}
check("test_notice_copy", PauseReason.check("x").notice?.title == "Search queue paused" && PauseReason.byOwner.notice == nil
      && PauseReason.stopped(until: t0, why: "the site answered 429").notice?.title == "Search queue stopped")

// W4 (Torrents, 12-21): `remaining` is the free items left after this batch, so the batch counts too.
do {
    var m = LiveQueueMachine(mirror: mirror)
    _ = m.start(now: t0)
    _ = m.fetched(LiveNext(items: [item("a"), item("b")], remaining: 10), now: t0)
    check("test_total_counts_the_batch", m.total == 12, "\(String(describing: m.total))")
}
do {
    var m = started([item("m1")])
    let first = m.expectedPage
    _ = page(&m, .results([lrow(412, 412)]))
    check("test_expected_page_follows_step", first == .search && m.expectedPage == .detail,
          "\(String(describing: first)) \(String(describing: m.expectedPage))")
}

print(failures == 0 ? "\nALL PASS" : "\n\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
