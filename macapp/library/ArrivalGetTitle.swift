import SwiftUI

extension NasWords {
    /// The Get-a-title dialog's head and the one sentence under it.
    static func getTitleHead(film: Bool) -> String { film ? "Get a Movie" : "Get a Show" }

    static func getTitleText(film: Bool) -> String {
        "Search for any \(film ? "movie" : "show") and Magnet tries to download it right away. One you offloaded comes right back."
    }

    /// The search field's hint, and the two sections its results split into.
    static let getTitleField = "Type a title"
    static let offloadedSection = "Offloaded"
    static let newSection = "New"

    /// A title Plex already has, so there is nothing to fetch — it is only named here.
    static let youHaveIt = "You have it"

    /// The empty states, in the order they can come up.
    static func nothingOffloaded(film: Bool) -> String {
        film ? "None of your movies are offloaded. Type a title to find a new one." : "None of your shows are offloaded. Type a title to find a new one."
    }

    static func nothingByName(film: Bool) -> String { film ? "No movie by that name." : "No show by that name." }
    static let nothingElse = "Nothing else by that name."
    static let searchUnanswered = "The search doesn\u{2019}t answer right now. Try again in a minute."

    /// Where what this fetch brings in lands, chosen before there is anything to fetch.
    static let thenIt = "Then it\u{2019}s"
    static let thenVisiting = "Visiting, for a month or longer"
    static let thenStaying = "Staying, for good"
}

/// The dialog that fetches one more title: whatever of it is already offloaded, and whatever Plex holds under that name.
struct ArrivalGetTitle: View {
    @ObservedObject var model: NasModel
    let film: Bool
    let onClose: () -> Void
    @State private var find = ""
    @State private var after = After.visiting

    /// Where a title this fetch brings in lands. Nothing on the NAS carries this yet, so it is only kept here.
    private enum After { case visiting, staying }

    var body: some View {
        let all = model.incoming(film: film)
        let offloaded = find.isEmpty ? all : all.filter { $0.title.localizedStandardContains(find) }
        // A title already offloaded is not also new, even when its name matches.
        let fresh = find.isEmpty ? [] : (model.titles ?? []).filter { t in
            t.film == film && t.title.localizedStandardContains(find)
                && !offloaded.contains { off in t.folders.contains { folder in off.path == folder || off.path.hasPrefix(folder + "/") } }
        }
        NasDialog(NasWords.getTitleHead(film: film), width: 500, onClose: onClose) {
            Text(NasWords.getTitleText(film: film))
                .font(.system(size: 13)).lineSpacing(3).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
            TextField(NasWords.getTitleField, text: $find)
                .textFieldStyle(.plain).font(.system(size: 13)).padding(.horizontal, 10).frame(height: 30)
                .background(Theme.surface).overlay(Rectangle().strokeBorder(Theme.border))
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    content(offloaded, fresh)
                    if !find.isEmpty { afterChoice.padding(.top, 12) }
                }
                .padding(.horizontal, 24).padding(.vertical, 12)
            }
            .frame(height: 308).padding(.horizontal, -24)
            Rule().padding(.horizontal, -24)
            HStack(spacing: 20) {
                Spacer(minLength: 0)
                PlainAction("Cancel", action: onClose)
            }
            .frame(height: 28).padding(.top, 14)
        }
    }

    @ViewBuilder private func content(_ offloaded: [ArrItem], _ fresh: [NasTitle]) -> some View {
        if find.isEmpty {
            if offloaded.isEmpty { nothing(NasWords.nothingOffloaded(film: film)) } else { section(NasWords.offloadedSection); rows(offloaded) }
        } else if model.arriving == nil {
            nothing(NasWords.searchUnanswered)
        } else if offloaded.isEmpty && fresh.isEmpty {
            nothing(NasWords.nothingByName(film: film))
        } else {
            if !offloaded.isEmpty { section(NasWords.offloadedSection); rows(offloaded) }
            if fresh.isEmpty {
                if !offloaded.isEmpty { nothing(NasWords.nothingElse) }
            } else { section(NasWords.newSection); ForEach(Array(fresh.enumerated()), id: \.element.id) { (i, t) in freshRow(t, first: i == 0) } }
        }
    }

    private func section(_ text: String) -> some View {
        Text(text).font(.system(size: 12, weight: .semibold)).foregroundStyle(Ink.dim)
            .padding(.top, 6).padding(.bottom, 4)
    }

    private func nothing(_ text: String) -> some View {
        Text(text).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true)
    }

    private func rows(_ items: [ArrItem]) -> some View {
        ForEach(Array(items.enumerated()), id: \.element.id) { (i, item) in offloadedRow(item, first: i == 0) }
    }

    /// A title that left: its health as the NAS words it, and Bring Back unless it is already on its way.
    private func offloadedRow(_ item: ArrItem, first: Bool) -> some View {
        let t = model.title(in: item.path)
        return RuledRow(first: first) {
            OpensTitle(model: model, title: t) { PosterView(t, name: item.title, width: 26) }.accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                OpensTitle(model: model, title: t) { Text(item.title).font(.system(size: 13, weight: .semibold)).lineLimit(1) }
                Text(item.health).font(.system(size: 12)).foregroundStyle(Ink.dim).lineLimit(1)
            }
            Spacer(minLength: 0)
            if model.onTheWay(item) {
                Text(NasWords.incomingState("arriving")).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize()
            } else if model.busy.contains(item.path) {
                PlainAction("Bring Back", busy: true) {}
            } else {
                PlainAction("Bring Back") { Task { await model.pull(.getItNow, item: item) } }
            }
        }
    }

    /// A title Plex holds under that name but this half of the page doesn't: named, with its year, and nothing to press.
    private func freshRow(_ t: NasTitle, first: Bool) -> some View {
        RuledRow(first: first) {
            OpensTitle(model: model, title: t) { PosterView(t, name: t.title, width: 26) }.accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                OpensTitle(model: model, title: t) { Text(t.title).font(.system(size: 13, weight: .semibold)).lineLimit(1) }
                Text([t.year.map(String.init), t.edition].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", "))
                    .font(.system(size: 12)).foregroundStyle(Ink.dim)
            }
            Spacer(minLength: 0)
            Text(NasWords.youHaveIt).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize()
        }
    }

    /// The landing spot of whatever this fetch brings in; a choice kept only while it is on screen.
    private var afterChoice: some View {
        HStack(spacing: 14) {
            Text(NasWords.thenIt).font(.system(size: 12)).foregroundStyle(Ink.dim)
            afterOption(NasWords.thenVisiting, on: after == .visiting) { after = .visiting }
            afterOption(NasWords.thenStaying, on: after == .staying) { after = .staying }
            Spacer(minLength: 0)
        }
    }

    private func afterOption(_ text: String, on: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(text).font(.system(size: 12)) }
            .buttonStyle(.plain)
            .foregroundStyle(on ? Theme.orange : Ink.dim)
            .accessibilityAddTraits(on ? .isSelected : [])
    }
}