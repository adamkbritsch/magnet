import SwiftUI

/// Arrivals & Departures: what is new in Plex, what may leave, and what the owner moved to Visiting.
struct DeparturesView: View {
    @ObservedObject var model: NasModel

    var body: some View {
        if model.titles == nil || model.week == nil { ReadingNas(why: model.missing([.titles, .week])) } else {
            VStack(spacing: 0) {
                NasPageFrame {
                    half(film: true).padding(.bottom, 44)
                    half(film: false)
                    moved.padding(.top, 28)
                }
                zone
            }
        }
    }

    private func half(film: Bool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeading(title: film ? "Movies" : "TV Shows")
            VStack(alignment: .leading, spacing: 28) {
                ThreeParts {
                    ArrivalIncoming(model: model, film: film)
                    new(film: film)
                    leaving(film: film)
                }
                if !film { PlainPart().frame(height: 200) }
            }
        }
    }

    private func part(_ title: String, note: String = "", @ViewBuilder _ content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Rule().padding(.bottom, 9)
            PageHeading(title: title, note: note, size: 13)
            content()
        }
    }

    /// With the button that adds to it: beside its title, or under it in a narrow window.
    private func part(_ title: String, film: Bool, leave: Bool, @ViewBuilder _ content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Rule().padding(.bottom, 9)
            if model.choices(film: film, leave: leave).isEmpty { PageHeading(title: title, size: 13) } else {
                let add = PlainAction(NasWords.chooseAction(film: film, leave: leave)) { model.asking = .choose(film: film, leave: leave) }
                ViewThatFits(in: .horizontal) {
                    PageHeading(title: title, size: 13) { add }
                    VStack(alignment: .leading, spacing: 0) {
                        PageHeading(title: title, size: 13).padding(.bottom, -10)
                        add.padding(.bottom, 14)
                    }
                }
            }
            content()
        }
    }

    private func nothing(_ text: String) -> some View {
        Text(text).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true)
    }

    // MARK: New arrivals

    private func new(film: Bool) -> some View {
        let titles = model.arrivals(film: film)
        return part("New arrivals", note: "in Plex this week") {
            if titles.isEmpty { nothing(NasWords.nothingNew(film: film)) } else {
                shelf(titles, across: 2) { t in
                    tile(t) { Text(NasWords.inPlex(t)).monospacedDigit() } action: {
                        if let lever = model.arrivalLever(t) {
                            PlainAction(lever.title, busy: model.busy.contains(t.id)) { Task { await model.pull(lever, of: t) } }
                        }
                    }
                }
            }
        }
    }

    // MARK: Moved to Visiting

    /// One part for films and shows together, at the end of the page.
    private var moved: some View {
        let titles = (model.titles ?? []).filter { $0.moved }
        return VStack(alignment: .leading, spacing: 0) {
            Rule().padding(.bottom, 9)
            if model.choices(film: true, leave: false).isEmpty && model.choices(film: false, leave: false).isEmpty {
                PageHeading(title: "Moved to Visiting", size: 13)
            } else {
                // With the buttons that add to it: beside its title, or under it in a narrow window.
                ViewThatFits(in: .horizontal) {
                    PageHeading(title: "Moved to Visiting", size: 13) { addButtons }
                    VStack(alignment: .leading, spacing: 0) {
                        PageHeading(title: "Moved to Visiting", size: 13).padding(.bottom, -10)
                        addButtons.padding(.bottom, 14)
                    }
                }
            }
            if titles.isEmpty { nothing(NasWords.nothingMoved) } else {
                shelf(titles) { t in
                    tile(t) { said(NasWords.mark(t, line: model.line(of: t), stage: model.stage), resting: Ink.dim) } action: {
                        PlainAction("Move to Staying", busy: model.busy.contains(t.id)) { Task { await model.keep(t) } }
                    }
                }
            }
        }
    }

    @ViewBuilder private var addButtons: some View {
        ForEach([true, false], id: \.self) { film in
            if !model.choices(film: film, leave: false).isEmpty {
                PlainAction(NasWords.chooseAction(film: film, leave: false)) { model.asking = .choose(film: film, leave: false) }
            }
        }
    }

    /// `across`: how many beside each other; nil for as many as fit.
    private func shelf(_ titles: [NasTitle], across: Int? = nil, @ViewBuilder _ tile: @escaping (NasTitle) -> some View) -> some View {
        let columns = across.map { Array(repeating: GridItem(.flexible(), spacing: 22, alignment: .topLeading), count: $0) }
            ?? [GridItem(.adaptive(minimum: 130), spacing: 22, alignment: .topLeading)]
        return LazyVGrid(columns: columns, alignment: .leading, spacing: 24) { ForEach(titles) { tile($0) } }
    }

    private func tile(_ t: NasTitle, @ViewBuilder state: () -> some View, @ViewBuilder action: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            OpensTitle(model: model, title: t) {
                VStack(alignment: .leading, spacing: 9) {
                    PosterView(t, name: t.title)
                    Text(t.title).font(.system(size: 13, weight: .semibold)).lineLimit(2)
                }
            }
            state().font(.system(size: 12)).padding(.top, -5)
            action()
        }
    }

    // MARK: Leaving

    private func leaving(film: Bool) -> some View {
        let lines = model.weekLines(film: film)
        let heading = NasWords.leavingHeading(lines.filter { $0.state == "listed" && model.title(in: $0.folder)?.stays != true }, stage: model.stage)
        return part(heading, film: film, leave: true) {
            if lines.isEmpty { nothing(NasWords.nothingLeaves(film: film, choosing: model.choosing, canLeave: model.canLeave)) } else {
                ForEach(lines) { line in
                    RuledRow(first: line.id == lines.first?.id, pad: 12) { row(line, heading: heading) }
                }
            }
        }
    }

    private func row(_ line: NasLine, heading: String) -> some View {
        let t = model.title(in: line.folder), why = NasWords.rowWhy(line)
        return HStack(alignment: .top, spacing: 12) {
            OpensTitle(model: model, title: t) { PosterView(t, name: line.title, width: 42) }.accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                OpensTitle(model: model, title: t) { Text(line.title).font(.system(size: 13, weight: .semibold)).lineLimit(2) }
                if let state = NasWords.rowState(line, of: t, stage: model.stage, heading: heading) { said(state, resting: .primary) }
                Text(NasWords.bytes(line.bytes)).monospacedDigit()
                if !why.isEmpty { Text(why).foregroundStyle(Ink.dim) }
                if let news = NasWords.rowSaid(line) { said(news, resting: Ink.dim) }
                levers(line).padding(.top, 5)
            }
            .font(.system(size: 12))
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// Without the Trash nothing can leave, so nothing here waits for the owner.
    private func said(_ mark: Mark, resting: Color) -> some View {
        Text(mark.text).foregroundStyle(mark.needsOwner && model.canLeave ? Theme.orange : resting)
    }

    @ViewBuilder private func levers(_ line: NasLine) -> some View {
        let all = model.levers(line)
        if let first = all.first {
            if model.busy.contains(model.place(of: line)) { PlainAction(first.title, busy: true) {} } else {
                let actions = ForEach(all) { lever in PlainAction(lever.title) { Task { await model.pull(lever, line) } } }
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 12) { actions }
                    VStack(alignment: .leading, spacing: 5) { actions }
                }
            }
        }
    }

    // MARK: The zone at the bottom

    /// It stays while the lists scroll, so what just happened is said here.
    @ViewBuilder private var zone: some View {
        let lines = model.offloadable, asks = model.asksFirst, days = model.trash?.days ?? 30
        let room = NasWords.zone(volumes: model.volumes ?? [], lines: lines, leaving: model.leaving, days: days)
        let note = model.shut ?? (asks == false ? NasWords.unasked(days: days) : nil)
        if model.said != nil || !room.head.isEmpty || !lines.isEmpty || asks != nil || note != nil {
            VStack(spacing: 0) {
                Rule()
                VStack(alignment: .leading, spacing: 10) {
                    SaidLine(model: model)
                    if !room.head.isEmpty || !lines.isEmpty || asks != nil {
                        HStack(spacing: 22) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(room.head).font(.system(size: 13.5, weight: .bold)).foregroundStyle(room.over ? Theme.orange : Color.primary)
                                Text(room.sub).font(.system(size: 12)).foregroundStyle(Ink.dim)
                            }
                            .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 0)
                            if let asks {
                                Toggle("Ask me before offloading", isOn: Binding(get: { asks }, set: { on in Task { await model.setAsk(on) } })).toggleStyle(NasSwitch())
                            }
                            if !lines.isEmpty {
                                SolidButton(NasWords.offloadButton(lines.count), busy: lines.contains { model.busy.contains(model.place(of: $0)) }) { model.offloadAll() }
                            } else if let volume = model.roomToMake {
                                SolidButton("Make Room\u{2026}") { model.asking = .room(volume) }
                            }
                        }
                    }
                    if let note {
                        Text(note).font(.system(size: 12)).foregroundStyle(Ink.dim)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.init(top: 13, leading: 24, bottom: 12, trailing: 24))
            }
            .background(Ink.zone)
        }
    }
}

/// Three parts side by side. The one in the middle is 1.7 times as wide as the others, and the first is as tall as the taller of
/// the other two.
struct ThreeParts: Layout {
    private static let gap: CGFloat = 28, least: CGFloat = 150

    static func widths(_ width: CGFloat) -> [CGFloat] {
        let room = max(0, width - 2 * gap) / 3.7
        return [room, room * 1.7, room]
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.replacingUnspecifiedDimensions(by: CGSize(width: 800, height: 0)).width
        let heights = zip(subviews, Self.widths(width)).dropFirst().map { $0.sizeThatFits(ProposedViewSize(width: $1, height: nil)).height }
        return CGSize(width: width, height: max(Self.least, heights.max() ?? 0))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX
        for (i, (part, width)) in zip(subviews, Self.widths(bounds.width)).enumerated() {
            part.place(at: CGPoint(x: x, y: bounds.minY), proposal: ProposedViewSize(width: width, height: i == 0 ? bounds.height : nil))
            x += width + Self.gap
        }
    }
}

/// A picture or a name that opens its title's page; its words are orange under the pointer.
struct OpensTitle<Label: View>: View {
    let model: NasModel
    /// nil: the list of titles doesn't have it, so there is no page.
    let title: NasTitle?
    @ViewBuilder let label: Label
    @State private var hovering = false

    var body: some View {
        if let title {
            Button { model.open = NasOpen(id: title.id, back: "Arrivals & Departures") } label: {
                label.foregroundStyle(hovering ? Theme.orange : Color.primary).multilineTextAlignment(.leading).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .onHover { hovering = $0 }
        } else { label }
    }
}

/// "Offload 3 titles?"
struct OffloadDialog: View {
    @ObservedObject var model: NasModel
    let plan: OffloadPlan
    let onClose: () -> Void

    var body: some View {
        NasDialog(NasWords.offloadHead(plan.lines), onClose: onClose) {
            Text(NasWords.offloadText(plan.lines, keeps: keeps, visiting: visiting, days: model.trash?.days ?? 30))
                .font(.system(size: 13)).lineSpacing(3).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
            if plan.lines.count > 5 {
                ScrollView { rows.padding(.horizontal, 24) }.frame(height: 308).padding(.horizontal, -24)
                Rule().padding(.horizontal, -24)
            } else { rows }
            HStack(spacing: 20) {
                Spacer(minLength: 0)
                PlainAction("Cancel", action: onClose)
                if model.canLeave { SolidButton("Offload", ready: !model.justAsked) { Task { await model.sayYes() } } }
            }
            .padding(.top, 14)
        }
    }

    private var keeps: Bool {
        plan.lines.first.map { $0.state == "asked" || model.title(in: $0.folder)?.stays == true } ?? false
    }

    /// Those the Trash may delete sooner. One the list doesn't have any more may be such a one.
    private var visiting: Int { plan.lines.filter { model.title(in: $0.folder)?.stays != true }.count }

    private var rows: some View {
        VStack(spacing: 0) {
            ForEach(plan.lines) { line in
                let t = model.title(in: line.folder)
                RuledRow {
                    PosterView(t, name: line.title, width: 26)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(line.title).font(.system(size: 13, weight: .semibold))
                        if let t, t.folders.count > 1 { Text(NasWords.everyCopy(t.folders.count)).font(.system(size: 12)).foregroundStyle(Ink.dim) }
                    }
                    Spacer(minLength: 0)
                    Text(NasWords.bytes(line.bytes)).font(.system(size: 12)).monospacedDigit().foregroundStyle(Ink.dim).fixedSize()
                }
            }
        }
    }
}

/// Chooses titles for a list: what visits to leave (`leave`), or what stays to move to Visiting.
struct ChooseDialog: View {
    @ObservedObject var model: NasModel
    let film: Bool
    let leave: Bool
    @State var ticked: Set<String> = []
    let onClose: () -> Void
    @State private var find = ""
    @State private var working = false

    var body: some View {
        let all = model.choices(film: film, leave: leave), chosen = all.filter { ticked.contains($0.id) }
        let shown = find.isEmpty ? all : all.filter { $0.title.localizedStandardContains(find) }
        NasDialog(NasWords.chooseHead(film: film, leave: leave), width: 500, onClose: onClose) {
            Text(NasWords.chooseText(leave: leave, asked: model.week?.stage != "auto", canLeave: model.canLeave))
                .font(.system(size: 13)).lineSpacing(3).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
            TextField("Find a title", text: $find)
                .textFieldStyle(.plain).font(.system(size: 13)).padding(.horizontal, 10).frame(height: 30)
                .background(Theme.surface).overlay(Rectangle().strokeBorder(Theme.border))
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if shown.isEmpty { Text(NasWords.nothingToChoose(leave: leave, find: find)).font(.system(size: 12)).foregroundStyle(Ink.dim) }
                    ForEach(shown) { t in
                        ChoiceRow(title: t, first: t.id == shown.first?.id, on: ticked.contains(t.id)) { ticked.formSymmetricDifference([t.id]) }
                    }
                }
                .padding(.horizontal, 24).padding(.vertical, 12)
            }
            .frame(height: 308).padding(.horizontal, -24)
            Rule().padding(.horizontal, -24)
            HStack(spacing: 20) {
                Spacer(minLength: 0)
                PlainAction("Cancel", action: onClose)
                if !chosen.isEmpty { SolidButton(NasWords.chooseButton(chosen.count, leave: leave), busy: working) { choose(chosen) } }
            }
            .frame(height: 28).padding(.top, 14)
        }
    }

    /// It stays open until the NAS has answered for each of them.
    private func choose(_ chosen: [NasTitle]) {
        working = true
        Task { await model.choose(chosen, leave: leave) }
    }
}

private struct ChoiceRow: View {
    let title: NasTitle
    let first: Bool
    let on: Bool
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            RuledRow(first: first) {
                RoundedRectangle(cornerRadius: 3).fill(on ? Theme.accent : .clear)
                    .overlay(RoundedRectangle(cornerRadius: 3).strokeBorder(hovering ? Theme.orange : on ? Theme.accent : Ink.faint))
                    .overlay { if on { Image(systemName: "checkmark").font(.system(size: 9, weight: .bold)).foregroundStyle(.white) } }
                    .frame(width: 16, height: 16)
                PosterView(title, name: title.title, width: 30)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title.title).font(.system(size: 13, weight: .semibold))
                    Text([title.year.map(String.init), title.edition].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", "))
                        .font(.system(size: 12)).foregroundStyle(Ink.dim)
                }
                Spacer(minLength: 0)
                if let size = title.size { Text(NasWords.bytes(size)).font(.system(size: 12)).monospacedDigit().foregroundStyle(Ink.dim).fixedSize() }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}
