import Foundation

/// The title that is being dragged. SwiftUI doesn't say when a drag ends beside every place that takes it, so the
/// mouse button is watched instead.
@MainActor
final class TitleDrag: ObservableObject {
    @Published private(set) var held: NasTitle?
    private let pressed: () -> Bool

    init(pressed: @escaping () -> Bool) { self.pressed = pressed }

    func begin(_ t: NasTitle) { held = t }

    /// It was let go on a word that takes it.
    func drop() -> NasTitle? {
        defer { held = nil }
        return held
    }

    func look() {
        if held != nil, !pressed() { held = nil }
    }

    /// Looks ten times a second while something is held. The drop comes a moment after the button is up, so that
    /// moment is waited for before the drag counts as over.
    func follow() async {
        while held != nil, !Task.isCancelled {
            try? await Task.sleep(for: .milliseconds(100))
            guard !pressed() else { continue }
            try? await Task.sleep(for: .milliseconds(300))
            look()
        }
    }
}
