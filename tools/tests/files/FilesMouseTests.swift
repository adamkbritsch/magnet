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

@MainActor
func testFilesMouse() {
    // A window that takes itself for the one with the keyboard, as the app's own is while it is used.
    let s = Stage(width: 1100, key: true)
    func middle(_ r: NSRect) -> NSPoint { NSPoint(x: r.midX, y: r.midY) }

    // MARK: The magnifier
    let found = spoken(s.host).first { $0.button && $0.text == "Search the Seedbox" }
    let onScreen = found.map { s.window.convertFromScreen($0.frame) } ?? .zero
    mouse([NSPoint(x: onScreen.midX, y: s.window.frame.height - onScreen.midY)], s)
    check("a click on the magnifier opens the search", s.stores.sourceSearch.active, "\(onScreen)")
    // More than once each: a field asked for too early gets the keyboard most of the time, and then never.
    func click(_ label: String) {
        guard let r = spoken(s.host).first(where: { $0.button && $0.text == label }).map({ s.window.convertFromScreen($0.frame) }) else { return check("there is a button \(label)", false) }
        mouse([NSPoint(x: r.midX, y: s.window.frame.height - r.midY)], s)
    }
    func typing(_ hint: String) -> Bool { ((s.window.firstResponder as? NSTextView)?.delegate as? NSTextField)?.placeholderString?.hasPrefix(hint) == true }
    var without: [String] = []
    click("Close search")
    for (open, shut, hint) in Array(repeating: [("Search the Seedbox", "Close search", "Search the"), ("Type a path", "Cancel", "Type a path"), ("Filter this folder", "Clear the filter", "Filter")], count: 8).joined() {
        click(open)
        until { typing(hint) }
        if !typing(hint) { without.append(open) }
        click(shut)
    }
    check("the keyboard is in the search, the path and the filter as soon as they are open", without.isEmpty, "\(without)")
    // From one to the next as well: the one that had the keyboard is on its way out then, and could take it along.
    without = []
    let next = Array(repeating: ("Filter this folder", "Type a path", "Type a path", ["Cancel", "Clear the filter"]), count: 8)
        + Array(repeating: [("Filter this folder", "Search the Seedbox", "Search the", ["Close search", "Clear the filter"]), ("Type a path", "Search the Seedbox", "Search the", ["Close search"]),
                            ("Type a path", "Filter this folder", "Filter", ["Clear the filter"]), ("Search the Seedbox", "Filter this folder", "Filter", ["Clear the filter"])], count: 2).joined()
    for (from, to, hint, shut) in next {
        click(from)
        until { s.window.firstResponder is NSTextView }
        click(to)
        until { typing(hint) }
        if !typing(hint) { without.append("\(from) > \(to)") }
        shut.forEach(click)
    }
    check("and in the next one when one of them was open already", without.isEmpty, "\(without)")
    without = []
    click("Filter this folder")
    until { typing("Filter") }
    for _ in 1...4 {
        click("Type a path")
        until { typing("Type a path") }
        s.settle()
        if !typing("Type a path") { without.append("path") }
        click("Cancel")
        if typing("Filter") { without.append("filter") }
    }
    click("Clear the filter")
    click("Type a path")
    until { typing("Type a path") }
    s.stores.sourceSearch.active = true
    until { typing("Search the") }
    s.stores.sourceSearch.active = false
    s.settle()
    check("a search leaves no half typed path behind", !typing("Type a path") && !spoken(s.host).contains { $0.button && $0.text == "Cancel" })
    check("the filter beside a path that is typed leaves the keyboard alone", without.isEmpty, "\(without)")
    without = []
    let taken = ConflictReport(destName: "a.mkv", conflicts: [.init(path: "a.mkv", srcSize: 1, srcMtime: 0, destSize: 2, destMtime: 0)], truncated: false)
    for n in 1...8 {
        for (name, view, choice) in [("New Folder", AnyView(NewFolderSheet(place: "Media", name: .constant(""), onCancel: {}, onConfirm: { _ in })), nil),
                                     ("Keep both", AnyView(ConflictSheet(report: taken, place: "Media", onCancel: {}, onConfirm: { _, _, _ in })), ConflictAction.rename.label(inside: false))] {
            let asked = Question(view, key: true)
            if let choice { asked.buttons.first { $0.text.hasPrefix(choice) }?.press() }
            func typing() -> Bool { (asked.window.firstResponder as? NSTextView)?.delegate is NSTextField }
            until { asked.host.layoutSubtreeIfNeeded(); return typing() }
            if !typing() { without.append("\(name) \(n)") }
        }
    }
    check("and in a dialog's field, there from the start or not", without.isEmpty, "\(without)")

    // MARK: A column's edge
    guard let table = s.list(1), let head = table.headerView, let col = table.tableColumns.firstIndex(where: { $0.title == "Size" }) else { return check("the right list has a Size column", false) }
    let was = table.tableColumns[col].width, cell = s.place(head).origin, r = head.headerRect(ofColumn: col)
    let edge = NSPoint(x: cell.x + r.maxX, y: cell.y + r.midY)
    mouse([edge, NSPoint(x: edge.x + 10, y: edge.y), NSPoint(x: edge.x + 24, y: edge.y)], s)
    check("a column's edge can be dragged", abs(table.tableColumns[col].width - was) > 8, "\(was) \(table.tableColumns[col].width)")

    // MARK: From one side to the other
    func names(_ job: [String: String]) -> String { (job["src"] ?? "") + " > " + (job["dest_dir"] ?? "") }
    check("rows dragged to the right are taken there", s.drag([1, 3], from: 0))
    check("and sent into its folder", s.relay.sent.count == 2 && s.relay.sent.allSatisfy { $0["dest_dir"] == "/queue/Media/Movies" && $0["src"]?.hasPrefix("/seedbox/downloads/Movies/") == true }, "\(s.relay.sent.map(names))")
    let before = s.relay.sent.count
    check("rows dragged to the left are taken there too", s.drag([1], from: 1))
    check("and sent the other way", s.relay.sent.count == before + 1 && s.relay.sent.last?["dest_dir"] == "/seedbox/downloads/Movies" && s.relay.sent.last?["src"]?.hasPrefix("/queue/Media/Movies/") == true,
          "\(s.relay.sent.map(names))")

    // MARK: Onto a row
    func at(_ name: String, _ pane: BrowseStore) -> Int {
        let sorted = pane.visibleEntries.sorted { $0.sortName < $1.sortName }
        return 1 + ((sorted.filter(\.isDir) + sorted.filter { !$0.isDir }).firstIndex { $0.name == name } ?? -1)
    }
    wait { await s.stores.dest.go(to: "/queue/Media") }
    s.settle(1)
    let into = s.stores.dest.visibleEntries.first { $0.isDir }, file = s.stores.dest.visibleEntries.first { !$0.isDir }
    if let into, let file {
        check("dragged onto a folder", s.drag([1], from: 0, onto: at(into.name, s.stores.dest)))
        check("they go in there", s.relay.sent.last?["dest_dir"] == into.path, "\(s.relay.sent.last.map(names) ?? "nothing") \(into.path)")
        check("dragged onto a file", s.drag([1], from: 0, onto: at(file.name, s.stores.dest)))
        check("they go beside it", s.relay.sent.last?["dest_dir"] == "/queue/Media", "\(s.relay.sent.last.map(names) ?? "nothing")")
        let sofar = s.relay.sent.count
        check("and onto the way up too", s.drag([1], from: 0, onto: 0) && s.relay.sent.count == sofar + 1 && s.relay.sent.last?["dest_dir"] == "/queue/Media", "\(s.relay.sent.last.map(names) ?? "nothing")")
        _ = s.drag([at(file.name, s.stores.dest)], from: 1, to: 1, onto: at(into.name, s.stores.dest))
        check("a drag within one side sends nothing", s.relay.sent.count == sofar + 1, "\(s.relay.sent.last.map(names) ?? "nothing")")

        // The frame, at the left edge of a row and of the list: only around what would get it.
        let folder = at(into.name, s.stores.dest)
        func framed(_ rows: [Int], from: Int, onto: Int?) -> [String] {
            guard let list = s.list(1), let (info, over) = s.hold(rows, from: from, to: 1, onto: onto) else { return ["nothing held"] }
            let side = s.parts(FilesLayout.keys[3])[2].minX, one = list.convert(list.rect(ofRow: folder), to: nil)
            let places = [("folder", NSPoint(x: side + 5, y: s.window.frame.height - one.midY)), ("list", NSPoint(x: side + 1, y: s.place(list.enclosingScrollView ?? list).maxY - 30))]
            func colours() -> [NSColor?] { let p = s.picture(); return places.map { p.colorAt(x: Int($0.1.x * 2), y: Int($0.1.y * 2)) } }
            let before = colours()
            let takers = over.filter { $0.draggingEntered(info) != [] }
            // What is dragged is only known a moment later.
            s.settle(0.3)
            for v in takers { _ = v.draggingUpdated(info) }
            s.settle(0.3)
            let now = colours()
            for v in takers { v.draggingExited(info) }
            s.settle(0.3)
            let after = colours()
            return places.indices.filter { now[$0] != before[$0] }.map { places[$0].0 } + places.indices.filter { after[$0] != before[$0] }.map { places[$0].0 + " still" }
        }
        let frames = [framed([1], from: 0, onto: folder), framed([1], from: 0, onto: at(file.name, s.stores.dest)), framed([at(file.name, s.stores.dest)], from: 1, onto: folder)]
        check("the frame is around the folder under the pointer, else around the list, and nowhere on the side it came from", frames == [["folder"], ["list"], []], "\(frames)")

        // An automated folder says no to an upscale on its row too, though it isn't the one that is open.
        let upscale = "Placeholder (2023) HDR10 DV upscaled.mkv", was = s.relay.sent.count, library = FileTags.shared.library
        s.relay.folders["/seedbox/downloads/TV"] = [.init(name: upscale, size: 9, mtime: 0)]
        FileTags.shared.setLibrary(.init(categories: [.init(name: "movies-automated", kind: "movies", folders: [into.path], removeAfter: false, automated: true)], shows: [], automatic: "TV", free: [:], copies: [:]))
        wait { await s.stores.seedbox.go(to: "/seedbox/downloads/TV") }
        s.settle()
        _ = s.drag([1], from: 0, onto: folder)
        check("an upscale isn't sent into an automated folder by its row", s.relay.sent.count == was && s.stores.store.toast?.text == "\(upscale) \(FileTags.masterRefused)", "\(s.stores.store.toast?.text ?? "nothing said")")
        _ = s.drag([1], from: 0)
        check("but beside it", s.relay.sent.count == was + 1 && s.relay.sent.last?["dest_dir"] == "/queue/Media", "\(s.relay.sent.last.map(names) ?? "nothing")")
        if let library { FileTags.shared.setLibrary(library) }
        wait { await s.stores.seedbox.go(to: "/seedbox/downloads/Movies") }

        // Scrolled, there are rows behind the heads.
        s.relay.folders["/queue/Media/Odd"] = (10...49).map { .init(name: "Folder \($0)", size: nil, mtime: 0) }
        wait { await s.stores.dest.go(to: "/queue/Media/Odd") }
        s.settle(1)
        if let list = s.list(1), let clip = list.enclosingScrollView?.contentView {
            clip.scroll(to: NSPoint(x: clip.bounds.minX, y: list.rect(ofRow: 20).minY))
            list.enclosingScrollView?.reflectScrolledClipView(clip)
            s.settle()
            let top = s.window.frame.height - s.place(list.enclosingScrollView ?? list).minY - 14
            let behind = list.row(at: list.convert(NSPoint(x: s.place(list).midX, y: top), from: nil))
            check("a scrolled list has a folder behind its heads", behind > 0, "\(behind)")
            check("let go over the heads", s.drag([1], from: 0, heads: true))
            check("they go into the folder shown, not into the one behind", s.relay.sent.last?["dest_dir"] == "/queue/Media/Odd", "\(s.relay.sent.last.map(names) ?? "nothing")")
            check("the rows under the heads still take them", s.drag([1], from: 0, onto: behind + 3) && s.relay.sent.last?["dest_dir"] == "/queue/Media/Odd/Folder \(behind + 3 + 9)", "\(s.relay.sent.last.map(names) ?? "nothing") \(behind)")
        }
    } else { check("the right side has a folder and a file", false, "\(s.stores.dest.visibleEntries.map(\.name))") }
    wait { await s.stores.dest.go(to: "/queue/Media/Movies") }
    s.settle(1)
    func target(_ row: Entry?, _ dragged: [String], shown: String = "/queue/Media/Movies") -> String? { FilesDrop.target(row: row, dragged: dragged, shown: shown) }
    func thing(_ path: String, dir: Bool = true) -> Entry { Entry(name: (path as NSString).lastPathComponent, path: path, isDir: dir, size: nil, mtime: nil) }
    let sent = ["/seedbox/downloads/Movies/A", "/seedbox/downloads/Movies/B"], up = Entry(name: "..", path: "/queue/Media", isDir: true, size: nil, mtime: nil)
    check("a folder's row takes what is dropped on it", target(thing("/queue/Media/Movies/Box Set"), sent) == "/queue/Media/Movies/Box Set")
    check("a file, the empty part and the way up leave it to the folder shown", [thing("/queue/Media/Movies/a.mkv", dir: false), nil, up].allSatisfy { target($0, sent) == "/queue/Media/Movies" })
    check("a volume takes it while all of them are shown", target(thing("/queue/Media"), sent, shown: "/queue") == "/queue/Media")
    check("nothing goes anywhere on the side it came from", target(thing("/queue/Media/Movies/Box Set"), ["/queue/Media/Movies/A"]) == nil && target(nil, ["/queue/Media/Movies/A"]) == nil)
    check("nor into itself, or where it is already", target(nil, ["/queue/Media/Movies"]) == nil && target(nil, ["/queue/Media"]) == nil
          && target(thing("/queue/Media/Movies"), ["/queue/Media/Movies/A"], shown: "/queue/Media") == nil)
    check("a name that only begins the same isn't the same folder", target(nil, ["/queue/Media/Mov"]) == "/queue/Media/Movies")
    let same = s.relay.sent.count
    check("the way up can\u{2019}t be dragged", s.list(0).map { l in l.item(atRow: 0).map { l.dataSource?.outlineView?(l, pasteboardWriterForItem: $0) == nil } ?? false } ?? false)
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
    if let right = other.list(1) {
        let row = (0..<right.numberOfRows).last ?? 0, at = right.convert(right.rect(ofRow: row), to: nil)
        mouse([NSPoint(x: at.minX + 80, y: other.window.frame.height - at.midY)], other)
        mouse([NSPoint(x: at.minX + 80, y: other.window.frame.height - at.midY)], other, clicks: 2)
        other.settle(1)
    }
    check("a file double-clicked on the right goes to the left", other.relay.sent.count == 1 && other.relay.sent.first?["dest_dir"] == "/queue/Second/Movies", "\(other.relay.sent.map(names)) \(other.stores.dest.selection)")
    Stage.forget()
}
