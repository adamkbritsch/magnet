import Foundation

extension LibraryTab {
    var title: String { rawValue.capitalized }
    /// The action under a title that this word can take.
    var moveHere: String { "Move to \(title)" }
}

extension NasWords {
    static let libraryFilms = "Movies", libraryShows = "TV Shows"
    static let libraryFind = "Find a title"
    static let libraryMade = "You made this one, so it always stays"

    /// What the chosen word means, on the line under the words.
    static func library(_ tab: LibraryTab, canLeave: Bool = true) -> String? {
        switch tab {
        case .all: return nil
        case .staying: return "They never leave without your yes. Drag one onto Visiting to \(canLeave ? "let it leave" : "move it there")."
        case .visiting: return "Here for now\(canLeave ? ": they can leave when Magnet needs the room" : ""). The ones you move here yourself stay for at least a month."
        case .offloaded: return "What left the NAS, the newest first."
        }
    }

    static func libraryEmpty(_ tab: LibraryTab, find: String, canLeave: Bool = true) -> String {
        let find = find.trimmingCharacters(in: .whitespaces)
        if !find.isEmpty { return "Nothing here has \u{201C}\(find)\u{201D} in its name." }
        switch tab {
        case .all: return "There are no movies or shows on the NAS yet."
        case .staying: return "Nothing is staying. Drag a title here from Visiting to keep it."
        case .visiting: return "Nothing is visiting. Drag a title here from Staying to \(canLeave ? "let it leave" : "move it")."
        case .offloaded: return "Nothing left yet."
        }
    }

    /// The line under a title. In Staying it goes without saying that it stays, so there the year takes its place.
    static func under(_ t: NasTitle, tab: LibraryTab, line: NasLine?, stage: String, now: Date = Date(), calendar: Calendar = .current) -> Mark {
        let mark = mark(t, line: line, stage: stage, now: now, calendar: calendar)
        if tab == .staying, mark == Mark(text: "Stays"), let year = t.year { return Mark(text: String(year)) }
        return mark
    }

    static func left(_ gone: NasGone, now: Date = Date(), calendar: Calendar = .current) -> String {
        "Left " + day(at: gone.at, now: now, calendar: calendar)
    }

    static func offloaded(_ gone: NasGone, now: Date = Date(), calendar: Calendar = .current) -> String {
        "Offloaded on \(day(at: gone.at, now: now, calendar: calendar))."
    }

    /// Why it left. The NAS has no words for what the owner moved to the Trash by hand.
    static func because(_ gone: NasGone) -> String {
        gone.why.isEmpty ? gone.by == "you" ? "You moved it to the Trash" : "It was on the week\u{2019}s list" : gone.why
    }

    /// What they took up together; "" unless the size of each is known.
    static func freed(_ gone: [NasGone]) -> String {
        let sizes = gone.compactMap(\.bytes)
        return sizes.isEmpty || sizes.count < gone.count ? "" : bytes(sizes.reduce(0, +))
    }

    /// Where a title that left stands when the Trash doesn't list it any more.
    static let goneNotTrashed = "The Trash doesn't list it any more."

    /// No folder begins like this, so that no title's id is the same.
    static func id(_ gone: NasGone) -> String { "gone \(gone.kind) \(gone.title) \(gone.year ?? 0) \(gone.at)" }
}
