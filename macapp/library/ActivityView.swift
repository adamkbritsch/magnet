import SwiftUI

/// Activity: what runs next, what happened, and what Magnet is connected to.
struct ActivityView: View {
    @ObservedObject var model: NasModel
    @ObservedObject var automatic: AutomaticModel
    let openAISettings: () -> Void
    var body: some View { NasPageFrame { PageHeading(title: "Activity") } }
}

/// What the AI wrote.
struct MessageDialog: View {
    @ObservedObject var model: NasModel
    let message: NasMessage
    let onClose: () -> Void
    var body: some View { NasDialog("Your AI writes", onClose: onClose) { EmptyView() } }
}
