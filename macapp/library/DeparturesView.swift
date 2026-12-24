import SwiftUI

/// Arrivals & Departures: what may leave, and what the owner moved to Visiting.
struct DeparturesView: View {
    @ObservedObject var model: NasModel
    var body: some View { NasPageFrame { PageHeading(title: "Arrivals & Departures") } }
}

/// "Offload 3 titles?"
struct OffloadDialog: View {
    @ObservedObject var model: NasModel
    let plan: OffloadPlan
    let onClose: () -> Void
    var body: some View { NasDialog("Offload", onClose: onClose) { EmptyView() } }
}

/// Chooses titles for a list: what visits to leave (`leave`), or what stays to move to Visiting.
struct ChooseDialog: View {
    @ObservedObject var model: NasModel
    let film: Bool
    let leave: Bool
    let onClose: () -> Void
    var body: some View { NasDialog("Choose", onClose: onClose) { EmptyView() } }
}
