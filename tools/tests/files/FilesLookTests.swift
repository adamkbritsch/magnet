import AppKit
import SwiftUI

// Files as it is laid out: two sides, the line between them and the transfers, and what each side's heading does.

@MainActor
func testFilesLook() {
    // MARK: The frame
    for (w, h) in [(880, 680), (700, 640)] as [(CGFloat, CGFloat)] {
        let s = Stage(width: w, height: h)
        let lists = s.views(NSTableView.self).compactMap(\.enclosingScrollView).map(s.place).prefix(2)
        check("both lists are equally high, \(Int(w)) by \(Int(h))",
              lists.count == 2 && lists[0].height > 100 && lists[0].height == lists[1].height && lists[0].minY == lists[1].minY, "\(lists)")
        check("and as wide as each other", lists.count == 2 && abs(lists[0].width - lists[1].width) < 2, "\(lists)")
        check("each under a heading of \(Int(FilesLayout.head))", [2, 3].allSatisfy { s.parts(FilesLayout.keys[$0]).first?.height == FilesLayout.head },
              "\(s.parts(FilesLayout.keys[2])) \(s.parts(FilesLayout.keys[3]))")
        check("the line between the sides and the transfers is \(Int(FilesLayout.send)) high", s.parts(FilesLayout.keys[0])[1].height == FilesLayout.send,
              "\(s.parts(FilesLayout.keys[0]))")
    }

    let s = Stage()
    func tree(_ side: Int) -> Bool { !s.stores.splits.isCollapsed(FilesLayout.keys[side], pane: FilesLayout.tree) }
    check("both trees start closed", !tree(2) && !tree(3))
    func toggle(_ s: Stage, _ split: Int, _ part: Int) {
        s.stores.splits.toggle(FilesLayout.keys[split], pane: part, animated: false)      // nothing is animated off screen
        s.settle()
    }
    toggle(s, 2, FilesLayout.tree)
    check("Folders opens the tree on that side only", tree(2) && !tree(3), "\(tree(2)) \(tree(3))")
    let open = s.parts(FilesLayout.keys[2])
    check("under the heading, which stays as it is", open[0].height == FilesLayout.head && open[1].height == ShuttleTheme.treeSeed, "\(open)")
    check("and says so to the page", s.stores.splits.collapsed[FilesLayout.keys[2]]?[FilesLayout.tree] == false
          && s.stores.splits.collapsed[FilesLayout.keys[3]]?[FilesLayout.tree] == true, "\(s.stores.splits.collapsed)")

    let before = s.parts(FilesLayout.keys[0])
    s.stores.splits.split(FilesLayout.keys[0])?.setDividerPosition(before[0].height - 60, at: 0)
    s.settle()
    let moved = s.parts(FilesLayout.keys[0])
    check("a divider moves the transfers' edge, not the line's height",
          moved[1].height == FilesLayout.send && abs(moved[2].height - before[2].height - 60) < 2, "\(before) \(moved)")
    toggle(s, 0, FilesLayout.queue)
    let hidden = s.parts(FilesLayout.keys[0])
    check("hiding the transfers leaves the send line", s.stores.splits.isCollapsed(FilesLayout.keys[0], pane: FilesLayout.queue)
          && hidden[1].height == FilesLayout.send && abs(hidden[1].maxY - 680) < 2, "\(hidden)")

    // MARK: What stays between two launches
    let first = Stage()
    toggle(first, 3, FilesLayout.tree)
    first.stores.splits.split(FilesLayout.keys[3])?.setDividerPosition(FilesLayout.head + 1 + 111, at: 1)
    first.settle()
    check("the folders can be made lower", abs(first.parts(FilesLayout.keys[3])[1].height - 111) < 1, "\(first.parts(FilesLayout.keys[3]))")
    toggle(first, 3, FilesLayout.tree)
    let second = Stage(keeping: true)
    check("closed, they are closed at the next launch", second.stores.splits.isCollapsed(FilesLayout.keys[3], pane: FilesLayout.tree))
    toggle(second, 3, FilesLayout.tree)
    check("and open as high as they were", abs(second.parts(FilesLayout.keys[3])[1].height - 111) < 1.5, "\(second.parts(FilesLayout.keys[3]))")

    // MARK: A side's heading
    let stores = s.stores
    wait { await stores.dest.go(to: "/queue/Media/Movies"); await stores.dest.goVolume("/queue/Second") }
    check("another volume opens the same folder when it has one", stores.dest.path == "/queue/Second/Movies", stores.dest.path)
    wait { await stores.dest.go(to: "/queue/Media/Odd"); await stores.dest.goVolume("/queue/Second") }
    check("else the volume's top", stores.dest.path == "/queue/Second", stores.dest.path)
    wait { await stores.dest.go(to: "/queue"); await stores.dest.goVolume("/queue/Media") }
    check("and from the list of volumes its top", stores.dest.path == "/queue/Media", stores.dest.path)

    wait { await stores.dest.go(to: "/queue/Media/Movies"); await stores.dest.goVolume("/queue/Media") }
    check("this volume itself is its top", stores.dest.path == "/queue/Media", stores.dest.path)

    check("a filter with text can't be hidden", PaneLine.filterShown(open: false, text: "x") && PaneLine.filterShown(open: true, text: "")
          && !PaneLine.filterShown(open: false, text: ""))
    PaneLine.favorites.show(search: stores.search, favorites: stores.favorites)
    check("Favorites takes the line", PaneLine.now(typing: false, search: stores.search, favorites: stores.favorites) == .favorites)
    PaneLine.search.show(search: stores.search, favorites: stores.favorites)
    check("opening Search closes Favorites", stores.search.active && !stores.favorites.active
          && PaneLine.now(typing: true, search: stores.search, favorites: stores.favorites) == .search)
    PaneLine.favorites.show(search: stores.search, favorites: stores.favorites)
    check("and the other way round", !stores.search.active && stores.favorites.active)
    PaneLine.path.show(search: stores.search, favorites: stores.favorites)
    check("closed, the path is back", PaneLine.now(typing: false, search: stores.search, favorites: stores.favorites) == .path
          && PaneLine.now(typing: true, search: stores.search, favorites: stores.favorites) == .typing)

    func names(_ b: FileBackend, _ path: String) -> [String] { FilesWords.crumbs(path, root: PaneHead.top(of: b)).map(\.name) }
    let home = NSHomeDirectory()
    check("the seedbox's path begins at its first folder", names(stores.store.seedboxBackend, "/seedbox/downloads/Movies") == ["downloads", "Movies"])
    check("the NAS's at its volume", names(stores.store.nasBackend, "/queue/Media/Movies") == ["Media", "Movies"])
    check("this Mac's at the home folder", names(stores.store.macBackend, home + "/Downloads") == [(home as NSString).lastPathComponent, "Downloads"])
    check("or, outside it, at the disk", names(stores.store.macBackend, "/Volumes/Stick") == ["Volumes", "Stick"])
    Stage.forget()
}
