import AppKit
import SwiftUI

// What Files asks before it does something: the words, and that every question has a way out.

@MainActor
func testFilesAsk() {
    let film = Entry(name: "Some.Film.2020.mkv", path: "/queue/Media/Movies/Some.Film.2020.mkv", isDir: false, size: 8_900_000_000, mtime: nil)
    let folder = Entry(name: "Some Show", path: "/queue/Media/TV-Shows/Some Show", isDir: true, size: nil, mtime: nil)
    func stat(_ files: Int, _ bytes: Int64, dir: Bool = true) -> StatResult { .init(path: "/x", isDir: dir, files: files, bytes: bytes) }
    let sure = "This can\u{2019}t be undone."

    // MARK: Deleting
    var d = FilesAsk.delete([film], stat: nil, where: "Media / Movies", note: nil)
    check("before the count is there nothing can be deleted", d == ("Delete \u{201C}Some.Film.2020.mkv\u{201D}?", "Checking what is there\u{2026}", false), "\(d)")
    d = FilesAsk.delete([film], stat: stat(1, 8_900_000_000, dir: false), where: "Media / Movies", note: nil)
    check("one file", d == ("Delete \u{201C}Some.Film.2020.mkv\u{201D}?", "8.9 GB, in Media / Movies. " + sure, true), "\(d)")
    d = FilesAsk.delete([folder], stat: stat(47, 22_400_000_000), where: "Media / TV-Shows", note: nil)
    check("a folder says how many files are in it", d.text == "47 files, 22.4 GB, in Media / TV-Shows. " + sure, d.text)
    d = FilesAsk.delete([film, folder], stat: stat(48, 31_300_000_000), where: "Media", note: "2 torrents are removed from qBittorrent too.")
    check("several, and what else goes", d == ("Delete 2 items?", "48 files, 31.3 GB, in Media. 2 torrents are removed from qBittorrent too. " + sure, true), "\(d)")

    let far = Entry(name: "Another.mkv", path: "/queue/Second/Another.mkv", isDir: false, size: 1, mtime: nil)
    check("where they are, when that is one place", FilesAsk.place([film, film]) == "Media / Movies" && FilesAsk.place([film, far]) == "")
    d = FilesAsk.delete([film, far], stat: stat(2, 9_000_000_000), where: FilesAsk.place([film, far]), note: nil)
    check("things from two folders aren\u{2019}t said to be in one", d.text == "2 files, 9.0 GB. " + sure || d.text == "2 files, 9 GB. " + sure, d.text)
    let mine = Entry(name: "Notes.txt", path: "/tmp/Notes.txt", isDir: false, size: 1, mtime: nil)
    d = FilesAsk.delete([mine], stat: stat(1, 8000, dir: false), where: "", note: nil)
    check("on this Mac it only goes to the Trash", d.text == "8 KB. It goes to the Trash.", d.text)
    d = FilesAsk.delete([mine, mine], stat: stat(2, 8000, dir: false), where: "", note: nil)
    check("several too", d.text == "2 files, 8 KB. They go to the Trash.", d.text)
    check("the top of a side has a name too", FilesWords.spot("/seedbox") == "the seedbox" && FilesWords.spot("/queue") == "the NAS"
          && FilesWords.spot("/queue/Media") == "Media" && FilesWords.spot("/") == "this Mac", FilesWords.spot("/"))

    // MARK: Moving
    func move(_ items: [Entry], _ to: String, same: Bool? = true) -> String { FilesAsk.move(items, to: to, from: "/queue/Media/Movies", sameVolume: same) }
    check("where it already is", move([film], "/queue/Media/Movies") == "It\u{2019}s already here." && move([film, film], "/queue/Media/Movies") == "They\u{2019}re already here.")
    check("on the same volume", move([film], "/queue/Media/Archive") == "Same volume, so it only takes a moment.")
    check("on another one", move([film, film], "/queue/Second", same: false)
          == "That\u{2019}s another volume, so they\u{2019}re copied there and the originals go once the copies check out.")
    check("one thing to another one", move([film], "/queue/Second", same: false)
          == "That\u{2019}s another volume, so it\u{2019}s copied there and the original goes once the copy checks out.")
    check("where there are no volumes, nothing about them", move([film], "/x", same: nil) == "")

    // MARK: Already there
    let one = Conflict(path: "Some.Film.2020.mkv", srcSize: 8_900_000_000, srcMtime: 1_766_000_000, destSize: 4_100_000_000, destMtime: 1_760_000_000)
    func clash(_ n: Int, cut: Bool = false) -> String {
        FilesAsk.clash(.init(destName: "Some.Film.2020.mkv", conflicts: Array(repeating: one, count: n), truncated: cut), where: "Media / Movies")
    }
    check("one name is taken", clash(1) == "In Media / Movies.", clash(1))
    check("several are", clash(3) == "3 files in Media / Movies have the same names.", clash(3))
    check("and when not all were looked at, at least so many", clash(500, cut: true) == "At least 500 files in Media / Movies have the same names."
          && clash(1, cut: true) == "At least 1 file in Media / Movies has the same name.", clash(1, cut: true))

    let inside = Conflict(path: "Season 1/E01.mkv", srcSize: 2, srcMtime: 2, destSize: 1, destMtime: 1)
    let part = FilesAsk.clash(.init(destName: "Some Show", conflicts: [inside], truncated: false), where: "Media / TV-Shows")
    check("one file of a folder is said to be one", part == "1 file in Media / TV-Shows has the same name.", part)
    check("then each answer is about those files, not about the whole folder",
          ConflictAction.skip.label(inside: true) == "Leave those as they are and send the rest" && ConflictAction.skip.label(inside: false) == "Leave what is there and skip the new one"
          && ConflictAction.overwrite.label(inside: true) == "Replace each one" && ConflictAction.rename.label(inside: true) == "Keep both, the new folder gets another name")
    check("and no answer says that nothing is sent when the rest is", !ConflictAction.skip.detail(inside: true).contains("nothing"), ConflictAction.skip.detail(inside: true))
    check("a folder on this Mac is asked about the same way", ConflictReport(destName: "a", conflicts: [one], truncated: false, folder: true).inside
          && !ConflictReport(destName: one.path, conflicts: [one], truncated: false).inside)
    let heard = spoken(Question(ConflictSheet(report: .init(destName: "Some Show", conflicts: [inside], truncated: false), sourceName: "Some Show", place: "Media", onCancel: {}, onConfirm: { _, _, _ in })).host).map(\.text)
    check("the dialog says so", heard.contains("Leave those as they are and send the rest"), "\(heard)")

    // A copy sent under another name whose name is taken there too.
    let waits = PendingConflict(src: "/seedbox/downloads/Movies/a.mkv", destDir: "/queue/Media/Movies", report: .init(destName: "b.mkv", conflicts: [one], truncated: false),
                                remaining: [], destName: "b.mkv")
    check("whatever is answered, it keeps the name it was given", waits.name(.overwrite, "") == "b.mkv" && waits.name(.skip, "") == "b.mkv" && waits.name(.rename, "c.mkv") == "c.mkv")
    check("one without a name of its own goes under its old one", PendingConflict(src: "a", destDir: "b", report: waits.report, remaining: []).name(.overwrite, "") == nil)

    // MARK: The way out
    var closed = 0, sent = 0
    let out = { closed += 1 }, yes = { sent += 1 }
    let two = [film, folder], show = FileTags.Candidate(tvdbId: 1, title: "Some Show", year: 2019, network: "A Network", overview: "People in a town.")
    let job = try! Wire.decoder.decode(Job.self, from: JSONSerialization.data(withJSONObject: FakeRelay.job(41, "done", "Sample.mkv")))
    let nas = RelayBackend(kind: .nas, api: RelayAPI(base: "http://relay.invalid:8789", token: "t"))
    let dialogs: [(String, AnyView, String)] = [
        ("Delete", AnyView(DeleteSheet(items: two, stat: stat(48, 31_300_000_000), place: "Media", onCancel: out, onConfirm: yes)), "Delete"),
        ("New Folder", AnyView(NewFolderSheet(place: "Media", name: .constant("New"), onCancel: out, onConfirm: { _ in yes() })), "Create"),
        ("Rename", AnyView(RenameSheet(entry: film, name: .constant("Another.mkv"), onCancel: out, onConfirm: { _ in yes() })), "Rename"),
        ("Rename on the way", AnyView(RenameSheet(entry: film, name: .constant("Another.mkv"), arriving: "Media / Movies", onCancel: out, onConfirm: { _ in yes() })), "Send with This Name"),
        ("Rename several", AnyView(BulkRenameSheet(items: two, existingNames: [], listingTruncated: false, spec: { var s = BulkRenameSpec(); s.find = "Some"; s.replace = "One"; return s }(),
                                                   onCancel: out, onApply: { _ in yes() })), "Rename 2"),
        ("Move", AnyView(MoveToFolderSheet(items: two, backend: nas, path: "/queue/Media/Archive", folders: [folder], loading: false, origin: "/queue/Media/Movies",
                                           newName: .constant(""), chosen: .constant(nil), onNavigate: { _ in }, onCancel: out, onConfirm: yes)), "Move Here"),
        ("Moved onto a name", AnyView(MoveClashSheet(name: film.name, place: "Media / Movies", rename: .constant("Another.mkv"), onCancel: out, onOverwrite: {}, onRename: yes)), "Move In As\u{2026}"),
        ("Already there", AnyView(ConflictSheet(report: .init(destName: film.name, conflicts: [one], truncated: false), sourceName: film.name, place: "Media / Movies",
                                                onCancel: out, onConfirm: { _, _, _ in yes() })), "Continue"),
        ("Replace", AnyView(ReplaceSheet(target: folder, source: film, targetStat: stat(10, 9_000_000_000), sourceStat: nil, onCancel: out, onConfirm: yes)), "Replace"),
        ("Category", AnyView(CategorySheet(title: "Move \u{201C}Some Show\u{201D} into TV?", text: "It moves.", onCancel: out, onConfirm: yes)), "Move"),
        ("Verify", AnyView(VerifySheet(job: job, result: nil, busy: true, close: out)), ""),
        ("Log", AnyView(LogSheet(job: job, text: "one\ntwo", close: out)), ""),
        ("Which show", AnyView(ShowPickerSheet(picking: .init(name: "Some Show", folder: nil, candidates: [show]), chosen: 1, onPick: { _ in yes() }, onCancel: out)), "Follow")]
    for (name, view, go) in dialogs {
        let asked = Question(view)
        func buttons() -> [Spoken] { asked.buttons }
        (closed, sent) = (0, 0)
        buttons().first { $0.text == "Close" }?.press()
        check("\(name) has an X, which only closes it", closed == 1 && sent == 0, "\(buttons().map(\.text))")
        if go.isEmpty { check("\(name) has nothing to answer", buttons().map(\.text) == ["Close"], "\(buttons().map(\.text))"); continue }
        buttons().first { $0.text == "Cancel" }?.press()
        check("Cancel does the same", closed == 2 && sent == 0, "\(buttons().map(\.text))")
        buttons().last?.press()
        check("and its last button is \u{201C}\(go)\u{201D}", buttons().last?.text == go && sent == 1 && closed == 2, "\(buttons().map(\.text))")
        check("it fits a small screen", asked.host.fittingSize.height <= 640 && asked.host.fittingSize.width <= 560, "\(asked.host.fittingSize)")
    }

    // MARK: Where a move may go
    func picker(_ path: String, name: String = "", chosen: String? = nil, folders: [Entry] = []) -> [String] {
        let sheet = MoveToFolderSheet(items: [film], backend: nas, path: path, folders: folders, loading: false, origin: "/queue/Media/Movies",
                                      newName: .constant(name), chosen: .constant(chosen), onNavigate: { _ in }, onCancel: {}, onConfirm: {})
        return Question(sheet).buttons.map(\.text)
    }
    let here = Entry(name: "Movies", path: "/queue/Media/Movies", isDir: true, size: nil, mtime: nil)
    check("where it already is there is nothing to press", picker("/queue/Media/Movies").last == "Cancel", "\(picker("/queue/Media/Movies"))")
    check("also when that folder is chosen from the one over it", picker("/queue/Media", chosen: here.path, folders: [here]).last == "Cancel")
    check("or typed", picker("/queue/Media", name: "Movies", folders: [here]).last == "Cancel")
    check("a name that can\u{2019}t be used moves nothing", picker("/queue/Media", name: "a/b").last == "Cancel", "\(picker("/queue/Media", name: "a/b"))")
    check("among the volumes one has to be chosen", picker("/queue").last == "Cancel" && picker("/queue", chosen: "/queue/Second").last == "Move")
    check("a new folder is made on the way", picker("/queue/Media", name: "New").last == "Create and Move")

    let counting = Question(ReplaceSheet(target: folder, source: film, targetStat: nil, sourceStat: nil, onCancel: {}, onConfirm: {}))
    check("Replace waits for the count, and says so", counting.buttons.last?.text == "Cancel" && spoken(counting.host).contains { $0.text.contains("Checking what is there") },
          "\(spoken(counting.host).map(\.text))")

    func cancel(_ view: some View) -> NSRect { Question(view).buttons.first { $0.text == "Cancel" }?.frame ?? .zero }
    func deleting(_ stat: StatResult?) -> NSRect { cancel(DeleteSheet(items: two, stat: stat, place: "Media", onCancel: {}, onConfirm: {})) }
    check("Delete never comes up where Cancel stood", deleting(nil).minX == deleting(stat(48, 31_300_000_000)).minX && deleting(nil).minX > 0, "\(deleting(nil))")
    func naming(_ name: String) -> NSRect { cancel(NewFolderSheet(place: "Media", name: .constant(name), onCancel: {}, onConfirm: { _ in })) }
    check("where only a name is missing, Cancel stands at the edge", naming("").minX > naming("New").minX, "\(naming("")) \(naming("New"))")

    func onto(_ name: String) -> [Spoken] {
        Question(MoveClashSheet(name: film.name, place: "Media", rename: .constant(name), onCancel: {}, onOverwrite: {}, onRename: {})).buttons
    }
    let taken = onto(film.name), fresh = onto("Another.mkv")
    let stands = [taken, fresh].map { b in b.first { $0.text == "Replace" }?.frame ?? .zero }
    check("Replace stays in its place, away from the others", stands[0] == stands[1] && stands[0].minX < 60 && stands[0].width > 0, "\(stands)")
    check("the other answer comes once there is another name", taken.last?.text == "Cancel" && fresh.last?.text == "Move In As\u{2026}", "\(taken.map(\.text))")
    func over(_ target: Entry) -> String {
        spoken(Question(ReplaceSheet(target: target, source: target, targetStat: stat(3, 1), sourceStat: nil, onCancel: {}, onConfirm: {})).host).map(\.text).joined(separator: " ")
    }
    check("a folder over one of the same name leaves its other files", over(folder).contains("Nothing is deleted afterwards."), over(folder))
    check("a file over its own is just that", over(film).contains("written over the old one") && !over(film).contains("Nothing is deleted"), over(film))

    // MARK: The keyboard
    var escaped = 0, returned = 0
    let create = Question(NewFolderSheet(place: "Media", name: .constant("New"), onCancel: { escaped += 1 }, onConfirm: { _ in returned += 1 }))
    create.type("\r", 36)
    check("Return answers, once, also while typing", returned == 1 && escaped == 0, "\(returned) \(escaped)")
    create.type("\u{1B}", 53)
    check("Escape closes", returned == 1 && escaped == 1, "\(returned) \(escaped)")
    (escaped, returned) = (0, 0)
    let nothing = Question(NewFolderSheet(place: "Media", name: .constant(" "), onCancel: { escaped += 1 }, onConfirm: { _ in returned += 1 }))
    nothing.type("\r", 36)
    check("Return does nothing while there is no answer", returned == 0 && escaped == 0 && nothing.buttons.last?.text == "Cancel")
    let gone = Question(DeleteSheet(items: two, stat: stat(48, 31_300_000_000), place: "Media", onCancel: { escaped += 1 }, onConfirm: { returned += 1 }))
    gone.type("\r", 36)
    check("and never deletes", returned == 0 && escaped == 0)
    gone.type("\u{1B}", 53)
    check("where Escape closes too", returned == 0 && escaped == 1, "\(returned) \(escaped)")
}
