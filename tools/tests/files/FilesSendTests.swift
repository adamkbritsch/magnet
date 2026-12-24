import AppKit
import SwiftUI

// The line between the sides and the transfers: what is sent, where to, and when it can't be.

@MainActor
func testFilesSend() {
    let film = Entry(name: "Some.Film.2020.mkv", path: "/seedbox/downloads/Some.Film.2020.mkv", isDir: false, size: 8_900_000_000, mtime: nil)
    let old = Entry(name: "Old Example (2014)", path: "/queue/Media/Movies/Old Example (2014)", isDir: true, size: nil, mtime: nil)
    check("nothing chosen, it waits", SendLine.state(chosen: [Entry](), canSend: false, replacing: nil) == .waiting)
    check("something chosen and a folder to send it to, it is ready", SendLine.state(chosen: [film], canSend: true, replacing: nil) == .ready)
    check("chosen, but the right shows only the volumes: it waits", SendLine.state(chosen: [film], canSend: false, replacing: nil) == .waiting)
    check("something to be replaced comes before all of it", [[], [film]].allSatisfy { SendLine.state(chosen: $0, canSend: false, replacing: old) == .replacing(old.name) })

    func line(_ s: Stage) -> (words: [String], buttons: [String]) {
        let part = s.stores.splits.split(FilesLayout.keys[0])!.splitViewItems[1].viewController.view
        return (spoken(part).map(\.text), spoken(part).filter(\.button).map(\.text))
    }
    let s = Stage(), dest = s.stores.dest
    check("waiting, it says what to do, and has no button", line(s).words.contains("Select something on the left to send it") && line(s).buttons.isEmpty, "\(line(s))")
    check("it already says where", line(s).words.contains("into Media / Movies, 1.4 TB free"), "\(line(s))")
    let chosen = "/seedbox/downloads/Movies/Placeholder.2023.1080p.WEB-DL.H264.mkv"
    s.stores.seedbox.selection = [chosen]
    s.settle()
    check("ready, it names it and has the one button", line(s).words.contains((chosen as NSString).lastPathComponent) && line(s).buttons == ["Send to NAS"], "\(line(s))")
    wait { await dest.go(to: "/queue") }
    s.settle()
    check("with only volumes on the right it says what is missing", line(s).words.contains("Open the folder it should go into on the right first") && line(s).buttons.isEmpty, "\(line(s))")
    wait { await dest.go(to: "/queue/Media/Movies") }

    // MARK: What is sent has a name that is taken
    func question() -> NSView? { s.settle(1); return NSApp.windows.last { "\(type(of: $0))".contains("Sheet") }?.contentView }
    func asked() -> [Spoken] { question().map { spoken($0) } ?? [] }
    func press(_ words: String) { asked().first { $0.text == words }?.press() }
    func says(_ name: String) -> Bool { asked().contains { $0.text == "\u{201C}\(name)\u{201D} is already there" } }
    let name = (chosen as NSString).lastPathComponent, both = ConflictAction.rename.label(inside: false)
    s.relay.taken = [name, "Other.mkv"]
    spoken(s.host).first { $0.text == "Send to NAS" }?.press()
    check("it is asked about", says(name) && s.relay.sent.count == 1, "\(asked().map(\.text)) \(s.relay.sent)")
    press(both)
    check("both can\u{2019}t be kept under the same name", asked().contains { $0.text == both } && !asked().contains { $0.text == "Continue" }, "\(asked().map(\.text))")
    if let q = question() { write("Other.mkv", in: q) }
    press("Continue")
    check("another name that is taken too is asked about, by that name", says("Other.mkv") && s.relay.sent.last == ["src": chosen, "dest_dir": "/queue/Media/Movies", "dest_name": "Other.mkv"],
          "\(asked().map(\.text).prefix(3)) \(s.relay.sent)")
    press("Continue")
    s.settle(1)
    check("the answer is about that name", s.relay.sent.last?["dest_name"] == "Other.mkv" && s.relay.sent.last?["on_conflict"] == "overwrite_size_or_newer" && s.relay.sent.count == 3, "\(s.relay.sent)")
    s.relay.taken = []

    // MARK: Renamed while it is on its way
    let busy = Stage { $0.stockTransfers() }, going = busy.stores.store.active.first
    check("what is on its way is known by where it goes", going != nil && busy.stores.store.arriving(going!.src, into: going!.destDir) == going
          && busy.stores.store.arriving(going!.src, into: "/queue/Second") == nil && busy.stores.store.arriving("/seedbox/a", into: going!.destDir) == nil)

    // MARK: This Mac
    let here = NSTemporaryDirectory() + "files-send-\(ProcessInfo.processInfo.processIdentifier)"
    try? FileManager.default.createDirectory(atPath: here + "/a.mkv", withIntermediateDirectories: true)
    var stopped = false
    if case .stop = LocalTransfers.decide(.overwriteSizeOrNewer, target: here + "/a.mkv", incoming: 1) { stopped = true }
    check("a file never takes the place of a folder on this Mac", stopped)
    if case .proceed(let to) = LocalTransfers.decide(.rename, target: here + "/a.mkv", incoming: 1) { check("beside it, it gets another name", to != here + "/a.mkv", to) }
    try? FileManager.default.removeItem(atPath: here)

    dest.replacing = old
    s.settle()
    check("while something is to be replaced nothing can be sent, only that be stopped", line(s).buttons == ["Cancel"]
          && line(s).words.contains("Right-click what should take its place. Sending waits until then."), "\(line(s))")
    s.stores.splits.toggle(FilesLayout.keys[0], pane: FilesLayout.queue, animated: false)
    s.settle()
    check("also with the transfers hidden, and as high as ever", line(s).buttons == ["Cancel"] && s.parts(FilesLayout.keys[0])[1].height == FilesLayout.send, "\(line(s))")
    spoken(s.stores.splits.split(FilesLayout.keys[0])!.splitViewItems[1].viewController.view).first { $0.text == "Cancel" }?.press()
    s.settle()
    check("Cancel ends it, and what was chosen can be sent again", dest.replacing == nil && line(s).buttons == ["Send to NAS"], "\(line(s))")
    dest.replacing = old
    wait { await dest.go(to: "/queue/Second") }
    check("it survives a look into another folder", dest.replacing == old)
    wait { await dest.switchTo(s.stores.store.macBackend) }
    check("but not another place: what it names isn't there", dest.replacing == nil)

    func low(_ free: Int64?) -> Bool { SendLine.low(free) }
    check("less than 20 GB free needs the owner", low(19_999_999_999) && !low(20_000_000_000) && !low(nil))
    Stage.forget()
}
