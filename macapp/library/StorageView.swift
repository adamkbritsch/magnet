import SwiftUI

/// Storage: what fills each volume, its goal, and the Trash.
struct StorageView: View {
    @ObservedObject var model: NasModel
    @ObservedObject var automatic: AutomaticModel
    var body: some View { NasPageFrame { PageHeading(title: "Storage") } }
}

/// "Delete Example Movie for good?"
struct DeleteDialog: View {
    @ObservedObject var model: NasModel
    let item: NasTrashed
    let question: NasQuestion
    let onClose: () -> Void
    var body: some View { NasDialog("Delete for good", onClose: onClose) { EmptyView() } }
}

/// "Keep Example Movie?", when nothing would be left that can leave.
struct KeepDialog: View {
    @ObservedObject var model: NasModel
    let title: NasTitle
    let onClose: () -> Void
    var body: some View { NasDialog("Keep \(title.title)?", onClose: onClose) { EmptyView() } }
}

/// "Make room on Disk3".
struct RoomDialog: View {
    @ObservedObject var model: NasModel
    let volume: NasVolume
    let onClose: () -> Void
    var body: some View { NasDialog("Make room on \(NasWords.volume(volume.path))", onClose: onClose) { EmptyView() } }
}
