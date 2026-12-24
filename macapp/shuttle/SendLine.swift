import SwiftUI

enum SendState: Equatable { case waiting, ready, replacing(String) }

/// The line across both sides: what is sent, into which folder, and the button that sends it. The button is there only
/// while there is something to send; the line is as high without it, so nothing moves when it comes.
struct SendLine: View {
    /// For the free space, which it learns after the list of folders is on screen.
    @ObservedObject var store: RelayStore
    let chosen: [Entry]
    @ObservedObject var destination: BrowseStore
    let canSend: Bool
    let onSend: () -> Void
    /// Armed to be replaced: shown the whole time, with the way out of it. Never done from here: only the menu of what
    /// takes its place does that, which names what it would delete.
    let replacing: Entry?
    let onCancel: () -> Void

    static func state(chosen: [Entry], canSend: Bool, replacing: Entry?) -> SendState {
        if let replacing { return .replacing(replacing.name) }
        return canSend && !chosen.isEmpty ? .ready : .waiting
    }

    static func low(_ free: Int64?) -> Bool { free.map { $0 < 20_000_000_000 } ?? false }

    var body: some View {
        let state = Self.state(chosen: chosen, canSend: canSend, replacing: replacing)
        HStack(spacing: 16) {
            VStack(alignment: .leading, spacing: 3) {
                if case .replacing(let name) = state {
                    HStack(spacing: 6) {
                        Text("Replacing").foregroundStyle(Theme.orange).fixedSize()
                        Text(name).truncationMode(.middle).help(name)
                    }
                    .font(.system(size: 12.5, weight: .semibold))
                    Text("Right-click what should take its place. Sending waits until then.").font(.system(size: 11.5)).foregroundStyle(Ink.dim)
                } else {
                    words
                }
            }
            .lineLimit(1)
            .frame(maxWidth: .infinity, alignment: .leading)
            switch state {
            case .waiting: EmptyView()
            // No shortcut here: it would hold for the whole window, the browser and qBittorrent included. Files > Send
            // Selection has it, which asks the same.
            case .ready: SolidButton("Send to " + destination.backend.shortLabel, action: onSend)
            case .replacing: PlainAction("Cancel", action: onCancel)
            }
        }
        .padding(.horizontal, FilesLayout.edge)
        .frame(maxHeight: .infinity)
    }

    @ViewBuilder private var words: some View {
        let backend = destination.backend, free = backend.freeBytes(for: destination.path)
        let ready = backend.isInsideRoot(destination.path)
        let (title, detail) = FilesWords.send(chosen, into: FilesWords.place(destination.path, root: PaneHead.top(of: backend)), free: free, ready: ready)
        Text(title).font(.system(size: 12.5, weight: chosen.isEmpty ? .regular : .semibold)).foregroundStyle(chosen.isEmpty ? Ink.dim : Color.primary)
            .truncationMode(.middle).help(chosen.count == 1 ? title : "")
        // The free space is the last thing it says.
        let space = ready && Self.low(free) ? detail.range(of: ", ", options: .backwards)?.upperBound ?? detail.endIndex : detail.endIndex
        (Text(detail[..<space]) + Text(detail[space...]).foregroundColor(Theme.orange))
            .font(.system(size: 11.5)).monospacedDigit().foregroundStyle(Ink.dim).truncationMode(.middle).help(detail)
    }
}
