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
check("Hidden is not offered for a new torrent: one with no category has nothing to be copied as",
      !NewTorrentQueue.categories(Data(#"{"Hidden":{"name":"Hidden"},"TV":{"name":"TV"}}"#.utf8)).contains("Hidden"))
check("magnet-check is not offered as a category: the NAS's link checks use it",
      !NewTorrentQueue.categories(Data(#"{"magnet-check":{"name":"magnet-check"},"TV":{"name":"TV"}}"#.utf8)).contains("magnet-check"))
check("an unreadable answer gives no categories", NewTorrentQueue.categories(Data("nope".utf8)).isEmpty)
let automated = NewTorrentQueue.categories(Data("""
{"TV":{"name":"TV","savePath":""},"tv-automated":{"name":"tv-automated","savePath":""},
 "Movies":{"name":"Movies","savePath":""},"movies-automated":{"name":"movies-automated","savePath":""}}
""".utf8))
check("the automated categories are offered, each right after its own: they are chosen by hand",
      automated == ["Movies", "movies-automated", "TV", "tv-automated"], "\(automated)")

// MARK: - Replacing something on the NAS (the row's right-click)

let model = NewTorrents()
var told: [(String, String?)] = []
var modes: [String] = []
model.tellNAS = { hash, target, mode in
    told.append((hash, target))
    modes.append(mode)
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

var fromNAS = NASReplacement(path: "/queue/Media/Movies/Old.mkv", isDir: false, status: "waiting")
check("a decision waiting for its torrent says so, and can be taken back",
      fromNAS.summary.contains("when it finishes") && fromNAS.canTakeBack)
fromNAS.status = "copying"
check("once its copy starts it says so, and can no longer be taken back",
      fromNAS.summary.contains("now") && !fromNAS.canTakeBack)
fromNAS.status = "done"
check("done reads as done", fromNAS.summary.hasPrefix("Replaced") && !fromNAS.canTakeBack)
var pooled = NASReplacement(path: "/queue/Media/Movies/Film.2011.mkv", isDir: false, mode: "beside",
                            together: "/queue/Media/Movies/Film (2011)")
check("keeping both says where the two go", pooled.summary.contains("\u{201C}Film (2011)\u{201D}")
      && pooled.summary.contains("Film.2011.mkv") && pooled.canTakeBack && !pooled.summary.contains("Replace"))
pooled.status = "done"
check("kept both and done reads as done", pooled.summary.hasPrefix("In \u{201C}Film (2011)\u{201D}"))
_ = await model.replace("b", with: pooled)
check("keeping both is told to the NAS as such", modes.last == "beside" && told.last?.1 == pooled.path)

// MARK: - After a category: a lookalike already on the NAS

let categorized = NewTorrentQueue.waiting(["film": t("Film", category: "Movies", added: 150)], since: 100, settled: [],
                                          asking: ["film"])
check("one given a category but asked about a lookalike stays on the list", categorized.map(\.hash) == ["film"])
var askingQueue = NewTorrentQueue()
askingQueue.update(categorized, asking: ["film"])
check("a lone row asking about the NAS is not ticked, so Cancel can't delete it", askingQueue.selected.isEmpty)
askingQueue.update(categorized + NewTorrentQueue.waiting(["new": t("New", added: 160)], since: 100, settled: []),
                   asking: ["film"])
check("a row asking about the NAS stays unticked beside one that is ticked", askingQueue.selected == ["new"])
check("one given a category and not asked about leaves it",
      NewTorrentQueue.waiting(["film": t("Film", category: "Movies", added: 150)], since: 100, settled: []).isEmpty)
let two = [NASLookalike(path: "/queue/Media/Movies/Film (2011)", name: "Film (2011)", isDir: true, files: 3, bytes: 9),
           NASLookalike(path: "/queue/Media/Movies/Film.2011.mkv", name: "Film.2011.mkv", isDir: false, files: 1, bytes: 8)]
var question = LookalikeQuestion(category: "Movies", found: two)
check("the best lookalike is the one offered first", question.pick.name == "Film (2011)")
question.chosen = 1
check("choosing another changes what Replace names", question.pick.name == "Film.2011.mkv"
      && question.pick.folder == "/queue/Media/Movies")
let loose = NASLookalike(path: "/queue/Media/Movies/Film.2011.mkv", name: "Film.2011.mkv", isDir: false, files: 1,
                         bytes: 8, together: "/queue/Media/Movies/Film (2011)")
let filmFolder = NASLookalike(path: "/queue/Media/Movies/Film (2011)", name: "Film (2011)", isDir: true, files: 3,
                              bytes: 9, together: "/queue/Media/Movies/Film (2011)")
let episode = NASLookalike(path: "/queue/Media/TV/Show/Season 01/Show.S01E02.mkv", name: "Show.S01E02.mkv",
                           isDir: false, files: 1, bytes: 1, together: "/queue/Media/TV/Show/Season 01")
check("Keep Both on a loose film names the folder they move into",
      loose.keepBoth.contains("\u{201C}Film (2011)\u{201D}") && loose.keepBoth.contains("folder of their own"))
check("Keep Both on a film folder adds to it", filmFolder.keepBoth.contains("adds this to \u{201C}Film (2011)\u{201D}"))
check("Keep Both on an episode puts it beside it in its season", episode.keepBoth.contains("\u{201C}Season 01\u{201D}"))

// MARK: - What a category is called

MainActor.assumeIsolated {
    let suite = "magnet-category-names-\(getpid())"
    let store = UserDefaults(suiteName: suite)!
    defer { store.removePersistentDomain(forName: suite) }
    let names = CategoryNames(defaults: store)
    check("without word from the NAS a category goes by its own name", names.shown("movies-automated") == "movies-automated")
    names.take([(name: "Movies", label: "Movies - Staying"), (name: "movies-automated", label: "Movies - Visiting"),
                (name: "Audiobooks", label: nil), (name: "Games", label: " "), (name: "Books", label: "Books")])
    check("then by the NAS's words", names.shown("movies-automated") == "Movies\u{00A0}- Visiting"
          && names.shown("Movies") == "Movies\u{00A0}- Staying", names.shown("Movies"))
    check("one it has no words for keeps its name", ["Audiobooks", "Games", "Books", "Seeding"].allSatisfy { names.shown($0) == $0 })
    check("the names are there at the next launch, before the NAS answers",
          CategoryNames(defaults: store).shown("Movies") == "Movies\u{00A0}- Staying")
    names.take([(name: "Movies", label: "Movies")])
    check("each answer is the whole list", names.shown("Movies") == "Movies" && names.shown("movies-automated") == "movies-automated"
          && CategoryNames(defaults: store).labels.isEmpty)
}

print(failures == 0 ? "newtorrents: all passed" : "newtorrents: \(failures) FAILED")
exit(failures == 0 ? 0 : 1)
