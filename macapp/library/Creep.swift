import Foundation

/// Which title has its action out: the one under the mouse. When the mouse leaves it for no other title, the action
/// stays while the mouse is near, and for a moment after that.
struct Creep {
    static let near = 34.0, wait = 0.5

    private var out: String?
    /// Since when the mouse is away from it.
    private var away: TimeInterval?

    /// It has to be asked again even if the mouse doesn't move.
    var waits: Bool { away != nil }

    mutating func mouse(_ p: CGPoint?, over frames: [String: CGRect], at time: TimeInterval) -> String? {
        if let p, let over = frames.first(where: { $0.value.contains(p) })?.key {
            (out, away) = (over, nil)
        } else if let p, let frame = out.flatMap({ frames[$0] }), Self.distance(p, frame) <= Self.near {
            away = nil
        } else if out != nil {
            let since = away ?? time
            (out, away) = time - since < Self.wait ? (out, since) : (nil, nil)
        }
        return out
    }

    private static func distance(_ p: CGPoint, _ r: CGRect) -> Double {
        hypot(max(r.minX - p.x, 0, p.x - r.maxX), max(r.minY - p.y, 0, p.y - r.maxY))
    }
}

/// The mouse over the wall of posters, taken once for all of them.
@MainActor
final class WallMouse: ObservableObject {
    @Published private(set) var out: String?
    /// Where the titles on screen are, by id.
    var places: [String: CGRect] = [:]
    private var creep = Creep()
    private var at: CGPoint?
    private var again: Task<Void, Never>?

    /// nil: it isn't over the wall.
    func moved(to p: CGPoint?) {
        at = p
        look()
    }

    private func look() {
        let now = creep.mouse(at, over: places, at: ProcessInfo.processInfo.systemUptime)
        if now != out { out = now }
        guard creep.waits, again == nil else { return }
        again = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(100))
            self?.again = nil
            self?.look()
        }
    }
}
