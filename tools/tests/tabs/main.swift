import Foundation

// The browser's rules: what the address bar does with what you type, how the tab list
// behaves, when a link gets a new tab, and when the star shows a site as on the bar.

var failures = 0
func check(_ n: String, _ c: Bool, _ got: String = "") {
    if c { print("  PASS  \(n)") } else { failures += 1; print("  FAIL  \(n)   \(got)") }
}
func u(_ s: String) -> URL { URL(string: s)! }

print("Address bar")
let home = u("https://1337x.to/home")
func dest(_ s: String) -> String { AddressInput.destination(s, home: home)?.absoluteString ?? "nil" }
check("a bare host and path gets https", dest("1337x.to/search/x/1/") == "https://1337x.to/search/x/1/", dest("1337x.to/search/x/1/"))
check("a full address is kept", dest("https://nyaa.si") == "https://nyaa.si", dest("https://nyaa.si"))
check("words search the home site",
      dest("doomsday 2026") == "https://1337x.to/search/doomsday%202026/1/", dest("doomsday 2026"))
check("a single word with no dot searches", dest("dune") == "https://1337x.to/search/dune/1/", dest("dune"))
check("localhost gets http", dest("localhost:8080") == "http://localhost:8080", dest("localhost:8080"))
check("blank input goes nowhere", dest("   ") == "nil", dest("   "))
check("surrounding spaces are ignored", dest("  nyaa.si  ") == "https://nyaa.si", dest("  nyaa.si  "))
check("a slash in the search terms stays in one path part",
      dest("ac/dc live") == "https://1337x.to/search/ac%2Fdc%20live/1/", dest("ac/dc live"))

print("\nTab list")
do {
    var list = TabList(home: home)
    check("starts with one tab, selected", list.tabs.count == 1 && list.selected == 0)
    check("on the home page", list.current.url == home)
    let b = list.open(u("https://b.example/"), after: 0, select: false)
    check("opening behind keeps the selection", list.selected == 0 && list.tabs[1].id == b.id)
    let c = list.open(u("https://c.example/"), after: 1, select: true)
    check("opening in front selects it", list.current.id == c.id && list.selected == 2)

    list.select(b.id)
    list.close(b.id, home: home)
    check("closing the selected tab selects its right neighbour",
          list.current.id == c.id && list.tabs.count == 2, "\(list.selected)")
    list.close(c.id, home: home)
    check("closing the rightmost selected tab selects the left one",
          list.selected == 0 && list.tabs.count == 1)

    let r = list.reopen()
    check("reopen brings back the last closed, selected", r?.id == c.id && list.current.id == c.id)
    check("at its old place", list.tabs.firstIndex { $0.id == c.id } == 1)

    var one = TabList(home: home)
    one.update(one.current.id, url: u("https://x.example/"), title: "X")
    one.close(one.current.id, home: home)
    check("closing the only tab leaves a fresh home tab",
          one.tabs.count == 1 && one.current.url == home && one.current.title.isEmpty)

    var wrap = TabList(home: home)
    _ = wrap.open(nil, after: 0, select: true)
    _ = wrap.open(nil, after: 1, select: true)
    wrap.step(1)
    check("next from the last wraps to the first", wrap.selected == 0)
    wrap.step(-1)
    check("previous from the first wraps to the last", wrap.selected == 2)

    var many = TabList(home: home)
    for i in 0..<25 {
        let t = many.open(u("https://s\(i).example/"), after: 0, select: false)
        many.close(t.id, home: home)
    }
    check("at most 20 closed tabs are remembered", many.closed.count == 20, "\(many.closed.count)")

    var saved = TabList(home: home)
    _ = saved.open(u("https://b.example/"), after: 0, select: true)
    saved.update(saved.current.id, url: u("https://b.example/page"), title: "B page")
    let data = try! JSONEncoder().encode(saved)
    let back = try! JSONDecoder().decode(TabList.self, from: data)
    check("survives a save and restore", back == saved)

    var gone = TabList(home: home)
    gone.select(UUID())
    check("selecting an unknown tab changes nothing", gone.selected == 0)
}

print("\nWhen a link gets a new tab")
check("Cmd-click opens behind", TabOpening.forLink(commandKey: true, middleButton: false) == .background)
check("middle-click opens behind", TabOpening.forLink(commandKey: false, middleButton: true) == .background)
check("a plain click stays here", TabOpening.forLink(commandKey: false, middleButton: false) == .here)
do {
    let now = Date()
    let page = u("https://1337x.to/torrent/1/x/")
    check("exact click on the page opens a foreground tab",
          TabOpening.forPopup(destination: page, clicks: [(page, now - 0.3)], now: now) == .foreground)
    // The tab-under advert: a real click on a torrent link, and the page opens a copy of
    // itself (same site, another page) in a new window.
    check("exact click on another page opens nothing",
          TabOpening.forPopup(destination: u("https://1337x.to/search/x/1/"),
                              clicks: [(page, now - 0.3)], now: now) == .drop)
    check("a click 3 s old opens nothing",
          TabOpening.forPopup(destination: page, clicks: [(page, now - 3)], now: now) == .drop)
    check("no click opens nothing", TabOpening.forPopup(destination: page, clicks: [], now: now) == .drop)
    check("the fragment does not matter",
          TabOpening.forPopup(destination: u("https://1337x.to/torrent/1/x/#files"),
                              clicks: [(page, now - 0.3)], now: now) == .foreground)
}

print("\nReview fixes: popups and links")
do {
    let now = Date()
    let page = u("https://1337x.to/torrent/1/x/")
    let search = u("https://1337x.to/search/x/1/")
    // A real click on an in-page anchor (href="#", "#files") records the page itself;
    // the tab-under advert then opens that same page in a new window.
    check("a click on an in-page anchor does not let the page open a copy of itself",
          TabOpening.forPopup(destination: search, opener: search,
                              clicks: [(u("https://1337x.to/search/x/1/#"), now - 0.3)], now: now) == .drop)
    check("nor a copy under another fragment",
          TabOpening.forPopup(destination: search, opener: u("https://1337x.to/search/x/1/#files"),
                              clicks: [(search, now - 0.3)], now: now) == .drop)
    check("Cmd-click on a new-window link opens behind",
          TabOpening.forPopup(destination: page, opener: search, clicks: [(page, now - 0.3)], now: now,
                              commandKey: true) == .background)
    check("middle-click on a new-window link opens behind",
          TabOpening.forPopup(destination: page, opener: search, clicks: [(page, now - 0.3)], now: now,
                              middleButton: true) == .background)
    check("Cmd-click on a file stays here, so the download goes through",
          TabOpening.forLink(commandKey: true, middleButton: false, isFile: true) == .here)
    check("middle-click on a file stays here",
          TabOpening.forLink(commandKey: false, middleButton: true, isFile: true) == .here)
}

print("\nReview fixes: a tab a page opened")
do {
    let out = u("https://1337x.to/out?id=9")
    let ad = u("https://ads.example/landing")
    func judge(_ from: URL?, _ to: URL, _ chain: RedirectGuard.Chain) -> String {
        let verdict = RedirectGuard.explain(from: from, to: to, navigationType: .script, chain: chain,
                                            known: [], approved: [], denied: [])
        return "\(verdict.decision)"
    }
    let clicked = TabTrust.firstChain(for: out, openedByPage: true)
    check("its first page loads", judge(nil, out, clicked) == "allow", judge(nil, out, clicked))
    check("an off-site redirect from it is blocked, as for a plain click",
          judge(out, ad, clicked) == "block", judge(out, ad, clicked))
    check("a redirect within its own site is allowed",
          judge(out, u("https://1337x.to/torrent/9/x/"), clicked) == "allow")
    let app = TabTrust.firstChain(for: out, openedByPage: false)
    check("a tab you opened yourself still trusts its redirects (mirrors)", judge(out, ad, app) == "allow")
}

print("\nReview fixes: tab order and saved tabs")
do {
    var order = TabList(home: home)
    let opener = order.current.id
    let a = order.open(u("https://a.example/"), from: opener, select: false)
    let b = order.open(u("https://b.example/"), from: opener, select: false)
    let c = order.open(u("https://c.example/"), from: opener, select: false)
    check("tabs opened behind from one page keep the order you opened them in",
          order.tabs.map(\.id) == [opener, a.id, b.id, c.id],
          order.tabs.map { $0.url?.host ?? "home" }.joined(separator: ","))
    order.select(c.id)
    order.select(opener)
    let d = order.open(u("https://d.example/"), from: opener, select: false)
    check("after switching tabs, the next one opens beside its page again", order.tabs[1].id == d.id)

    let id = UUID().uuidString
    func decode(_ json: String) -> TabList? { try? JSONDecoder().decode(TabList.self, from: Data(json.utf8)) }
    let wild = decode(#"{"tabs":[{"id":"\#(id)","title":""}],"selected":5,"closed":[],"closedAt":[]}"#)
    check("a damaged saved selection is pulled back into range",
          wild.map { $0.selected >= 0 && $0.selected < $0.tabs.count } == true, "\(String(describing: wild?.selected))")
    var neg = decode(#"{"tabs":[{"id":"\#(id)","title":""}],"selected":0,"closed":[{"id":"\#(UUID().uuidString)","title":""}],"closedAt":[-3]}"#)
    check("a damaged closed-tab place does not crash reopen", neg?.reopen() != nil && neg?.selected == 0)
    check("a saved list with no tabs is refused", decode(#"{"tabs":[],"selected":0,"closed":[],"closedAt":[]}"#) == nil)
}

print("\nReview fixes: address bar")
check("a pasted magnet link is kept as it is",
      dest("magnet:?xt=urn:btih:abc&dn=x") == "magnet:?xt=urn:btih:abc&dn=x", dest("magnet:?xt=urn:btih:abc&dn=x"))
check("about:blank is an address, not a search", dest("about:blank") == "about:blank", dest("about:blank"))
check("javascript: is not run from the address bar",
      !dest("javascript:alert(1)").hasPrefix("javascript:"), dest("javascript:alert(1)"))
check("localhost with a port still gets http", dest("localhost:8080/x") == "http://localhost:8080/x")

print("\nReview fixes: site icons")
check("a PNG is a picture", IconBytes.isBitmap(Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0])))
check("an ICO is a picture", IconBytes.isBitmap(Data([0, 0, 1, 0, 1, 0, 16, 16])))
check("a JPEG is a picture", IconBytes.isBitmap(Data([0xFF, 0xD8, 0xFF, 0xE0, 0])))
check("a GIF is a picture", IconBytes.isBitmap(Data("GIF89a".utf8)))
check("a WebP is a picture", IconBytes.isBitmap(Data("RIFF\u{0}\u{0}\u{0}\u{0}WEBPVP8 ".utf8)))
check("a PDF is not", !IconBytes.isBitmap(Data("%PDF-1.7".utf8)))
check("an SVG is not", !IconBytes.isBitmap(Data("<svg xmlns=".utf8)))
check("nothing is not", !IconBytes.isBitmap(Data()))

print("\nReview fixes: one rebuild per route check")
do {
    var gate = RebuildGate()
    check("the first rebuild runs", gate.shouldApply(key: "3|lists"))
    check("the same route check asking again is skipped", !gate.shouldApply(key: "3|lists"))
    check("a new route check runs", gate.shouldApply(key: "4|lists"))
    check("new filters run", gate.shouldApply(key: "4|lists+1"))
}

print("\nStar: is the site on the bar")
let bar = [u("https://1337x.to/"), u("https://nyaa.si/")]
func mirrors(_ url: URL) -> [String] { url.host == "1337x.to" ? ["1337x.to", "x1337x.cc"] : [] }
check("same host", BarMembership.siteOnBar(u("https://nyaa.si/view/1"), bar: bar, alsoKnownAs: mirrors) == bar[1])
check("www. prefix", BarMembership.siteOnBar(u("https://www.nyaa.si/"), bar: bar, alsoKnownAs: mirrors) == bar[1])
check("siteOnBar matches a mirror",
      BarMembership.siteOnBar(u("https://x1337x.cc/torrent/9"), bar: bar, alsoKnownAs: mirrors) == bar[0])
check("an unrelated site is not on the bar",
      BarMembership.siteOnBar(u("https://elsewhere.example/"), bar: bar, alsoKnownAs: mirrors) == nil)

print("\nThe search queue's tab")
do {
    let id = UUID()
    let old = #"{"tabs":[{"id":"\#(id.uuidString)","url":"https://1337x.to/home","title":"Home"}],"selected":0,"closed":[],"closedAt":[]}"#
    let list = try? JSONDecoder().decode(TabList.self, from: old.data(using: .utf8)!)
    check("test_old_saved_list_decodes_without_role", list?.tabs.count == 1 && list?.tabs.allSatisfy { $0.role == nil } == true)

    var tabs = TabList(home: home)
    tabs.open(u("https://b.example/"), after: 0, select: false)
    let queue = tabs.openBehind(nil, role: .liveQueue)
    check("test_open_behind_keeps_selection",
          tabs.selected == 0 && tabs.tabs.last?.id == queue.id && queue.role == .liveQueue && queue.url == nil)

    tabs.select(queue.id)
    let saved = tabs.withoutRoleTabs(home: home)
    check("test_role_tab_not_saved", saved.tabs.count == 2 && saved.tabs.allSatisfy { $0.role == nil }
          && saved.tabs.indices.contains(saved.selected), "\(saved.tabs.count) \(saved.selected)")

    var onlyQueue = TabList(home: home)
    let q2 = onlyQueue.openBehind(nil, role: .liveQueue)
    onlyQueue.close(onlyQueue.tabs[0].id, home: home)
    let lone = onlyQueue.withoutRoleTabs(home: home)
    check("test_only_role_tab_saves_a_home_tab", onlyQueue.tabs.map(\.id) == [q2.id]
          && lone.tabs.count == 1 && lone.tabs[0].url == home && lone.tabs[0].role == nil)

    var closing = TabList(home: home)
    let q3 = closing.openBehind(nil, role: .liveQueue)
    closing.close(q3.id, home: home)
    check("test_role_tab_not_reopenable", closing.reopen() == nil && closing.tabs.count == 1)
}

print(failures == 0 ? "\nALL PASS" : "\n\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
