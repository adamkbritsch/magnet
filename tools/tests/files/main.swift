import AppKit
import SwiftUI

// Files (what was Shuttle) inside Magnet, and the window's qBittorrent look: the
// one-time copy of Shuttle's settings, and the palette read from qBittorrent's CSS.

var failures = 0
func check(_ name: String, _ cond: Bool, _ detail: @autoclosure () -> String = "") {
    if cond { print("  PASS  \(name)") } else { failures += 1; print("  FAIL  \(name)   \(detail())") }
}

// MARK: - Shuttle's settings, copied once

func scratch(_ tag: String) -> (UserDefaults, String) {
    let name = "magnet-tests-\(tag)-\(ProcessInfo.processInfo.processIdentifier)"
    return (UserDefaults(suiteName: name)!, name)
}

let (old, oldName) = scratch("shuttle")
let (new, newName) = scratch("magnet")
old.set("http://relay.example:8789", forKey: "relay.base")
old.set("/queue/Media/TV", forKey: "browse.path.dest")
old.set(Data([1, 2, 3]), forKey: "SplitLayout.main.rows")
old.set("left alone", forKey: "NSWindow Frame ShuttleMainWindow")
new.set("/already/here", forKey: "shuttle.browse.path.dest")

let copied = ShuttleMigration.runOnce(into: new, from: old)
check("copies what Shuttle had", copied == 2, "copied \(copied)")
check("under a shuttle. prefix", new.string(forKey: "shuttle.relay.base") == "http://relay.example:8789")
check("binary layouts come across intact", new.data(forKey: "shuttle.SplitLayout.main.rows") == Data([1, 2, 3]))
check("never overwrites a value Magnet already has",
      new.string(forKey: "shuttle.browse.path.dest") == "/already/here")
check("leaves Shuttle's own window frame behind",
      new.object(forKey: "shuttle.NSWindow Frame ShuttleMainWindow") == nil)
check("leaves the standalone app's settings untouched",
      old.string(forKey: "relay.base") == "http://relay.example:8789")
old.set("http://changed.example:8789", forKey: "relay.base")
check("runs once only", ShuttleMigration.runOnce(into: new, from: old) == 0
      && new.string(forKey: "shuttle.relay.base") == "http://relay.example:8789")
let (fresh, freshName) = scratch("fresh")
check("with nowhere to copy from, nothing is copied and nothing is marked done",
      ShuttleMigration.runOnce(into: fresh, from: nil) == 0 && !fresh.bool(forKey: ShuttleMigration.doneKey))
for n in [oldName, newName, freshName] { UserDefaults.standard.removePersistentDomain(forName: n) }

// MARK: - qBittorrent's palette

func rgb(_ c: NSColor) -> [Int] {
    let s = c.usingColorSpace(.sRGB)!
    return [s.redComponent, s.greenComponent, s.blueComponent].map { Int(($0 * 255).rounded()) }
}
check("hsl(210 65% 55%) is the WebUI's light accent, rgb(66,140,215)",
      rgb(Theme.hsl(210, 65, 55)) == [66, 140, 215], "\(rgb(Theme.hsl(210, 65, 55)))")
check("hsl(26 80% 60%) is its orange hover, rgb(235,142,71)",
      rgb(Theme.hsl(26, 80, 60)) == [235, 142, 71], "\(rgb(Theme.hsl(26, 80, 60)))")
check("hsl(0 0% 25%) is its dark chrome, rgb(64,64,64)", rgb(Theme.hsl(0, 0, 25)) == [64, 64, 64])
check("hsl(0 0% 7%) is its dark list background, rgb(18,18,18)", rgb(Theme.hsl(0, 0, 7)) == [18, 18, 18])

func resolved(_ ns: NSColor, _ look: NSAppearance.Name) -> [Int] {
    var out: [Int] = []
    NSAppearance(named: look)!.performAsCurrentDrawingAppearance { out = rgb(ns) }
    return out
}
check("chrome follows the appearance like the WebUI's .dark class",
      resolved(Theme.chromeNS, .aqua) == [240, 240, 240] && resolved(Theme.chromeNS, .darkAqua) == [64, 64, 64],
      "\(resolved(Theme.chromeNS, .aqua)) \(resolved(Theme.chromeNS, .darkAqua))")

// The WebUI's rule: orange under the pointer, blue once chosen, hover winning.
check("hover is orange", QBFill.background(hovering: true, selected: false) == Theme.hover)
check("selected is blue", QBFill.background(hovering: false, selected: true) == Theme.accent)
check("hover wins over selected, as on a selected row", QBFill.background(hovering: true, selected: true) == Theme.hover)
check("text goes white on either", QBFill.foreground(hovering: true, selected: false) == .white
      && QBFill.foreground(hovering: false, selected: true) == .white)
check("a disabled control ignores the pointer",
      QBFill.background(hovering: true, selected: false, enabled: false) == .clear)

// The relay's manifest, byte for byte as it answers: what every download to this
// Mac starts from. It once failed to decode for every file, so nothing came down.
let relayManifest = #"{"path": "/queue/_scratch/bulk", "is_dir": true, "files": [{"rel": "Ep 01.mkv", "size": 1}, {"rel": "Ep 02.mkv", "size": 1}], "bytes": 2}"#
let m = Manifest.from(Data(relayManifest.utf8))
check("the relay's manifest decodes", m != nil)
check("a folder's manifest lists its files", m?.isDir == true && m?.files.map(\.rel) == ["Ep 01.mkv", "Ep 02.mkv"] && m?.bytes == 2)
let oneFile = #"{"path": "/queue/Movies/A.mkv", "is_dir": false, "files": [{"rel": "A.mkv", "size": 88246893816}], "bytes": 88246893816}"#
check("a single big file's manifest decodes", Manifest.from(Data(oneFile.utf8))?.files.first?.size == 88246893816)

// Files following qBittorrent: what each change in qBittorrent's feed means for Files.
MainActor.assumeIsolated {
    let files: (String) -> String? = { QBWatcher.shared.filesPath($0) }
    check("qBittorrent's downloads are Files' seedbox downloads",
          files("/downloads/tv-sonarr/Show.S01E01") == "/seedbox/downloads/tv-sonarr/Show.S01E01")
    check("a path Files cannot see is left out", files("/somewhere/else/x") == nil)
    func t(_ state: String, _ p: Double, _ path: String = "/downloads/Show", size: Int64 = 100) -> QBTorrent {
        QBTorrent(name: "Show", state: state, progress: p, contentPath: path, size: size)
    }
    func diff(_ old: [String: QBTorrent], _ new: [String: QBTorrent]) -> [SeedboxLink.Change] {
        QBDiff.changes(old: old, new: new, files: files).changes
    }
    check("a torrent added appears", diff([:], ["a": t("downloading", 0)]) == [.appeared("/seedbox/downloads/Show")])
    check("a torrent removed is removed", diff(["a": t("uploading", 1)], [:]) == [.removed("/seedbox/downloads/Show")])
    check("downloading to seeding is finished",
          diff(["a": t("downloading", 0.99)], ["a": t("stalledUP", 1)]) == [.finished("/seedbox/downloads/Show")])
    check("renamed or moved is a move", diff(["a": t("uploading", 1)], ["a": t("uploading", 1, "/downloads/tv/Show")])
          == [.moved(from: "/seedbox/downloads/Show", to: "/seedbox/downloads/tv/Show")])
    check("its files arriving is a change", diff(["a": t("metaDL", 0, size: 0)], ["a": t("downloading", 0)])
          == [.changed("/seedbox/downloads/Show")])
    check("every 5% is a change", diff(["a": t("downloading", 0.12)], ["a": t("downloading", 0.16)])
          == [.changed("/seedbox/downloads/Show")])
    check("less than that is not", diff(["a": t("downloading", 0.11)], ["a": t("downloading", 0.13)]).isEmpty)
    check("a seeding torrent's state changes are not Files' news",
          diff(["a": t("uploading", 1)], ["a": t("stoppedUP", 1)]).isEmpty)
    let problem = QBDiff.changes(old: ["a": t("downloading", 0.5)], new: ["a": t("missingFiles", 0.5)], files: files)
    check("missing files is said", problem.messages.first?.text == "qBittorrent: Show is missing its files"
          && problem.messages.first?.isError == true)
    check("a progress change is not structural", !SeedboxLink.Change.changed("/x").structural)

    let link = SeedboxLink.shared
    link.publish([], torrents: [.init(hash: "h", name: "Show", path: "/seedbox/downloads/Show", finished: false)])
    check("a file inside a torrent belongs to it", link.torrent(owning: "/seedbox/downloads/Show/ep.mkv.!qB")?.hash == "h")
    check("only its own path is the torrent itself", link.torrent(at: "/seedbox/downloads/Show/ep.mkv") == nil
          && link.torrent(at: "/seedbox/downloads/Show")?.hash == "h")
    check("a neighbour with a longer name is not part of it", link.torrent(owning: "/seedbox/downloads/Show2") == nil)
    check("a pane showing the folder, its parent or inside it is touched",
          SeedboxLink.touches("/seedbox/downloads", "/seedbox/downloads/Show")
          && SeedboxLink.touches("/seedbox/downloads/Show", "/seedbox/downloads/Show")
          && SeedboxLink.touches("/seedbox/downloads/Show/Sub", "/seedbox/downloads/Show")
          && !SeedboxLink.touches("/seedbox/downloads/Other", "/seedbox/downloads/Show"))
    let before = link.batch.seq
    link.publish([], torrents: [])
    check("a quiet pass publishes nothing", link.batch.seq == before)
}

print(failures == 0 ? "\nfiles: all passed" : "\nfiles: \(failures) FAILED")
exit(failures == 0 ? 0 : 1)
