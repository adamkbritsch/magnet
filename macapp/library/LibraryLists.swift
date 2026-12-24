import Foundation

/// What a word of Library shows: films, then shows.
struct Shelf: Equatable { let films: [NasTitle], shows: [NasTitle] }

enum LibraryLists {
    /// The words this NAS has something for.
    static func words(_ has: Set<NasPart>) -> [LibraryTab] { LibraryTab.allCases.filter { $0 != .offloaded || has.contains(.departed) } }

    static func shelf(_ all: [NasTitle], tab: LibraryTab, find: String) -> Shelf {
        let shown = all.filter { t in
            switch tab {
            case .all: return named(t.title, find)
            case .staying: return t.stays && named(t.title, find)
            case .visiting: return !t.stays && named(t.title, find)
            case .offloaded: return false
            }
        }
        return Shelf(films: shown.filter(\.film), shows: shown.filter { !$0.film })
    }

    static func gone(_ all: [NasGone], find: String) -> [NasGone] { all.filter { named($0.title, find) } }

    static func counts(_ all: [NasTitle], gone: Int) -> [LibraryTab: Int] {
        let staying = all.filter(\.stays).count
        return [.all: all.count, .staying: staying, .visiting: all.count - staying, .offloaded: gone]
    }

    /// The word a title can be moved to by hand; nil when it can't be moved, or is on its way already.
    static func way(_ t: NasTitle, line: NasLine? = nil) -> LibraryTab? {
        // "keeping" is the owner's own Keep, while the files still wait for their move. And the NAS moves none that lies in several folders.
        if t.made || t.folders.count > 1 || (t.stays ? t.moved : t.keep?.why == "keeping") || ["agreed", "moving", "going"].contains(line?.state) { return nil }
        return t.stays ? .visiting : .staying
    }

    /// Whether this word can take this title.
    static func takes(_ tab: LibraryTab, _ t: NasTitle) -> Bool { way(t) == tab }

    private static func named(_ name: String, _ find: String) -> Bool {
        let find = find.trimmingCharacters(in: .whitespaces)
        return find.isEmpty || name.range(of: find, options: [.caseInsensitive, .diacriticInsensitive]) != nil
    }
}
