import AppKit
import SwiftUI

// Every page as a picture. Each page has its own file here, which calls `draw` for each of its states.

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
let only = CommandLine.arguments.count > 2 ? CommandLine.arguments[2] : ""

NSApplication.shared.setActivationPolicy(.prohibited)

/// SwiftUI follows the mouse only in a window that says it is on screen. With a mouse of its own this one says so, and still isn't.
private final class PictureWindow: NSWindow {
    var mouse: NSPoint?
    override var isVisible: Bool { mouse != nil || super.isVisible }
    override var mouseLocationOutsideOfEventStream: NSPoint { mouse ?? super.mouseLocationOutsideOfEventStream }
}

/// Writes `<name>-light.png` and `<name>-dark.png`. The window is never ordered in. `mouse`: where the mouse rests, from the top left.
@MainActor func draw<V: View>(_ name: String, width: CGFloat = 880, height: CGFloat = 680, mouse: CGPoint? = nil, @ViewBuilder _ view: () -> V) async {
    guard only.isEmpty || name.contains(only) else { return }
    for (look, appearance) in [("light", NSAppearance.Name.aqua), ("dark", .darkAqua)] {
        let size = NSRect(x: 0, y: 0, width: width, height: height)
        let window = PictureWindow(contentRect: size, styleMask: .borderless, backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.mouse = mouse.map { NSPoint(x: $0.x, y: height - $0.y) }
        window.appearance = NSAppearance(named: appearance)
        let host = NSHostingView(rootView: view().frame(width: width, height: height).background(Theme.surface)
            .environment(\.colorScheme, look == "dark" ? .dark : .light))
        host.frame = size
        window.contentView = host
        // Long enough for what a page loads, and for what it animates.
        for _ in 0..<12 { host.layoutSubtreeIfNeeded(); try? await Task.sleep(for: .milliseconds(50)) }
        if let mouse = window.mouse {
            host.mouseMoved(with: NSEvent.mouseEvent(with: .mouseMoved, location: mouse, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                                                     windowNumber: window.windowNumber, context: nil, eventNumber: 0, clickCount: 0, pressure: 0)!)
            for _ in 0..<12 { host.layoutSubtreeIfNeeded(); try? await Task.sleep(for: .milliseconds(50)) }
        }
        let picture = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(width * 2), pixelsHigh: Int(height * 2), bitsPerSample: 8, samplesPerPixel: 4,
                                       hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        picture.size = size.size
        host.cacheDisplay(in: size, to: picture)
        try! picture.representation(using: .png, properties: [:])!.write(to: folder.appendingPathComponent("\(name)-\(look).png"))
        print("\(name)-\(look).png")
    }
}

/// A made-up picture for a title: two colours of its own, and its name.
@MainActor func poster(_ name: String, _ hue: CGFloat) -> Data {
    let image = NSImage(size: NSSize(width: 320, height: 480), flipped: false) { r in
        NSGradient(starting: NSColor(hue: hue, saturation: 0.55, brightness: 0.62, alpha: 1), ending: NSColor(hue: hue + 0.08, saturation: 0.7, brightness: 0.2, alpha: 1))!
            .draw(in: r, angle: -60)
        (name as NSString).draw(in: r.insetBy(dx: 28, dy: 40), withAttributes: [.font: NSFont.boldSystemFont(ofSize: 40), .foregroundColor: NSColor.white])
        return true
    }
    return NSBitmapImageRep(data: image.tiffRepresentation!)!.representation(using: .jpeg, properties: [:])!
}

/// A stand-in with something of everything, and a store that has read it.
@MainActor func stocked(_ change: (Fake) -> Void = { _ in }) async -> (fake: Fake, model: NasModel) {
    let fake = Fake(), now = Date().timeIntervalSince1970, day = 86_400.0
    func iso(_ days: Double) -> String { Date(timeIntervalSince1970: now + days * day).formatted(.iso8601.year().month().day()) }
    let films = ["Example Movie", "Another Example", "The Long Example of a Much Longer Name", "Sample Night", "Placeholder", "A Test in Paris", "Second Sample"]
    let shows = ["Example Show", "The Sample Files", "Placeholder Street", "Test Kitchen Stories"]
    for (i, name) in (films + shows).enumerated() {
        let film = i < films.count, stays = i % 3 != 1
        let keep: NasKeep? = i == 4 ? NasKeep(why: "moved", until: iso(30)) : i == 10 ? NasKeep(why: "watching", until: iso(100)) : nil
        if name != "Placeholder" { fake.pictures["p\(i)"] = poster(name, CGFloat(i) / 11) }
        fake.titles.append(Made.title(name, year: 2009 + i, film: film, stays: stays && keep == nil, volume: "/queue/" + ["Disk3", "Disk2", "Media"][i % 3],
                                      size: Int64(8 + i * 7) * 1_000_000_000, made: name == "Sample Night", keep: keep, poster: name == "Placeholder" ? nil : "p\(i)",
                                      since: now - Double(i * 9 + 2) * day, last: i % 2 == 0 ? now - Double(i * 40 + 9) * day : nil))
    }
    let visiting = fake.titles.filter { !$0.stays && $0.keep == nil }, stays = fake.titles.filter { $0.stays && !$0.made }
    fake.weekNow = NasWeek(stage: "ask", leaving: visiting.enumerated().map { i, t in
        Made.line(i + 1, of: t, by: i == 1 ? "you" : "ai", why: i == 1 ? "You put it here" : "You finished it in March", said: i == 2 ? "Not yet: it is playing now" : "", due: now + 4 * day)
    }, asked: [Made.line(9, of: stays[1], state: "asked", side: "ask", why: "Nobody has played it for two years")])
    fake.volumes = [Made.disk("Media", size: 8_000_000_000_000, free: 3_100_000_000_000, episodes: 90_000_000_000, movies: 3_300_000_000_000, shows: 1_200_000_000_000, visiting: 300_000_000_000, other: 100_000_000_000),
                    Made.disk("Disk2", size: 16_000_000_000_000, free: 1_000_000_000_000, episodes: 48_000_000_000, movies: 9_000_000_000_000, shows: 4_600_000_000_000, visiting: 900_000_000_000, other: 500_000_000_000),
                    Made.disk("Disk3", size: 4_000_000_000_000, free: 900_000_000_000, episodes: 0, movies: 1_900_000_000_000, shows: 700_000_000_000, visiting: 400_000_000_000, other: 100_000_000_000)]
    let gone = Made.title("Old Example", year: 1998, volume: "/queue/Disk2")
    fake.trashNow = NasTrash(days: 30, off: "", items: [
        NasTrashed(title: "Old Example (1998)", from: gone.id, folder: "/queue/Disk2/.trash/1/Old Example (1998)", state: "in", at: now - 5 * day, until: now + 25 * day, why: "", bytes: 43_000_000_000),
        NasTrashed(title: "Stuck Sample (2004)", from: "/queue/Media/Movies/Stuck Sample (2004)", folder: "/queue/Media/.trash/2/Stuck Sample (2004)", state: "stopped", at: now - 2 * day, until: nil, why: "Its folder has files that weren\u{2019}t there before", bytes: 12_000_000_000)])
    fake.goneNow = [NasGone(title: "Old Example", year: 1998, kind: "movie", at: now - 5 * day, by: "you", why: ""),
                    NasGone(title: "Sample Season", year: 2015, kind: "show", at: now - 12 * day, by: "week", why: "You finished it in March", bytes: 86_000_000_000)]
    fake.deciderNow = NasDecider(rows: .init(on: true, running: false, next: nil), choose: .init(stage: "ask", limit: "auto", running: false, next: iso(4)),
                                 connection: .init(style: "openai", address: "http://ai.local:11434/v1", model: "example-model", home: true, key: false,
                                                   test: .init(running: false, passed: true, at: now - 3 * day, steps: nil)),
                                 tokens: .init(month: "2026-12", used: 412_000, limit: 0))
    change(fake)
    Posters.shared.service = { fake }
    let model = NasModel { fake }
    model.settles = .zero
    await model.refresh(Set(NasPart.allCases))
    return (fake, model)
}

await drawStrip()
await drawLibrary()
await drawTitle()
await drawDepartures()
await drawStorage()
await drawActivity()
await drawAISettings()
