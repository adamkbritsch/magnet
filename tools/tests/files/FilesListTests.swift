import AppKit
import SwiftUI

// What a side's list says about each row, and how its columns share the room there is.

@MainActor
func testFilesList() {
    // MARK: The mark
    func tag(_ status: String?, _ label: String = "Movies\u{00A0}- Staying", following: Bool = false) -> FileTags.Tag {
        .init(label: label, kind: "movies", category: nil, place: "", inherited: false, automatic: false,
              show: following ? .init(id: 1, title: "Sample", year: nil, folder: nil, following: true) : nil, showName: nil, showFolder: nil, status: status)
    }
    let name = tag(nil).label
    let words: [(String?, Int?, String, Bool)] = [
        (nil, nil, name, false), (nil, 64, "Copying 64%", false),
        ("Copying to the NAS", 64, "Copying 64%", false), ("Copying to the NAS", nil, "Copying", false),
        ("Waiting to copy", nil, "Waiting", false), ("Waiting: the volume is full", nil, "Waiting", false), ("Waiting to copy (it tries again by itself)", nil, "Waiting", false),
        ("On the NAS", nil, "On the NAS", false), ("Not copied: no episode in it", nil, "Not copied", true), ("Copy failed: the line broke", nil, "Copy failed", true),
        ("Refused: too small", nil, "Refused", false), ("The library kept its own copy", nil, "The library kept its own copy", false)]
    for (status, percent, want, needs) in words {
        let got = CategoryMark.text(tag(status), percent: percent)
        check("the mark for \(status ?? "no status")\(percent.map { " at \($0)" } ?? "") is \u{201C}\(want)\u{201D}", got.words == want && got.needsOwner == needs, "\(got)")
    }
    check("its tooltip has the category, then the whole reason", CategoryMark.whole(tag("Copy failed: the line broke")) == name + ". Copy failed: the line broke"
          && CategoryMark.whole(tag(nil)) == name, CategoryMark.whole(tag("Copy failed: the line broke")))

    // As a table draws them: its cells start at one line.
    func size(_ view: some View, _ width: CGFloat) -> CGSize { NSHostingController(rootView: view.lineLimit(1)).sizeThatFits(in: CGSize(width: width, height: 1000)) }
    let one = size(CategoryMark(tag: tag(nil)), 400).height
    let staying = FileTags.Category(name: "Movies", kind: "movies", folders: [], removeAfter: false, label: name)
    let least = CategoryMark.narrowest([staying])
    for width in [least, 91] {
        let two = size(CategoryMark(tag: tag(nil)), width).height
        check("at \(Int(width)) wide its longest name takes two lines, not more", two > one * 1.5 && two < one * 2.5, "\(one) \(two)")
    }
    for status in ["Copying to the NAS", "On the NAS", "Copy failed", "Not copied"] {
        check("so does \u{201C}\(status)\u{201D}", size(CategoryMark(tag: tag(status), percent: 64), least).height < one * 2.5)
    }
    let long = FileTags.Category(name: "Documentaries", kind: "custom", folders: [], removeAfter: false)
    check("the narrowest column holds the longest word of any category whole",
          CategoryMark.narrowest([staying, long]) >= size(CategoryMark(tag: tag(nil, "Documentaries")).fixedSize(), 400).width, "\(CategoryMark.narrowest([staying, long]))")

    // MARK: A name
    func parts(_ n: String, dir: Bool = false) -> [String] {
        let p = NameCell.parts(Entry(name: n, path: "/" + n, isDir: dir, size: nil, mtime: nil))
        return [p.stem, p.ending]
    }
    check("a file's ending is kept apart", parts("Some.Film.2020.1080p.mkv") == ["Some.Film.2020.1080p", ".mkv"], "\(parts("Some.Film.2020.1080p.mkv"))")
    check("and a folder's year", parts("Some Film (2020)", dir: true) == ["Some Film", " (2020)"], "\(parts("Some Film (2020)", dir: true))")
    check("a folder's name has no ending", parts("Some.Film.2020.x264", dir: true) == ["Some.Film.2020.x264", ""])
    check("nor has a hidden file's, one without, or one with a dot in a sentence",
          [".hidden", "README", "No. 5 in the list"].allSatisfy { parts($0) == [$0, ""] }, "\([".hidden", "README", "No. 5 in the list"].map { parts($0) })")

    // MARK: The columns
    check("the names take what the others leave", FileColumns.share(500, wanted: [0, 60, 91, 60], least: [94, 48, 68, 52]) == [289, 60, 91, 60])
    let tight = FileColumns.share(270, wanted: [0, 60, 91, 60], least: [94, 48, 68, 52])
    check("when it is tight, the others give way before a name gets too short", abs(tight.reduce(0, +) - 270) < 0.01 && tight[0] == 94
          && zip(tight, [94, 48, 68, 52]).allSatisfy { $0 >= $1 }, "\(tight)")
    check("and none gets less than it needs", FileColumns.share(100, wanted: [0, 60, 91, 60], least: [94, 48, 68, 52]) == [94, 48, 68, 52])
    let texts: CGFloat = least + FileColumns.least["Name"]! + FileColumns.least["Size"]! + FileColumns.least["Changed"]!
    let four: CGFloat = texts + 2 * FileColumns.side + 3 * FileColumns.gap
    check("all four fit a side of 330", four <= 330, "\(four)")
    func width(_ s: String) -> CGFloat { (s as NSString).size(withAttributes: [.font: NSFont.systemFont(ofSize: 11.5)]).width }
    let sizes = ["88.8 GB", "888 MB", "888 GB"].map(width).max()!, dates = ["12:58 PM", "Sep 2025", "Nov 28"].map(width).max()!
    check("every size and date fits its narrowest column", sizes <= FileColumns.least["Size"]! && dates <= FileColumns.least["Changed"]!, "\(sizes) \(dates)")

    stockCategories()
    for w in [661, 700, 880, 1500] as [CGFloat] {
        let s = Stage(width: w, height: 640)
        for (side, table) in s.views(NSTableView.self).prefix(2).enumerated() {
            let shown = table.tableColumns.filter { !$0.isHidden }, room = table.enclosingScrollView!.contentView.bounds.width
            check("every column is in sight, \(side == 0 ? "left" : "right") in a window of \(Int(w))",
                  shown.map(\.title) == ["Name", "Size", "Category"] + (w > 800 ? ["Changed"] : []) && table.frame.width <= room + 0.5
                  && shown[0].width >= 120, "\(shown.map { "\($0.title) \($0.width)" }) of \(room), list \(table.frame.width), columns \(shown.indices.map { table.rect(ofColumn: $0) })")
            if w == 1500 { check("and only the names get wider", shown[0].width > 350 && shown.dropFirst().allSatisfy { $0.width <= 100 }, "\(shown.map(\.width))") }
        }
    }

    let s = Stage(right: "/queue/Media/Movies")
    func titles() -> [String] { s.views(NSTableView.self)[1].tableColumns.filter { !$0.isHidden }.map(\.title) }
    wait { await s.stores.dest.go(to: "/queue") }
    s.settle()
    check("where no row has a category there is no such column", titles() == ["Name", "Size", "Changed"], "\(titles())")
    wait { await s.stores.dest.go(to: "/queue/Media/Movies") }
    s.settle()
    check("and it is back where they have one", titles() == ["Name", "Size", "Category", "Changed"], "\(titles())")
    let kept = UserDefaults.standard.data(forKey: "shuttle.table.columns.dest").flatMap { String(data: $0, encoding: .utf8) } ?? ""
    check("which isn't kept as the owner's own choice", !kept.contains("\"hidden\""), kept)

    // In a narrow side the date gives way to the names, unless it is asked for.
    let thin = Stage(width: 700, height: 640)
    let list = thin.views(NSTableView.self)[1]
    func shownNow() -> [String] { list.tableColumns.filter { !$0.isHidden }.map(\.title) }
    // As a right-click on the heads does, which makes it.
    let menu = list.headerView?.menu(for: NSEvent())
    let item = menu?.items.first { $0.title == "Changed" }
    check("the column heads' menu offers what is hidden", item != nil && item?.state == .off, "\(menu?.items.map(\.title) ?? [])")
    if let menu, let item { menu.performActionForItem(at: menu.index(of: item)) }
    thin.settle()
    check("and what is chosen there stays, however narrow", shownNow() == ["Name", "Size", "Category", "Changed"], "\(shownNow())")

    // A column made wider by hand keeps that width, and the names give it the room.
    let wide = Stage(width: 1200, height: 640)
    let files = wide.views(NSTableView.self)[0], heads = files.headerView!
    func at(_ column: String) -> Int { files.tableColumns.firstIndex { $0.title == column }! }
    func across(_ column: String) -> CGFloat { files.tableColumns[at(column)].width }
    let before = (size: across("Size"), name: across("Name"))
    let edge = heads.convert(NSPoint(x: heads.headerRect(ofColumn: at("Size")).maxX - 1, y: heads.bounds.midY), to: nil)
    func mouse(_ type: NSEvent.EventType, _ dx: CGFloat) -> NSEvent {
        NSEvent.mouseEvent(with: type, location: NSPoint(x: edge.x + dx, y: edge.y), modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                           windowNumber: heads.window!.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!
    }
    for e in [mouse(.leftMouseDragged, 10), mouse(.leftMouseDragged, 24), mouse(.leftMouseUp, 24)] { NSApp.postEvent(e, atStart: false) }
    heads.mouseDown(with: mouse(.leftMouseDown, 0))
    wide.settle()
    check("a column dragged wider stays so, and the names give way", abs(across("Size") - before.size - 24) < 4 && abs(before.name - across("Name") - 24) < 4
          && files.frame.width <= files.enclosingScrollView!.contentView.bounds.width + 0.5, "\(before) \(across("Size")) \(across("Name")) \(files.frame.width)")
    let again = Stage(width: 1200, height: 640, keeping: true).views(NSTableView.self)[0]
    check("also the next time", abs(again.tableColumns[at("Size")].width - before.size - 24) < 4, "\(again.tableColumns.map(\.width))")

    // MARK: Under it
    let dest = s.stores.dest
    check("the line under a list says what is in it", ListStatusLine(browse: dest, connected: true, left: false).text == "4 folders")
    dest.filter = "example"
    check("with a filter, what it leaves", ListStatusLine(browse: dest, connected: true, left: false).text == "2 folders", ListStatusLine(browse: dest, connected: true, left: false).text)
    check("a search says how much it found", FilesWords.found(14, shown: 14) == "14 found" && FilesWords.found(0, shown: 0) == "Nothing found")
    check("or that there is more", FilesWords.found(7008, shown: 500) == "The first 500 of 7,008")
    check("or that it was cut short", FilesWords.found(12, shown: 12, cutShort: true) == "12 found before it took too long", FilesWords.found(12, shown: 12, cutShort: true))
    FileTags.shared.setLibrary(nil)
    Stage.forget()
}
