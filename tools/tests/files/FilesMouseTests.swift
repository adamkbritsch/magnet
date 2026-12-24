import AppKit
import SwiftUI

// What is done with the mouse: a click into the search, a column's edge, a double click, and dragging from one side to the other.

/// Presses at the first point, moves over the others and lets go at the last, as real events arrive. From the window's top left.
@MainActor private func mouse(_ points: [NSPoint], _ s: Stage, clicks: Int = 1) {
    func event(_ kind: NSEvent.EventType, _ p: NSPoint) -> NSEvent {
        NSEvent.mouseEvent(with: kind, location: NSPoint(x: p.x, y: s.window.frame.height - p.y), modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                           windowNumber: s.window.windowNumber, context: nil, eventNumber: 0, clickCount: clicks, pressure: kind == .leftMouseUp ? 0 : 1)!
    }
    // What follows the press waits in the queue: a list follows the mouse from inside the press.
    for p in points.dropFirst() { NSApp.postEvent(event(.leftMouseDragged, p), atStart: false) }
    NSApp.postEvent(event(.leftMouseUp, points.last!), atStart: false)
    // To the view under the mouse: a window that isn't on screen passes no press on.
    let down = event(.leftMouseDown, points[0]), under = s.host.hitTest(s.host.superview?.convert(down.locationInWindow, from: nil) ?? down.locationInWindow)
    under?.mouseDown(with: down)
    while let e = NSApp.nextEvent(matching: [.leftMouseDragged, .leftMouseUp], until: Date().addingTimeInterval(0.05), inMode: .default, dequeue: true) {
        e.type == .leftMouseUp ? under?.mouseUp(with: e) : under?.mouseDragged(with: e)
    }
    s.settle()
}

/// Rows on their way over a window, with what the list itself gave for them.
private final class Dragged: NSObject, NSDraggingInfo {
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

@MainActor
func testFilesMouse() {
    // A window that takes itself for the one with the keyboard, as the app's own is while it is used.
    let s = Stage(width: 1100, key: true)
    func list(_ side: Int, _ s: Stage) -> NSOutlineView? {
        let part = s.stores.splits.split(FilesLayout.keys[2 + side])?.splitViewItems[2].viewController.view
        func find(_ v: NSView) -> NSOutlineView? { v as? NSOutlineView ?? v.subviews.lazy.compactMap(find).first }
        return part.flatMap(find)
    }
    func middle(_ r: NSRect) -> NSPoint { NSPoint(x: r.midX, y: r.midY) }

    // MARK: The magnifier
    let found = spoken(s.host).first { $0.button && $0.text == "Search the Seedbox" }
    let onScreen = found.map { s.window.convertFromScreen($0.frame) } ?? .zero
    mouse([NSPoint(x: onScreen.midX, y: s.window.frame.height - onScreen.midY)], s)
    check("a click on the magnifier opens the search", s.stores.sourceSearch.active, "\(onScreen)")
    until { (s.window.firstResponder as? NSTextView)?.delegate is NSTextField }
    let field = (s.window.firstResponder as? NSTextView)?.delegate as? NSTextField
    check("with the keyboard in its field", field != nil, "\(String(describing: s.window.firstResponder))")
    s.stores.sourceSearch.active = false
    s.settle()

    // MARK: A column's edge
    guard let table = list(1, s), let head = table.headerView, let col = table.tableColumns.firstIndex(where: { $0.title == "Size" }) else { return check("the right list has a Size column", false) }
    let was = table.tableColumns[col].width, cell = s.place(head).origin, r = head.headerRect(ofColumn: col)
    let edge = NSPoint(x: cell.x + r.maxX, y: cell.y + r.midY)
    mouse([edge, NSPoint(x: edge.x + 10, y: edge.y), NSPoint(x: edge.x + 24, y: edge.y)], s)
    check("a column's edge can be dragged", abs(table.tableColumns[col].width - was) > 8, "\(was) \(table.tableColumns[col].width)")

    // MARK: From one side to the other
    func row(_ list: NSOutlineView, _ n: Int) -> NSPasteboardWriting? { list.item(atRow: n).flatMap { list.dataSource?.outlineView?(list, pasteboardWriterForItem: $0) ?? nil } }
    func drag(_ rows: [Int], from: Int, _ s: Stage) -> Bool {
        guard let a = list(from, s), let b = list(1 - from, s) else { return false }
        let given = rows.compactMap { row(a, $0) }
        guard given.count == rows.count else { print("        no writer: \(given.count) of \(rows.count)"); return false }
        let place = s.place(b.enclosingScrollView ?? b), point = NSPoint(x: place.midX, y: s.window.frame.height - place.midY)
        let info = Dragged(given, at: point, in: s.window)
        func takers(_ v: NSView) -> [NSView] { (v.registeredDraggedTypes.isEmpty ? [] : [v]) + v.subviews.flatMap(takers) }
        for v in takers(s.host).reversed() where v.bounds.contains(v.convert(point, from: nil)) && v.draggingEntered(info) != [] {
            _ = v.draggingUpdated(info)
            let taken = v.prepareForDragOperation(info) && v.performDragOperation(info)
            v.concludeDragOperation(info)
            s.settle(1)
            if taken { return true }
        }
        return false
    }
    func names(_ job: [String: String]) -> String { (job["src"] ?? "") + " > " + (job["dest_dir"] ?? "") }
    check("rows dragged to the right are taken there", drag([1, 3], from: 0, s))
    check("and sent into its folder", s.relay.sent.count == 2 && s.relay.sent.allSatisfy { $0["dest_dir"] == "/queue/Media/Movies" && $0["src"]?.hasPrefix("/seedbox/downloads/Movies/") == true }, "\(s.relay.sent.map(names))")
    let before = s.relay.sent.count
    check("rows dragged to the left are taken there too", drag([1], from: 1, s))
    check("and sent the other way", s.relay.sent.count == before + 1 && s.relay.sent.last?["dest_dir"] == "/seedbox/downloads/Movies" && s.relay.sent.last?["src"]?.hasPrefix("/queue/Media/Movies/") == true,
          "\(s.relay.sent.map(names))")
    let same = s.relay.sent.count
    check("the way up can\u{2019}t be dragged", list(0, s).map { row($0, 0) == nil } ?? false)
    check("nothing else was sent", s.relay.sent.count == same)

    // MARK: The seedbox on the right
    let other = Stage(width: 1100, key: true)
    wait {
        await other.stores.seedbox.switchTo(other.stores.store.nasBackend)
        await other.stores.seedbox.go(to: "/queue/Second/Movies")
        await other.stores.dest.switchTo(other.stores.store.seedboxBackend)
        await other.stores.dest.go(to: "/seedbox/downloads/Movies")
    }
    other.settle(1)
    if let right = list(1, other) {
        let row = (0..<right.numberOfRows).last ?? 0, at = right.convert(right.rect(ofRow: row), to: nil)
        mouse([NSPoint(x: at.minX + 80, y: other.window.frame.height - at.midY)], other)
        mouse([NSPoint(x: at.minX + 80, y: other.window.frame.height - at.midY)], other, clicks: 2)
        other.settle(1)
    }
    check("a file double-clicked on the right goes to the left", other.relay.sent.count == 1 && other.relay.sent.first?["dest_dir"] == "/queue/Second/Movies", "\(other.relay.sent.map(names)) \(other.stores.dest.selection)")
    Stage.forget()
}
