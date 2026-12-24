import SwiftUI

@MainActor func drawStorage() async {
    let tera: Int64 = 1_000_000_000_000, giga: Int64 = 1_000_000_000
    func automatic(free: Int64, plan: Int64?) -> AutomaticModel {
        let model = AutomaticModel(), quota = plan.map { ",\"quotaBytes\":\($0)" } ?? ""
        model.overview = try! JSONDecoder().decode(AutoOverview.self, from: Data(#"{"version":"1","following":[],"upcoming":[],"seedbox":{"torrents":[]},"blocked":[],"transfers":[],"health":{"seedboxLogin":true,"seedboxBlocked":false,"sonarr":true,"freeBytes":\#(free)\#(quota)}}"#.utf8))
        return model
    }
    func page(_ model: NasModel, _ automatic: AutomaticModel) -> some View {
        ZStack { StorageView(model: model, automatic: automatic); NasDialogHost(model: model) }
    }

    let seedbox = automatic(free: 599 * giga, plan: 750 * giga)
    let (_, plain) = await stocked { $0.trashNow = NasTrash(days: 30, off: "", items: []) }
    await draw("storage") { page(plain, seedbox) }

    let now = Date().timeIntervalSince1970
    func item(_ name: String, _ state: String, folder: Bool = true, why: String = "", bytes: Int64) -> NasTrashed {
        let from = "/queue/Disk2/movies-automated/\(name)"
        return NasTrashed(title: name, from: from, folder: folder ? "/queue/Disk2/magnet-trash/\(name) #1" : nil, state: state, at: now, until: state == "in" ? now + 25 * 86_400 : nil, why: why, bytes: bytes)
    }
    let (fake, full) = await stocked {
        $0.trashNow = NasTrash(days: 30, off: "", items: [
            item("Old Example (1998)", "in", bytes: 43 * giga), item("Leaving Example (2011)", "moving", folder: false, why: "someone is watching on Plex", bytes: 21 * giga),
            item("Stuck Sample (2004)", "stopped", why: "Stuck Sample.mkv is not as it was when you put it in the Trash", bytes: 12 * giga),
            item("Wanted Again (2016)", "going back", bytes: 30 * giga), item("Last Sample (2013)", "deleting", why: "it is deleted once nobody is watching on Plex", bytes: 9 * giga),
            item("Playing Sample (2019)", "not moved", folder: false, why: "it is playing now", bytes: 17 * giga)])
    }
    await draw("storage-trash", height: 1000) { page(full, seedbox) }

    let (_, odd) = await stocked {
        $0.volumes = [Made.disk("Disk2", size: 16 * tera, free: 30 * giga, episodes: 48 * giga, movies: 9 * tera, shows: 4_600 * giga, visiting: 1_870 * giga, other: 500 * giga),
                      Made.disk("Disk3", size: 4 * tera, free: 900 * giga, episodes: nil, movies: 1_900 * giga, shows: 700 * giga, visiting: 400 * giga, other: 100 * giga),
                      Made.disk("Media", size: 0, free: 0)]
        $0.trashNow = NasTrash(days: 30, off: "", items: [])
    }
    odd.said = .no("The goal didn\u{2019}t change: the NAS is busy")
    await draw("storage-over") { page(odd, automatic(free: 1_200 * giga, plan: nil)) }

    /// Disk2 over its goal by this much, with a dialog open.
    func over(_ bytes: Int64, goal: Int = 90, _ ask: (NasModel) async -> Void) async -> NasModel {
        let (_, model) = await stocked {
            $0.volumes[1] = Made.disk("Disk2", size: tera, free: Int64(100 - goal) * 10 * giga - bytes, goal: goal, movies: 400 * giga, shows: 250 * giga, visiting: 120 * giga,
                                      other: Int64(goal) * 10 * giga + bytes - 770 * giga)
            $0.trashNow = NasTrash(days: 30, off: "", items: [])
            for i in $0.titles.indices { $0.titles[i] = $0.titles[i].on("/queue/Disk2") }
            $0.weekNow = NasWeek(stage: "ask", leaving: [Made.line(1, of: $0.titles.first { !$0.stays && $0.keep == nil }!)], asked: [])
        }
        await ask(model)
        return model
    }
    let enough = await over(40 * giga) { $0.asking = .room($0.volumes![1]) }
    await draw("ask-room") { page(enough, seedbox) }
    let staying = await over(180 * giga, goal: 80) { $0.asking = .room($0.volumes![1]) }
    await draw("ask-room-staying") { page(staying, seedbox) }
    let keep = await over(95 * giga) { model in await model.keep(model.notLeaving.first { !$0.stays && $0.keep == nil }!) }
    await draw("ask-keep") { page(keep, seedbox) }
    fake.trashAnswers = [.ask(confirm: "one", bytes: 43 * giga, title: "Old Example (1998)")]
    await full.askDelete(full.trash!.items[0])
    await draw("ask-delete") { page(full, seedbox) }
}

extension NasTitle {
    fileprivate func on(_ volume: String) -> NasTitle {
        NasTitle(id: id, folders: folders, kind: kind, title: title, year: year, edition: edition, home: home, volume: volume, size: size, made: made, keep: keep, poster: poster, since: since, last: last)
    }
}
