import SwiftUI
import UniformTypeIdentifiers

private extension UTType {
    /// What a dragged title is. Nothing else in the window or on the Mac takes it, and the words take nothing else.
    static let nasTitle = UTType(exportedAs: "magnet.nas-title")
}

/// Library: what stays, what visits and what left. The words stay above the wall while it scrolls: they are where a
/// title is dropped, and the line under them says what became of it.
struct LibraryView: View {
    @ObservedObject var model: NasModel
    @StateObject private var drag = TitleDrag { NSEvent.pressedMouseButtons & 1 == 1 }
    @State private var find = ""
    /// The word the dragged title is over.
    @State private var aimed: LibraryTab?

    var body: some View {
        if let titles = model.titles {
            let words = LibraryLists.words(model.has), tab = words.contains(model.libraryTab) ? model.libraryTab : .all
            VStack(alignment: .leading, spacing: 0) {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 20) {
                        self.words(words, on: tab, counts: LibraryLists.counts(titles, gone: model.gone.count))
                        Spacer(minLength: 0)
                        FindField(text: $find)
                    }
                    if model.said != nil { SaidLine(model: model) } else if let about = NasWords.library(tab, canLeave: model.canLeave) { DimLine(text: about) }
                }
                .padding(.init(top: 26, leading: 24, bottom: 8, trailing: 24))
                LibraryWall(model: model, drag: drag, tab: tab, find: find, shelf: LibraryLists.shelf(titles, tab: tab, find: find),
                            gone: tab == .offloaded ? LibraryLists.gone(model.gone, find: find) : []).id(tab)
            }
            .background(Theme.surface)
            .task(id: drag.held?.id) { await drag.follow() }
        } else {
            ReadingNas(why: model.missing([.titles]))
        }
    }

    private func words(_ words: [LibraryTab], on: LibraryTab, counts: [LibraryTab: Int]) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 20) {
            ForEach(words, id: \.self) { word in
                let can = drag.held.map { LibraryLists.takes(word, $0) } ?? false
                WordTab(title: word.title, count: counts[word], on: word == on, far: word == .offloaded, can: can, aim: can && aimed == word) {
                    model.said = nil
                    model.libraryTab = word
                }
                // Easier to hit than the word alone.
                .padding(.horizontal, 10).padding(.vertical, 14).contentShape(Rectangle())
                .onDrop(of: [.nasTitle], delegate: WordDrop(word: word, drag: drag, aimed: $aimed) { t in Task { await model.send(t, to: word) } })
                .padding(.horizontal, -10).padding(.vertical, -14)
            }
        }
    }
}

/// A word that takes the title that is held, when it can.
private struct WordDrop: DropDelegate {
    let word: LibraryTab
    let drag: TitleDrag
    @Binding var aimed: LibraryTab?
    let send: (NasTitle) -> Void

    func validateDrop(info: DropInfo) -> Bool { drag.held.map { LibraryLists.takes(word, $0) } ?? false }
    func dropEntered(info: DropInfo) { aimed = word }
    func dropUpdated(info: DropInfo) -> DropProposal? { DropProposal(operation: .move) }
    func dropExited(info: DropInfo) { if aimed == word { aimed = nil } }

    func performDrop(info: DropInfo) -> Bool {
        aimed = nil
        guard let t = drag.drop() else { return false }
        send(t)
        return true
    }
}

private struct DimLine: View {
    let text: String
    var body: some View { Text(text).font(.system(size: 12)).foregroundStyle(Ink.dim).fixedSize(horizontal: false, vertical: true) }
}

private struct FindField: View {
    @Binding var text: String

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 7) {
                Image(systemName: "magnifyingglass").font(.system(size: 11.5)).foregroundStyle(Ink.faint)
                TextField(NasWords.libraryFind, text: $text).textFieldStyle(.plain).font(.system(size: 12.5))
                if !text.isEmpty {
                    Button { text = "" } label: { Image(systemName: "xmark").font(.system(size: 9.5, weight: .semibold)).foregroundStyle(Ink.dim) }
                        .buttonStyle(.plain).accessibilityLabel("Clear")
                }
            }
            .frame(height: 25)
            Rule()
        }
        .frame(minWidth: 110, maxWidth: 220)
    }
}

/// Everything under the words.
private struct LibraryWall: View {
    @ObservedObject var model: NasModel
    @ObservedObject var drag: TitleDrag
    let tab: LibraryTab
    let find: String
    let shelf: Shelf
    let gone: [NasGone]
    @State private var mouse = WallMouse()

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 44) {
                if shelf.films.isEmpty, shelf.shows.isEmpty, gone.isEmpty { DimLine(text: NasWords.libraryEmpty(tab, find: find, canLeave: model.canLeave)) }
                part(NasWords.libraryFilms, shelf.films, gone.filter { $0.kind == "movie" })
                part(NasWords.libraryShows, shelf.shows, gone.filter { $0.kind != "movie" })
            }
            .frame(maxWidth: .infinity, alignment: .topLeading)
            .padding(.init(top: 14, leading: 24, bottom: 34, trailing: 24))
            .contentShape(Rectangle())
            .coordinateSpace(.named(Self.space))
            .onContinuousHover(coordinateSpace: .named(Self.space)) { phase in
                if case .active(let p) = phase { mouse.moved(to: p) } else { mouse.moved(to: nil) }
            }
        }
    }

    static let space = "library"

    @ViewBuilder private func part(_ heading: String, _ titles: [NasTitle], _ gone: [NasGone]) -> some View {
        if !titles.isEmpty || !gone.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                PageHeading(title: heading, note: NasWords.freed(gone))
                Rule()
                if gone.isEmpty {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 120), spacing: 22, alignment: .top)], alignment: .leading, spacing: 24) {
                        ForEach(titles) { title($0) }
                    }
                    .padding(.top, 18)
                } else {
                    LazyVStack(spacing: 0) { ForEach(Array(gone.enumerated()), id: \.element) { GoneRow(model: model, gone: $1, first: $0 == 0) } }
                        .padding(.top, 9)
                }
            }
        }
    }

    private func title(_ t: NasTitle) -> some View {
        let line = model.line(of: t)
        return WallTitle(t: t, under: NasWords.under(t, tab: tab, line: line, stage: model.stage), way: LibraryLists.way(t, line: line),
                         busy: model.busy.contains(t.id), mouse: mouse, open: { model.open = NasOpen(id: t.id, back: AutoPane.library.title) },
                         hold: { drag.begin(t) }, send: { to in Task { await model.send(t, to: to) } })
            .opacity(drag.held?.id == t.id ? 0.35 : 1)
    }
}

/// A title on the wall: its picture and name, which open its page, and the action that comes out from under them.
private struct WallTitle: View {
    let t: NasTitle
    let under: Mark
    let way: LibraryTab?
    let busy: Bool
    let mouse: WallMouse
    let open: () -> Void
    let hold: () -> Void
    let send: (LibraryTab) -> Void
    @State private var hovering = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button(action: open) {
                // Dragged from inside the button: around it, the button would keep the mouse and no drag would ever begin.
                if way != nil, !busy {
                    face.onDrag {
                        hold()
                        let title = NSItemProvider()
                        title.registerDataRepresentation(forTypeIdentifier: UTType.nasTitle.identifier, visibility: .ownProcess) { [id = t.id] done in
                            done(Data(id.utf8), nil)
                            return nil
                        }
                        return title
                    }
                } else {
                    face
                }
            }
            .buttonStyle(.plain)
            .onHover { hovering = $0 }
            .help(t.made ? NasWords.libraryMade : "")
            .accessibilityActions { if let way, !busy { Button(way.moveHere) { send(way) } } }
            CreepingAction(id: t.id, way: way, busy: busy, mouse: mouse, send: send)
        }
        .onGeometryChange(for: CGRect.self) { $0.frame(in: .named(LibraryWall.space)) } action: { mouse.places[t.id] = $0 }
        .onDisappear { mouse.places[t.id] = nil }
    }

    private var face: some View {
        VStack(alignment: .leading, spacing: 0) {
            PosterView(t, name: t.title)
            Text(t.title).font(.system(size: 13, weight: .semibold)).foregroundStyle(hovering ? Theme.orange : Color.primary)
                .padding(.top, 9).padding(.bottom, 2)
            Text(under.text).font(.system(size: 12)).foregroundStyle(under.needsOwner ? Theme.orange : Ink.dim)
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
    }
}

/// "Move to Visiting", under a title. VoiceOver finds it as an action of the title.
private struct CreepingAction: View {
    let id: String
    let way: LibraryTab?
    let busy: Bool
    @ObservedObject var mouse: WallMouse
    let send: (LibraryTab) -> Void
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        let out = busy || mouse.out == id
        ZStack(alignment: .leading) {
            Color.clear
            if let way {
                PlainAction(way.moveHere, busy: busy) { send(way) }
                    .opacity(out ? 1 : 0)
                    .offset(y: out || still ? 0 : -20)
                    .disabled(!out)
                    .allowsHitTesting(out)
            }
        }
        .frame(height: 20)
        .clipped()
        .animation(still ? .easeInOut(duration: 0.2) : out ? .timingCurve(0.2, 0.75, 0.25, 1, duration: 0.42).delay(0.08) : .easeIn(duration: 0.22),
                   value: out)
        .accessibilityHidden(!busy)
    }
}

/// A title that left. Its name opens its page; the field stands for what this app has nothing for.
private struct GoneRow: View {
    let model: NasModel
    let gone: NasGone
    let first: Bool
    @State private var hovering = false

    var body: some View {
        RuledRow(first: first, spacing: 22) {
            Button { model.open = NasOpen(id: NasWords.id(gone), back: AutoPane.library.title, gone: gone) } label: {
                HStack(spacing: 13) {
                    PosterView(nil, name: gone.title, width: 30)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(gone.title).font(.system(size: 13, weight: .semibold)).foregroundStyle(hovering ? Theme.orange : Color.primary)
                            if let year = gone.year { Text(String(year)).foregroundStyle(Ink.dim) }
                        }
                        Text("\(NasWords.left(gone)) \u{00B7} \(NasWords.because(gone))").foregroundStyle(Ink.dim)
                    }
                    .font(.system(size: 12))
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    // Its place stays empty when the NAS doesn't know it.
                    Text(gone.bytes.map(NasWords.bytes) ?? "").font(.system(size: 12)).foregroundStyle(Ink.dim).monospacedDigit().frame(width: 62, alignment: .trailing)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .onHover { hovering = $0 }
            GoneRowField(model: model, gone: gone)
        }
    }
}

/// What stands at the right of a title that left: its place in the Trash, when the NAS still lists it there, with the
/// first thing the owner can do about it. Without a Trash place the field stands empty.
private struct GoneRowField: View {
    @ObservedObject var model: NasModel
    let gone: NasGone

    /// Its place in the Trash, when the NAS still lists it there.
    private var item: NasTrashed? { model.trashed(gone) }

    private var says: Mark? { item.map { NasWords.trashed($0) } }

    var body: some View {
        if let item, let says {
            HStack(spacing: 14) {
                Text(says.text).font(.system(size: 12)).foregroundStyle(says.needsOwner ? Theme.orange : Ink.dim)
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if let lever = StorageButton.levers(item, lists: model.trash?.lists == true).first {
                    PlainAction(lever.rawValue, busy: model.busy.contains(item.id)) {
                        Task { if lever == .putBack { await model.putBack(item) } else { await model.askDelete(item) } }
                    }
                }
            }
            .frame(minWidth: 130, maxWidth: 362, alignment: .trailing)
            .frame(height: 45)
        }
    }
}
