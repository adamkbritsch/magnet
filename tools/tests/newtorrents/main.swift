import Foundation

// The new-torrent question: which torrents it asks about, and how its selection
// behaves as more arrive while it is open.

var failures = 0
func check(_ name: String, _ cond: Bool, _ detail: @autoclosure () -> String = "") {
    if cond { print("  PASS  \(name)") } else { failures += 1; print("  FAIL  \(name)   \(detail())") }
}

func t(_ name: String, category: String = "", added: Int, size: Int64 = 1000, state: String = "downloading") -> [String: Any] {
    ["name": name, "category": category, "added_on": NSNumber(value: added), "size": NSNumber(value: size),
     "progress": NSNumber(value: 0.25), "state": state]
}

// MARK: - Which torrents are asked about

let seedbox: [String: [String: Any]] = [
    "old": t("Already there", added: 90),
    "tv": t("Automatic's", category: "TV", added: 120),
    "new": t("Fresh", added: 150),
    "left": t("Left alone", added: 160),
    "meta": t("Magnet", added: 170, size: 0, state: "metaDL"),
]
let waiting = NewTorrentQueue.waiting(seedbox, since: 100, settled: ["left"])
let names = Set(waiting.map(\.hash))
check("a torrent added with no category is asked about", names.contains("new"))
check("one still fetching its details is asked about too", names.contains("meta"))
check("what was on the seedbox before Magnet first looked is not", !names.contains("old"))
check("a torrent that came with a category (Automatic's) is not", !names.contains("tv"))
check("one left without a category on purpose is not asked again", !names.contains("left"))
check("a magnet without its details yet says so",
      waiting.first { $0.hash == "meta" }?.fetchingMetadata == true)

// MARK: - Selection as torrents arrive

var q = NewTorrentQueue()
let a = NewTorrentQueue.Row(hash: "a", name: "A", size: 1, progress: 0, state: "downloading", addedOn: 10)
let b = NewTorrentQueue.Row(hash: "b", name: "B", size: 1, progress: 0, state: "downloading", addedOn: 20)
let c = NewTorrentQueue.Row(hash: "c", name: "C", size: 1, progress: 0, state: "downloading", addedOn: 30)

let first = q.update([a])
check("the first torrent is new and selected, so one click answers it", first == ["a"] && q.selected == ["a"])
q.update([b, a])
check("more added while it is open join the list, oldest first", q.rows.map(\.hash) == ["a", "b"])
check("and are selected while everything already was", q.selected == ["a", "b"] && q.allSelected)
q.selected = ["a"]
q.update([a, b, c])
check("after picking some out by hand, a newcomer is not slipped into the selection",
      q.selected == ["a"] && q.rows.count == 3)
q.update([a, c])
check("a torrent gone from qBittorrent (or categorised there) leaves the list", q.rows.map(\.hash) == ["a", "c"])
q.selected = ["a", "c"]
q.remove(["a", "c"])
check("answered ones leave the list and the selection", q.rows.isEmpty && q.selected.isEmpty)
let again = q.update([b])
check("with the list empty, the next one is selected again", again == ["b"] && q.selected == ["b"])
check("an unchanged list reports nothing new", q.update([b]).isEmpty)
q.update([b, c])
q.selected = ["c"]
q.remove(["c"])                         // c given its own category; b was unticked
check("a lone torrent left over is the one acted on, ticked or not", q.selected == ["b"])
q.update([b, a])
q.selected = []
q.update([b])
check("so is one left when the others leave qBittorrent", q.selected == ["b"])

// MARK: - qBittorrent's categories

let cats = NewTorrentQueue.categories(Data("""
{"Videos":{"name":"Videos","savePath":""},"TV":{"name":"TV","savePath":""},
 "Audiobooks":{"name":"Audiobooks","savePath":""},"Movies":{"name":"Movies","savePath":""},
 "VR Videos":{"name":"VR Videos","savePath":""}}
""".utf8))
check("categories are read from qBittorrent, in order",
      cats == ["Audiobooks", "Movies", "TV", "Videos", "VR Videos"], "\(cats)")
check("Seeding is never offered: the NAS puts torrents there itself",
      !NewTorrentQueue.categories(Data(#"{"Seeding":{"name":"Seeding"},"TV":{"name":"TV"}}"#.utf8)).contains("Seeding"))
check("an unreadable answer gives no categories", NewTorrentQueue.categories(Data("nope".utf8)).isEmpty)

// MARK: - Replacing something on the NAS (the row's right-click)

let model = NewTorrents()
var told: [(String, String?)] = []
model.tellNAS = { hash, target in
    told.append((hash, target))
    return target?.hasSuffix("Gone.mkv") == true ? "Gone.mkv is not on the NAS" : nil
}
let old = NASReplacement(path: "/queue/Media/Movies/Old.mkv", isDir: false)
let refused = await model.replace("a", with: NASReplacement(path: "/queue/Media/Movies/Gone.mkv", isDir: false))
check("the NAS saying no is passed on, and the row shows nothing", refused != nil && model.replacing["a"] == nil)
let accepted = await model.replace("a", with: old)
check("what the NAS accepted shows on the row",
      accepted == nil && model.replacing["a"] == old && told.last?.1 == old.path)
_ = await model.replace("a", with: nil)
check("taking it back tells the NAS and clears the row",
      model.replacing["a"] == nil && told.count == 3 && told.last?.1 == nil)
check("the item is named by its own name", old.name == "Old.mkv")
let unwired = NewTorrents()
check("with no way to the NAS it says so rather than pretending",
      await unwired.replace("a", with: old) != nil && unwired.replacing.isEmpty)

print(failures == 0 ? "newtorrents: all passed" : "newtorrents: \(failures) FAILED")
exit(failures == 0 ? 0 : 1)
