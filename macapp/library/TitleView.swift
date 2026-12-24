import SwiftUI

/// One title's page, over the page it was opened from.
struct TitleView: View {
    @ObservedObject var model: NasModel
    @ObservedObject var automatic: AutomaticModel
    let open: NasOpen
    var body: some View {
        NasPageFrame { BackLink(title: open.back, escape: model.asking == nil) { model.open = nil } }
    }
}

/// "Move Example Movie to the Trash?"
struct TrashDialog: View {
    @ObservedObject var model: NasModel
    let plan: OffloadPlan
    let onClose: () -> Void
    var body: some View { NasDialog("Move to Trash", onClose: onClose) { EmptyView() } }
}
