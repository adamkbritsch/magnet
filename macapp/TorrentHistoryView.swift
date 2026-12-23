import SwiftUI

/// The torrent history the bell in the window's top-right corner opens: kept between
/// launches, fed by the NAS's activity feed, qBittorrent, and Magnet's own sends.
@MainActor
final class TorrentHistory: ObservableObject {
    static let shared = TorrentHistory()

    @Published private(set) var list: [TorrentHistoryLog.Entry] = []
    /// Anything after this is news the bell counts.
    @Published private(set) var seenThrough: Date
    /// Why the NAS's side is missing, when it is.
    @Published private(set) var nasProblem: String?

    private var log: TorrentHistoryLog
    private var task: Task<Void, Never>?
    private var fetching = false
    private let defaults = UserDefaults.standard
    private static let logKey = "torrentHistory.log"
    private static let seenKey = "torrentHistory.seenThrough"

    init() {
        log = (defaults.data(forKey: Self.logKey))
            .flatMap { try? JSONDecoder().decode(TorrentHistoryLog.self, from: $0) } ?? TorrentHistoryLog()
        if let seen = defaults.object(forKey: Self.seenKey) as? Date {
            seenThrough = seen
        } else {
            // The first look is a baseline: what happened before Magnet had a bell is not news.
            seenThrough = Date()
            defaults.set(seenThrough, forKey: Self.seenKey)
        }
        list = log.list
    }

    var unseen: Int { list.filter { $0.at > seenThrough }.count }
    var unseenFailed: Bool { list.contains { $0.at > seenThrough && $0.outcome == .failed } }

    func start() {
        guard task == nil else { return }
        NotificationCenter.default.addObserver(forName: .torrentSendFailed, object: nil, queue: .main) { note in
            let name = note.userInfo?["name"] as? String ?? "A torrent"
            let why = note.userInfo?["why"] as? String ?? "no reason given"
            Task { @MainActor in TorrentHistory.shared.sendFailed(name: name, why: why) }
        }
        task = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: .seconds(120))
            }
        }
    }

    /// Reads what the NAS did since the last look.
    func refresh() async {
        guard !fetching else { return }
        guard let client = AutoClient.current() else {
            nasProblem = "Automatic isn't set up, so only what qBittorrent reports shows here."
            return
        }
        fetching = true
        defer { fetching = false }
        do {
            var feed = try await client.activity(since: log.latestEvent, limit: 300)
            var next = log
            if feed.latest < next.latestEvent {
                next.rebase()
                feed = try await client.activity(since: 0, limit: 300)
            }
            next.absorb(feed.events.reversed().map(Self.event))
            nasProblem = nil
            commit(next)
        } catch {
            nasProblem = "Can't reach Automatic on the NAS, so its copies are missing: "
                + error.localizedDescription
        }
    }

    /// qBittorrent's torrents as the new-torrent question last saw them.
    func observe(qb raw: [String: [String: Any]]) {
        var next = log
        if next.observe(qb: raw, now: Date(), calling: { CategoryNames.shared.shown($0) }) { commit(next) }
    }

    private func sendFailed(name: String, why: String) {
        var next = log
        next.sendFailed(id: "send-" + UUID().uuidString, name: name, why: why, at: Date())
        commit(next)
    }

    func markSeen() {
        seenThrough = max(Date(), list.first?.at ?? .distantPast)
        defaults.set(seenThrough, forKey: Self.seenKey)
    }

    private func commit(_ next: TorrentHistoryLog) {
        guard next != log else { return }
        log = next
        list = next.list
        if let data = try? JSONEncoder().encode(next) { defaults.set(data, forKey: Self.logKey) }
    }

    private static func event(_ a: AutoActivity) -> TorrentHistoryLog.Event {
        let show = [a.series, a.code].compactMap { $0 }.joined(separator: " ")
        return .init(id: a.id, at: a.date, kind: a.kind, hash: a.hash, message: a.message, subject: a.subject,
                     detail: a.detail, upgrade: a.upgrade == true, show: a.series == nil ? nil : show)
    }
}

/// The bell at the far right of both bars, with a count of what is new since it was last opened.
struct TorrentHistoryButton: View {
    @ObservedObject private var model = TorrentHistory.shared
    @State private var open = false
    /// What counted as news when the panel opened, so it stays marked while it is open.
    @State private var newerThan: Date = .distantFuture

    var body: some View {
        ChromeButton(symbol: "bell", help: "Torrent history: what went through, and what failed and why",
                     isOn: open) {
            if !open {
                newerThan = model.seenThrough
                model.markSeen()
                Task { await model.refresh() }
            }
            open.toggle()
        }
        .overlay(alignment: .topTrailing) {
            if model.unseen > 0 && !open {
                Text(model.unseen > 99 ? "99+" : "\(model.unseen)")
                    .font(.system(size: 9, weight: .bold))
                    .monospacedDigit()
                    .foregroundStyle(.white)
                    .padding(.horizontal, 4)
                    .frame(minWidth: 14, minHeight: 14)
                    .background(Capsule().fill(model.unseenFailed ? Theme.red : Theme.accent))
                    .offset(x: 6, y: -5)
                    .allowsHitTesting(false)
            }
        }
        .popover(isPresented: $open, arrowEdge: .bottom) {
            TorrentHistoryPanel(model: model, newerThan: newerThan) { open = false }
        }
    }
}

private struct TorrentHistoryPanel: View {
    @ObservedObject var model: TorrentHistory
    let newerThan: Date
    let close: () -> Void
    @State private var closeHover = false

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: "bell.fill")
                    .font(.system(size: 22))
                    .foregroundStyle(Theme.accent)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Torrent history")
                        .font(.system(size: 15, weight: .semibold))
                    Text(summary)
                        .font(.system(size: 11.5))
                        .foregroundStyle(.secondary)
                }
                Spacer(minLength: 8)
                Button(action: close) {
                    Image(systemName: "xmark")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(Color.primary.opacity(0.6))
                        .frame(width: 22, height: 22)
                        .background(RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(closeHover ? Theme.pillFill : .clear))
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .onHover { closeHover = $0 }
                .keyboardShortcut(.cancelAction)
                .help("Close (Esc)")
            }
            .padding(16)

            Divider()

            if model.list.isEmpty {
                Text("Nothing yet. Each torrent shows up here once it is on the NAS or the seedbox, "
                     + "or if something stops it, with the reason.")
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 28).padding(.vertical, 32)
                    .frame(maxWidth: .infinity)
                    .background(Theme.chrome)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(model.list) { e in
                            row(e)
                            if e.id != model.list.last?.id { Divider().opacity(0.6) }
                        }
                    }
                }
                .frame(maxHeight: 440)
                .background(Theme.chrome)
            }

            if let note = model.nasProblem {
                Divider()
                Text(note)
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .frame(width: 460)
        .background(Theme.popup)
        .presentationBackground(Theme.popup)
    }

    private var summary: String {
        let done = model.list.filter { $0.outcome == .done }.count
        let failed = model.list.filter { $0.outcome == .failed }.count
        let skipped = model.list.filter { $0.outcome == .skipped }.count
        var parts = ["\(done) went through"]
        if failed > 0 { parts.append("\(failed) failed") }
        if skipped > 0 { parts.append("\(skipped) not used") }
        return parts.joined(separator: " \u{00B7} ") + ", newest first"
    }

    private func row(_ e: TorrentHistoryLog.Entry) -> some View {
        let symbol: String, tint: Color
        switch e.outcome {
        case .failed: (symbol, tint) = ("xmark.circle.fill", Theme.red)
        case .skipped: (symbol, tint) = ("minus.circle.fill", Theme.textDisabled)
        default: (symbol, tint) = ("checkmark.circle.fill", Theme.green)
        }
        return HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol)
                .font(.system(size: 13))
                .foregroundStyle(tint)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 2) {
                Text(e.name)
                    .font(.system(size: 12, weight: .medium))
                    .lineLimit(1)
                    .truncationMode(.middle)
                Text(e.text)
                    .font(.system(size: 11))
                    .foregroundStyle(e.outcome == .failed ? Theme.red : Color.secondary)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 6)
            Text(TorrentHistoryLog.when(e.at, now: Date()))
                .font(.system(size: 10.5))
                .monospacedDigit()
                .foregroundStyle(.tertiary)
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(e.at > newerThan ? Theme.accent.opacity(0.09) : .clear)
        .help(e.name + "\n" + e.text + "\n" + e.at.formatted(date: .abbreviated, time: .shortened))
    }
}
