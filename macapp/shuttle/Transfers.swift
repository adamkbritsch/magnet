import SwiftUI

/// Under the two sides: what is transferring now, and what recently finished.
struct TransfersPane: View {
    @ObservedObject var store: RelayStore
    /// Transfers onto this Mac, shown in the same three tabs. Merged rather than
    /// given their own pane: they are the same activity, and splitting them would
    /// mean looking in two places to answer "is it done yet?".
    @ObservedObject var local: LocalTransfers
    @Binding var tab: Tab
    /// The row ⌘⌫ acts on. Nil means nothing is selected and the shortcut
    /// deliberately does nothing.
    @Binding var selected: Int?

    /// FileZilla's three queue tabs, verbatim labels.
    enum Tab: String, CaseIterable, Identifiable {
        case queued = "Queued files"
        case failed = "Failed transfers"
        case done = "Successful transfers"
        var id: String { rawValue }
    }

    @State private var logJob: Job?
    @State private var logText: String = ""
    @State private var verifyJob: Job?
    @State private var verifyResult: VerifyResult?
    @State private var verifyBusy = false

    private func count(_ t: Tab) -> Int { rows(for: t).count }

    /// Extracted from the ForEach body on purpose: with all seven closures inline
    /// the expression exceeded the type-checker's budget and the build failed with
    /// "unable to type-check this expression in reasonable time".
    private func row(_ job: Job) -> some View {
        JobRow(job: job, isSelected: tab == .queued && selected == job.id, onSelect: { selected = job.id }, act: { act($0, on: job) })
    }

    /// Done by whoever does the transfer: this Mac, Automatic for a move between volumes, or else the relay.
    private func act(_ act: JobAct, on job: Job) {
        func elsewhere(_ mine: (Int) -> Void, _ move: String, _ relay: @escaping () async -> Void) {
            if job.isLocal { mine(job.id) } else if job.isNASMove { Task { await store.nasMove(job.nasMoveID, move) } } else { Task { await relay() } }
        }
        switch act {
        case .stop: elsewhere(local.cancel, "cancel") { await store.cancel(job.id) }
        case .clear: elsewhere(local.dismiss, "dismiss") { await store.dismiss(job.id) }
        case .tryAgain: elsewhere(local.retry, "retry") { _ = await store.retry(job.id) }
        case .startNow: Task { _ = await store.startNow(job.id) }
        case .log: openLog(job)
        case .verify: openVerify(job)
        }
    }

    private var rows: [Job] { rows(for: tab) }

    /// Newest first across both engines, so a Mac transfer and a NAS one queued
    /// seconds apart appear in the order they were started rather than grouped by
    /// which engine happens to own them.
    private func rows(for t: Tab) -> [Job] {
        // Transfers onto this Mac, and moves between NAS volumes (done by Automatic).
        let mine = local.jobs.map(Job.init) + store.moves.map(Job.init)
        let merged: [Job]
        switch t {
        case .queued:
            merged = store.active + mine.filter(\.isActive)
        case .failed:
            merged = store.recent.filter { $0.kind == .failed || $0.kind == .cancelled }
                + mine.filter { $0.kind == .failed || $0.kind == .cancelled }
        case .done:
            merged = store.recent.filter { $0.kind == .done } + mine.filter { $0.kind == .done }
        }
        if t == .queued { return merged.sorted { ($0.createdAt ?? 0) < ($1.createdAt ?? 0) } }
        return merged.sorted { ($0.finishedAt ?? 0) > ($1.finishedAt ?? 0) }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 20) {
                ForEach(Tab.allCases) { t in
                    let n = count(t)
                    WordTab(title: t.rawValue, count: n > 0 ? n : nil, needsOwner: t == .failed, on: tab == t) { tab = t }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, FilesLayout.edge)
            .frame(height: FilesLayout.tabs)
            Rule(color: Ink.soft)
            if rows.isEmpty {
                PaneNote(empty.text, empty.more)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) { ForEach(rows) { row($0) } }
                }
            }
        }
        .background(Theme.surface)
        .sheet(item: $logJob) { job in
            LogSheet(job: job, text: logText) { logJob = nil }
        }
        .sheet(item: $verifyJob) { job in
            VerifySheet(job: job, result: verifyResult, busy: verifyBusy) { verifyJob = nil }
        }
    }

    private var empty: (text: String, more: String) {
        switch tab {
        case .queued: return ("Nothing is transferring.", "What you send shows up here.")
        case .failed: return ("Nothing failed.", "")
        case .done: return ("Nothing finished yet.", "")
        }
    }

    private func openLog(_ job: Job) {
        logText = "Loading…"
        logJob = job
        Task {
            if case .text(let t) = await store.api.log(job.id) { logText = t }
            else { logText = "Could not read the log." }
        }
    }

    private func openVerify(_ job: Job) {
        verifyResult = nil
        verifyBusy = true
        verifyJob = job
        Task {
            switch await store.api.verify(job.id) {
            case .result(let v): verifyResult = v
            case .refused(let w), .unreachable(let w): store.show(w, isError: true)
            }
            verifyBusy = false
        }
    }
}

private func copyText(_ s: String) {
    let pb = NSPasteboard.general
    pb.clearContents()
    pb.setString(s, forType: .string)
}

/// What can be done with a transfer.
enum JobAct: String {
    case stop = "Stop", tryAgain = "Try Again", startNow = "Start Now", verify = "Verify", log = "Log", clear = "Clear"

    var help: String {
        switch self {
        case .stop: return "Stop this transfer"
        case .tryAgain: return "Queue this transfer again"
        case .startNow: return "Try this again now instead of waiting"
        case .verify: return "Count the files on both sides"
        case .log: return "Open the rclone log"
        case .clear: return "Clear from this list"
        }
    }
}

struct JobRow: View {
    let job: Job
    let isSelected: Bool
    let onSelect: () -> Void
    let act: (JobAct) -> Void

    /// Only what works for it: a log and a check of the files belong to the relay's own transfers, and "Start Now" to one
    /// that the relay holds back for a while. What takes the row away comes last, so it stands in one line down the list.
    static func acts(_ job: Job) -> [JobAct] {
        switch job.kind {
        case .queued: return job.isHeld ? [.startNow, .stop] : [.stop]
        case .running: return job.isRelay ? [.log, .stop] : [.stop]
        case .failed: return job.isRelay ? [.tryAgain, .log, .clear] : [.tryAgain, .clear]
        case .done: return job.isRelay ? [.verify, .log, .clear] : [.clear]
        default: return job.isRelay ? [.log, .clear] : [.clear]
        }
    }

    /// "Media / Movies": as the path over its side reads.
    static func place(_ folder: String) -> String {
        let root = ["/queue", "/seedbox"].first { folder == $0 || folder.hasPrefix($0 + "/") }
        return FilesWords.place(folder, root: root ?? (NSHomeDirectory() as NSString).deletingLastPathComponent)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(job.destName).font(.system(size: 12.5, weight: .semibold)).lineLimit(1).truncationMode(.middle)
                        .help(job.destName + (job.isRelay ? "\nTransfer j\(job.id)" : ""))
                    Text(job.progressText).font(.system(size: 11.5)).monospacedDigit().foregroundStyle(job.kind == .failed ? Theme.orange : Ink.dim)
                        .lineLimit(job.kind == .failed ? 2 : 1).help(job.progressText)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                HStack(spacing: 16) {
                    Text("to " + Self.place(job.destDir)).font(.system(size: 11.5)).foregroundStyle(Ink.dim).lineLimit(1).truncationMode(.head)
                        .help(job.destPath)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    ForEach(Self.acts(job), id: \.self) { a in PlainAction(a.rawValue) { act(a) }.help(a.help) }
                }
                .padding(.leading, FilesLayout.inner)
                .frame(maxWidth: .infinity)
            }
            .padding(.vertical, 10)
            if job.kind == .running {
                GeometryReader { room in
                    Rectangle().fill(Theme.blue).frame(width: room.size.width * min(1, max(0.004, job.percent / 100)))
                }
                .frame(height: 3).background(Ink.field).accessibilityHidden(true)
                .padding(.bottom, 9)
            }
            Rule(color: Ink.soft)
        }
        .padding(.horizontal, FilesLayout.edge)
        .background(isSelected ? ShuttleTheme.accentSoft : .clear)
        .contentShape(Rectangle())
        .onTapGesture { onSelect() }
        .contextMenu {
            let can = Self.acts(job)
            if can.contains(.startNow) {
                Button("Try Again Now") { act(.startNow) }
                Divider()
            }
            if can.contains(.stop) {
                Button("Stop Transfer") { act(.stop) }
                Divider()
            }
            if can.contains(.verify) { Button("Verify File Counts") { act(.verify) } }
            if job.isRelay { Button("Open rclone Log") { act(.log) } }
            Divider()
            Button("Copy Source Path") { copyText(job.src) }
            Button("Copy Destination Path") { copyText(job.destPath) }
            if can.contains(.clear) {
                Divider()
                if can.contains(.tryAgain) { Button("Try Again") { act(.tryAgain) } }
                Button("Remove from List") { act(.clear) }
            }
        }
    }
}

private struct LogSheet: View {
    let job: Job
    let text: String
    let close: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Log — j\(job.id) \(job.destName)")
                .font(.system(size: 13, weight: .semibold))
                .lineLimit(1).truncationMode(.middle)
                .padding(.bottom, 10)
            ScrollView {
                Text(text)
                    .font(.system(size: 10.5, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(height: 340)
            .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(ShuttleTheme.cardFill))
            HStack {
                Spacer()
                Button("Close", action: close).keyboardShortcut(.cancelAction)
            }
            .padding(.top, 12)
        }
        .padding(20)
        .frame(width: 620)
    }
}

private struct VerifySheet: View {
    let job: Job
    let result: VerifyResult?
    let busy: Bool
    let close: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Verify — j\(job.id)")
                .font(.system(size: 13, weight: .semibold))
            Text("Walks both trees and counts files. rclone's own totals are what lied "
                 + "once before, so this is the check that actually catches a silent drop.")
                .font(.system(size: 10.5))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            if busy {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Walking both sides…").font(.system(size: 11.5))
                }
                .padding(.vertical, 6)
            } else if let result {
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 7) {
                        Image(systemName: result.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                            .foregroundStyle(result.ok ? ShuttleTint.good.color : ShuttleTint.bad.color)
                        Text(result.summary)
                            .font(.system(size: 12, weight: .medium))
                    }
                    Text(result.src.path).font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(.secondary).lineLimit(1).truncationMode(.head)
                    Text(result.dest.path).font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(.secondary).lineLimit(1).truncationMode(.head)
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(ShuttleTheme.cardFill))
            }

            HStack {
                Spacer()
                Button("Close", action: close).keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(width: 470)
    }
}
