import SwiftUI

/// The page that is open for a title, on the NAS or gone from it.
struct OpenTitle: View {
    let model: NasModel
    let automatic: AutomaticModel
    let open: NasOpen

    var body: some View {
        if let gone = open.gone { GoneView(model: model, open: open, gone: gone) } else { TitleView(model: model, automatic: automatic, open: open) }
    }
}

/// One title's page, over the page it was opened from.
struct TitleView: View {
    @ObservedObject var model: NasModel
    @ObservedObject var automatic: AutomaticModel
    let open: NasOpen
    @State private var page: NasPage?
    /// Why the page couldn't be read.
    @State private var failed: String?
    @State private var tries = 0
    @State private var pressed: Lever?
    /// What GET /v1/nfo/links says of this title, when the NAS answers it.
    @State private var links: NasLinks?

    private struct Reading: Equatable { let title: NasTitle?, tries: Int }

    private var listed: NasTitle? { model.title(from: open.id) }

    var body: some View {
        let title = page?.title ?? listed
        NasPageFrame {
            BackLink(title: open.back, escape: model.asking == nil && automatic.openShowID == nil) { model.open = nil }.padding(.bottom, 20)
            if let title {
                TitleHead(title: title, name: title.title, about: NasWords.about(title),
                          lead: page.map(NasWords.lead) ?? NasWords.mark(title, line: model.line(of: title), stage: model.stage).text,
                          trailing: { CertaintyRing(links: links) })
                if model.said != nil { SaidLine(model: model).padding(.bottom, 16) }
            }
            if let failed { sorry(failed) }
            if let page {
                rows(page, of: page.title)
            } else if title == nil, failed == nil {
                Text("Reading the NAS\u{2026}").font(.system(size: 12.5)).foregroundStyle(Ink.dim)
            }
        }
        .task(id: Reading(title: listed, tries: tries)) { await read() }
        .onChange(of: listed, initial: true) { _, now in
            if now == nil, model.titles != nil, model.open == open { model.open = nil }
        }
        // A page that couldn't be read tries again by itself, while it is on screen.
        .task(id: failed) {
            while failed != nil, !Task.isCancelled {
                try? await Task.sleep(for: model.again)
                if !Task.isCancelled, !model.watched.isEmpty { tries += 1 }
            }
        }
    }

    private func read() async {
        guard let service = model.service() else { return }
        do {
            let new = try await service.page(listed?.id ?? open.id)
            guard !Task.isCancelled else { return }
            (page, failed) = (new, nil)
            // Best effort: a title without an answer gets the plain field instead.
            links = try? await service.links(listed?.id ?? open.id)
        } catch {
            if !Task.isCancelled, !(error is CancellationError) { failed = error.localizedDescription }
        }
    }

    // MARK: Its parts

    private func sorry(_ why: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            // The list may have failed the same way, and then that is said already.
            if model.said?.text != why {
                Text(NasWords.unread(why)).font(.system(size: 12)).foregroundStyle(Theme.orange).fixedSize(horizontal: false, vertical: true)
            }
            PlainAction("Try Again") { tries += 1 }
        }
        .padding(.bottom, 16)
    }

    @ViewBuilder private func rows(_ page: NasPage, of t: NasTitle) -> some View {
        let show = t.followed(in: automatic.overview?.following ?? []).flatMap(\.id)
        let facts = model.facts(for: page, followed: show != nil), seasons = NasWords.seasons(page)
        ForEach(facts, id: \.key) { fact in
            KeyRow(key: fact.key, width: 160, rule: fact == facts.first ? Theme.border : Ink.soft) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(fact.text).font(.system(size: 13)).foregroundStyle(fact.needsOwner ? Theme.orange : Color.primary)
                    if !fact.note.isEmpty { Text(fact.note).font(.system(size: 11.5)).foregroundStyle(Ink.dim) }
                }
                .fixedSize(horizontal: false, vertical: true)
            } actions: {
                ForEach(fact.levers) { lever in PlainAction(lever.title, busy: pressed == lever) { pull(lever, t, show) } }
            }
            // On every page alike, so that a field says nothing about its title. Where the NAS answers with
            // links that still work, the field says how many.
            if fact.key == "Space" || fact.key == "Episodes" {
                if let links, links.working > 0 {
                    KeyRow(key: "Links", width: 160, rule: Ink.soft) {
                        Text(NasWords.arrivalLinks(links.working)).font(.system(size: 13)).monospacedDigit()
                    } actions: {}
                } else {
                    KeyRow(key: "Links", width: 160, rule: Ink.soft) {
                        Text(NasWords.arrivalLinksNone(answered: links != nil)).font(.system(size: 13)).foregroundStyle(Ink.dim)
                    } actions: {}
                }
            }
        }
        if !seasons.isEmpty {
            PageHeading(title: "Seasons", size: 13).padding(.top, 30)
            ForEach(seasons, id: \.key) { season in
                KeyRow(key: season.key, width: 160, rule: season == seasons.first ? Theme.border : Ink.soft) {
                    Text(season.text).font(.system(size: 13)).monospacedDigit()
                } actions: {
                    Text(season.note).font(.system(size: 12)).foregroundStyle(Ink.dim).monospacedDigit()
                }
            }
        }
    }

    /// Everything the rows can do. `show`: Automatic's number for a followed show.
    private func pull(_ lever: Lever, _ t: NasTitle, _ show: Int?) {
        if lever == .episodes { return automatic.openShow(show) }
        guard pressed == nil else { return }
        pressed = lever
        Task {
            await model.pull(lever, of: t)
            // Until the page has the new state, so that the old lever isn't there again for a moment.
            await read()
            pressed = nil
        }
    }
}

/// A title's picture and name, over its page. `trailing`: what stands to the right of the name.
private struct TitleHead<Trailing: View>: View {
    /// nil: it left, so there is no picture.
    let title: NasTitle?
    let name: String, about: String, lead: String
    let trailing: () -> Trailing

    init(title: NasTitle?, name: String, about: String, lead: String, @ViewBuilder trailing: @escaping () -> Trailing) {
        self.title = title; self.name = name; self.about = about; self.lead = lead
        self.trailing = trailing
    }

    var body: some View {
        HStack(spacing: 26) {
            PosterView(title, name: name, width: 148)
            VStack(alignment: .leading, spacing: 0) {
                Text(name).font(.system(size: 34, weight: .bold)).tracking(-0.6).fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                Text(about).font(.system(size: 12.5)).foregroundStyle(Ink.dim).padding(.top, 7)
                Text(lead).font(.system(size: 13)).padding(.top, 14)
            }
            Spacer(minLength: 0)
            trailing()
        }
        .fixedSize(horizontal: false, vertical: true)       // the picture keeps its width where the page is as tall as the window
        .padding(.bottom, 28)
    }
}

/// How sure a title that left can come back, as a ring. With no certainty to show — the NAS hasn't answered, or nothing
/// it answered with works — it stands as a question mark rather than a plain field.
private struct CertaintyRing: View {
    let links: NasLinks?

    private var pct: Int? { links.flatMap { $0.working > 0 ? ArrOdds.certainty($0) : nil } }

    var body: some View {
        ZStack {
            Circle().stroke(Ink.soft, lineWidth: 5)
            if let pct {
                Circle().trim(from: 0, to: Double(pct) / 100)
                    .stroke(pct >= ArrOdds.safe ? Theme.accent : Theme.orange, style: StrokeStyle(lineWidth: 5, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                VStack(spacing: 1) {
                    Text("\(pct)%").font(.system(size: 20, weight: .bold)).monospacedDigit()
                    Text("come back").font(.system(size: 10)).foregroundStyle(Ink.dim)
                }
            } else {
                Text("?").font(.system(size: 22, weight: .bold)).foregroundStyle(Ink.dim)
            }
        }
        .frame(width: 84, height: 84)
        .accessibilityLabel(pct.map(NasWords.arrivalRing) ?? NasWords.arrivalRingUnknown(answered: links != nil))
    }
}

/// The page of a title that left: when and why, and its place in the Trash.
struct GoneView: View {
    @ObservedObject var model: NasModel
    let open: NasOpen
    /// As it was in the list when its page was opened.
    let gone: NasGone

    /// As the list has it now: the NAS may know more about it since.
    private var listed: NasGone? { model.gone.first { NasWords.id($0) == open.id } }

    /// Its place in the Trash, when the NAS still lists it there.
    private var item: NasTrashed? { model.trashed(listed ?? gone) }

    var body: some View {
        let gone = listed ?? gone
        NasPageFrame(fills: true) {
            BackLink(title: open.back, escape: model.asking == nil) { model.open = nil }.padding(.bottom, 20)
            TitleHead(title: nil, name: gone.title, about: NasWords.about(gone), lead: NasWords.offloaded(gone),
                      trailing: { TrashRing(item: item) })
            if model.said != nil { SaidLine(model: model).padding(.bottom, 16) }
            KeyRow(key: "Left because", width: 160, rule: Theme.border) {
                Text(NasWords.because(gone)).font(.system(size: 13)).fixedSize(horizontal: false, vertical: true)
            } actions: {}
            if let item {
                KeyRow(key: "In the Trash", width: 160, rule: Ink.soft) {
                    let says = NasWords.trashed(item)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(says.text).font(.system(size: 13)).foregroundStyle(says.needsOwner ? Theme.orange : Color.primary)
                        if let folder = item.folder {
                            Text(NasWords.place(folder)).font(.system(size: 11.5)).foregroundStyle(Ink.dim)
                        }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                } actions: {
                    ForEach(StorageButton.levers(item, lists: model.trash?.lists == true)) { lever in
                        PlainAction(lever.rawValue, busy: model.busy.contains(item.id)) {
                            Task { if lever == .putBack { await model.putBack(item) } else { await model.askDelete(item) } }
                        }
                    }
                }
            } else {
                KeyRow(key: "In the Trash", width: 160, rule: Ink.soft) {
                    Text(NasWords.goneNotTrashed).font(.system(size: 13)).foregroundStyle(Ink.dim)
                } actions: {}
            }
        }
        .onChange(of: listed != nil) { _, there in
            if !there, model.open == open { model.open = nil }
        }
    }
}

/// How long a title that left waits in the Trash, as a ring. Without a Trash place that counts days — the Trash doesn't
/// list it, or it isn't waiting to be deleted — it stands as a question mark rather than a plain field.
private struct TrashRing: View {
    let item: NasTrashed?

    var body: some View {
        ZStack {
            Circle().stroke(Ink.soft, lineWidth: 5)
            if let item, item.state == "in", let until = item.until {
                let days = NasWords.daysLeft(until)
                VStack(spacing: 1) {
                    Text(NasWords.number(days)).font(.system(size: 20, weight: .bold)).monospacedDigit()
                    Text(NasWords.count(days, "day")).font(.system(size: 10)).foregroundStyle(Ink.dim)
                }
            } else {
                Text("?").font(.system(size: 22, weight: .bold)).foregroundStyle(Ink.dim)
            }
        }
        .frame(width: 84, height: 84)
        .accessibilityLabel(item.map { NasWords.trashed($0).text } ?? NasWords.goneNotTrashed)
    }
}

/// "Move Example Movie to the Trash?"
struct TrashDialog: View {
    @ObservedObject var model: NasModel
    let plan: OffloadPlan
    let onClose: () -> Void
    @State private var busy = false
    @State private var again = false

    private var one: Bool { plan.titles.count == 1 }

    var body: some View {
        NasDialog(NasWords.trashAsk(plan.titles), onClose: onClose) {
            VStack(alignment: .leading, spacing: 9) {
                if again { mind(NasWords.askedAgain(plan.titles)) }
                Text(NasWords.trashWhat(plan.titles)).font(.system(size: 13)).lineSpacing(3).foregroundStyle(Ink.dim)
                if one { minds(0) }
                ForEach(plan.not, id: \.self, content: mind)
                if !model.canLeave { mind(NasWords.trashShut + ".") }
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.bottom, 14)
            ViewThatFits(in: .vertical) {
                rows
                ScrollView { rows }
            }
            HStack(spacing: 20) {
                Spacer(minLength: 0)
                PlainAction("Cancel", action: onClose)
                if model.canLeave { SolidButton("Move to Trash", busy: busy, ready: !model.justAsked, action: yes) }
            }
            .padding(.top, 7)
        }
        // Still open with another question: something changed since the one the owner said yes to.
        .onChange(of: plan.questions) { again = true }
    }

    private var rows: some View {
        VStack(spacing: 0) {
            ForEach(Array(plan.titles.enumerated()), id: \.element.id) { i, t in
                RuledRow(spacing: 12) {
                    PosterView(t, name: t.title, width: 26)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(t.title).font(.system(size: 13, weight: .semibold))
                        if !one {
                            if NasWords.kept(t) { Text(NasWords.keptByOwner).font(.system(size: 11.5)).foregroundStyle(Ink.dim) }
                            minds(i)
                        }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    if let bytes = plan.questions[i].bytes ?? t.size {
                        Text(NasWords.bytes(bytes)).font(.system(size: 12)).foregroundStyle(Ink.dim).monospacedDigit()
                    }
                }
            }
        }
    }

    private func minds(_ i: Int) -> some View {
        ForEach(NasWords.minds(plan.titles[i], plan.questions[i]), id: \.self, content: mind)
    }

    private func mind(_ text: String) -> some View {
        Text(text).font(.system(size: one ? 13 : 11.5)).foregroundStyle(Theme.orange)
    }

    private func yes() {
        busy = true
        Task {
            await model.sayYes()
            busy = false
        }
    }
}
