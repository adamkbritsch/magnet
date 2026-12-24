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
    draw("files")
    draw("files-narrow", width: 700, height: 640)
    draw("files-trees") { toggle($0, 2, FilesLayout.tree); toggle($0, 3, FilesLayout.tree); $0.stores.dest.filter = "example" }
    draw("files-search", right: "/queue") { $0.stores.search.active = true; $0.stores.sourceFavorites.active = true }
}
