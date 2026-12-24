import SwiftUI

/// Storage: what fills each volume, its goal, and the Trash.
struct StorageView: View {
    @ObservedObject var model: NasModel
    @ObservedObject var automatic: AutomaticModel
    @StateObject private var goals: GoalSteps

    init(model: NasModel, automatic: AutomaticModel) {
        (self.model, self.automatic) = (model, automatic)
        _goals = StateObject(wrappedValue: GoalSteps(model))
    }

    var body: some View {
        if let volumes = model.volumes, model.titles != nil {
            NasPageFrame {
                if model.said != nil { SaidLine(model: model).padding(.bottom, 22) }
                if let shut = model.shut, volumes.contains(where: { model.need($0) > 0 }) {
                    Text(shut).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true).padding(.bottom, 22)
                }
                Legend(parts: VolumePart.legend(volumes)).padding(.bottom, 26)
                ForEach(volumes) { VolumeSection(model: model, goals: goals, v: goals.shown($0)) }
                SeedboxSection(free: automatic.health?.freeBytes, plan: automatic.health?.quotaBytes)
                if let items = model.trash?.items, !items.isEmpty { TrashSection(model: model, items: items) }
            }
        } else {
            ReadingNas(why: model.missing([.titles, .room]))
        }
    }
}

/// A part of the page: its name and what there is to say about it, under a line.
private struct PagePart<Content: View>: View {
    let title: String
    let note: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Rule()
            PageHeading(title: title, size: 19) { Text(note).font(.system(size: 12)).foregroundStyle(Ink.dim).monospacedDigit() }
                .padding(.top, 13)
            content
        }
        .padding(.bottom, 26)
    }
}

private struct VolumeSection: View {
    @ObservedObject var model: NasModel
    let goals: GoalSteps
    let v: NasVolume

    var body: some View {
        let name = NasWords.volume(v.path), goal = NasWords.goalText(v, leaving: model.leaving(v))
        PagePart(title: name, note: NasWords.fullLine(v)) {
            if v.size > 0 { VolumeBar(v: v).padding(.bottom, 13) }
            HStack(spacing: 18) {
                Text(goal.text).font(.system(size: 12)).monospacedDigit().foregroundStyle(goal.needsOwner ? Theme.orange : Color.primary)
                if model.canMakeRoom(v) { PlainAction(StorageButton.makeRoom.rawValue) { model.asking = .room(v) } }
                Spacer(minLength: 0)
                if v.size > 0 {
                    HStack(spacing: 9) {
                        Text("Goal \(v.goal)%").font(.system(size: 12.5)).monospacedDigit()
                        Steps(of: "goal for \(name)", up: step(1), down: step(-1))
                    }
                }
            }
        }
    }

    private func step(_ by: Int) -> (() -> Void)? { MakeRoom.step(v.goal, by) == v.goal ? nil : { goals.step(v, by) } }
}

// MARK: The bar

extension VolumePart {
    /// Neighbours differ in lightness, so that they can be told apart without seeing colours.
    fileprivate var color: Color {
        switch self {
        case .movies: return Theme.dynamic(light: Theme.hsl(0, 0, 34), dark: Theme.hsl(0, 0, 66))
        case .shows: return Theme.dynamic(light: Theme.hsl(0, 0, 54), dark: Theme.hsl(0, 0, 45))
        case .other: return Theme.dynamic(light: Theme.hsl(0, 0, 74), dark: Theme.hsl(0, 0, 28))
        case .visiting: return Theme.accent
        case .episodes: return Theme.dynamic(light: Theme.hsl(0, 0, 78), dark: Theme.hsl(0, 0, 30))
        }
    }

    /// What is on its way is hatched.
    @ViewBuilder fileprivate var fill: some View {
        if self == .episodes {
            color.overlay(Hatch().stroke(Theme.dynamic(light: Theme.hsl(0, 0, 20), dark: Theme.hsl(0, 0, 82)), lineWidth: 1.5)).clipped()
        } else {
            color
        }
    }
}

private struct Hatch: Shape {
    func path(in r: CGRect) -> Path {
        Path { p in
            for x in stride(from: -r.height, to: r.width, by: 5.6) {
                p.move(to: CGPoint(x: x, y: r.maxY))
                p.addLine(to: CGPoint(x: x + r.height, y: r.minY))
            }
        }
    }
}

private struct Legend: View {
    let parts: [VolumePart]

    var body: some View {
        HStack(spacing: 22) {
            ForEach(parts, id: \.self) { part in
                HStack(spacing: 7) {
                    part.fill.frame(width: 10, height: 10)
                    Text(part.title).font(.system(size: 12)).foregroundStyle(Ink.dim).lineLimit(1)
                }
            }
        }
        .accessibilityHidden(true)
    }
}

/// What fills a volume, with the owner's goal as a line across it.
private struct VolumeBar: View {
    let v: NasVolume

    var body: some View {
        GeometryReader { g in
            let here = VolumePart.allCases.dropLast(), filled = here.reduce(0) { $0 + width($1, g.size.width) }
            HStack(spacing: 0) {
                HStack(spacing: 0) { ForEach(here, id: \.self) { part($0, g.size.width) } }
                    .frame(width: min(filled, g.size.width - width(.episodes, g.size.width)), alignment: .leading)
                    .clipped()
                    .overlay(alignment: .trailing) { Theme.surface.frame(width: 2) }
                part(.episodes, g.size.width)
            }
            .frame(width: g.size.width, alignment: .leading)
            .background(Ink.field)
            .overlay(alignment: .leading) {
                Theme.dynamic(light: Theme.hsl(0, 0, 10), dark: Theme.hsl(0, 0, 100)).frame(width: 2)
                    .padding(.horizontal, 1).background(Theme.surface)
                    .padding(.vertical, -5)
                    .offset(x: g.size.width * Double(v.goal) / 100 - 2)
            }
        }
        .frame(height: 20)
        .accessibilityElement()
        .accessibilityLabel(NasWords.barText(v))
    }

    /// A month's episodes are so little of a volume that they get a width that can be seen, also on a full one.
    private func width(_ part: VolumePart, _ whole: CGFloat) -> CGFloat {
        let bytes = part.bytes(v)
        return bytes > 0 ? max(part == .episodes ? 9 : 3, whole * Double(bytes) / Double(v.size)) : 0
    }

    @ViewBuilder private func part(_ part: VolumePart, _ whole: CGFloat) -> some View {
        if part.bytes(v) > 0 {
            part.fill.padding(.trailing, 2).background(Theme.surface).frame(width: width(part, whole))
                .help("\(part.title): \(NasWords.bytes(part.bytes(v)))")
        }
    }
}

// MARK: The seedbox and the Trash

/// Shown once the NAS knows how much room the seedbox has.
private struct SeedboxSection: View {
    let free: Int64?
    let plan: Int64?

    var body: some View {
        if let note = NasWords.seedbox(free: free, plan: plan) {
            PagePart(title: "Seedbox", note: note) {
                if let free, let plan, plan > 0 {
                    GeometryReader { g in VolumePart.shows.color.frame(width: g.size.width * Double(max(0, plan - free)) / Double(plan)) }
                        .frame(height: 20).background(Ink.field).accessibilityHidden(true)
                }
            }
        }
    }
}

private struct TrashSection: View {
    @ObservedObject var model: NasModel
    let items: [NasTrashed]

    var body: some View {
        PagePart(title: "Trash", note: NasWords.trashNote(items)) {
            if let sooner = NasWords.trashSooner(items) {
                Text(sooner).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true).padding(.bottom, 10)
            }
            ForEach(items) { item in
                let says = NasWords.trashed(item), busy = model.busy.contains(item.id)
                RuledRow {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(item.title).font(.system(size: 13, weight: .semibold))
                        Text(says.text).font(.system(size: 11.5)).foregroundStyle(says.needsOwner ? Theme.orange : Ink.dim)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    Text(NasWords.bytes(item.bytes)).font(.system(size: 12)).foregroundStyle(Ink.dim).monospacedDigit()
                    ForEach(StorageButton.levers(item, lists: model.trash?.lists == true).prefix(busy ? 1 : 2)) { lever in
                        PlainAction(lever.rawValue, busy: busy) {
                            Task { if lever == .putBack { await model.putBack(item) } else { await model.askDelete(item) } }
                        }
                    }
                }
            }
        }
    }
}

// MARK: The dialogs

/// A dialog's buttons, at its right.
private struct End<Content: View>: View {
    @ViewBuilder let content: Content
    var body: some View { HStack(spacing: 20) { Spacer(minLength: 0); content }.padding(.top, 16) }
}

/// "Delete Example Movie for good?" It says what the NAS asked, as the yes is to exactly that.
struct DeleteDialog: View {
    @ObservedObject var model: NasModel
    let question: NasQuestion
    let again: Bool
    let onClose: () -> Void
    @State private var busy = false

    var body: some View {
        NasDialog(NasWords.deleteHeading(question), width: 520, onClose: onClose) {
            if again { mind(NasWords.deletedAgain).padding(.bottom, 8) }
            DialogText(NasWords.deleteText(question))
            ForEach(question.warnings ?? [], id: \.self) { mind($0).padding(.top, 8) }
            DialogList(max: 270, long: (question.folders ?? []).reduce(0) { $0 + ($1.list?.count ?? 0) } > 12) { files }.padding(.top, 14)
            End {
                PlainAction(StorageButton.cancel.rawValue, action: onClose)
                SolidButton(StorageButton.delete.rawValue, busy: busy, ready: !model.justAsked) {
                    busy = true
                    Task { await model.sayYes(); busy = false }
                }
            }
        }
    }

    private func mind(_ text: String) -> some View {
        Text(text).font(.system(size: 12.5)).foregroundStyle(Theme.orange).fixedSize(horizontal: false, vertical: true)
    }

    /// Every file the yes is for, under the folder it lies in.
    private var files: some View {
        ForEach(question.folders ?? [], id: \.folder) { folder in
            HStack(alignment: .firstTextBaseline, spacing: 16) {
                Text(NasWords.place(folder.folder)).fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
                Text(NasWords.count(folder.list?.count ?? 0, "file")).monospacedDigit()
            }
            .font(.system(size: 11.5)).foregroundStyle(Ink.dim).padding(.bottom, 7)
            ForEach(Array(NasWords.deleted(folder).enumerated()), id: \.offset) { _, file in
                RuledRow(pad: 7) {
                    Text(file.name).font(.system(size: 12.5)).fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
                    TitleSize(file.size)
                }
            }
        }
    }
}

/// "Keep Example Movie?", when nothing would be left that can leave.
struct KeepDialog: View {
    @ObservedObject var model: NasModel
    let title: NasTitle
    let onClose: () -> Void
    /// As it was when the dialog opened: once the title is kept, there is nothing to say any more.
    @State private var room: (on: String, need: Int64, left: Int64)?

    init(model: NasModel, title: NasTitle, onClose: @escaping () -> Void) {
        (self.model, self.title, self.onClose) = (model, title, onClose)
        _room = State(initialValue: model.lastRoom(keeping: title))
    }

    var body: some View {
        let volume = model.volumes?.first { $0.path == room?.on ?? title.volume }, busy = model.busy.contains(title.id)
        NasDialog(NasWords.keepHeading(title.title), width: 520, onClose: onClose) {
            if let room {
                DialogText(NasWords.keepText(NasWords.volume(room.on), need: room.need, left: room.left)).padding(.bottom, 14)
            }
            RuledRow {
                PosterView(title, name: title.title, width: 34)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title.title).font(.system(size: 13, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                    Text(NasWords.staysNow).font(.system(size: 11.5)).foregroundStyle(Ink.dim)
                }
                Spacer(minLength: 0)
                TitleSize(title.size)
            }
            End {
                PlainAction(StorageButton.cancel.rawValue, action: onClose)
                if let volume, !busy, model.canMakeRoom(volume) {
                    PlainAction(StorageButton.keepAndMakeRoom.rawValue) { Task { await model.keepAndMakeRoom(title) } }.disabled(model.justAsked)
                }
                SolidButton(StorageButton.keep.rawValue, busy: busy, ready: !model.justAsked) {
                    Task {
                        await model.move(title, stays: true)
                        if model.asking == .keep(title) { onClose() }
                    }
                }
            }
        }
    }
}

private struct DialogText: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.system(size: 12.5)).lineSpacing(3).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true) }
}

/// Nothing when nobody knows it.
private struct TitleSize: View {
    let size: Int64?
    init(_ size: Int64?) { self.size = size }
    var body: some View { Text(size.map(NasWords.bytes) ?? "").font(.system(size: 12)).foregroundStyle(Ink.dim).monospacedDigit() }
}

/// "Make room on Disk3": what visits is ticked ahead, what stays only when the owner ticks it.
struct RoomDialog: View {
    @ObservedObject var model: NasModel
    let volume: NasVolume
    let onClose: () -> Void
    /// Only the owner changes it once the dialog is open.
    @StateObject private var ticks: Ticks
    @State private var all = false
    @State private var busy: StorageStep?
    /// Why the NAS said no to what was pressed here.
    @State private var no = ""

    private enum StorageStep { case offload, raise }

    /// What is ticked ahead is only worked out when the dialog opens.
    @MainActor private final class Ticks: ObservableObject {
        @Published var on: Set<String>
        init(_ on: Set<String>) { self.on = on }
    }

    init(model: NasModel, volume: NasVolume, onClose: @escaping () -> Void) {
        (self.model, self.volume, self.onClose) = (model, volume, onClose)
        _ticks = StateObject(wrappedValue: Ticks(model.ticks(on: volume)))
    }

    var body: some View {
        // The room as it is by now, with the goal that Make Room… was pressed at.
        let v = (model.volumes?.first { $0.path == volume.path } ?? volume).with(goal: volume.goal)
        let need = model.need(v), leaving = model.leaving(v), name = NasWords.volume(v.path)
        let (guests, stayers) = model.offers(on: v)
        let chosen = model.chosen(ticks.on, on: v), got = MakeRoom.bytes(chosen, on: v), visiting = MakeRoom.bytes(guests, on: v)
        let total = NasWords.roomTotal(got: got, need: need)

        NasDialog(NasWords.roomHeading(name, enough: visiting >= need), width: 540, onClose: onClose) {
            DialogText(NasWords.roomText(v, need: need, leaving: leaving, visiting: visiting, days: model.trash?.days ?? 30)).padding(.bottom, 14)
            DialogList(max: 352, long: guests.count + stayers.count > 12) { list(guests, stayers) }
            Rule()
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Text(total.text).font(.system(size: 13.5, weight: .bold)).foregroundStyle(total.needsOwner ? Theme.orange : Color.primary)
                Text(NasWords.roomSum(got: got, need: need)).font(.system(size: 11.5)).foregroundStyle(Ink.dim)
            }
            .monospacedDigit().padding(.top, 13)
            if !no.isEmpty {
                Text(no).font(.system(size: 12)).foregroundStyle(Theme.orange).fixedSize(horizontal: false, vertical: true).padding(.top, 8)
            }
            End {
                if let goal = MakeRoom.raise(v, got: leaving) {
                    PlainAction(NasWords.raiseTitle(goal), busy: busy == .raise) { run(.raise) { await model.raise(v, to: goal) } }.disabled(model.justAsked)
                }
                PlainAction(StorageButton.notNow.rawValue, action: onClose)
                if !chosen.isEmpty, model.canLeave {
                    SolidButton(NasWords.offloadTitle(chosen.count), busy: busy == .offload) { run(.offload) { await model.askTrash(chosen) } }
                }
            }
        }
    }

    /// Both ways close this dialog or put another in its place. When it is still there, the NAS said no.
    private func run(_ step: StorageStep, _ what: @escaping () async -> Void) {
        guard busy == nil else { return }
        (busy, no) = (step, "")
        Task {
            await what()
            busy = nil
            if model.asking == .room(volume), let said = model.said, said.bad { no = said.text }
        }
    }

    @ViewBuilder private func list(_ guests: [NasTitle], _ stayers: [NasTitle]) -> some View {
        let lines = Dictionary(model.roomLines.map { ($0.folder, $0) }) { first, _ in first }
        let shown = all ? stayers : stayers.enumerated().filter { $0.offset < 5 || ticks.on.contains($0.element.id) }.map(\.element)
        if !guests.isEmpty {
            heading("Visiting")
            ForEach(guests) { t in row(t, says(t, line: t.folders.lazy.compactMap { lines[$0] }.first), first: t.id == guests.first?.id) }
        }
        if !stayers.isEmpty {
            heading("Staying", NasWords.longest).padding(.top, guests.isEmpty ? 0 : 20)
            ForEach(shown) { t in row(t, NasWords.played(t), first: t.id == shown.first?.id) }
            if shown.count < stayers.count { PlainAction(NasWords.showAll(stayers.count)) { all = true }.padding(.vertical, 10) }
        }
    }

    private func heading(_ title: String, _ note: String = "") -> some View {
        VStack(spacing: 0) {
            PageHeading(title: title, note: note, size: 13).padding(.bottom, -8)
            Rule()
        }
    }

    /// Why it may leave, or since when it visits.
    private func says(_ t: NasTitle, line: NasLine?) -> String {
        line.map(\.why).flatMap { $0.isEmpty ? nil : $0 } ?? NasWords.mark(t, line: line, stage: model.stage).text
    }

    private func row(_ t: NasTitle, _ says: String, first: Bool) -> some View {
        TickRow(on: Binding(get: { ticks.on.contains(t.id) }, set: { if $0 { ticks.on.insert(t.id) } else { ticks.on.remove(t.id) } }),
                title: t, size: t.size(on: volume.path), says: says, first: first)
    }
}

private struct TickRow: View {
    @Binding var on: Bool
    let title: NasTitle
    let size: Int64?
    let says: String
    let first: Bool
    @State private var hovering = false

    var body: some View {
        Button { on.toggle() } label: {
            RuledRow(first: first) {
                RoundedRectangle(cornerRadius: 3).fill(on ? Theme.accent : .clear)
                    .overlay(RoundedRectangle(cornerRadius: 3).strokeBorder(on ? Theme.accent : hovering ? Theme.orange : Ink.faint))
                    .overlay { if on { Image(systemName: "checkmark").font(.system(size: 9, weight: .bold)).foregroundStyle(.white) } }
                    .frame(width: 16, height: 16)
                PosterView(title, name: title.title, width: 30)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title.title).font(.system(size: 13, weight: .semibold))
                    Text(says).font(.system(size: 11.5)).foregroundStyle(Ink.dim)
                }
                .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                TitleSize(size)
            }
            .padding(.top, first ? 9 : 0)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityRepresentation { Toggle(isOn: $on) { Text("\(title.title), \(says)") } }
    }
}
