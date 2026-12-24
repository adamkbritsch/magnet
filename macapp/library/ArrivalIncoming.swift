import SwiftUI

extension NasWords {
    /// The heading of the Going page's first column: what the NAS is getting back.
    static let incoming = "Incoming"

    /// The button beside it, which searches for one title more.
    static func getTitleAction(film: Bool) -> String { film ? "Get a Movie\u{2026}" : "Get a Show\u{2026}" }

    /// The one sentence where the column would otherwise stand empty.
    static func nothingIncoming(film: Bool) -> String {
        film ? "Movies on their way to the NAS show up here." : "Shows on their way to the NAS show up here."
    }

    /// A row's state, in words. The shortlist only ever says "last-legs"; the rest are kept for when it stops.
    static func incomingState(_ state: String) -> String {
        switch state {
        case "arriving": return "On its way"
        case "last-legs": return "Last legs"
        case "link-rotting": return "Link rotting"
        case "dying": return "Dying"
        case "checked": return "Checked"
        default: return "Offloaded"
        }
    }

    /// A row's second line: that it is coming back, and why now — its last watching, however long ago.
    static func incomingRow(_ item: ArrItem) -> String {
        if let days = item.daysSincePlay {
            return days <= 1 ? "Coming back. You watched it recently." : "Coming back. You haven\u{2019}t watched it in " + count(days, "day") + "."
        }
        return "Coming back. You have never watched it."
    }
}

extension NasModel {
    /// The rows that are coming back for this half of the page.
    func incoming(film: Bool) -> [ArrItem] { (arriving ?? []).filter { $0.type == (film ? "movie" : "show") } }

    /// Whether a row is already on its way: the NAS marked it, or this session asked for it.
    func onTheWay(_ item: ArrItem) -> Bool { item.state == "arriving" || broughtBack.contains(item.path) }

    /// The lever a row gets; one already on its way gets none. Only the fetch is offered: the shortlist holds
    /// last-legs rows, so the stop and look-again kinds never come up.
    func incomingLever(_ item: ArrItem) -> Lever? {
        onTheWay(item) ? nil : ArrLever.kinds(state: item.state, isNew: false, workingLinks: 1).first == .getItNow ? .getItNow : nil
    }

    /// Bring one row back now. Asking twice for the same path keeps the first mark, so a second press is safe.
    func pull(_ lever: Lever, item: ArrItem) async {
        guard let service = service() else { return }
        busy.insert(item.path)
        defer { busy.remove(item.path) }
        let what = "\(item.title) starts coming back"
        do {
            _ = try await service.bringBack(item.path, "magnet")
            broughtBack.insert(item.path)
            said = .good(what + ".")
        } catch is CancellationError {
        } catch where isLost(error) {
            said = leaveOpen(what, after: []) { self.broughtBack.contains(item.path) ? .good(what + ".") : nil }
        } catch {
            said = .no(why("\(item.title) didn\u{2019}t start coming back", error))
        }
        await refresh([.arrivals])
    }
}

/// The Going page's first column: what is coming back to the NAS, and the one more title the owner can fetch.
struct ArrivalIncoming: View {
    @ObservedObject var model: NasModel
    let film: Bool

    var body: some View {
        let items = model.incoming(film: film)
        VStack(alignment: .leading, spacing: 0) {
            Rule().padding(.bottom, 9)
            let add = PlainAction(NasWords.getTitleAction(film: film)) { model.asking = .getTitle(film: film) }
            ViewThatFits(in: .horizontal) {
                PageHeading(title: NasWords.incoming, size: 13) { add }
                VStack(alignment: .leading, spacing: 0) {
                    PageHeading(title: NasWords.incoming, size: 13).padding(.bottom, -10)
                    add.padding(.bottom, 14)
                }
            }
            if items.isEmpty {
                Text(NasWords.nothingIncoming(film: film)).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true)
            } else {
                ForEach(items) { item in
                    RuledRow(first: item.id == items.first?.id, pad: 12) { row(item) }
                }
            }
        }
    }

    private func row(_ item: ArrItem) -> some View {
        let title = model.title(in: item.path)
        let state = model.onTheWay(item) ? NasWords.incomingState("arriving") : NasWords.incomingState(item.state)
        return HStack(alignment: .top, spacing: 12) {
            OpensTitle(model: model, title: title) { PosterView(nil, name: item.title, width: 42) }.accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                OpensTitle(model: model, title: title) { Text(item.title).font(.system(size: 13, weight: .semibold)).lineLimit(2) }
                Text(state).monospacedDigit()
                Text(NasWords.incomingRow(item)).foregroundStyle(Ink.dim)
                lever(item).padding(.top, 5)
            }
            .font(.system(size: 12))
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    @ViewBuilder private func lever(_ item: ArrItem) -> some View {
        if let action = model.incomingLever(item) {
            if model.busy.contains(item.path) { PlainAction(action.title, busy: true) {} } else {
                PlainAction(action.title) { Task { await model.pull(action, item: item) } }
            }
        }
    }
}