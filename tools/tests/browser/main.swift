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

print("\nStar: is the site on the bar")
let bar = [u("https://1337x.to/"), u("https://nyaa.si/")]
func mirrors(_ url: URL) -> [String] { url.host == "1337x.to" ? ["1337x.to", "x1337x.cc"] : [] }
check("same host", BarMembership.siteOnBar(u("https://nyaa.si/view/1"), bar: bar, alsoKnownAs: mirrors) == bar[1])
check("www. prefix", BarMembership.siteOnBar(u("https://www.nyaa.si/"), bar: bar, alsoKnownAs: mirrors) == bar[1])
check("siteOnBar matches a mirror",
      BarMembership.siteOnBar(u("https://x1337x.cc/torrent/9"), bar: bar, alsoKnownAs: mirrors) == bar[0])
check("an unrelated site is not on the bar",
      BarMembership.siteOnBar(u("https://elsewhere.example/"), bar: bar, alsoKnownAs: mirrors) == nil)

print(failures == 0 ? "\nALL PASS" : "\n\(failures) FAILURE(S)")
exit(failures == 0 ? 0 : 1)
