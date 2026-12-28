import Foundation

extension NasModel {
    /// A title that left's place in the Trash, when the NAS still lists it there. The two match by name and the moment it left —
    /// the Trash lists folders, so its name keeps the year a gone one has apart — and not by size: a title in two folders leaves
    /// as one entry whose size is the sum, so sizes don't match one item.
    func trashed(_ gone: NasGone) -> NasTrashed? {
        (trash?.items ?? []).first {
            $0.at == gone.at && $0.title.replacingOccurrences(of: " \\(\\d{4}\\)$", with: "", options: .regularExpression) == gone.title
        }
    }

    /// A title dropped on a word of Library, or sent there by the action under it. The NAS says no when it can't go.
    func send(_ t: NasTitle, to tab: LibraryTab) async {
        switch tab {
        case .staying: await keep(t)
        case .visiting: await move(t, stays: false)
        case .all, .offloaded: break
        }
    }
}
