import AppKit
import SwiftUI

// The pages that used to stand plain: the words that are in those places now, and the few fields still plain where they should be.

/// A page as it is drawn and as VoiceOver reads it, in a window that is never ordered in.
@MainActor final class SeenPage {
    struct Spoken { let words: String, button: Bool, top: CGFloat, press: () -> Bool }

    let spoken: [Spoken]
    /// The plain fields, from the top.
    let fields: [CGRect]
    private let window: NSWindow

    /// `typing`: what is typed into its first field. `key`: a key that is pressed then.
    init(_ view: some View, width: CGFloat = 880, height: CGFloat = 820, typing: String? = nil, escape: Bool = false) async {
        _ = NSApplication.shared
        // As a screen reader does: SwiftUI builds what it reads only then.
        NSApp.perform(NSSelectorFromString("accessibilitySetValue:forAttribute:"), with: true as NSNumber, with: "AXEnhancedUserInterface" as NSString)
        let size = NSRect(x: 0, y: 0, width: width, height: height)
        window = NSWindow(contentRect: size, styleMask: .borderless, backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: .aqua)
        let host = NSHostingView(rootView: view.frame(width: width, height: height).background(Theme.surface).environment(\.colorScheme, .light))
        host.frame = size
        window.contentView = host
        func settle() async { for _ in 0..<12 { host.layoutSubtreeIfNeeded(); try? await Task.sleep(for: .milliseconds(30)) } }
        func field(_ v: NSView) -> NSTextField? { (v as? NSTextField).flatMap { $0.isEditable ? $0 : nil } ?? v.subviews.lazy.compactMap(field).first }
        await settle()
        if let typing, let field = field(host), window.makeFirstResponder(field) {
            (window.firstResponder as? NSTextView)?.insertText(typing, replacementRange: NSRange(location: NSNotFound, length: 0))
            await settle()
        }
        if escape {
            window.sendEvent(NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                                              context: nil, characters: "\u{1b}", charactersIgnoringModifiers: "\u{1b}", isARepeat: false, keyCode: 53)!)
            await settle()
        }
        let picture = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(width), pixelsHigh: Int(height), bitsPerSample: 8, samplesPerPixel: 4,
                                       hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        picture.size = size.size
        host.cacheDisplay(in: size, to: picture)
        fields = Self.fields(picture)
        let top = window.frame.maxY
        spoken = Self.nodes(host).map { node in
            @MainActor func text(_ key: String) -> String { (Self.ask(node, key) as? String) ?? "" }
            let role = text("accessibilityRole")
            return Spoken(words: [text("accessibilityLabel"), text("accessibilityValue"), text("accessibilityPlaceholderValue")].filter { !$0.isEmpty }.joined(separator: ": "), button: role == "AXButton",
                          top: top - ((node as AnyObject).accessibilityFrame?().maxY ?? 0),
                          press: { (node as AnyObject).accessibilityPerformPress?() ?? false })
        }.sorted { $0.top < $1.top }
    }

    var words: [String] { spoken.map(\.words) }
    func top(_ words: String) -> CGFloat { spoken.first { $0.words == words }?.top ?? -1 }
    /// Fields of this size, give or take a point.
    func fields(_ width: CGFloat, _ height: CGFloat) -> [CGRect] { fields.filter { abs($0.width - width) <= 1 && abs($0.height - height) <= 1 } }

    private static func ask(_ node: NSObject, _ key: String) -> Any? {
        node.responds(to: NSSelectorFromString(key)) ? node.perform(NSSelectorFromString(key))?.takeUnretainedValue() : nil
    }

    /// Everything VoiceOver stops at: what holds nothing else.
    private static func nodes(_ node: NSObject) -> [NSObject] {
        let inside = (ask(node, "accessibilityChildren") as? [NSObject] ?? []).filter { !($0 is NSScroller) }
        let itself = ask(node, "accessibilityRole") as? String
        return inside.isEmpty || itself == "AXButton" ? (node is NSView ? [] : [node]) : inside.flatMap(nodes)
    }

    private static func fields(_ picture: NSBitmapImageRep) -> [CGRect] {
        let wide = picture.pixelsWide, high = picture.pixelsHigh, row = picture.bytesPerRow, data = picture.bitmapData!
        func plain(_ x: Int, _ y: Int) -> Bool { (0..<3).allSatisfy { abs(Int(data[y * row + x * 4 + $0]) - 232) <= 1 } }       // Ink.field, light
        var seen = [Bool](repeating: false, count: wide * high), found: [CGRect] = []
        for y in 0..<high {
            for x in 0..<wide where !seen[y * wide + x] && plain(x, y) {
                var right = x, bottom = y
                while right < wide, !seen[y * wide + right], plain(right, y) { right += 1 }
                while bottom < high, (x..<right).allSatisfy({ plain($0, bottom) }) { bottom += 1 }
                for j in y..<bottom { for i in x..<right { seen[j * wide + i] = true } }
                if right - x >= 20, bottom - y >= 20 { found.append(CGRect(x: x, y: y, width: right - x, height: bottom - y)) }
            }
        }
        return found
    }
}

@MainActor func blockTests() async {
    print("blocks")
    func start(_ titles: [NasTitle], _ change: (Fake) -> Void = { _ in }) async -> (Fake, NasModel) {
        let fake = Fake()
        fake.titles = titles
        for t in titles { fake.pages[t.id] = NasPage(title: t, format: nil, seasons: [], move: NasWay(to: "", why: "")) }
        change(fake)
        let model = NasModel { fake }
        await model.refresh(Set(NasPart.allCases))
        return (fake, model)
    }
    func silent(_ name: String, _ page: SeenPage) { check("VoiceOver finds nothing without words \(name)", !page.words.isEmpty && !page.words.contains(""), "\(page.words)") }

    // A title's page.
    let film = Made.title("Example Movie", stays: false), show = Made.title("Example Show", film: false), split = Made.title("In Two Places", size: nil, folders: ["/queue/Disk3/Movies/In Two Places (2020)", "/queue/Disk2/Movies/In Two Places (2020)"])
    var (fake, model) = await start([film, show, split])
    func page(_ t: NasTitle, following: Bool = false) async -> SeenPage {
        let automatic = AutomaticModel()
        if following {
            automatic.overview = try! JSONDecoder().decode(AutoOverview.self, from: Data(#"""
            {"version":"1","following":[{"id":7,"title":"\#(t.title)","path":"/tv/\#(NasWords.volume(t.id))"}],"upcoming":[],"seedbox":{"torrents":[]},"blocked":[],"transfers":[],
             "health":{"seedboxLogin":true,"seedboxBlocked":false,"sonarr":true}}
            """#.utf8))
        }
        return await SeenPage(OpenTitle(model: model, automatic: automatic, open: NasOpen(id: t.id, back: "Library")))
    }
    for (name, t, following) in [("a film's page", film, false), ("the page of a show nobody follows", show, false), ("a followed show's page", show, true), ("the page of a title in two folders", split, false)] {
        let seen = await page(t, following: following)
        check("\(name) has a word beside its name saying nothing can come back yet", seen.words.contains(NasWords.arrivalRingUnknown(answered: true)), "\(seen.words)")
        let links = seen.spoken.filter { $0.words == NasWords.arrivalLinksNone(answered: true) }
        check(following ? "and one between Space and Files and one after Episodes" : "and one between Space and Files, and no other",
              links.count == (following ? 2 : 1) && links.filter { seen.top("Space") < $0.top && $0.top < seen.top("Files") }.count == 1
              && (!following || links.contains { $0.top > seen.top("Episodes") && seen.top("Episodes") > 0 }),
              "\(links.map(\.top)), \(seen.top("Space")), \(seen.top("Files")), \(seen.top("Episodes"))")
        silent("on \(name)", seen)
    }
    fake.pages = [:]
    let unread = await page(film)
    check("the one beside the name doesn't wait for the page", unread.words.filter { $0 == NasWords.arrivalRingUnknown(answered: false) }.count == 1, "\(unread.words)")

    // What left.
    let day = 86_400.0, now = Date().timeIntervalSince1970
    let old = NasGone(title: "Old Example", year: 1998, kind: "movie", at: now - 5 * day, by: "you", why: ""),
        season = NasGone(title: "Sample Season", year: nil, kind: "show", at: now - 12 * day, by: "week", why: "You finished it in March")
    (fake, model) = await start([film]) { $0.goneNow = [old, season] }
    model.libraryTab = .offloaded
    for width in [880.0, 740] {
        let list = await SeenPage(LibraryView(model: model), width: width)
        check("each title that left keeps its picture's place, \(Int(width)) points wide, and nothing else stands plain there", list.fields(30, 45).count == 2 && list.fields.filter { $0.width > 100 }.isEmpty, "\(list.fields)")
        silent("among what left", list)
    }
    var list = await SeenPage(LibraryView(model: model))
    check("without a size there is nothing in its place", !list.words.contains { $0.contains("GB") }, "\(list.words)")
    let known = NasGone(title: "Placeholder", year: 2001, kind: "movie", at: now - 8 * day, by: "you", why: "", bytes: 43_000_000_000),
        series = NasGone(title: "Example Show", year: 2016, kind: "show", at: now - 9 * day, by: "week", why: "You finished it in March", bytes: 186_000_000_000)
    fake.goneNow = [old, known, series]
    await model.refresh([.departed])
    list = await SeenPage(LibraryView(model: model))
    let gb = list.spoken.filter { $0.words.contains("43 GB") }
    check("a known size is in its row, and nothing else stands plain where the fields were", gb.count == 1 && list.fields.filter { $0.width > 100 }.isEmpty, "\(list.words), \(list.fields)")
    let found = await SeenPage(LibraryView(model: model), typing: "place")
    check("and with a search the sum of what it found", found.words.filter { $0 == "43 GB" }.count == 1 && !found.words.contains { $0.contains("Old Example") }, "\(found.words)")
    check("the heading has the sum where every size is known", list.words.filter { $0 == "186 GB" }.count == 1 && list.words.filter { $0.contains("186 GB") }.count == 2 && list.words.filter { $0.contains("43 GB") }.count == 1, "\(list.words)")
    fake.goneNow = [old, season]
    await model.refresh([.departed])
    list = await SeenPage(LibraryView(model: model))
    let row = list.spoken.first { $0.button && $0.words.contains("Old Example") }
    check("its row says when and why it left", list.words.contains { $0.contains("Sample Season") && $0.contains(NasWords.left(season)) && $0.contains("You finished it in March") }, "\(list.words)")
    check("its row opens its page", row?.press() == true && model.open == NasOpen(id: NasWords.id(old), back: "Library", gone: old), "\(list.words), \(String(describing: model.open))")

    func gonePage(_ g: NasGone, height: CGFloat = 820, escape: Bool = false) async -> SeenPage {
        let open = NasOpen(id: NasWords.id(g), back: "Library", gone: g)
        model.open = open
        return await SeenPage(OpenTitle(model: model, automatic: AutomaticModel(), open: open), height: height, escape: escape)
    }
    var seen = await gonePage(season)
    check("the page says when it left and why, and what the Trash doesn't list", Set(seen.words) == ["Back to Library", "Sample Season", "TV show", NasWords.offloaded(season), "Left because", "You finished it in March", "In the Trash", NasWords.goneNotTrashed], "\(seen.words)")
    let rings = seen.spoken.filter { $0.words == NasWords.goneNotTrashed }
    check("it says beside the name what the Trash doesn't list, above the reason", rings.count == 2 && rings[0].top < seen.top("Left because"), "\(seen.spoken.map(\.top))")
    check("and nothing else stands plain on it", seen.top("In the Trash") > seen.top("Left because") && seen.fields.filter { $0.width > 400 }.isEmpty, "\(seen.fields)")
    seen = await gonePage(old)
    check("without a reason of the NAS's it names the owner", seen.words.contains("You moved it to the Trash") && seen.words.contains("1998 \u{00B7} Film"), "\(seen.words)")
    seen = await gonePage(old, height: 560)
    check("its picture's place is as wide in a low window", seen.fields.filter { $0.minX == 24 && $0.width < 832 }.map(\.width).max() == 148 && seen.words.contains(NasWords.goneNotTrashed), "\(seen.fields), \(seen.words)")
    seen = await gonePage(old, height: 460)
    check("in a low window it goes on below the edge", seen.words.contains("Left because") && seen.words.contains("You moved it to the Trash") && seen.words.contains("In the Trash"), "\(seen.words)")
    model.said = .good("Example Movie is on its way to the Trash.")
    seen = await gonePage(old)
    check("what became of something else is said there too", seen.words.contains("Example Movie is on its way to the Trash."), "\(seen.words)")
    model.said = nil
    _ = await gonePage(old, escape: true)
    check("Escape closes it", model.open == nil)
    // Its place in the Trash, which keeps the year its folder's name has and may list a title twice, its size a sum of both.
    fake.trashNow = NasTrash(days: 30, off: "", items: [
        NasTrashed(title: "Old Example (1998)", from: "/queue/Disk2/Movies/Old Example (1998)", folder: "/queue/Disk2/magnet-trash/Old Example (1998) #1", state: "in", at: old.at, until: now + 25 * day, why: "", bytes: 10_000_000_000),
        NasTrashed(title: "Twin Movie (2020)", from: "/queue/Disk3/Movies/Twin Movie (2020)", folder: "/queue/Disk3/magnet-trash/Twin Movie (2020) #1", state: "in", at: now - 8 * day, until: nil, why: "", bytes: 10_000_000_000),
        NasTrashed(title: "Twin Movie (2020)", from: "/queue/Disk2/Movies/Twin Movie (2020)", folder: "/queue/Disk2/magnet-trash/Twin Movie (2020) #1", state: "in", at: now - 8 * day, until: nil, why: "", bytes: 5_000_000_000)])
    await model.refresh([.trash])
    let twin = NasGone(title: "Twin Movie", year: 2020, kind: "movie", at: now - 8 * day, by: "you", why: "", bytes: 15_000_000_000),
        stranger = NasGone(title: "Different Title", year: nil, kind: "movie", at: now - 8 * day, by: "you", why: "")
    check("the Trash is found by name and moment, though its name keeps the year and its size is a sum of its folders'",
          model.trashed(old)?.state == "in" && model.trashed(twin)?.bytes == 10_000_000_000, "\(String(describing: model.trashed(old))), \(String(describing: model.trashed(twin)))")
    check("nor another title's that left at the same moment, with no size of its own to go by", model.trashed(stranger) == nil, "\(String(describing: model.trashed(stranger)))")
    seen = await gonePage(old)
    check("a title the Trash lists doesn't say it doesn't", !seen.words.contains(NasWords.goneNotTrashed), "\(seen.words)")
    fake.trashNow = NasTrash(days: 30, off: "", items: [])
    await model.refresh([.trash])
    /// Its page, while a new list comes.
    func then(_ list: [NasGone]) async -> SeenPage {
        fake.goneNow = [old, season]
        await model.refresh([.departed])
        let page = Task { await gonePage(old) }
        try? await Task.sleep(for: .milliseconds(100))
        fake.goneNow = list
        await model.refresh([.departed])
        return await page.value
    }
    seen = await then([NasGone(title: old.title, year: old.year, kind: old.kind, at: old.at, by: old.by, why: "You finished it in May", bytes: 43_000_000_000), season])
    check("it stays when the NAS says more about it, and says it too", model.open?.id == NasWords.id(old) && seen.words.contains("You finished it in May"), "\(seen.words)")
    _ = await then([season])
    check("once the list doesn't have it any more, its page closes", model.open == nil)
    _ = await then([NasGone(title: old.title, year: old.year, kind: old.kind, at: now, by: old.by, why: old.why), season])
    check("nor does one that left again keep it open", model.open == nil)

    // Settings > AI.
    (fake, model) = await start([film])
    let settings = await SeenPage(AISettingsView(model: model), width: 840, height: 900)
    check("What it does says its rows over the place where the field was", settings.top("What it does") >= 0 && settings.words.contains(AIWords.rows) && settings.top(AIWords.rows) > settings.top("What it does") && settings.fields.filter { $0.width > 700 }.isEmpty, "\(settings.fields), \(settings.words)")
    silent("in the settings", settings)

    // Arrivals & Departures.
    let departures = await SeenPage(DeparturesView(model: model), height: 1400)
    check("the Incoming column has words for films and for shows, and nothing stands plain below it", departures.words.filter { $0 == NasWords.incoming }.count == 2 && departures.words.contains("Get a Movie\u{2026}") && departures.words.contains("Get a Show\u{2026}") && departures.fields.filter { $0.minX == 24 && $0.height > 100 }.isEmpty, "\(departures.fields), \(departures.words)")
    silent("in Arrivals & Departures", departures)

    allTexts += [old, season].flatMap { [NasWords.offloaded($0), NasWords.because($0), NasWords.about($0)] }
}
