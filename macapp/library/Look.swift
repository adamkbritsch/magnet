import SwiftUI

// The parts the pages about the NAS are made of: ruled rows, words to choose from, plain blue text for what
// can be done and at most one solid button on a page. No pills, no cards, no tinted boxes.

enum Ink {
    static let dim = Color.primary.opacity(0.62)
    static let faint = Color.primary.opacity(0.4)
    /// Between rows; `Theme.border` is for what begins a part of the page.
    static let soft = Theme.dynamic(light: Theme.hsl(0, 0, 90), dark: Theme.hsl(0, 0, 18))
    /// Where a picture will be, and an empty bar.
    static let field = Theme.dynamic(light: Theme.hsl(0, 0, 91), dark: Theme.hsl(0, 0, 17))
    /// The band at the bottom of a page.
    static let zone = Theme.dynamic(light: Theme.hsl(0, 0, 97), dark: Theme.hsl(0, 0, 12))
    /// Red under white words; `Theme.red` is for words and too light for that.
    static let danger = Color(nsColor: Theme.hsl(352, 56, 43)), dangerHover = Color(nsColor: Theme.hsl(352, 56, 50))
    /// A dialog: darker than `soft`, so that its rows' lines show.
    static let dialog = Theme.dynamic(light: Theme.hsl(0, 0, 100), dark: Theme.hsl(0, 0, 14))
}

struct Rule: View {
    var color: Color = Theme.border
    var body: some View { Rectangle().fill(color).frame(height: 1).accessibilityHidden(true) }
}

/// What this app has nothing for: a plain field as large as its place, without a word. `rule`: the line over it.
struct PlainPart: View {
    var rule: Color? = Theme.border

    var body: some View {
        VStack(spacing: 9) {
            if let rule { Rule(color: rule) }
            Rectangle().fill(Ink.field)
        }
        .accessibilityHidden(true)
    }
}

/// Text that does something: blue, orange under the pointer.
struct PlainStyle: ButtonStyle {
    var resting: Color = Theme.blue
    @State private var hovering = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(hovering ? Theme.orange : resting)
            .opacity(configuration.isPressed ? 0.7 : 1)
            .contentShape(Rectangle())
            .onHover { hovering = $0 }
    }
}

/// A small action: "Undo", "Keep", "Make Room\u{2026}".
struct PlainAction: View {
    let title: String
    let busy: Bool
    let action: () -> Void

    init(_ title: String, busy: Bool = false, action: @escaping () -> Void) {
        (self.title, self.busy, self.action) = (title, busy, action)
    }

    var body: some View {
        if busy {
            ProgressView().controlSize(.mini).accessibilityLabel("\(title): under way")
        } else {
            Button(action: action) { Text(title).font(.system(size: 12, weight: .medium)).lineLimit(1).fixedSize() }
                .buttonStyle(PlainStyle())
        }
    }
}

/// The page's or the dialog's one solid button.
struct SolidButton: View {
    let title: String
    let busy: Bool
    /// Not while its dialog has only just opened.
    let ready: Bool
    /// Red: what it does can't be undone.
    let danger: Bool
    let action: () -> Void
    @State private var hovering = false

    init(_ title: String, busy: Bool = false, ready: Bool = true, danger: Bool = false, action: @escaping () -> Void) {
        (self.title, self.busy, self.ready, self.danger, self.action) = (title, busy, ready, danger, action)
    }

    var body: some View {
        Button { if !busy, ready { action() } } label: {
            Text(title).font(.system(size: 12.5, weight: .semibold)).lineLimit(1).fixedSize()
                .opacity(busy ? 0 : 1)
                .overlay { if busy { ProgressView().controlSize(.small) } }
                .foregroundStyle(.white)
                .padding(.horizontal, 16).frame(height: 28)
                .background(RoundedRectangle(cornerRadius: 6).fill(danger ? (hovering && !busy && ready ? Ink.dangerHover : Ink.danger)
                                                                   : hovering && !busy && ready ? Theme.hover : Theme.accent))
                .opacity(ready ? 1 : 0.5)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
    }
}

/// A row under a thin line; the first one of a list goes without it.
struct RuledRow<Content: View>: View {
    var first = false
    var spacing: CGFloat = 16
    var pad: CGFloat = 9
    @ViewBuilder let content: Content

    var body: some View {
        VStack(spacing: 0) {
            if !first { Rule(color: Ink.soft) }
            HStack(spacing: spacing) { content }.padding(.top, first ? 0 : pad).padding(.bottom, pad)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A ruled row with what it is about at the left: "Space", then "43 GB on Disk3", then what can be done.
struct KeyRow<Content: View, Actions: View>: View {
    let key: String
    var width: CGFloat = 142
    var rule: Color = Ink.soft
    @ViewBuilder let content: Content
    @ViewBuilder let actions: Actions

    var body: some View {
        VStack(spacing: 0) {
            Rule(color: rule)
            HStack(alignment: .firstTextBaseline, spacing: 14) {
                Text(key).font(.system(size: 12.5)).foregroundStyle(Ink.dim).frame(width: width, alignment: .leading)
                content.frame(maxWidth: .infinity, alignment: .leading)
                HStack(spacing: 18) { actions }
            }
            .padding(.vertical, 11)
        }
    }
}

/// What a page or a part of it is called, over a line.
struct PageHeading<Actions: View>: View {
    let title: String
    var note = ""
    var size: CGFloat = 25
    @ViewBuilder let actions: Actions

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(title).font(.system(size: size, weight: .bold)).tracking(-size * 0.012).accessibilityAddTraits(.isHeader)
            if !note.isEmpty { Text(note).font(.system(size: 12)).foregroundStyle(Ink.dim).monospacedDigit() }
            Spacer(minLength: 0)
            actions
        }
        .padding(.bottom, 14)
    }
}

extension PageHeading where Actions == EmptyView {
    init(title: String, note: String = "", size: CGFloat = 25) { self.init(title: title, note: note, size: size) { EmptyView() } }
}

/// One of the words at the top of a page. While a title is dragged, those that can take it are blue (`can`)
/// and the one under the pointer is filled (`aim`).
struct WordTab: View {
    let title: String
    var count: Int?
    /// The count is of things that need the owner.
    var needsOwner = false
    var on = false
    var far = false
    var can = false
    var aim = false
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                Text(title).font(.system(size: 13, weight: on ? .semibold : .regular))
                    .foregroundStyle(aim ? .white : can ? Theme.blue : hovering ? Theme.orange : on ? Color.primary : Ink.dim)
                if let count {
                    Text("\(count)").font(.system(size: 11.5)).monospacedDigit().foregroundStyle(aim ? .white : needsOwner ? Theme.orange : Ink.faint)
                }
            }
            .background(Theme.accent.opacity(aim ? 1 : 0).padding(-7))
            .contentShape(Rectangle().inset(by: -7))
        }
        .buttonStyle(.plain)
        .opacity(far && !can && !aim && !hovering ? (on ? 0.82 : 0.68) : 1)
        .onHover { hovering = $0 }
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// Words to choose one from.
struct WordTabs<Value: Hashable>: View {
    @Binding var selection: Value
    let words: [(value: Value, title: String, count: Int?)]

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 20) {
            ForEach(words, id: \.value) { word in
                WordTab(title: word.title, count: word.count, on: selection == word.value) { selection = word.value }
            }
        }
    }
}

/// On or off, for `Toggle`.
struct NasSwitch: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            HStack(spacing: 10) {
                configuration.label.font(.system(size: 12))
                Capsule().fill(configuration.isOn ? Theme.accent : Theme.dynamic(light: Theme.hsl(0, 0, 76), dark: Theme.hsl(0, 0, 34)))
                    .frame(width: 32, height: 19)
                    .overlay(alignment: configuration.isOn ? .trailing : .leading) {
                        Circle().fill(.white).frame(width: 15, height: 15).padding(2)
                    }
                    .animation(.easeOut(duration: 0.15), value: configuration.isOn)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityRepresentation { Toggle(isOn: configuration.$isOn) { configuration.label } }
    }
}

/// A number's two small steps, one over the other.
struct Steps: View {
    /// What they change: "goal for Disk3".
    let of: String
    /// nil where it can't go further. The other one stays in its place, so that a click too many isn't one the other way.
    let up: (() -> Void)?
    let down: (() -> Void)?

    var body: some View {
        VStack(spacing: 0) {
            step("chevron.up", "Raise the \(of)", up)
            Rule()
            step("chevron.down", "Lower the \(of)", down)
        }
        .frame(width: 17)
        .clipShape(RoundedRectangle(cornerRadius: 4))
        .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(Theme.border))
        .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 4 }
    }

    @ViewBuilder private func step(_ symbol: String, _ label: String, _ action: (() -> Void)?) -> some View {
        if let action {
            Button(action: action) {
                Image(systemName: symbol).font(.system(size: 7, weight: .bold)).frame(width: 17, height: 11).contentShape(Rectangle())
            }
            .buttonStyle(PlainStyle(resting: Ink.dim))
            .accessibilityLabel(label)
        } else {
            Color.clear.frame(width: 17, height: 11).accessibilityHidden(true)
        }
    }
}

/// The way back from a page that lies over another. Escape does the same, unless a dialog is open.
struct BackLink: View {
    let title: String
    var escape = true
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Image(systemName: "chevron.left").font(.system(size: 10, weight: .semibold))
                Text(title)
            }
            .font(.system(size: 12))
        }
        .buttonStyle(PlainStyle(resting: Ink.dim))
        .keyboardShortcut(escape ? .cancelAction : nil)
        .accessibilityLabel("Back to \(title)")
    }
}

/// A page's frame: it scrolls, with the mockup's room around it.
struct NasPageFrame<Content: View>: View {
    /// Whether it is at least as tall as the window's place for it.
    var fills = false
    @ViewBuilder let content: Content

    var body: some View {
        GeometryReader { place in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) { content }
                    .frame(maxWidth: .infinity, minHeight: fills ? max(0, place.size.height - 60) : nil, alignment: .topLeading)
                    .padding(.init(top: 26, leading: 24, bottom: 34, trailing: 24))
            }
        }
        .background(Theme.surface)
    }
}

/// What a page shows before the NAS has given its first complete list.
struct ReadingNas: View {
    /// Why it can't be read; nil while it is being read.
    let why: String?

    var body: some View {
        Text(why ?? "Reading the NAS\u{2026}").font(.system(size: 12.5)).foregroundStyle(why == nil ? Ink.dim : Theme.orange)
            .multilineTextAlignment(.center).padding(.horizontal, 24)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Theme.surface)
    }
}

/// What just happened, with Undo, or why it didn't. Nothing when there is nothing to say.
struct SaidLine: View {
    @ObservedObject var model: NasModel

    var body: some View {
        if let said = model.said {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(said.text).font(.system(size: 12)).foregroundStyle(said.bad ? Theme.orange : Color.primary)
                    .fixedSize(horizontal: false, vertical: true)
                if said.undo != nil { PlainAction("Undo") { Task { await model.undo() } } }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// Something above a page that needs a person: a line in its colour, what can be done, and a rule.
struct NoticeLine: View {
    let symbol: String
    let text: String
    let tint: Color
    var action: (title: String, run: () -> Void)?

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Image(systemName: symbol).foregroundStyle(tint)
                Text(text).font(.system(size: 12)).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                if let action { PlainAction(action.title, action: action.run) }
            }
            .padding(.horizontal, 24).padding(.vertical, 9)
            Rule()
        }
        .background(Theme.surface)
    }
}

/// An entry of the strip at the top of Transfer.
struct StripTab: View {
    let title: String
    let symbol: String
    /// What needs the owner there.
    var needs = 0
    let on: Bool
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 6) {
                Image(systemName: symbol).font(.system(size: 12))
                Text(title).font(.system(size: 12, weight: .medium)).lineLimit(1).fixedSize()
                if needs > 0 { Text("\(needs)").font(.system(size: 11.5, weight: .bold)).monospacedDigit().foregroundStyle(Theme.orange) }
            }
            .foregroundStyle(hovering ? Theme.orange : Color.primary.opacity(on ? 1 : 0.72))
            .frame(height: 35)
            .overlay(alignment: .bottom) { if on { Rectangle().fill(Theme.blue).frame(height: 2) } }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityLabel(needs > 0 ? "\(title), \(needs) for you" : title)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// A dialog over the page: what it asks, and an X at the top right that Escape presses too.
struct NasDialog<Content: View>: View {
    let label: String
    /// A small line above it: who asks.
    let over: String
    let width: CGFloat
    /// Not in a sheet: that is a card already.
    let card: Bool
    let onClose: () -> Void
    let content: Content

    init(_ label: String, over: String = "", width: CGFloat = 460, card: Bool = true, onClose: @escaping () -> Void, @ViewBuilder content: () -> Content) {
        (self.label, self.over, self.width, self.card, self.onClose, self.content) = (label, over, width, card, onClose, content())
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 7) {
                    if !over.isEmpty { Text(over).font(.system(size: 12)).foregroundStyle(Ink.dim) }
                    Text(label).font(.system(size: 18, weight: .bold)).fixedSize(horizontal: false, vertical: true).accessibilityAddTraits(.isHeader)
                }
                Spacer(minLength: 0)
                Button(action: onClose) {
                    Image(systemName: "xmark").font(.system(size: 12, weight: .semibold)).frame(width: 22, height: 22)
                }
                .buttonStyle(PlainStyle(resting: Ink.dim))
                .keyboardShortcut(.cancelAction)
                .accessibilityLabel("Close")
            }
            .padding(.bottom, 10)
            content
        }
        .padding(.init(top: 22, leading: 24, bottom: 20, trailing: 24))
        .frame(width: width)
        // The shadow is the shape's: one on the whole dialog falls from its texts and buttons too.
        .background { if card { RoundedRectangle(cornerRadius: 10).fill(Ink.dialog).shadow(color: .black.opacity(0.35), radius: 24, y: 10) } }
        .overlay { if card { RoundedRectangle(cornerRadius: 10).strokeBorder(Theme.border) } }
        // While the keyboard is in a field, Escape doesn't reach the X.
        .onExitCommand(perform: onClose)
        .accessibilityElement(children: .contain)
        .accessibilityAddTraits(.isModal)
    }
}

/// A list in a dialog: as tall as it is, up to `max` or what the window has room for, and then it scrolls. `long`: it is taller than
/// that for certain, so only the rows in sight are made; to see whether a list fits, all of them have to be.
struct DialogList<Content: View>: View {
    let max: CGFloat
    var long = false
    @ViewBuilder let content: Content

    var body: some View {
        AtMost(height: max) {
            if long { scrolling } else {
                ViewThatFits(in: .vertical) {
                    VStack(alignment: .leading, spacing: 0) { content }
                    scrolling
                }
            }
        }
    }

    private var scrolling: some View {
        ScrollView { LazyVStack(alignment: .leading, spacing: 0) { content }.padding(.horizontal, 24) }.padding(.horizontal, -24)
    }
}

/// A frame with a greatest height takes all of it; this one is only as tall as what is in it.
private struct AtMost: Layout {
    let height: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        subviews.first?.sizeThatFits(ProposedViewSize(width: proposal.width, height: min(proposal.height ?? height, height))) ?? .zero
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        subviews.first?.place(at: bounds.origin, proposal: ProposedViewSize(bounds.size))
    }
}

/// A title's picture, or its name in the middle of a grey field. Its corners are square.
struct PosterView: View {
    let title: NasTitle?
    let name: String
    /// nil: as wide as its place.
    let width: CGFloat?
    @ObservedObject private var posters = Posters.shared
    /// The last picture that came, and whose it is: this view may show another title by now.
    @State private var got: (key: String, image: NSImage)?
    @State private var place: CGFloat = 0
    @Environment(\.displayScale) private var scale

    init(_ title: NasTitle?, name: String, width: CGFloat? = nil) { (self.title, self.name, self.width) = (title, name, width) }

    private var key: String { title?.poster ?? "" }
    private var pixels: Int { Int((width ?? place) * scale) }

    var body: some View {
        Ink.field
            .aspectRatio(2 / 3, contentMode: .fit)
            .frame(width: width)
            .overlay {
                if let shown = got.flatMap({ $0.key == key ? $0.image : nil }) ?? posters.kept(key, pixels: pixels) {
                    Image(nsImage: shown).resizable().aspectRatio(contentMode: .fill)
                } else if (width ?? place) >= 60 {
                    Text(name).font(.system(size: 12, weight: .semibold)).foregroundStyle(Ink.faint).multilineTextAlignment(.center).padding(8)
                }
            }
            .clipped()
            .background(GeometryReader { g in Color.clear.onAppear { place = g.size.width }.onChange(of: g.size.width) { _, w in place = w } })
            .task(id: "\(key) \(Posters.size(pixels))") {
                guard pixels > 0 else { return }
                let key = key
                if let image = await posters.image(key, pixels: pixels), !Task.isCancelled { got = (key, image) }
            }
            .accessibilityHidden(true)
    }
}
