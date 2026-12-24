import SwiftUI

extension AutoAttention {
    /// The NAS's notes that this page has a line for: every one that isn't a banner on all of them.
    static func onlyInActivity(_ all: [AutoAttention]) -> [AutoAttention] { all.filter { !$0.key.hasPrefix("copy-") && !$0.isOrganizer } }
}

/// Activity: what runs next, what happened, and what Magnet is connected to.
struct ActivityView: View {
    @ObservedObject var model: NasModel
    @ObservedObject var automatic: AutomaticModel
    let openAISettings: () -> Void
    @AppStorage("automatic.activity.filter") private var filter = ActivityFilter.all
    @State private var starting: Set<NextLever> = []

    var body: some View {
        NasPageFrame {
            SaidLine(model: model).padding(.bottom, model.said == nil ? 0 : 22)
            let notes = AutoAttention.onlyInActivity(automatic.attention)
            if !notes.isEmpty { self.notes(notes).padding(.bottom, 36) }
            VStack(alignment: .leading, spacing: 44) {
                if !jobs.isEmpty { next }
                done
                connections
            }
        }
        .task { await automatic.loadActivity() }
    }

    /// What the number beside Activity counts.
    private func notes(_ notes: [AutoAttention]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(notes) { note in
                RuledRow(first: note.id == notes.first?.id, pad: 10) {
                    Image(systemName: "exclamationmark.triangle").font(.system(size: 13)).foregroundStyle(Theme.orange).accessibilityLabel("Needs you")
                    VStack(alignment: .leading, spacing: 2) {
                        Text(note.title).font(.system(size: 13, weight: .semibold))
                        if !note.detail.isEmpty { Text(ActivityDays.capital(note.detail)).font(.system(size: 12)).foregroundStyle(Ink.dim) }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .textSelection(.enabled)
                }
            }
        }
    }

    private var jobs: [NextJob] { model.jobs }

    private var next: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeading(title: "Next")
            ForEach(Array(jobs.enumerated()), id: \.element.what) { i, job in
                KeyRow(key: job.when, rule: i == 0 ? Theme.border : Ink.soft) {
                    Text(job.what).font(.system(size: 13, weight: .semibold))
                } actions: {
                    if let lever = job.lever { PlainAction(ActivityWords.run, busy: starting.contains(lever)) { start(lever) } }
                }
            }
        }
    }

    private func start(_ lever: NextLever) {
        starting.insert(lever)
        Task {
            await model.run(lever)
            starting.remove(lever)
        }
    }

    // MARK: Done

    @ViewBuilder private var done: some View {
        let events = automatic.activity?.events, days = ActivityDays.days(events ?? [], titles: model.titles ?? [], gone: model.gone, filter: filter)
        VStack(alignment: .leading, spacing: 0) {
            PageHeading(title: "Done") {
                if events?.isEmpty == false { WordTabs(selection: $filter, words: ActivityFilter.allCases.map { ($0, $0.rawValue, nil) }) }
            }
            Rule()
            LazyVStack(alignment: .leading, spacing: 0) {
                if let message = model.writing?.message { wrote(message) }
                if events == nil {
                    if let error = automatic.activityError {
                        HStack(spacing: 12) {
                            Text(error).font(.system(size: 12)).foregroundStyle(Theme.orange)
                            PlainAction("Try Again") { Task { await automatic.loadActivity() } }
                        }
                        .padding(.vertical, 11)
                    } else { quiet(ActivityWords.reading) }
                } else if days.isEmpty {
                    quiet(events!.isEmpty ? ActivityWords.nothingDone : ActivityWords.nothingLikeIt)
                }
                ForEach(Array(days.enumerated()), id: \.element.day) { i, day in
                    if i > 0 || model.writing?.message != nil { Rule(color: Ink.soft) }
                    row(day.day) { ForEach(day.stories) { story($0) } }
                }
            }
        }
    }

    private func quiet(_ text: String) -> some View {
        Text(text).font(.system(size: 12.5)).foregroundStyle(Ink.dim).padding(.vertical, 11)
    }

    private func row(_ day: String, @ViewBuilder _ content: () -> some View) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 14) {
            Text(day).font(.system(size: 12.5)).foregroundStyle(Ink.dim).frame(width: 142, alignment: .leading)
            VStack(alignment: .leading, spacing: 14) { content() }.frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.vertical, 11)
    }

    private func wrote(_ message: NasMessage) -> some View {
        let at = Date(timeIntervalSince1970: message.at)
        return row(ActivityDays.day(at, now: Date(), calendar: .current)) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Text("Your AI").fontWeight(.semibold)
                    Text(ActivityWords.wrote).foregroundStyle(Ink.dim)
                }
                .font(.system(size: 13))
                line(ActivityDays.time(at, .current)) { PlainAction(message.title) { model.asking = .message(message) } }
            }
        }
    }

    private func story(_ story: DayStory) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if let id = story.seriesId {
                NameAction(name: story.name) { automatic.openShow(id) }
            } else if let id = story.titleID {
                NameAction(name: story.name) { model.open = NasOpen(id: id, back: AutoPane.activity.title) }
            } else {
                Text(story.name).font(.system(size: 13, weight: .semibold)).textSelection(.enabled)
            }
            ForEach(Array(story.lines.enumerated()), id: \.offset) { _, one in
                line(one.time) { Text(one.text).fixedSize(horizontal: false, vertical: true).foregroundStyle(Ink.dim).textSelection(.enabled) }
            }
        }
    }

    private func line(_ time: String, @ViewBuilder _ content: () -> some View) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(time).foregroundStyle(Ink.faint).monospacedDigit().frame(width: 56, alignment: .leading)
            content()
        }
        .font(.system(size: 12))
    }

    // MARK: Connections

    private var connections: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeading(title: "Connections")
            connection("NAS", NasWords.nas(error: automatic.error, paused: automatic.paused), rule: Theme.border)
            if let health = automatic.health {
                connection("Sonarr", NasWords.sonarr(health)).help(health.sonarrError ?? "")
                connection("Seedbox", NasWords.seedbox(health)).help(health.seedboxError ?? "")
            }
            if let decider = model.decider, model.has.contains(.decider) {
                connection("AI", NasWords.ai(decider)) { PlainAction(ActivityWords.settings, action: openAISettings) }
            }
        }
    }

    private func connection(_ name: String, _ mark: Mark, rule: Color = Ink.soft, @ViewBuilder _ action: () -> some View = { EmptyView() }) -> some View {
        KeyRow(key: name, rule: rule) {
            Text(mark.text).font(.system(size: 12.5)).foregroundStyle(mark.needsOwner ? Theme.orange : Color.primary)
                .fixedSize(horizontal: false, vertical: true)
        } actions: { action() }
    }
}

/// A name that opens its page: as text, orange under the pointer.
private struct NameAction: View {
    let name: String
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            Text(name).font(.system(size: 13, weight: .semibold)).foregroundStyle(hovering ? Theme.orange : Color.primary)
                .multilineTextAlignment(.leading).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
    }
}

/// What the AI wrote. Its words are shown as they are: nothing in them can be clicked.
struct MessageDialog: View {
    @ObservedObject var model: NasModel
    let message: NasMessage
    let onClose: () -> Void
    /// The words of the button that was pressed, while the NAS hasn't answered.
    @State private var answering: String?
    @State private var failed = false

    var body: some View {
        NasDialog(message.title, over: ActivityWords.writes, width: 440, onClose: { Task { await model.close(message) } }) {
            VStack(alignment: .leading, spacing: 9) {
                ForEach(Array(message.text.enumerated()), id: \.offset) { _, part in
                    Text(verbatim: part).font(.system(size: 13.5)).lineSpacing(4).fixedSize(horizontal: false, vertical: true)
                }
            }
            if !message.titles.isEmpty {
                HStack(alignment: .top, spacing: 18) {
                    ForEach(message.titles.prefix(3), id: \.self) { about in poster(about) }
                }
                .padding(.top, 17)
            }
            if failed { SaidLine(model: model).padding(.top, 14) }
            Rule().padding(.top, 18)
            HStack(spacing: 22) {
                ForEach(answering.map { [$0] } ?? message.answers, id: \.self) { words in
                    PlainAction(words, busy: answering != nil) { answer(words) }.disabled(model.justAsked)
                }
            }
            .padding(.top, 14)
        }
    }

    private func answer(_ words: String) {
        answering = words
        Task {
            await model.answer(message, words)
            (answering, failed) = (nil, true)
        }
    }

    @ViewBuilder private func poster(_ about: NasMessage.About) -> some View {
        let title = model.title(for: about), picture = VStack(alignment: .leading, spacing: 7) {
            PosterView(model.picture(for: about), name: about.title, width: 74)
            Text(verbatim: about.title).font(.system(size: 12, weight: .semibold)).lineLimit(3).frame(width: 74, alignment: .leading)
        }
        if let title {
            // The message stays in Done: this only looks something up.
            Button {
                model.open = NasOpen(id: title.id, back: AutoPane.activity.title)
                onClose()
            } label: { picture.contentShape(Rectangle()) }
            .buttonStyle(.plain)
        } else { picture }
    }
}
