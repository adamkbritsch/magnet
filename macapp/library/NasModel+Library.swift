import Foundation

extension NasModel {
    /// A title dropped on a word of Library, or sent there by the action under it. The NAS says no when it can't go.
    func send(_ t: NasTitle, to tab: LibraryTab) async {
        switch tab {
        case .staying: await keep(t)
        case .visiting: await move(t, stays: false)
        case .all, .offloaded: break
        }
    }
}
