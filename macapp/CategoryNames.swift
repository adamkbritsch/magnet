import Foundation

/// What Magnet calls each of the seedbox's categories. A category's own name ("movies-automated")
/// points at its folders on the seedbox and the NAS, so everything that is sent or compared uses
/// that; the NAS sends the words to show for it ("Movies - Visiting"). Without any, its name is shown.
@MainActor
final class CategoryNames: ObservableObject {
    static let shared = CategoryNames()

    private static let key = "categories.labels"
    private let defaults: UserDefaults
    /// By the category's own name; only those that are called something else.
    @Published private(set) var labels: [String: String]

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        labels = defaults.dictionary(forKey: Self.key) as? [String: String] ?? [:]
    }

    /// The NAS's whole list, as it just answered. Kept for the next launch, before it answers again.
    func take(_ list: [(name: String, label: String?)]) {
        var new: [String: String] = [:]
        for c in list {
            let label = (c.label ?? "").trimmingCharacters(in: .whitespaces)
            // On two lines it is "Movies -" and "Visiting", not "- Visiting".
            if !label.isEmpty, label != c.name { new[c.name] = label.replacingOccurrences(of: " - ", with: "\u{00A0}- ") }
        }
        guard new != labels else { return }
        labels = new
        defaults.set(new, forKey: Self.key)
    }

    func shown(_ name: String) -> String { labels[name] ?? name }
}
