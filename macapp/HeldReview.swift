import AppKit
import SwiftUI

/// Category torrents the NAS held on the seedbox because they carry a program (.exe and
/// the like). Shown when Magnet opens, and again whenever a new one is held: each is
/// approved (it downloads and is copied), or replaced (the NAS finds another release
/// of the same thing, skipping any with a program in it).
@MainActor
final class HeldReview: ObservableObject {
    static let shared = HeldReview()

    @Published private(set) var items: [AutoReviewItem] = []
    @Published var showing = false
    @Published private(set) var working: String?
    @Published private(set) var error: String?
    /// Held items already put in front of you: "Later" keeps them back until Magnet is
    /// opened again or something new is held.
    private var seen = Set<String>()
    private var poller: Task<Void, Never>?

    /// When Magnet opens: everything waiting.
    func opened() {
        seen = []
        Task { await check() }
    }

    /// When Magnet comes to the front: only something held since.
    func activated() {
        Task { await check() }
    }

    func check() async {
        guard let client = AutoClient.current(), let got = try? await client.review() else { return }
        items = got.items
        let new = Set(items.filter { $0.status == "held" }.map(\.key)).subtracting(seen)
        if !new.isEmpty || (showing && !items.isEmpty) {
            seen.formUnion(new)
            show()
        } else if items.isEmpty {
            close()
        }
    }

    func act(_ item: AutoReviewItem, _ action: String) {
        guard let client = AutoClient.current() else { return }
        working = item.key
        error = nil
        Task {
            do {
                items = try await client.review(item.key, action).items
            } catch {
                self.error = error.localizedDescription
            }
            working = nil
            if items.isEmpty { close() }
        }
    }

    func later() { close() }

    private func show() {
        showing = true
        // A replacement search takes a while: follow it while the window is up.
        guard poller == nil else { return }
        poller = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(5))
                guard let self, self.showing else { return }
                if let client = AutoClient.current(), let got = try? await client.review() {
                    self.items = got.items
                }
            }
        }
    }

    private func close() {
        showing = false
        poller?.cancel()
        poller = nil
    }
}

/// The popup.
struct HeldReviewSheet: View {
    @ObservedObject var review: HeldReview

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 10) {
                Image(systemName: "exclamationmark.shield").font(.system(size: 22)).foregroundStyle(.orange)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Held for review").font(.headline)
                    Text("These downloads carry a program (.exe and the like), so they were stopped on the seedbox "
                         + "and nothing was copied.")
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            ScrollView {
                VStack(spacing: 10) {
                    ForEach(review.items) { item in row(item) }
                }
            }
            .frame(maxHeight: 420)
            if let error = review.error {
                Text(error).font(.system(size: 11)).foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button("Later") { review.later() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(20)
        .frame(width: 560)
    }

    @ViewBuilder
    private func row(_ item: AutoReviewItem) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(item.name).font(.system(size: 13, weight: .semibold)).lineLimit(2).textSelection(.enabled)
            Text([CategoryNames.shared.shown(item.category), item.why].compactMap { $0 }.joined(separator: " \u{00B7} "))
                .font(.system(size: 11)).foregroundStyle(.secondary)
            if let files = item.files, !files.isEmpty, item.status == "held" {
                VStack(alignment: .leading, spacing: 1) {
                    ForEach(files.prefix(3), id: \.self) { f in
                        Text(f).font(.system(size: 11, design: .monospaced)).lineLimit(1).truncationMode(.middle)
                    }
                    if files.count > 3 {
                        Text("and \(files.count - 3) more").font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }
            }
            HStack(spacing: 8) {
                switch item.status {
                case "held":
                    Button("Approve") { review.act(item, "approve") }
                        .help("It downloads, and is copied with the program check skipped for it alone.")
                    Button("Find a Replacement") { review.act(item, "replace") }
                        .help("It is removed, and another release of the same thing is looked for and "
                              + "downloaded; any with a program in it is skipped.")
                case "replacing":
                    ProgressView().controlSize(.small)
                    Text(item.note ?? "Looking for another release").font(.system(size: 11)).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle)
                default:
                    Text(item.note ?? "No release without a program was found.")
                        .font(.system(size: 11)).foregroundStyle(.secondary)
                    Spacer()
                    Button("OK") { review.act(item, "dismiss") }
                }
                if item.status == "held" { Spacer() }
                if review.working == item.key { ProgressView().controlSize(.small) }
            }
            .disabled(review.working != nil)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// Puts the popup on Magnet's window: checked when it opens and when it comes forward.
struct HeldReviewPrompt: ViewModifier {
    @ObservedObject private var review = HeldReview.shared

    func body(content: Content) -> some View {
        content
            .sheet(isPresented: $review.showing) { HeldReviewSheet(review: review) }
            .onAppear { review.opened() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                review.activated()
            }
    }
}
