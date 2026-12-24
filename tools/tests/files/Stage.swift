import AppKit
import SwiftUI

/// Files as it stands in the window, against the made-up relay. The window is never ordered in.
@MainActor final class Stage {
    let relay = FakeRelay()
    let stores: ShuttleStores
    let window: NSWindow
    let host: NSHostingView<AnyView>

    init(width: CGFloat = 880, height: CGFloat = 680, dark: Bool = true, left: String = "/seedbox/downloads/Movies",
         right: String = "/queue/Media/Movies", chrome: FilesChrome = FilesChrome(), keeping: Bool = false, _ change: (FakeRelay) -> Void = { _ in }) {
        if !keeping { Self.forget() }
        relay.stock()
        change(relay)
        UserDefaults.standard.register(defaults: ["shuttle.browse.path.source": left, "shuttle.browse.path.dest": right])
        let store = relay.store()
        precondition(store.baseURL.isEmpty, "this test must not touch the real relay address")
        stores = ShuttleStores(testing: store)
        let size = NSRect(x: 0, y: 0, width: width, height: height)
        window = NSWindow(contentRect: size, styleMask: .borderless, backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        host = NSHostingView(rootView: AnyView(ShuttleView(
            stores: stores, inTitlebar: false, gutter: false, paneAxis: .horizontal, onTogglePane: {}, onToggleShuttle: {}, onSettings: {},
            chrome: chrome).frame(width: width, height: height).environment(\.colorScheme, dark ? .dark : .light)))
        host.frame = size
        window.contentView = host
        // What the app does when it starts, without the sign-in.
        wait { [stores] in
            await store.refreshStatus()
            await store.loadTargets()
            await store.poll(force: true)
            await stores.seedbox.restoreOrFallback()
            await stores.dest.restoreOrFallback()
        }
        settle()
    }

    /// Long enough for what is animated, and for what the dividers do a turn later.
    func settle(_ seconds: Double = 0.5) {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end { host.layoutSubtreeIfNeeded(); RunLoop.main.run(until: Date().addingTimeInterval(0.03)) }
    }

    func views<V: NSView>(_ kind: V.Type) -> [V] {
        func all(_ v: NSView) -> [V] { (v as? V).map { [$0] } ?? v.subviews.flatMap(all) }
        return all(host)
    }

    /// Where a view is, from the window's top left.
    func place(_ v: NSView) -> NSRect {
        let r = v.convert(v.bounds, to: nil)
        return NSRect(x: r.minX, y: window.frame.height - r.maxY, width: r.width, height: r.height)
    }

    /// The parts of one split, in order.
    func parts(_ key: String) -> [NSRect] { stores.splits.split(key)?.splitViewItems.map { place($0.viewController.view) } ?? [] }

    func picture() -> NSBitmapImageRep {
        let size = host.bounds.size
        let picture = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2), bitsPerSample: 8,
                                       samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        picture.size = size
        host.cacheDisplay(in: host.bounds, to: picture)
        return picture
    }

    /// Nothing of an earlier one, and nothing kept.
    static func forget() {
        for k in UserDefaults.standard.dictionaryRepresentation().keys where k.hasPrefix("shuttle.") { UserDefaults.standard.removeObject(forKey: k) }
    }
}
