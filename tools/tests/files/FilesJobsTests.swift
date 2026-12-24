import AppKit
import SwiftUI

// The transfers under the two sides: what each row says, and what can be done with it.

@MainActor
func testFilesJobs() {
    func job(_ id: Int, _ state: String, more: [String: Any] = [:]) -> Job {
        try! Wire.decoder.decode(Job.self, from: JSONSerialization.data(withJSONObject: FakeRelay.job(id, state, "Sample.mkv", more: more)))
    }
    let soon = Date().timeIntervalSince1970 + 600, move = NASMove.idBase + 1
    let acts: [(String, Job, [JobAct])] = [
        ("one under way", job(1, "running"), [.log, .stop]), ("one waiting its turn", job(1, "queued"), [.stop]),
        ("one held back", job(1, "queued", more: ["not_before": soon]), [.startNow, .stop]),
        ("a failed one", job(1, "failed"), [.tryAgain, .log, .clear]), ("a stopped one", job(1, "cancelled"), [.log, .clear]),
        ("a finished one", job(1, "done"), [.verify, .log, .clear]),
        ("this Mac's own, under way", job(-1, "running"), [.stop]), ("this Mac's own, failed", job(-1, "failed"), [.tryAgain, .clear]),
        ("this Mac's own, finished", job(-1, "done"), [.clear]),
        ("a move on the NAS, under way", job(move, "running"), [.stop]), ("a failed move", job(move, "failed"), [.tryAgain, .clear]), ("a finished move", job(move, "done"), [.clear])]
    for (what, j, want) in acts { check("what can be done with \(what)", JobRow.acts(j) == want, "\(JobRow.acts(j))") }

    check("a row says which folder it goes to", FilesWords.place("/queue/Media/Movies") == "Media / Movies" && FilesWords.place("/seedbox/downloads/Movies") == "downloads / Movies")
    let home = NSHomeDirectory()
    check("also on this Mac", FilesWords.place(home + "/Downloads") == (home as NSString).lastPathComponent + " / Downloads", FilesWords.place(home + "/Downloads"))

    let s = Stage { $0.stockTransfers() }
    func part() -> NSView { s.stores.splits.split(FilesLayout.keys[0])!.splitViewItems[FilesLayout.queue].viewController.view }
    func all() -> [String] { spoken(part()).map(\.text) }
    func buttons() -> [String] { spoken(part()).filter(\.button).map(\.text) }
    func press(_ begins: String) { spoken(part()).first { $0.button && $0.text.hasPrefix(begins) }?.press(); s.settle() }
    check("the three lists are named at the top, with how many are in them", Array(buttons().prefix(3)) == ["Queued files, 2", "Failed transfers, 1", "Successful transfers, 2"], "\(buttons())")
    check("a transfer's name, how far it is and where to", ["Example.Movie.2018.2160p.WEB-DL.DV.H265", "64% of 43 GB, 84 MB/s, 3 minutes left", "to Media / Movies"].allSatisfy(all().contains), "\(all())")
    check("its number isn't in the way", !all().contains { $0.contains("j41") }, "\(all())")
    check("what can be done is in words", Array(buttons().dropFirst(3)) == ["Log", "Stop", "Stop"], "\(buttons())")
    press("Failed transfers")
    check("a failed one says why", all().contains("The seedbox closed the connection") && Array(buttons().dropFirst(3)) == ["Try Again", "Log", "Clear"], "\(all())")
    press("Successful transfers")
    check("a finished one what it was", all().contains("Copied 41.2 GB") && all().contains("to Media / TV-Shows"), "\(all())")

    let idle = Stage()
    func words(_ begins: String) -> [String] {
        let view = idle.stores.splits.split(FilesLayout.keys[0])!.splitViewItems[FilesLayout.queue].viewController.view
        spoken(view).first { $0.button && $0.text.hasPrefix(begins) }?.press()
        idle.settle()
        return spoken(view).filter { !$0.button }.map(\.text)
    }
    check("with nothing there it says so", words("Queued files") == ["Nothing is transferring.", "What you send shows up here."] && words("Failed transfers") == ["Nothing failed."]
          && words("Successful transfers") == ["Nothing finished yet."], "\(words("Queued files")) \(words("Failed transfers")) \(words("Successful transfers"))")
    Stage.forget()
}
