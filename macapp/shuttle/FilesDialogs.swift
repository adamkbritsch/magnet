import SwiftUI

// What Files asks before it does something. Every question stands in the same frame: a heading, an X that Escape
// presses too, Cancel, and one solid button. They are sheets, so nothing under them gets a click or a key.

/// The words of the questions that depend on what they are about.
enum FilesAsk {
    /// `ready` once the count is there: a reflexive click can't come before what is at stake is on screen.
    static func delete(_ items: [Entry], stat: StatResult?, where place: String, note: String?) -> (title: String, text: String, ready: Bool) {
        let title = items.count == 1 ? "Delete \u{201C}\(items[0].name)\u{201D}?" : "Delete \(items.count) items?"
        guard let stat else { return (title, "Checking what is there\u{2026}", false) }
        let mine = !items.contains { $0.path.hasPrefix("/queue/") || $0.path.hasPrefix("/seedbox/") }
        let what = [items.count == 1 && !stat.isDir ? "" : FilesWords.count(stat.files, "file"), FilesWords.size(stat.bytes), place.isEmpty ? "" : "in " + place]
        return (title, [what.filter { !$0.isEmpty }.joined(separator: ", ") + ".", note ?? "", mine ? (items.count == 1 ? "It goes" : "They go") + " to the Trash." : "This can\u{2019}t be undone."]
            .filter { !$0.isEmpty }.joined(separator: " "), true)
    }

    /// The folder all of them are in; nothing when it isn't one.
    static func place(_ items: [Entry]) -> String {
        let folders = Set(items.map { parent($0.path) })
        return folders.count == 1 ? FilesWords.spot(folders.first!) : ""
    }

    /// What a move takes. `sameVolume`: nil where there are no volumes to speak of.
    static func move(_ items: [Entry], to: String, from: String, sameVolume: Bool?, home: FileTags.Home = .init()) -> String {
        let one = items.count == 1, they = one ? "it\u{2019}s" : "they\u{2019}re"
        if to == from { return (one ? "It\u{2019}s" : "They\u{2019}re") + " already here." }
        guard let sameVolume else { return "" }
        guard home.can else { return home.says }
        // The NAS moves a title when it gets to it, which isn't always at once.
        return sameVolume ? (home.says.isEmpty ? "Same volume, so it only takes a moment." : "Same volume, so nothing is copied. " + home.says)
            : "That\u{2019}s another volume, so \(they) copied there and the " + (one ? "original goes once the copy checks out." : "originals go once the copies check out.")
    }

    static func clash(_ report: ConflictReport, where place: String) -> String {
        let n = report.conflicts.count
        if report.folder { return "In \(place). What is sent goes into it." }
        if n == 1, !report.inside { return "In \(place)." }
        return (report.truncated ? "At least " : "") + FilesWords.count(n, "file") + " in \(place) " + (n == 1 ? "has the same name." : "have the same names.")
    }
}

// MARK: - What they are made of

struct FilesDialog<Content: View, Answer: View>: View {
    let title: String
    let width: CGFloat
    let onClose: () -> Void
    /// Another answer, which isn't the usual one. It stands at the other end, so it never comes up under a hand that waits
    /// for the button.
    let other: (title: String, action: () -> Void)?
    let content: Content
    let answer: Answer

    init(_ title: String, width: CGFloat = 460, onClose: @escaping () -> Void, other: (String, () -> Void)? = nil,
         @ViewBuilder content: () -> Content, @ViewBuilder answer: () -> Answer) {
        (self.title, self.width, self.onClose, self.other) = (title, width, onClose, other)
        (self.content, self.answer) = (content(), answer())
    }

    var body: some View {
        NasDialog(title, width: width, card: false, onClose: onClose) {
            content
            if Answer.self != EmptyView.self {
                HStack(spacing: 20) {
                    if let other { PlainAction(other.title, action: other.action) }
                    Spacer(minLength: 0)
                    PlainAction("Cancel", action: onClose)
                    answer
                }
                // As high without its button, so nothing moves when that comes.
                .frame(minHeight: 28).padding(.top, 16)
            }
        }
        .background(Ink.dialog)
        .presentationBackground(Ink.dialog)
    }
}

extension FilesDialog where Answer == EmptyView {
    init(_ title: String, width: CGFloat = 460, onClose: @escaping () -> Void, @ViewBuilder content: () -> Content) {
        self.init(title, width: width, onClose: onClose, content: content) { EmptyView() }
    }
}

/// The dialog's one solid button, there once it can be used.
private struct Answer: View {
    let title: String
    var ready = true
    var danger = false
    /// It deletes something, once that is counted. Return doesn't press it, and its room is kept while the count is on its
    /// way: it must never come up where Cancel stood a moment ago.
    var counts = false
    let action: () -> Void

    var body: some View {
        if ready || counts {
            SolidButton(title, danger: danger, action: action)
                .keyboardShortcut(counts ? nil : .defaultAction)
                .disabled(!ready).opacity(ready ? 1 : 0).accessibilityHidden(!ready)
        }
    }
}

private struct Say: View {
    let text: String
    var needsOwner = false
    init(_ text: String, needsOwner: Bool = false) { (self.text, self.needsOwner) = (text, needsOwner) }

    var body: some View {
        Text(text).font(.system(size: 12.5)).lineSpacing(2).foregroundStyle(needsOwner ? Theme.orange : Ink.dim)
            .fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct Field: View {
    let hint: String
    @Binding var text: String
    /// The keyboard is in it when the dialog opens. It has no `onSubmit`: with one, Return wouldn't reach the dialog's button.
    var first = false
    @FocusState private var typing: Bool

    var body: some View {
        TextField(hint, text: $text).textFieldStyle(.plain).font(.system(size: 12.5)).focused($typing)
            .padding(.horizontal, 10).frame(height: 30)
            .background(Theme.surface)
            .overlay(Rectangle().strokeBorder(typing ? Theme.blue : Theme.border))
            .accessibilityLabel(hint)
            // From a task, as in a pane's own fields: earlier than that the keyboard sometimes never comes.
            .task { if first { typing = true } }
    }
}

/// One of several to choose from.
private struct Pick: View {
    let title: String
    var more = ""
    let on: Bool
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.system(size: 12.5, weight: on ? .semibold : .regular)).foregroundStyle(hovering ? Theme.orange : on ? Color.primary : Ink.dim)
                    if !more.isEmpty { Text(more).font(.system(size: 11.5)).foregroundStyle(Ink.dim).lineLimit(2) }
                }
                Spacer(minLength: 0)
                Image(systemName: "checkmark").font(.system(size: 11, weight: .semibold)).foregroundStyle(Theme.blue).opacity(on ? 1 : 0)
            }
            .padding(.vertical, 7)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityLabel(title)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// A list inside a dialog, never so high that the buttons under it leave the screen.
private struct Listed<Content: View>: View {
    var height: CGFloat = 220
    /// Only as high as what is in it.
    var hugs = false
    @ViewBuilder let content: Content

    var body: some View {
        ScrollView { content.frame(maxWidth: .infinity, alignment: .leading) }
            .frame(minHeight: hugs ? nil : height, maxHeight: height).fixedSize(horizontal: false, vertical: hugs)
            .background(Theme.surface)
            .overlay(Rectangle().strokeBorder(Theme.border))
    }
}

/// "The new one", then what is known about it.
private struct SideRow: View {
    let key: String
    let name: String
    let about: String
    var bad = false

    var body: some View {
        KeyRow(key: key, width: 110) {
            VStack(alignment: .leading, spacing: 2) {
                if !name.isEmpty { Text(name).font(.system(size: 12.5)).lineLimit(1).truncationMode(.middle).help(name) }
                if !about.isEmpty { Text(about).font(.system(size: name.isEmpty ? 12.5 : 11.5)).foregroundStyle(bad ? Theme.orange : name.isEmpty ? Color.primary : Ink.dim) }
            }
        } actions: { EmptyView() }
    }
}

private func usable(_ name: String) -> Bool { !name.isEmpty && name != "." && name != ".." && !name.contains("/") }
private func parent(_ path: String) -> String { (path as NSString).deletingLastPathComponent }

// MARK: - The questions

struct DeleteSheet: View {
    let items: [Entry]
    /// What is in all of them together; nil until the other side has counted.
    let stat: StatResult?
    let place: String
    let onCancel: () -> Void
    let onConfirm: () -> Void
    /// What else happens: torrents leaving qBittorrent with their files.
    var note: String?

    var body: some View {
        let ask = FilesAsk.delete(items, stat: stat, where: place, note: note)
        FilesDialog(ask.title, onClose: onCancel) { Say(ask.text) } answer: {
            Answer(title: "Delete", ready: ask.ready, danger: true, counts: true, action: onConfirm)
        }
    }
}

struct NewFolderSheet: View {
    let place: String
    @Binding var name: String
    let onCancel: () -> Void
    let onConfirm: (String) -> Void

    var body: some View {
        let given = name.trimmingCharacters(in: .whitespaces)
        FilesDialog("New Folder", onClose: onCancel) {
            Say("In \(place).").padding(.bottom, 12)
            Field(hint: "Name", text: $name, first: true)
        } answer: {
            Answer(title: "Create", ready: !given.isEmpty) { onConfirm(given) }
        }
    }
}

struct RenameSheet: View {
    let entry: Entry
    @Binding var name: String
    /// On the seedbox: the folder its copy goes to. The thing itself keeps its name there, which the dialog has to say.
    var arriving: String?
    let onCancel: () -> Void
    let onConfirm: (String) -> Void

    private var about: String {
        if let arriving { return "It keeps its name on the seedbox, so it can still be shared from there. It\u{2019}s sent to \(arriving) under the new one." }
        return "In \(FilesWords.spot(parent(entry.path)))."
            + (entry.path.hasPrefix("/queue/") ? " If a transfer is still writing to it, it gets the new name when that ends." : "")
    }

    var body: some View {
        let given = name.trimmingCharacters(in: .whitespacesAndNewlines)
        FilesDialog("Rename", onClose: onCancel) {
            Say(about).padding(.bottom, 12)
            Field(hint: "New name", text: $name, first: true)
        } answer: {
            Answer(title: arriving == nil ? "Rename" : "Send with This Name", ready: usable(given) && given != entry.name) { onConfirm(given) }
        }
    }
}

/// Where things go: a folder is chosen or looked into, or a new one is made. It opens where they are, because the folder
/// they should go to is often beside that one. On the NAS the way up ends at the volumes: one of those can be chosen, but
/// nothing can be put beside them.
struct MoveToFolderSheet: View {
    let items: [Entry]
    /// Says how far up one may go.
    let backend: FileBackend
    let path: String
    let folders: [Entry]
    let loading: Bool
    /// Where they are now.
    let origin: String
    @Binding var newName: String
    @Binding var chosen: String?
    let onNavigate: (String) -> Void
    let onCancel: () -> Void
    let onConfirm: () -> Void

    /// What the NAS said about the last folder it was asked about.
    @State private var home: (folder: String, says: FileTags.Home)?

    private var known: FileTags.Home { home.flatMap { $0.folder == goes ? $0.says : nil } ?? .init() }
    private var given: String { newName.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var inside: Bool { backend.isInsideRoot(path) }
    private var joins: Bool { chosen == nil && folders.contains { $0.name == given } }
    /// Nothing while no folder is named that they could go to.
    private var goes: String? {
        if let chosen { return chosen }
        guard inside, given.isEmpty || usable(given) else { return nil }
        return given.isEmpty ? path : (path as NSString).appendingPathComponent(given)
    }

    private var note: String {
        guard let goes else { return inside ? "A folder can\u{2019}t have that name." : "Choose a volume, or open one." }
        let takes = FilesAsk.move(items, to: goes, from: origin, sameVolume: backend.kind == .nas ? !backend.kind.crossesVolumes(items.first?.path ?? "", into: goes) : nil, home: known)
        return (joins ? "That folder is there already, so \(items.count == 1 ? "it\u{2019}s" : "they\u{2019}re") added to it. " : "") + takes
    }

    var body: some View {
        FilesDialog(items.count == 1 ? "Move \u{201C}\(items[0].name)\u{201D}" : "Move \(items.count) items", width: 480, onClose: onCancel) {
            HStack(spacing: 8) {
                if let up = backend.moveParent(of: path) {
                    Button { onNavigate(up) } label: { Image(systemName: "chevron.left").font(.system(size: 11, weight: .semibold)).frame(width: 16, height: 20) }
                        .buttonStyle(PlainStyle(resting: Ink.dim)).help("Enclosing folder").accessibilityLabel("Enclosing folder")
                }
                let place = FilesWords.place(path)
                Text(place.isEmpty ? "All volumes" : place).font(.system(size: 12.5, weight: .semibold)).lineLimit(1).truncationMode(.head).help(place)
                Spacer(minLength: 0)
                if loading { ProgressView().controlSize(.mini) }
            }
            .frame(height: 24).padding(.bottom, 6)
            Listed {
                LazyVStack(spacing: 0) {
                    if folders.isEmpty, !loading { Say("No folders in here.").padding(11) }
                    ForEach(folders) { folder in
                        HStack(spacing: 8) {
                            Image(systemName: "folder.fill").font(.system(size: 11.5)).foregroundStyle(Theme.accent)
                            Pick(title: folder.name, on: chosen == folder.path) { chosen = folder.path }
                            Button { onNavigate(folder.path) } label: { Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).frame(width: 24, height: 24) }
                                .buttonStyle(PlainStyle(resting: Ink.dim)).help("Look inside").accessibilityLabel("Look inside \(folder.name)")
                        }
                        .padding(.leading, 11).padding(.trailing, 5)
                        Rule(color: Ink.soft)
                    }
                }
            }
            if inside {
                Field(hint: "Or a new folder in here", text: $newName)
                    .onChange(of: newName) { _, new in if !new.isEmpty { chosen = nil } }
                    .padding(.top, 8)
            }
            Say(note).padding(.top, 11)
        } answer: {
            Answer(title: chosen != nil || joins ? "Move" : usable(given) && inside ? "Create and Move" : "Move Here", ready: goes != nil && goes != origin && known.can, action: onConfirm)
        }
        .task(id: goes) {
            guard backend.kind == .nas, let goes, goes != origin else { return }
            let says = await FileTags.home(items, into: goes, on: backend)
            if !Task.isCancelled { home = (goes, says) }
        }
    }
}

/// Something could not be moved because the name is taken there. Only these two ways: the finer choices of a transfer mean
/// nothing for a move, which is one step.
struct MoveClashSheet: View {
    let name: String
    let place: String
    @Binding var rename: String
    let onCancel: () -> Void
    let onOverwrite: () -> Void
    let onRename: () -> Void

    var body: some View {
        let given = rename.trimmingCharacters(in: .whitespacesAndNewlines)
        FilesDialog("\u{201C}\(name)\u{201D} is already in that folder", onClose: onCancel, other: ("Replace", onOverwrite)) {
            Say("In \(place). Give it another name, or replace what is there now.").padding(.bottom, 12)
            Field(hint: "Another name", text: $rename, first: true)
        } answer: {
            Answer(title: "Move In As\u{2026}", ready: usable(given) && given != name, action: onRename)
        }
    }
}

/// Something sent has a name that is taken. Resuming isn't offered: a copy that was cut off starts over.
struct ConflictSheet: View {
    let report: ConflictReport
    let place: String
    let onCancel: () -> Void
    let onConfirm: (ConflictAction, _ applyToAll: Bool, _ newName: String) -> Void

    @State private var action: ConflictAction = .overwriteSizeOrNewer
    @State private var applyToAll = true
    @State private var newName = ""

    private func about(_ size: Int64, _ when: Double) -> String { FilesWords.size(size) + (when > 0 ? ", " + FilesWords.changedInFull(when) : "") }

    var body: some View {
        let given = newName.trimmingCharacters(in: .whitespacesAndNewlines)
        FilesDialog("\u{201C}\(report.destName)\u{201D} is already there", width: 520, onClose: onCancel) {
            Say(FilesAsk.clash(report, where: place)).padding(.bottom, 8)
            if let first = report.conflicts.first, !report.folder {
                if report.inside { Say((report.conflicts.count > 1 ? "The first is" : "It\u{2019}s") + " \u{201C}\(first.path)\u{201D}.").padding(.bottom, 8) }
                // Sent to this Mac, its size isn't known here.
                if first.srcSize > 0 { SideRow(key: "The new one", name: "", about: about(first.srcSize, first.srcMtime)) }
                SideRow(key: "There now", name: "", about: about(first.destSize, first.destMtime))
            }
            Text(report.inside ? "What should happen to files with the same name?" : "What should happen?").font(.system(size: 13, weight: .semibold)).padding(.top, 10).padding(.bottom, 6)
            ForEach(ConflictAction.allCases) { a in
                Rule(color: Ink.soft)
                Pick(title: a.label(inside: report.inside), on: action == a) {
                    action = a
                    if a == .rename, newName.isEmpty { newName = report.destName }
                }
                .help(a.detail(inside: report.inside))
                if a == .rename, action == .rename { Field(hint: "New name", text: $newName, first: true).padding(.bottom, 8) }
            }
            Rule(color: Ink.soft)
            Toggle("Do the same for the rest of what is sent", isOn: $applyToAll).toggleStyle(.checkbox).font(.system(size: 12.5)).padding(.top, 12)
        } answer: {
            Answer(title: "Continue", ready: action != .rename || usable(given) && given != report.destName) { onConfirm(action, applyToAll, given) }
        }
    }
}

struct ReplaceSheet: View {
    /// What goes, and what takes its place.
    let target: Entry, source: Entry
    let targetStat: StatResult?, sourceStat: StatResult?
    let onCancel: () -> Void
    let onConfirm: () -> Void

    private func about(_ e: Entry, _ stat: StatResult?) -> String {
        ((stat.map { [$0.isDir ? FilesWords.count($0.files, "file") : "", FilesWords.size($0.bytes)] } ?? []).filter { !$0.isEmpty }
            + ["in " + FilesWords.spot(parent(e.path))]).joined(separator: ", ")
    }

    var body: some View {
        FilesDialog("Replace \u{201C}\(target.name)\u{201D}?", onClose: onCancel) {
            // With the same name the copy lands on the old one, and nothing is left to delete.
            Say(target.name == source.name ? "The new one has the same name, so "
                    + (target.isDir ? "its files are written over those of the old one. Nothing is deleted afterwards." : "it\u{2019}s written over the old one.")
                : "The new one is copied first. The old one is deleted once the copy is there and checks out. If it doesn\u{2019}t, both stay.").padding(.bottom, 12)
            SideRow(key: "There now", name: target.name, about: targetStat == nil ? "Checking what is there\u{2026}" : about(target, targetStat))
            SideRow(key: "The new one", name: source.name, about: about(source, sourceStat))
        } answer: {
            Answer(title: "Replace", ready: targetStat != nil, counts: true, action: onConfirm)
        }
    }
}

/// Into another category's folder.
struct CategorySheet: View {
    let title: String, text: String
    let onCancel: () -> Void
    let onConfirm: () -> Void

    var body: some View {
        FilesDialog(title, onClose: onCancel) { Say(text) } answer: { Answer(title: "Move", action: onConfirm) }
    }
}

/// For a name that could be several shows.
struct ShowPickerSheet: View {
    let picking: FileTags.Picking
    let onPick: (FileTags.Candidate) -> Void
    let onCancel: () -> Void
    @State private var chosen: Int?

    init(picking: FileTags.Picking, chosen: Int? = nil, onPick: @escaping (FileTags.Candidate) -> Void, onCancel: @escaping () -> Void) {
        (self.picking, self.onPick, self.onCancel) = (picking, onPick, onCancel)
        _chosen = State(initialValue: chosen)
    }

    var body: some View {
        FilesDialog("Which show is \u{201C}\(picking.name)\u{201D}?", onClose: onCancel) {
            Say(picking.folder == nil ? "New episodes of the one you choose download to the seedbox as they air."
                : "New episodes of the one you choose go into this folder as they air.").padding(.bottom, 12)
            Listed(hugs: true) {
                VStack(spacing: 0) {
                    ForEach(picking.candidates) { c in
                        Pick(title: c.year.map { "\(c.title) (\($0))" } ?? c.title, more: [c.network ?? "", c.overview].filter { !$0.isEmpty }.joined(separator: ". "),
                             on: chosen == c.id) { chosen = c.id }
                            .padding(.horizontal, 11)
                        Rule(color: Ink.soft)
                    }
                }
            }
        } answer: {
            Answer(title: "Follow", ready: chosen != nil) { if let c = picking.candidates.first(where: { $0.id == chosen }) { onPick(c) } }
        }
    }
}

// MARK: - Renaming several

/// Every item shows its new name as the fields change, and what can't be is said before anything is sent: the relay renames
/// one at a time and can't know that two of them would get the same name. While one is flagged nothing can be renamed.
struct BulkRenameSheet: View {
    let items: [Entry]
    /// Every name in the folder, also of what a filter hides.
    let existingNames: Set<String>
    /// The folder was too long to list whole, so a name that is taken may go unnoticed.
    let listingTruncated: Bool
    let onCancel: () -> Void
    let onApply: (BulkRenamePlan) -> Void
    @State private var spec: BulkRenameSpec

    init(items: [Entry], existingNames: Set<String>, listingTruncated: Bool, spec: BulkRenameSpec = BulkRenameSpec(),
         onCancel: @escaping () -> Void, onApply: @escaping (BulkRenamePlan) -> Void) {
        (self.items, self.existingNames, self.listingTruncated, self.onCancel, self.onApply) = (items, existingNames, listingTruncated, onCancel, onApply)
        _spec = State(initialValue: spec)
    }

    var body: some View {
        let plan = BulkRenamePlan.make(items: items, spec: spec, existingNames: existingNames)
        let flagged = plan.rows.filter { $0.issue != nil }.count
        FilesDialog("Rename \(items.count) items", width: 560, onClose: onCancel) {
            WordTabs(selection: $spec.op, words: BulkRenameOp.allCases.map { ($0, $0.label, nil) }).padding(.bottom, 8)
            Say(spec.op.detail).padding(.bottom, 10)
            VStack(alignment: .leading, spacing: 8) { fields }.frame(height: 98, alignment: .top)
            Listed {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(plan.rows) { row in
                        VStack(alignment: .leading, spacing: 1) {
                            HStack(spacing: 6) {
                                Text(row.entry.name).foregroundStyle(Ink.dim)
                                if row.changed {
                                    Image(systemName: "arrow.right").font(.system(size: 8, weight: .semibold)).foregroundStyle(Ink.faint)
                                    Text(row.newName).foregroundStyle(row.issue == nil ? Color.primary : Theme.orange).help(row.newName)
                                }
                            }
                            .font(.system(size: 12)).lineLimit(1).truncationMode(.middle)
                            if let reason = row.reason { Text(reason).font(.system(size: 11)).foregroundStyle(Theme.orange).lineLimit(2) }
                        }
                        .padding(.horizontal, 11).padding(.vertical, 4)
                    }
                }
                .padding(.vertical, 5)
            }
            Say(flagged > 0 ? (flagged == 1 ? "1 name can\u{2019}t be used." : "\(flagged) names can\u{2019}t be used.")
                : plan.changedCount == 0 ? "Nothing changes yet." : "\(plan.changedCount) of \(items.count) get a new name.", needsOwner: flagged > 0).padding(.top, 10)
            if listingTruncated {
                Say("This folder has more in it than was listed, so a name that is taken further down can\u{2019}t be seen here.", needsOwner: true).padding(.top, 4)
            }
        } answer: {
            Answer(title: plan.changedCount == 0 ? "Rename" : "Rename \(plan.changedCount)", ready: plan.canApply) { onApply(plan) }
        }
    }

    @ViewBuilder private var fields: some View {
        switch spec.op {
        case .findReplace:
            line("Find") { Field(hint: "Find", text: $spec.find, first: true) }
            line("Replace with") { Field(hint: "Replace with", text: $spec.replace) }
            line("") { Toggle("Ignore case", isOn: $spec.ignoreCase).toggleStyle(.checkbox).font(.system(size: 12)) }
        case .affix:
            line("Before the name") { Field(hint: "Before the name", text: $spec.prefix, first: true) }
            line("After it") { Field(hint: "After it", text: $spec.suffix) }
            line("") { Text("The ending stays the ending, so a file still opens.").font(.system(size: 11.5)).foregroundStyle(Ink.dim) }
        case .number:
            line("Pattern") { Field(hint: "Pattern", text: $spec.pattern, first: true) }
            line("Begin at") {
                Stepper("\(spec.start)", value: $spec.start, in: 0...9999).fixedSize()
                Text("Digits").foregroundStyle(Ink.dim).padding(.leading, 16)
                Stepper("\(spec.pad)", value: $spec.pad, in: 0...6).fixedSize()
            }
            if !spec.pattern.contains("{n}") { line("") { Text("The pattern needs {n}, where the number goes.").font(.system(size: 11.5)).foregroundStyle(Theme.orange) } }
        }
    }

    private func line(_ label: String, @ViewBuilder _ content: () -> some View) -> some View {
        HStack(spacing: 8) {
            Text(label).foregroundStyle(Ink.dim).frame(width: 110, alignment: .leading)
            content()
        }
        .font(.system(size: 12.5)).monospacedDigit()
    }
}

// MARK: - About one transfer

/// The files on both sides, counted: a copy can say that it is done and still miss one.
struct VerifySheet: View {
    let job: Job
    let result: VerifyResult?
    let busy: Bool
    let close: () -> Void

    private var title: String {
        guard let result else { return "Verify" }
        return result.src.files == nil || result.dest.files == nil ? "Couldn\u{2019}t count both sides" : result.ok ? "Both sides match" : "The two sides differ"
    }

    var body: some View {
        FilesDialog(title, onClose: close) {
            Say(job.destName).lineLimit(2).padding(.bottom, 12)
            if let result {
                side(result.src, bad: !result.ok)
                side(result.dest, bad: !result.ok)
            } else if busy {
                HStack(spacing: 8) { ProgressView().controlSize(.small); Say("Counting the files on both sides\u{2026}") }
            } else {
                Say("The relay gave no answer. Try it again later.", needsOwner: true)
            }
        }
    }

    private func side(_ s: VerifyResult.Side, bad: Bool) -> some View {
        SideRow(key: s.path.hasPrefix("/seedbox") ? "Seedbox" : "NAS", name: "",
             about: [s.files.map { FilesWords.count($0, "file") } ?? (s.exists ? "not counted" : "not there"), s.bytes.map(FilesWords.size) ?? ""].filter { !$0.isEmpty }.joined(separator: ", "),
             bad: bad).help(s.path)
    }
}

struct LogSheet: View {
    let job: Job
    let text: String
    let close: () -> Void

    var body: some View {
        FilesDialog("Log", width: 560, onClose: close) {
            Say("\(job.destName), transfer j\(job.id)").lineLimit(2).padding(.bottom, 12)
            Listed(height: 260) { Text(text).font(.system(size: 11, design: .monospaced)).textSelection(.enabled).padding(11) }
        }
    }
}
