import SwiftUI

/// Several titles at once, with what the NAS asked about each, or the lines of the week's list they are on.
struct OffloadPlan: Equatable {
    var titles: [NasTitle]
    var questions: [NasQuestion]
    var lines: [NasLine]
    /// Those that were chosen too and can't leave, and why.
    var not: [String] = []

    var bytes: Int64 { questions.reduce(0) { $0 + ($1.bytes ?? 0) } + lines.reduce(0) { $0 + $1.bytes } }
}

/// The dialogs of these pages. Only one is open at a time.
enum NasAsk: Equatable {
    case offload(OffloadPlan)
    case trash(OffloadPlan)
    /// `again`: its files changed since the owner said yes to the last question.
    case delete(NasTrashed, NasQuestion, again: Bool = false)
    case keep(NasTitle)
    case room(NasVolume)
    case choose(film: Bool, leave: Bool)
    case getTitle(film: Bool)
    case message(NasMessage)
}

/// Shows the dialog that is open over whatever page is there. Each is beside the page it belongs to.
struct NasDialogHost: View {
    @ObservedObject var model: NasModel

    var body: some View {
        if let asking = model.asking {
            ZStack {
                Color.black.opacity(0.4).contentShape(Rectangle()).onTapGesture {}
                dialog(asking).padding(24)
            }
        }
    }

    @ViewBuilder private func dialog(_ asking: NasAsk) -> some View {
        let close = { model.cancel() }
        switch asking {
        case .trash(let plan): TrashDialog(model: model, plan: plan, onClose: close)
        case .offload(let plan): OffloadDialog(model: model, plan: plan, onClose: close)
        case .choose(let film, let leave): ChooseDialog(model: model, film: film, leave: leave, onClose: close)
        case .getTitle(let film): ArrivalGetTitle(model: model, film: film, onClose: close)
        case .delete(_, let question, let again): DeleteDialog(model: model, question: question, again: again, onClose: close)
        case .keep(let title): KeepDialog(model: model, title: title, onClose: close)
        case .room(let volume): RoomDialog(model: model, volume: volume, onClose: close)
        case .message(let message): MessageDialog(model: model, message: message, onClose: close)
        }
    }
}
