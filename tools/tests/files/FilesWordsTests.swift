import Foundation

// Every line of text in Files that depends on a size, a date, a folder or a transfer.

@MainActor
func testFilesWords() {
    var utc = Calendar(identifier: .gregorian)
    utc.timeZone = TimeZone(identifier: "UTC")!
    func at(_ y: Int, _ mo: Int, _ d: Int, _ h: Int, _ mi: Int) -> Double {
        utc.date(from: DateComponents(year: y, month: mo, day: d, hour: h, minute: mi))!.timeIntervalSince1970
    }
    func same(_ name: String, _ got: String, _ want: String) { check(name, got == want, "got \(got.debugDescription), not \(want.debugDescription)") }
    let now = Date(timeIntervalSince1970: at(2026, 12, 22, 23, 24))

    // MARK: Sizes count in thousands, as Finder's do
    for (n, want) in [(0, "0 KB"), (9, "1 KB"), (90_000, "90 KB"), (310_000_000, "310 MB"), (8_900_000_000, "8.9 GB"),
                      (43_000_000_000, "43 GB"), (41_240_000_000, "41.2 GB"), (99_960_000_000, "100 GB"), (116_400_000_000, "116 GB"),
                      (1_400_000_000_000, "1.4 TB"), (999_999_999, "1 GB"), (999_600, "1 MB"), (999_499_999_999, "999 GB")] as [(Int64, String)] {
        same("\(n) bytes are \(want)", FilesWords.size(n), want)
        same("and everywhere else in the app too", humanBytes(n), want)
    }

    // MARK: Dates
    func changed(_ t: Double?) -> String { FilesWords.changed(t, now: now, calendar: utc) }
    func full(_ t: Double?) -> String { FilesWords.changedInFull(t, now: now, calendar: utc) }
    same("changed today: the time", changed(at(2026, 12, 22, 19, 48)), "7:48 PM")
    same("changed this year: the day", changed(at(2026, 12, 20, 9, 0)), "Dec 20")
    same("changed in another year: the month", changed(at(2025, 2, 11, 10, 15)), "Feb 2025")
    same("no date, no words", changed(nil), "")
    same("in full, this year", full(at(2026, 12, 22, 19, 48)), "December 22, 7:48 PM")
    same("in full, another year", full(at(2025, 2, 11, 10, 15)), "February 11, 2025, 10:15 AM")
    same("in full, no date", full(nil), "")

    // MARK: Folders
    check("a path's parts, each with where it leads",
          FilesWords.crumbs("/queue/Media/Movies", root: "/queue")
              == [Crumb(name: "Media", path: "/queue/Media"), Crumb(name: "Movies", path: "/queue/Media/Movies")])
    check("the top has none", FilesWords.crumbs("/queue", root: "/queue").isEmpty && FilesWords.crumbs("/", root: "/").isEmpty)
    check("a folder beside the root is read from the disk's top",
          FilesWords.crumbs("/queue-old/x", root: "/queue") == [Crumb(name: "queue-old", path: "/queue-old"), Crumb(name: "x", path: "/queue-old/x")])
    check("on a Mac the root is the disk itself",
          FilesWords.crumbs("/Volumes/Stick", root: "/") == [Crumb(name: "Volumes", path: "/Volumes"), Crumb(name: "Stick", path: "/Volumes/Stick")])
    same("a place in words", FilesWords.place("/queue/Media/Movies", root: "/queue"), "Media / Movies")

    // MARK: Under a list
    same("folders and files", FilesWords.footer(folders: 2, files: 5, bytes: 116_000_000_000), "2 folders and 5 files, 116 GB")
    same("only folders: no size", FilesWords.footer(folders: 6, files: 0, bytes: 0), "6 folders")
    same("only one file", FilesWords.footer(folders: 0, files: 1, bytes: 9_000_000), "1 file, 9 MB")
    same("one of each", FilesWords.footer(folders: 1, files: 1, bytes: 9_000_000), "1 folder and 1 file, 9 MB")
    same("nothing there: the list itself says so", FilesWords.footer(folders: 0, files: 0, bytes: 0), "")

    same("a folder too long to list whole", FilesWords.cut(shown: 5000, of: 17_008), "The first 5,000 of 17,008")

    func file(_ name: String, _ size: Int64?) -> Entry { Entry(name: name, path: "/seedbox/downloads/\(name)", isDir: false, size: size, mtime: nil) }
    let folder = Entry(name: "Some Show", path: "/seedbox/downloads/Some Show", isDir: true, size: nil, mtime: nil)
    let film = file("Some.Film.2020.mkv", 8_900_000_000)
    same("two files chosen", FilesWords.chosen([file("a", 5_000_000_000), file("b", 7_000_000_000)]), "2 selected, 12 GB")
    same("a folder's size isn't known, so neither is the sum", FilesWords.chosen([film, folder]), "2 selected")

    // MARK: Time left
    for (s, want) in [(0, ""), (-1, ""), (40, "less than a minute left"), (60, "1 minute left"), (180, "3 minutes left"), (3600, "1 hour left"),
                      (5400, "1 hour 30 minutes left"), (7260, "2 hours 1 minute left")] {
        same("\(s) seconds: \(want.isEmpty ? "nothing" : want)", FilesWords.left(s), want)
    }

    // MARK: What is sent, and where
    let tb: Int64 = 1_400_000_000_000
    func send(_ items: [Entry], free: Int64? = 1_400_000_000_000, ready: Bool = true) -> (title: String, detail: String) {
        FilesWords.send(items, into: "Media / Movies", free: free, ready: ready)
    }
    check("nothing chosen", send([]) == ("Select something on the left to send it", "into Media / Movies, 1.4 TB free"), "\(send([]))")
    check("one file, with what it takes", send([film]) == ("Some.Film.2020.mkv", "into Media / Movies, takes 8.9 GB, 1.4 TB free"), "\(send([film]))")
    check("a folder's size isn't known", send([folder]) == ("Some Show", "into Media / Movies, 1.4 TB free"), "\(send([folder]))")
    check("several files", send([film, film]) == ("2 items", "into Media / Movies, takes 17.8 GB, 1.4 TB free"), "\(send([film, film]))")
    check("several, one a folder", send([film, film, folder]) == ("3 items", "into Media / Movies, 1.4 TB free"), "\(send([film, film, folder]))")
    check("free space not known", send([film], free: nil) == ("Some.Film.2020.mkv", "into Media / Movies, takes 8.9 GB"), "\(send([film], free: nil))")
    check("no folder open on the right", send([film], free: tb, ready: false)
          == ("Some.Film.2020.mkv", "Open the folder it should go into on the right first"), "\(send([film], ready: false))")

    // MARK: A transfer's line
    func job(_ state: String, percent: Double = 64.4, done: Int64 = 27_700_000_000, total: Int64 = 43_000_000_000, speed: Double = 84_000_000,
             eta: Int = 180, files: (Int, Int) = (0, 1), error: String? = nil, note: String? = nil, keep: Bool? = nil, id: Int = 7) -> Job {
        var j = try! Wire.decoder.decode(Job.self, from: JSONSerialization.data(withJSONObject: [
            "id": id, "state": state, "is_dir": files.1 > 1, "src": "/seedbox/downloads/A", "dest_dir": "/queue/Media/Movies", "dest_name": "A",
            "bytes_done": done, "bytes_total": total, "percent": percent, "speed": speed, "eta": eta, "files_done": files.0,
            "files_total": files.1, "error": error as Any? ?? NSNull(), "dest_preexisted": false]))
        (j.nasNote, j.nasKeep) = (note, keep)
        return j
    }
    let move = NASMove.idBase + 1
    same("under way", job("running").progressText, "64% of 43 GB, 84 MB/s, 3 minutes left")
    same("under way, several files", job("running", files: (2, 10)).progressText, "64% of 43 GB, 84 MB/s, 3 minutes left, file 2 of 10")
    same("no speed yet, no time left", job("running", speed: 0, eta: -1).progressText, "64% of 43 GB")
    same("almost there is not there", job("running", percent: 99.97, speed: 0, eta: 0).progressText, "99% of 43 GB")
    same("nothing counted yet", job("running", percent: 0, done: 0, total: 0, speed: 0, eta: -1).progressText, "Starting")
    same("on the NAS, with its note", job("running", speed: 0, eta: 0, note: "waiting for Plex to finish streaming", id: move).progressText,
         "64% of 43 GB, waiting for Plex to finish streaming")
    same("copied", job("done", done: 43_000_000_000).progressText, "Copied 43 GB")
    same("moved on the NAS", job("done", done: 43_000_000_000, id: move).progressText, "Moved 43 GB")
    same("copied on the NAS, with its note", job("done", done: 43_000_000_000, note: "the original is still there", keep: true, id: move).progressText,
         "Copied 43 GB, the original is still there")
    same("stopped", job("cancelled", percent: 35.2).progressText, "Stopped at 35%")
    same("failed: the relay's own reason", job("failed", error: "No space left").progressText, "No space left")
    same("failed without a reason", job("failed").progressText, "Failed")
    same("waiting its turn", job("queued").progressText, "Queued")
}
