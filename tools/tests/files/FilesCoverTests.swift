import AppKit
import SwiftUI

// What lies over the lists, and what VoiceOver gets to hear of the page.

@MainActor
func testFilesCover() {
    let film = "Placeholder.2023.1080p.WEB-DL.H264.mkv"
    func lists(_ s: Stage) -> [NSTableView] { s.views(NSTableView.self) }
    func frames(_ s: Stage) -> [[NSRect]] { FilesLayout.keys.map(s.parts) }
    func says(_ s: Stage, _ words: String) -> Bool { spoken(s.host).contains { $0.text.contains(words) } }

    // MARK: The relay goes away, and comes back
    let s = Stage { $0.stockTransfers() }
    s.stores.seedbox.selection = ["/seedbox/downloads/Movies/" + film]
    s.settle()
    let before = frames(s)
    check("while the relay answers, the lists can be reached", !lists(s).isEmpty && lists(s).allSatisfy(\.canBecomeKeyView) && says(s, "Placeholder.2023"))
    s.relay.away = true
    wait { await s.stores.store.refreshStatus() }
    s.settle()
    check("once it is away, none of what was listed can", !lists(s).isEmpty && !lists(s).contains(where: \.canBecomeKeyView) && !says(s, "Placeholder.2023"))
    check("the page says so, with what can be done", says(s, "Can\u{2019}t reach the relay")
          && spoken(s.host).filter(\.button).map(\.text).filter { ["Try Again", "Files Settings\u{2026}"].contains($0) } == ["Files Settings\u{2026}", "Try Again"],
          "\(spoken(s.host).map(\.text))")
    check("and no divider moves", frames(s) == before)
    s.relay.away = false
    wait { await s.stores.store.refreshStatus() }
    s.settle()
    check("when it is back, all is as it was", lists(s).allSatisfy(\.canBecomeKeyView) && says(s, "Placeholder.2023") && frames(s) == before
          && s.stores.seedbox.selection == ["/seedbox/downloads/Movies/" + film])

    // MARK: A page over the lists
    let page = Stage(chrome: FilesChrome(cover: AnyView(Theme.surface.overlay(Text("A page"))), covers: true)) { $0.stockTransfers() }
    check("under a page, neither Tab nor VoiceOver gets to the lists", !lists(page).isEmpty && !lists(page).contains(where: \.canBecomeKeyView)
          && !says(page, "Placeholder.2023") && says(page, "A page"))
    let question = Stage(chrome: FilesChrome(cover: AnyView(Text("A question")))) { $0.stockTransfers() }
    check("under a question alone they stay on screen", !lists(question).contains(where: \.isHiddenOrHasHiddenAncestor))

    // MARK: VoiceOver's words
    s.stores.dest.filter = "example"
    for key in [FilesLayout.keys[2], FilesLayout.keys[3]] { s.stores.splits.toggle(key, pane: FilesLayout.tree, animated: false) }
    s.settle()
    let heard = spoken(s.host)
    check("every button has a name", !heard.contains { $0.button && $0.text.isEmpty }, "\(heard.filter { $0.button && $0.text.isEmpty }.map(\.frame))")
    let symbols = heard.map(\.text).filter { $0.contains("Chevron") || $0.contains("chevron") || $0.contains("gearshape") || $0.contains(".fill") || $0.contains("arrow.") || ["Forward", "Move"].contains($0) }
    check("and no symbol is read out", symbols.isEmpty, "\(symbols) of \(heard.map { ($0.button ? "[" : "") + $0.text })")
    check("a running copy says how far it is", heard.contains { $0.text.contains("% of ") }, "\(heard.map(\.text))")
    for name in ["Folders", "Search", "Favorites", "Filter"] {
        check("\u{201C}\(name)\u{201D} is on both sides", heard.filter { $0.button && $0.text.hasPrefix(name) }.count == 2, "\(heard.filter(\.button).map(\.text))")
    }
    check("a folder in the tree is opened by name", heard.contains { $0.button && $0.text == "Open Second" } && heard.contains { $0.button && $0.text == "Second" })
    heard.first { $0.button && $0.text == "Second" }?.press()
    s.settle()
    check("and gone to by pressing it", s.stores.dest.path == "/queue/Second", s.stores.dest.path)

    // MARK: The folders
    let f = Stage { $0.stockTransfers() }
    check("closed folders aren't read", f.stores.sourceTree.children.isEmpty && f.stores.destTree.children.isEmpty, "\(f.stores.sourceTree.children.keys)")
    f.stores.sourceFavorites.add(Entry(name: "Sample.Night.2023.1080p.BluRay.x264", path: "/seedbox/downloads/Movies/Sample.Night.2023.1080p.BluRay.x264", isDir: true, size: nil, mtime: nil))
    f.stores.sourceFavorites.active = true
    f.settle()
    let kept = spoken(f.stores.splits.split(FilesLayout.keys[2])!.splitViewItems[2].viewController.view).first { $0.text.hasPrefix("Sample.Night") }
    kept?.press()
    f.settle(1)
    check("nor when a favorite is gone to", !f.stores.sourceFavorites.active && f.stores.sourceTree.children.isEmpty, "\(String(describing: kept)) \(f.stores.sourceTree.children.keys)")
    let tops = f.relay.folders
    (f.relay.folders["/queue"], f.relay.folders["/seedbox"]) = (nil, nil)
    for key in [FilesLayout.keys[2], FilesLayout.keys[3]] { f.stores.splits.toggle(key, pane: FilesLayout.tree, animated: false) }
    f.settle()
    let again = spoken(f.host).filter { $0.button && $0.text == "Try Again" }
    check("folders that couldn't be read can be asked for again", again.count == 2, "\(spoken(f.host).map(\.text))")
    f.relay.folders = tops
    again.last?.press()
    f.settle()
    check("and then they are there", spoken(f.host).contains { $0.button && $0.text == "Second" } && spoken(f.host).filter { $0.text == "Try Again" }.count == 1)
    NotificationCenter.default.post(name: .shuttleRefresh, object: nil)
    until { f.settle(0.1); return !spoken(f.host).contains { $0.text == "Try Again" } && f.stores.sourceTree.isLoaded("/seedbox") }
    check("Refresh asks for them too", !spoken(f.host).contains { $0.text == "Try Again" } && f.stores.sourceTree.isLoaded("/seedbox"), "\(spoken(f.host).map(\.text)) \(f.stores.sourceTree.isLoaded("/seedbox"))")

    // MARK: Escape, while typing
    let k = Stage { $0.stockTransfers() }, escape: (String?) -> Void = { key("\u{1B}", 53, in: k.host, field: $0); k.settle() }
    k.stores.search.active = true
    k.settle()
    let fields = k.views(NSTextField.self).filter(\.isEditable).map { $0.placeholderString ?? "" }
    escape(fields.first)
    check("Escape closes the search from its field", fields.count == 1 && !k.stores.search.active, "\(fields)")
    k.stores.search.query = "example"
    wait { await k.stores.search.run() }
    k.stores.search.active = true
    k.settle()
    escape(nil)
    check("but keeps what it found, which may have taken a while", !k.stores.search.active && !k.stores.search.results.isEmpty)
    spoken(k.host).last { $0.text == "Type a path" }?.press()
    k.settle()
    let typed = k.views(NSTextField.self).filter(\.isEditable)
    escape(typed.first?.placeholderString)
    check("and puts the path back", typed.count == 1 && !k.views(NSTextField.self).contains(where: \.isEditable), "\(typed.map(\.stringValue))")
    k.stores.dest.filter = "example"
    k.settle()
    escape("Filter")
    check("and clears the filter", k.stores.dest.filter.isEmpty && !k.views(NSTextField.self).contains(where: \.isEditable))

    // MARK: Reset Layout
    let ours = { UserDefaults.standard.dictionaryRepresentation().keys.filter { $0.hasPrefix("shuttle.table.") || $0.hasPrefix("shuttle.SplitLayout.") } }
    for side in ["source", "dest"] {
        UserDefaults.standard.set([300.0], forKey: "shuttle.table.widths.\(side)")
        UserDefaults.standard.set("x", forKey: "shuttle.table.columns.\(side)")
    }
    NotificationCenter.default.post(name: .shuttleResetLayout, object: nil)
    check("Reset Layout forgets the dividers and every column", ours().isEmpty, "\(ours())")

    let copying = FileTags.Tag(label: "Movies - Staying", kind: "movies", category: nil, place: "", inherited: false, automatic: false,
                               show: nil, showName: nil, showFolder: nil, status: "Copying to the NAS")
    let mark = spoken(Question(CategoryMark(tag: copying, percent: 64)).host).map(\.text)
    check("the mark reads as words", mark == ["Copying 64%, Movies - Staying"], "\(mark)")
    Stage.forget()
}
