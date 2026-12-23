import AppKit
import SwiftUI

/// Movies and TV downloads that Plex would not match under their names. The NAS asks
/// Plex before anything goes into the library, and holds back the ones it cannot place:
/// each is renamed (to a name Plex matches, asked again on the spot) or given another
/// category. Shown when Magnet opens, when it comes forward, and when a new one turns up.
@MainActor
final class UnmatchedReview: ObservableObject {
    static let shared = UnmatchedReview()

    @Published private(set) var items: [AutoUnmatchedItem] = []
    @Published var showing = false
    @Published private(set) var working: String?
    /// Per item: what the NAS said when a rename or a category did not take.
    @Published private(set) var errors: [String: String] = [:]
    /// Per item: the rename box.
    @Published var drafts: [String: String] = [:]
    /// Already put in front of you: "Later" keeps them back until Magnet is opened again
    /// or a new one turns up.
    private var seen = Set<String>()
    private var poller: Task<Void, Never>?

    func opened() {
        seen = []
        Task { await check() }
        // A download can finish being judged while Magnet is in front: look again now and then.
        guard poller == nil else { return }
        poller = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(60))
                guard let self, NSApp.isActive else { continue }
                await self.check()
            }
        }
    }

    func activated() {
        Task { await check() }
    }

    func check() async {
        guard let client = AutoClient.current(), let got = try? await client.unmatched() else { return }
        update(got.items)
        let new = Set(items.map(\.key)).subtracting(seen)
        if !new.isEmpty {
            seen.formUnion(new)
            showing = true
        } else if items.isEmpty {
            showing = false
        }
    }

    func rename(_ item: AutoUnmatchedItem) {
        let name = (drafts[item.key] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else { return }
        act(item) { try await $0.unmatched(item.key, rename: name) }
    }

    func recategorize(_ item: AutoUnmatchedItem, _ category: String) {
        act(item) { try await $0.unmatched(item.key, category: category) }
    }

    func later() { showing = false }

    private func act(_ item: AutoUnmatchedItem, _ call: @escaping (AutoClient) async throws -> AutoUnmatched) {
        guard let client = AutoClient.current() else { return }
        working = item.key
        errors[item.key] = nil
        Task {
            do {
                update(try await call(client).items)
            } catch {
                errors[item.key] = error.localizedDescription
            }
            working = nil
            if items.isEmpty { showing = false }
        }
    }

    private func update(_ got: [AutoUnmatchedItem]) {
        items = got
        for item in got where drafts[item.key] == nil {
            drafts[item.key] = item.suggest ?? ""
        }
        let keys = Set(got.map(\.key))
        drafts = drafts.filter { keys.contains($0.key) }
        errors = errors.filter { keys.contains($0.key) }
    }
}

/// The popup.
struct UnmatchedReviewSheet: View {
    @ObservedObject var review: UnmatchedReview
    @ObservedObject private var torrents = NewTorrents.shared
    @ObservedObject private var names = CategoryNames.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "questionmark.folder").font(.system(size: 22)).foregroundStyle(.orange)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Plex would not match these").font(.headline)
                    Text("They have not gone to the NAS yet. Rename each to the title Plex knows it by, "
                         + "with its year, or give it another category.")
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
                Button { review.later() } label: {
                    Image(systemName: "xmark").font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(.secondary)
                        .frame(width: 22, height: 22)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Close (Esc)")
            }
            ScrollView {
                VStack(spacing: 10) {
                    ForEach(review.items) { item in row(item) }
                }
            }
            .frame(maxHeight: 440)
            HStack {
                Spacer()
                Button("Later") { review.later() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(20)
        .frame(width: 580)
    }

    @ViewBuilder
    private func row(_ item: AutoUnmatchedItem) -> some View {
        let busy = review.working == item.key
        VStack(alignment: .leading, spacing: 7) {
            Text(item.name).font(.system(size: 13, weight: .semibold)).lineLimit(2).textSelection(.enabled)
            Text("\(names.shown(item.category)) \u{00B7} \(item.why)")
                .font(.system(size: 11)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                TextField(item.kind == "tv" ? "Show name" : "Title (Year)",
                          text: Binding(get: { review.drafts[item.key] ?? "" },
                                        set: { review.drafts[item.key] = $0 }))
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { review.rename(item) }
                Button("Rename and Try Again") { review.rename(item) }
                    .disabled((review.drafts[item.key] ?? "").trimmingCharacters(in: .whitespaces).isEmpty)
                Menu("Change Category") {
                    ForEach(torrents.categories.filter { $0 != item.category }, id: \.self) { name in
                        Button(names.shown(name)) { review.recategorize(item, name) }
                    }
                }
                .fixedSize()
                if busy { ProgressView().controlSize(.small) }
            }
            .disabled(review.working != nil)
            if let error = review.errors[item.key] {
                Text(error).font(.system(size: 11)).foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// Puts the popup on Magnet's window: checked when it opens, when it comes forward, and
/// every minute while it is in front.
struct UnmatchedReviewPrompt: ViewModifier {
    @ObservedObject private var review = UnmatchedReview.shared

    func body(content: Content) -> some View {
        content
            .sheet(isPresented: $review.showing) { UnmatchedReviewSheet(review: review) }
            .onAppear { review.opened() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                review.activated()
            }
    }
}
