import Foundation

extension NasModel {
    /// A title that left's place in the Trash, when the NAS still lists it there. The two match by the moment it left.
    func trashed(_ gone: NasGone) -> NasTrashed? {
        (trash?.items ?? []).first { $0.at == gone.at && (gone.bytes == nil || $0.bytes == gone.bytes) }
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
