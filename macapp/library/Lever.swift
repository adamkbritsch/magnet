import Foundation

/// The small actions beside a title or a line of the week's list.
enum Lever: String, CaseIterable, Identifiable {
    case keep, stopKeeping, letGo, keepIt, takeOff, stop, again, episodes, trash, lookAgain, getItNow

    var id: String { rawValue }

    var title: String {
        switch self {
        case .keep: return "Keep"
        case .stopKeeping: return "Stop Keeping"
        case .letGo: return "Let It Leave"
        case .keepIt: return "Keep It"
        case .takeOff: return "Take Off the List"
        case .stop: return "Stop"
        case .again: return "Do It Again"
        case .episodes: return "Episodes\u{2026}"
        case .trash: return "Move to Trash\u{2026}"
        case .lookAgain: return "Look Again"
        case .getItNow: return "Get It Now"
        }
    }
}

extension NasWords {
    /// `stays`: the title has a copy in the owner's own folder, so only a yes to this very line lets it leave.
    static func levers(_ line: NasLine, stays: Bool = false) -> [Lever] {
        switch line.state {
        case "asked": return [.letGo, .keepIt]
        case "listed" where stays: return [.letGo, line.by == "you" ? .takeOff : .keepIt]
        case "listed": return [line.by == "you" ? .takeOff : .keep]
        case "agreed": return [.stop]
        default: return []
        }
    }
}

extension NasModel {
    /// Those that can be used now.
    func levers(_ line: NasLine) -> [Lever] {
        NasWords.levers(line, stays: title(in: line.folder)?.stays == true).filter { canLeave || $0 != .letGo }
    }
}
