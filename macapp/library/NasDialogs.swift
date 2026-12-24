import Foundation

/// Several titles at once, with what the NAS asked about each, or the lines of the week's list they are on.
struct OffloadPlan: Equatable {
    var titles: [NasTitle]
    var questions: [NasQuestion]
    var lines: [NasLine]

    var bytes: Int64 { questions.reduce(0) { $0 + ($1.bytes ?? 0) } + lines.reduce(0) { $0 + $1.bytes } }
}

/// The dialogs of these pages. Only one is open at a time.
enum NasAsk: Equatable {
    case offload(OffloadPlan)
    case trash(OffloadPlan)
    case delete(NasTrashed, NasQuestion)
    case keep(NasTitle)
    case room(NasVolume)
    case choose(film: Bool, leave: Bool)
    case message(NasMessage)
}
