import SwiftUI

/// The search queue's bar, over its tab's page: progress, the item being searched, Pause or Resume (only
/// the one that applies), the reason while paused, and an X (also Esc) that stops the queue until the next
/// launch.
struct LiveQueueBar: View {
    @ObservedObject var queue: LiveQueue

    static let title = "Search queue"

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: queue.needsOwner ? "exclamationmark.circle.fill" : "magnifyingglass")
                .foregroundStyle(tint)
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 6) {
                    Text(Self.title).font(.system(size: 11.5, weight: .semibold))
                    Text(progress).font(.system(size: 11.5)).foregroundStyle(.secondary).monospacedDigit()
                }
                if let line = detail {
                    Text(line).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 8)
            TimelineView(.periodic(from: .now, by: 30)) { context in control(now: context.date) }
            Button { queue.closeTab() } label: {
                Image(systemName: "xmark").font(.system(size: 9, weight: .semibold))
            }
            .buttonStyle(.plain).foregroundStyle(.secondary)
            .keyboardShortcut(.cancelAction)
            .help("Stop the search queue until Magnet opens again")
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 7)
        .background(tint.opacity(0.12))
        .overlay(alignment: .bottom) { Divider().overlay(Theme.hairline) }
    }

    private var tint: Color { queue.needsOwner ? Theme.orange : Theme.accent }

    private var progress: String {
        let done = Self.number(queue.done)
        guard let remaining = queue.remaining else { return "\(done) done" }
        return "\(done) of \(Self.number(queue.done + remaining))"
    }

    private var detail: String? {
        switch queue.phase {
        case .paused(.byOwner): return "Paused"
        case .paused(.noRoute): return "Waiting for the connection"
        case .paused(let reason): return reason.notice?.body
        case .working, .fetching: return queue.currentQuery
        case .idle, .closed: return nil
        }
    }

    @ViewBuilder private func control(now: Date) -> some View {
        switch queue.phase {
        case .working, .fetching:
            Button("Pause") { queue.pauseByOwner() }.controlSize(.small)
        case .paused(.noRoute):
            EmptyView()     // it carries on by itself when the route is back
        case .paused(.stopped(let until, _)) where now < until:
            Text("Resume at \(until.formatted(date: .omitted, time: .shortened))")
                .font(.system(size: 11)).foregroundStyle(.secondary)
        case .paused:
            Button("Resume") { queue.resume() }.controlSize(.small)
        case .idle, .closed:
            EmptyView()
        }
    }

    private static func number(_ n: Int) -> String { n.formatted(.number) }
}
