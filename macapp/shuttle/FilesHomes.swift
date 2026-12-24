import Foundation

/// A title of the NAS's library in Files: a film or a show lies in one of two homes, where it stays or where it's visiting.
/// Its own folder changes homes by the NAS itself, which from then on knows what the owner wants; everything else is only moved.
extension FileTags {
    enum Way: Hashable { case keep(Bool), relay }

    /// Where the NAS last said it takes a title, by the folder its list had it in then.
    static var sent: [String: String] = [:]

    /// The NAS said yes to a title's other home, asked from here or from the title's page.
    static func took(_ folder: String, film: Bool, stays: Bool) {
        let homes = (shared.library?.categories ?? []).filter { $0.kind == (film ? "movies" : "tv") && $0.automated != stays }.flatMap(\.folders).filter { volume($0) == volume(folder) }
        // The way it came here by is over. Another folder of its name may lie there one day.
        sent = sent.filter { $0.value != folder || $0.key == folder }
        if homes.count == 1 { sent[folder] = (homes[0] as NSString).appendingPathComponent((folder as NSString).lastPathComponent) }
    }

    /// Where the NAS's list has a path. It follows a move up to half an hour later, and until then has the title in its old folder.
    static func listed(_ path: String) -> String {
        guard let (was, now) = sent.first(where: { (path == $1 || path.hasPrefix($1 + "/")) && FilesHooks.nasTitle?($0)?.id == $0 }), FilesHooks.nasTitle?(path) == nil else { return path }
        return was + path.dropFirst(now.count)
    }

    /// The title a path is, or is inside of.
    static func title(at path: String) -> FilesHooks.NasEntry? {
        let there = listed(path)
        guard let t = FilesHooks.nasTitle?(there) else { return nil }
        return there == path ? t : .init(id: sent[t.id] ?? path, film: t.film, stays: !t.stays, made: t.made, split: false)
    }

    static func way(for e: Entry, to c: Category) -> Way {
        guard let t = title(at: e.path), t.id == e.path, !t.split, c.kind == (t.film ? "movies" : "tv"), t.stays == c.automated,
              c.folders.filter({ volume($0) == volume(e.path) }).count == 1 else { return .relay }
        return .keep(!c.automated)
    }

    /// The same for the folder it is moved into, which is a home only when it is a category's own.
    static func way(for e: Entry, into folder: String) -> Way {
        guard volume(folder) == volume(e.path), let c = shared.library?.categories.first(where: { $0.folders.contains(folder) }) else { return .relay }
        return way(for: e, to: c)
    }

    /// The way once the NAS was asked. One that moves no titles leaves it to the relay, and a title that can't go now has its reason.
    static func settled(_ way: Way, for e: Entry, on backend: FileBackend) async -> Result<Way, Refusal> {
        guard case .keep(let stays) = way else { return .success(way) }
        if !stays, title(at: e.path)?.made == true { return .failure(Refusal(message: "You made \(e.name), so it always stays")) }
        // The NAS's list is behind, so what it would say of a move is about the old folder. The move itself gets the right answer.
        // Unless its own folder is still where the list has it: then this is another one, whose name kept the title from moving in.
        let was = listed(e.path)
        if was != e.path { return .success(await has((was as NSString).lastPathComponent, in: (was as NSString).deletingLastPathComponent, on: backend) == true ? .relay : way) }
        guard let why = await FilesHooks.canMoveNasTitle?(e.path) else { return .success(.relay) }
        return why.isEmpty ? .success(way) : .failure(Refusal(message: "\(e.name) can\u{2019}t move: \(why)"))
    }

    /// What a move into a folder says about their homes, when it is true of all of them, or why the NAS doesn't move them there.
    struct Home: Equatable { var says = "", can = true }

    static func home(_ items: [Entry], into folder: String, on backend: FileBackend) async -> Home {
        var ways: Set<Way> = []
        for e in items {
            switch await settled(way(for: e, into: folder), for: e, on: backend) {
            case .success(let way): ways.insert(way)
            case .failure(let no): return Home(says: no.message, can: false)
            }
        }
        guard ways.count == 1, case .keep(let stays)? = ways.first else { return Home() }
        return Home(says: stay(stays, items.count))
    }

    /// What the new home means, for the question before the move.
    static func stay(_ stays: Bool, _ count: Int = 1) -> String {
        stays ? (count == 1 ? "It stays" : "They stay") + " for good from then on."
            : "From then on " + (count == 1 ? "it\u{2019}s" : "they\u{2019}re") + " visiting, for at least a month."
    }

    /// What to say once the NAS took them all: its own answer, or how many there were.
    static func said(_ answers: [String], stays: Bool) -> String? {
        guard answers.count > 1 else { return answers.first }
        return stays ? "\(answers.count) titles stay from now on."
            : "\(answers.count) titles are moving to Visiting. They stay there for at least a month."
    }

    /// The NAS moves a folder when it gets to it: in a moment, or once nobody watches anything any more, which can take an evening.
    /// Whether it has come, and has left where it was: another one of its name could be there already.
    static func arrives(_ name: String, in folder: String, from old: String, on backend: FileBackend,
                        after pauses: [Double] = [1, 2, 3, 5, 10, 20, 40] + Array(repeating: 60, count: 10) + Array(repeating: 300, count: 70), while going: () -> Bool) async -> Bool {
        for pause in pauses {
            try? await Task.sleep(for: .seconds(pause))
            guard going() else { return false }
            if await has(name, in: folder, on: backend) == true, await has(name, in: old, on: backend) == false { return true }
        }
        return false
    }

    /// Whether a folder holds something of that name, or nil when it can't be read.
    private static func has(_ name: String, in folder: String, on backend: FileBackend) async -> Bool? {
        guard case .listing(let now) = await backend.browse(folder, limit: 5000) else { return nil }
        return now.entries.contains { $0.name == name }
    }

    // MARK: Its page

    /// The title's own page, or Automatic's page of a followed show the NAS's list doesn't have.
    enum Page: Equatable { case title(String, film: Bool), show(Int) }

    static func pageLabel(film: Bool) -> String { film ? "Show Movie Page" : "Show Page" }

    func page(for e: Entry, on kind: BackendKind) -> Page? {
        let show = tag(for: e, on: kind)?.show
        if let path = kind == .nas ? e.path : show?.folder, let t = Self.title(at: path) { return .title(path, film: t.film) }
        return show.map { .show($0.id) }
    }

    func open(_ page: Page) {
        switch page {
        case .title(let path, _): FilesHooks.showNasTitle?(Self.listed(path))
        case .show(let id): actions?.openShow(id)
        }
    }
}
