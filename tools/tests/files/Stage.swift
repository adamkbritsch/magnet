import AppKit
import SwiftUI

/// Takes itself for the window with the keyboard, which one that isn't on screen never is.
final class KeyWindow: NSWindow {
    override var canBecomeKey: Bool { true }
    override var isKeyWindow: Bool { true }
}

/// Files as it stands in the window, against the made-up relay. The window is never ordered in.
@MainActor final class Stage {
    let relay = FakeRelay()
    let stores: ShuttleStores
    let window: NSWindow
    let host: NSHostingView<AnyView>

    init(width: CGFloat = 880, height: CGFloat = 680, dark: Bool = true, left: String = "/seedbox/downloads/Movies",
         right: String = "/queue/Media/Movies", chrome: FilesChrome = FilesChrome(), keeping: Bool = false, key: Bool = false, _ change: (FakeRelay) -> Void = { _ in }) {
        if !keeping { Self.forget() }
        relay.stock()
        change(relay)
        UserDefaults.standard.register(defaults: ["shuttle.browse.path.source": left, "shuttle.browse.path.dest": right])
        let store = relay.store()
        precondition(store.baseURL.isEmpty, "this test must not touch the real relay address")
        stores = ShuttleStores(testing: store)
        let size = NSRect(x: 0, y: 0, width: width, height: height)
        window = (key ? KeyWindow.self : NSWindow.self).init(contentRect: size, styleMask: .borderless, backing: .buffered, defer: false)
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

    /// Long enough for what is animated, and for what the dividers do a turn later. On a busy Mac the time alone says little: as many
    /// turns as there are on a quiet one belong to it.
    func settle(_ seconds: Double = 0.5) {
        let end = Date().addingTimeInterval(seconds)
        var turns = Int(seconds / 0.03)
        while Date() < end || turns > 0 {
            host.layoutSubtreeIfNeeded()
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            turns -= 1
        }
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

    func picture() -> NSBitmapImageRep { drawn(host) }

    // MARK: Dragging

    /// The list of the left side (0) or the right one.
    func list(_ side: Int) -> NSOutlineView? {
        let part = stores.splits.split(FilesLayout.keys[2 + side])?.splitViewItems[2].viewController.view
        func find(_ v: NSView) -> NSOutlineView? { v as? NSOutlineView ?? v.subviews.lazy.compactMap(find).first }
        return part.flatMap(find)
    }

    /// Takes rows of one list over the other: onto one of its rows, over its heads, or into the empty part under the rows.
    func hold(_ rows: [Int], from: Int, to: Int? = nil, onto: Int? = nil, heads: Bool = false) -> (info: Dragged, over: [NSView])? {
        guard let a = list(from), let b = list(to ?? 1 - from) else { return nil }
        let given = rows.compactMap { n in a.item(atRow: n).flatMap { a.dataSource?.outlineView?(a, pasteboardWriterForItem: $0) ?? nil } }
        guard given.count == rows.count else { print("        no writer: \(given.count) of \(rows.count)"); return nil }
        let all = place(b.enclosingScrollView ?? b)
        var point = NSPoint(x: all.midX, y: window.frame.height - all.maxY + 12)
        if let onto { let r = b.convert(b.rect(ofRow: onto), to: nil); point = NSPoint(x: r.midX, y: r.midY) }
        if heads { point.y = window.frame.height - all.minY - 14 }
        func takers(_ v: NSView) -> [NSView] { (v.registeredDraggedTypes.isEmpty ? [] : [v]) + v.subviews.flatMap(takers) }
        return (Dragged(given, at: point, in: window), takers(host).reversed().filter { $0.bounds.contains($0.convert(point, from: nil)) })
    }

    /// Lets them go there; whether something took them.
    func drag(_ rows: [Int], from: Int, to: Int? = nil, onto: Int? = nil, heads: Bool = false) -> Bool {
        guard let (info, over) = hold(rows, from: from, to: to, onto: onto, heads: heads) else { return false }
        for v in over where v.draggingEntered(info) != [] {
            _ = v.draggingUpdated(info)
            let taken = v.prepareForDragOperation(info) && v.performDragOperation(info)
            v.concludeDragOperation(info)
            settle(1)
            if taken { return true }
        }
        return false
    }

    /// Nothing of an earlier one, and nothing kept.
    static func forget() {
        for k in UserDefaults.standard.dictionaryRepresentation().keys where k.hasPrefix("shuttle.") { UserDefaults.standard.removeObject(forKey: k) }
    }
}

/// Rows on their way over a window, with what the list itself gave for them.
final class Dragged: NSObject, NSDraggingInfo {
    let draggingPasteboard = NSPasteboard(name: .init("files-tests-\(ProcessInfo.processInfo.processIdentifier)")), draggingLocation: NSPoint
    weak var draggingDestinationWindow: NSWindow?
    let draggingSourceOperationMask: NSDragOperation = [.copy, .generic], draggingSource: Any? = nil, draggingSequenceNumber = 1, draggedImage: NSImage? = nil
    var draggedImageLocation: NSPoint { draggingLocation }
    var draggingFormation = NSDraggingFormation.default, animatesToDestination = false, numberOfValidItemsForDrop = 1
    let springLoadingHighlight = NSSpringLoadingHighlight.none

    init(_ rows: [NSPasteboardWriting], at point: NSPoint, in window: NSWindow) {
        (draggingLocation, draggingDestinationWindow) = (point, window)
        super.init()
        draggingPasteboard.clearContents()
        draggingPasteboard.writeObjects(rows)
    }
    func slideDraggedImage(to screenPoint: NSPoint) {}
    func resetSpringLoading() {}
    func enumerateDraggingItems(options: NSDraggingItemEnumerationOptions = [], for view: NSView?, classes: [AnyClass], searchOptions: [NSPasteboard.ReadingOptionKey: Any] = [:],
                                using block: @escaping (NSDraggingItem, Int, UnsafeMutablePointer<ObjCBool>) -> Void) {
        var stop = ObjCBool(false)
        for (i, item) in (draggingPasteboard.pasteboardItems ?? []).enumerated() where !stop.boolValue { block(NSDraggingItem(pasteboardWriter: item), i, &stop) }
    }
}

/// Something VoiceOver finds: its words, whether it is a button, and a press on it.
@MainActor struct Spoken {
    let text: String, button: Bool
    fileprivate let node: AnyObject
    func press() { _ = node.accessibilityPerformPress?() }
    var frame: NSRect { node.accessibilityFrame?() ?? .zero }
}

/// What VoiceOver finds in a view, in order; a button without a name has no text. SwiftUI makes it only for whom it takes for one.
@MainActor func spoken(_ view: NSView) -> [Spoken] {
    let on = NSAccessibility.Attribute(rawValue: "AXEnhancedUserInterface")
    if NSApp.accessibilityAttributeValue(on) as? Bool != true {
        NSApp.accessibilitySetValue(true, forAttribute: on)
        let end = Date().addingTimeInterval(0.3)
        while Date() < end { view.window?.contentView?.layoutSubtreeIfNeeded(); RunLoop.main.run(until: Date().addingTimeInterval(0.03)) }
    }
    func all(_ node: AnyObject, _ depth: Int) -> [Spoken] {
        guard depth < 60 else { return [] }
        let role: NSAccessibility.Role? = node.accessibilityRole?() ?? nil, label: String? = node.accessibilityLabel?() ?? nil
        let title: String? = node.accessibilityTitle?() ?? nil, value: Any? = node.accessibilityValue?() ?? nil, below: [Any]? = node.accessibilityChildren?() ?? nil
        let button = role == .button || role == .menuButton || role == .popUpButton
        let text = [label, title, value as? String].compactMap { $0 }.first { !$0.isEmpty }
        // A scroll bar's own parts have no name and nobody hears them.
        let bar = view.window != nil && node.accessibilityParent?() is NSScroller
        return (text.map { [Spoken(text: $0, button: button, node: node)] } ?? (button && !bar ? [Spoken(text: "", button: true, node: node)] : [])) + (button ? [] : (below ?? []).flatMap { all($0 as AnyObject, depth + 1) })
    }
    return all(view, 0)
}

@MainActor func drawn(_ view: NSView) -> NSBitmapImageRep {
    let size = view.bounds.size
    let picture = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2), bitsPerSample: 8,
                                   samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    picture.size = size
    view.cacheDisplay(in: view.bounds, to: picture)
    return picture
}

/// A question off screen, as VoiceOver and the keyboard get it.
@MainActor
final class Question {
    let host: NSHostingView<AnyView>, window: NSWindow

    init(_ view: some View, dark: Bool = false, key: Bool = false) {
        host = NSHostingView(rootView: AnyView(view))
        window = (key ? KeyWindow.self : NSWindow.self).init(contentRect: NSRect(x: 0, y: 0, width: 700, height: 600), styleMask: .titled, backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        window.contentView = host
        settle()
    }

    func settle() {
        let end = Date().addingTimeInterval(0.15)
        while Date() < end { host.layoutSubtreeIfNeeded(); RunLoop.main.run(until: Date().addingTimeInterval(0.03)) }
    }

    func picture() -> NSBitmapImageRep {
        settle()
        // Its own size: the window is larger than it.
        window.setContentSize(host.fittingSize)
        settle()
        return drawn(host)
    }

    var buttons: [Spoken] { settle(); return spoken(host).filter(\.button) }

    /// With the keyboard in the first field, if there is one.
    func type(_ characters: String, _ code: UInt16) {
        key(characters, code, in: host)
        settle()
    }
}

/// Types into the first field there is, over what it holds.
@MainActor func write(_ text: String, in view: NSView) {
    func field(_ v: NSView) -> NSTextField? { (v as? NSTextField).flatMap { $0.isEditable ? $0 : nil } ?? v.subviews.lazy.compactMap(field).first }
    guard let f = field(view), let window = view.window, window.makeFirstResponder(f), let typing = f.currentEditor() as? NSTextView else { return }
    typing.selectAll(nil)
    typing.insertText(text, replacementRange: typing.selectedRange())
}

/// A key as a real one arrives, with the keyboard in the first field there is, or in the one with this hint.
@MainActor func key(_ characters: String, _ code: UInt16, in view: NSView, field hint: String? = nil) {
    guard let window = view.window else { return }
    func field(_ v: NSView) -> NSTextField? {
        if let f = v as? NSTextField, f.isEditable, hint == nil || f.placeholderString == hint { return f }
        return v.subviews.lazy.compactMap(field).first
    }
    if let f = field(view) { window.makeFirstResponder(f) }
    let end = Date().addingTimeInterval(0.1)
    while Date() < end { view.layoutSubtreeIfNeeded(); RunLoop.main.run(until: Date().addingTimeInterval(0.03)) }
    for kind in [NSEvent.EventType.keyDown, .keyUp] {
        NSApp.postEvent(NSEvent.keyEvent(with: kind, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                                         context: nil, characters: characters, charactersIgnoringModifiers: characters, isARepeat: false, keyCode: code)!, atStart: false)
        // Taken from the app's queue, so that it is the app's current event: a field passes Return and Escape on by that.
        guard let event = NSApp.nextEvent(matching: [.keyDown, .keyUp], until: Date().addingTimeInterval(1), inMode: .default, dequeue: true) else { return }
        window.sendEvent(event)
    }
}
