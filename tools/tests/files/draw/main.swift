import AppKit
import SwiftUI

// Files as pictures, against the stand-in the tests use, light and dark.

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
let only = CommandLine.arguments.count > 2 ? CommandLine.arguments[2] : ""
NSApplication.shared.setActivationPolicy(.prohibited)

/// Writes `<name>-light.png` and `<name>-dark.png`, of the page as `change` leaves it.
@MainActor func draw(_ name: String, width: CGFloat = 880, height: CGFloat = 680, right: String = "/queue/Media/Movies", chrome: FilesChrome = FilesChrome(),
                     relay: (FakeRelay) -> Void = { $0.stockTransfers() }, _ change: (Stage) -> Void = { _ in }) {
    guard only.isEmpty || name.contains(only) else { return }
    for dark in [false, true] {
        stockCategories()
        let stage = Stage(width: width, height: height, dark: dark, right: right, chrome: chrome, relay)
        change(stage)
        stage.settle()
        let file = "\(name)-\(dark ? "dark" : "light").png"
        try! stage.picture().representation(using: .png, properties: [:])!.write(to: folder.appendingPathComponent(file))
        print(file)
    }
    Stage.forget()
}

@MainActor func toggle(_ s: Stage, _ split: Int, _ part: Int) { s.stores.splits.toggle(FilesLayout.keys[split], pane: part, animated: false) }

MainActor.assumeIsolated {
    drawQuestions()
    draw("files")
    draw("files-narrow", width: 700, height: 640) { $0.stores.seedbox.selection = ["/seedbox/downloads/Movies/Placeholder.2023.1080p.WEB-DL.H264.mkv"] }
    draw("files-replacing") { s in
        s.stores.dest.replacing = s.stores.dest.entries.first
        s.stores.seedbox.selection = ["/seedbox/downloads/Movies/Placeholder.2023.1080p.WEB-DL.H264.mkv"]
    }
    draw("files-failed") { s in
        let transfers = s.stores.splits.split(FilesLayout.keys[0])!.splitViewItems[FilesLayout.queue].viewController.view
        spoken(transfers).first { $0.button && $0.text.hasPrefix("Failed transfers") }?.press()
    }
    draw("files-trees") { toggle($0, 2, FilesLayout.tree); toggle($0, 3, FilesLayout.tree); $0.stores.dest.filter = "example" }
    draw("files-trees-failed") { s in
        (s.relay.folders["/queue"], s.relay.folders["/seedbox"]) = (nil, nil)
        toggle(s, 2, FilesLayout.tree); toggle(s, 3, FilesLayout.tree)
    }
    draw("files-search") { s in
        s.stores.sourceFavorites.add(Entry(name: "Example.Movie.2018.2160p.WEB-DL.DV.H265", path: "/seedbox/downloads/Movies/Example.Movie.2018.2160p.WEB-DL.DV.H265", isDir: true, size: nil, mtime: nil))
        s.stores.sourceFavorites.add(Entry(name: "Audiobooks", path: "/seedbox/downloads/Audiobooks", isDir: true, size: nil, mtime: nil))
        s.stores.sourceFavorites.active = true
        (s.stores.search.active, s.stores.search.query) = (true, "example")
        wait { await s.stores.search.run() }
    }
    draw("files-dropping", right: "/queue/Media") { s in
        guard let (info, over) = s.hold([3], from: 0, onto: 2) else { return }
        for v in over where v.draggingEntered(info) != [] { _ = v.draggingUpdated(info) }
    }
    draw("files-away") { s in
        s.relay.away = true
        wait { await s.stores.store.refreshStatus() }
    }
    draw("files-said") { $0.stores.store.show("Placeholder.2023.1080p.WEB-DL.H264.mkv is queued", isError: false) }
    draw("files-said-failed") { $0.stores.store.show("Can\u{2019}t rename Placeholder.2023.1080p.WEB-DL.H264.mkv: that name is taken", isError: true) }
    draw("files-empty", right: "/queue/Media/Odd") { $0.stores.seedbox.filter = "nothing" }
}
