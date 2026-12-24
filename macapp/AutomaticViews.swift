import AppKit
import SwiftUI

// Automatic's screens, inside Files: a strip of pages under Files' bar (Files itself
// first), each page laid over the panes, and a show's page beside them. The pages about
// what is on the NAS are in library/. Status is a tinted capsule with coloured type -- never a
// stripe down the side of a row -- and controls that cannot do anything right now
// are hidden rather than shown disabled.

private enum Tint {
    static let ok = Theme.green
    static let busy = Theme.blue
    static let warn = Theme.orange
    static let bad = Theme.red
    static let check = Color(nsColor: .systemPurple)
}

/// The strip at the top of Transfer: Files itself, then the pages, then Pause; under it,
/// anything that needs you. Nothing at all without the NAS service.
struct FilesAutoStrip: View {
    @ObservedObject var model: AutomaticModel
    @ObservedObject var nas: NasModel
    let openSettings: () -> Void

    var body: some View {
        if model.configured {
            VStack(spacing: 0) {
                HStack(spacing: 23) {
                    tab(nil, title: "Files", symbol: "folder")
                    ForEach(AutoPane.offered(nas.has)) { tab($0, title: $0.title, symbol: $0.symbol) }
                    Spacer(minLength: 0)
                    pause
                }
                .padding(.horizontal, 24)
                .frame(height: 35)
                .background(Theme.chrome)
                Divider().overlay(Theme.hairline)
                AutoBanners(model: model, openSettings: openSettings)
            }
            .onChange(of: watched, initial: true) { _, parts in nas.watch(parts) }
            .onChange(of: model.filesPane) { _, _ in nas.said = nil }
        }
    }

    /// What the NAS is asked about while this is on screen.
    private var watched: Set<NasPart> { model.active ? NasModel.needs(model.filesPane, title: nas.open != nil) : [] }

    private func tab(_ pane: AutoPane?, title: String, symbol: String) -> some View {
        StripTab(title: title, symbol: symbol, needs: needs(pane), on: model.filesPane == pane && nas.open == nil) {
            // A show's page opened beside the files stays; one opened over a page closes.
            if pane != nil || model.filesPane != nil || nas.open != nil { model.closeShow() }
            nas.open = nil
            model.filesPane = pane
            if pane == .activity { Task { await model.loadActivity() } }
        }
    }

    private func needs(_ pane: AutoPane?) -> Int {
        switch pane {
        case .departures: return nas.needsOwner
        case .activity: return model.attention.count + (nas.writing?.message.map { $0.seen == nil } == true ? 1 : 0)
        default: return 0
        }
    }

    // Only against a NAS that knows how to pause.
    @ViewBuilder private var pause: some View {
        if model.overview?.paused != nil {
            if model.busy.contains("pause") {
                ProgressView().controlSize(.mini)
            } else {
                StripTab(title: model.paused ? "Resume" : "Pause", symbol: model.paused ? "play.fill" : "pause.fill", on: false) {
                    Task { await model.setPaused(!model.paused) }
                }
                .help(model.paused
                      ? "Start searching, downloading and copying again"
                      : "Stop searching for, starting and copying anything new. Downloads under way finish.")
            }
        }
    }
}

/// The page that is chosen in the strip, laid over Files' panes. A title's page and a show's
/// open over it, and it is as it was when they close; the one open dialog is over all of them.
struct FilesAutoCover: View {
    @ObservedObject var model: AutomaticModel
    @ObservedObject var nas: NasModel
    let openAISettings: () -> Void

    var body: some View {
        if model.configured {
            ZStack {
                if let pane = model.filesPane {
                    layer(under: nas.open != nil || model.openShowID != nil) { page(pane) }
                }
                if let open = nas.open {
                    layer(under: model.openShowID != nil) { TitleView(model: nas, automatic: model, open: open).id(open.id) }
                }
                if model.filesPane != nil || nas.open != nil, let id = model.openShowID {
                    layer(under: false) { AutoShowPage(model: model, showID: id, back: back) }
                }
                NasDialogHost(model: nas)
            }
        }
    }

    private func layer(under: Bool, @ViewBuilder _ content: () -> some View) -> some View {
        content()
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Theme.surface)
            .opacity(under ? 0 : 1)
            .disabled(under)
            .accessibilityHidden(under || nas.asking != nil)
    }

    /// Where a show's page goes back to.
    private var back: String {
        if let open = nas.open { return nas.titles?.first { $0.id == open.id }?.title ?? "Back" }
        return model.filesPane == .following ? model.followingTab.title : model.filesPane?.title ?? "Close"
    }

    @ViewBuilder private func page(_ pane: AutoPane) -> some View {
        switch pane {
        case .library: LibraryView(model: nas)
        case .departures: DeparturesView(model: nas)
        case .storage: StorageView(model: nas, automatic: model)
        case .activity: AutoActivityView(model: model)
        case .following:
            VStack(spacing: 0) {
                HStack {
                    WordTabs(selection: $model.followingTab, words: FollowingTab.allCases.map { ($0, $0.title, model.count($0)) })
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 24).padding(.vertical, 12)
                Rule()
                switch model.followingTab {
                case .following: AutoFollowingView(model: model)
                case .upcoming: AutoComingUpView(model: model)
                case .suggestions: AutoSuggestionsView(model: model)
                }
            }
        }
    }
}

/// A show's page beside the files, when it was opened from them (a row's tag, or a
/// notification).
struct FilesShowPanel: View {
    @ObservedObject var model: AutomaticModel
    @ObservedObject var nas: NasModel

    var body: some View {
        if model.configured, model.filesPane == nil, nas.open == nil, let id = model.openShowID {
            HStack(spacing: 0) {
                Divider().overlay(Theme.hairline)
                AutoShowPage(model: model, showID: id, compact: true)
                    .frame(width: 440)
                    .frame(maxHeight: .infinity)
                    .background(Theme.surface)
            }
            .transition(.move(edge: .trailing))
        }
    }
}

private struct AutoHealthLine: View {
    @ObservedObject var model: AutomaticModel

    var body: some View {
        HStack(spacing: 12) {
            if model.paused {
                dot("Paused", Tint.warn, help: "Nothing new is searched for, started or copied")
            }
            if let h = model.health {
                dot(h.sonarr ? "Sonarr" : (h.streaming == true ? "Sonarr paused for Plex" : "Sonarr not answering"),
                    h.sonarr ? Tint.ok : (h.streaming == true ? Tint.warn : Tint.bad),
                    help: h.sonarrError ?? "")
                dot(h.seedboxBlocked ? "Seedbox refused the sign-in" : (h.seedboxLogin ? "Seedbox" : "Seedbox sign-in needed"),
                    h.seedboxLogin && !h.seedboxBlocked ? Tint.ok : Tint.warn, help: h.seedboxError ?? "")
                if let free = h.freeBytes {
                    Text("\(AutoFormat.bytes(free)) free" + (h.quotaBytes.map { " of \(AutoFormat.bytes($0))" } ?? ""))
                        .font(.system(size: 10.5)).foregroundStyle(.secondary)
                        .help(h.quotaBytes == nil ? "qBittorrent's figure; set the seedbox plan's size in Settings "
                              + "\u{2192} Automatic for the real room" : "On the seedbox plan")
                }
            } else if model.error != nil {
                dot("NAS unreachable", Tint.bad, help: model.error ?? "")
            }
        }
    }

    private func dot(_ text: String, _ color: Color, help: String) -> some View {
        HStack(spacing: 5) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(text).font(.system(size: 10.5, weight: .medium)).foregroundStyle(.secondary)
        }
        .help(help)
    }
}

private struct AutoBanners: View {
    @ObservedObject var model: AutomaticModel
    let openSettings: () -> Void
    @State private var sending = false
    @State private var sendError: String?

    var body: some View {
        let copies = model.attention.filter { $0.key.hasPrefix("copy-") }
        let organizer = model.attention.filter(\.isOrganizer)
        VStack(spacing: 0) {
            if model.paused && model.error == nil {
                NoticeLine(symbol: "pause.circle",
                           text: "Automatic is paused. Nothing new is searched for, started or copied to the NAS; downloads already under way finish.",
                           tint: Tint.warn,
                           action: model.busy.contains("pause") ? nil : ("Resume", { Task { await model.setPaused(false) } }))
            }
            ForEach(copies.prefix(3)) { a in
                NoticeLine(symbol: "exclamationmark.triangle", text: "\(a.title). \(a.detail)", tint: Tint.bad,
                           action: ("Show", { model.closeShow(); model.filesPane = nil }))
            }
            ForEach(organizer) { a in
                NoticeLine(symbol: a.isOrganizerStop ? "exclamationmark.triangle" : "folder", text: "\(a.title). \(a.detail)",
                           tint: a.isOrganizerStop ? Tint.bad : Tint.warn,
                           action: a.opensOrganizer
                               ? ("Review\u{2026}", { Task { await OrganizeReview.shared.open() } }) : nil)
            }
            if let err = model.error {
                NoticeLine(symbol: "wifi.exclamationmark", text: err, tint: Tint.bad,
                           action: ("Settings\u{2026}", openSettings))
            } else if model.needsSeedboxLogin {
                NoticeLine(symbol: "key",
                           text: sendError ?? "The NAS needs the seedbox's qBittorrent sign-in before it can download anything. Magnet can send the one it uses for magnets.",
                           tint: Tint.warn,
                           action: sending ? nil : ("Send Sign-In", send))
            }
            if let notice = model.notice {
                NoticeLine(symbol: "info.circle", text: notice, tint: Tint.busy, action: ("OK", { model.notice = nil }))
            }
        }
    }

    private func send() {
        sending = true
        Task {
            sendError = await model.sendSeedboxLogin()
            sending = false
        }
    }
}

// MARK: - Components

struct AutoChip: View {
    let text: String
    var tint: Color = .secondary
    var symbol: String? = nil

    var body: some View {
        HStack(spacing: 4) {
            if let symbol { Image(systemName: symbol).font(.system(size: 9.5, weight: .semibold)) }
            Text(text)
        }
        .font(.system(size: 11, weight: .medium))
        .foregroundStyle(tint)
        .padding(.horizontal, 8)
        .frame(height: 20)
        .background(Capsule().fill(tint.opacity(0.13)))
        .fixedSize()
    }
}

private struct AutoPoster: View {
    let url: String?
    var width: CGFloat = 140

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
        ZStack {
            shape.fill(Theme.pillFill)
            if let s = url, let u = URL(string: s) {
                AsyncImage(url: u, transaction: Transaction(animation: .easeOut(duration: 0.2))) { phase in
                    if case .success(let img) = phase {
                        img.resizable().aspectRatio(contentMode: .fill)
                    } else {
                        placeholder
                    }
                }
            } else {
                placeholder
            }
        }
        .frame(width: width, height: width * 1.5)
        .clipShape(shape)
        .overlay(shape.strokeBorder(Color.primary.opacity(0.06)))
    }

    private var placeholder: some View {
        Image(systemName: "tv").font(.system(size: width / 4, weight: .light)).foregroundStyle(.tertiary)
    }
}

private struct AutoEmpty: View {
    let symbol: String
    let title: String
    let message: String

    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: symbol).font(.system(size: 34, weight: .light)).foregroundStyle(.tertiary)
            Text(title).font(.system(size: 17, weight: .semibold))
            Text(message).font(.system(size: 12)).foregroundStyle(.secondary)
                .multilineTextAlignment(.center).frame(maxWidth: 420)
        }
        .padding(40)
        .frame(maxWidth: .infinity)
    }
}

private struct AutoBanner: View {
    let symbol: String
    let text: String
    var tint: Color = Tint.warn
    var action: (title: String, run: () -> Void)? = nil

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol).foregroundStyle(tint)
            Text(text).font(.system(size: 12)).foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            if let action { Button(action.title, action: action.run).controlSize(.small) }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(tint.opacity(0.12)))
    }
}

private struct AutoHeader: View {
    let title: String
    var subtitle: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.system(size: 22, weight: .bold))
            if let subtitle {
                Text(subtitle).font(.system(size: 12)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct AutoFollowingView: View {
    @ObservedObject var model: AutomaticModel
    @State private var query = ""
    @State private var confirmUnfollow: AutoShow?

    private let columns = [GridItem(.adaptive(minimum: 140, maximum: 170), spacing: 20, alignment: .top)]
    private var searchingNow: Bool { !query.trimmingCharacters(in: .whitespaces).isEmpty }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(alignment: .bottom) {
                    AutoHeader(title: "Following", subtitle: "New episodes of these shows download to the seedbox as they air.")
                    searchField
                }
                if searchingNow {
                    results
                } else if let shows = model.overview?.following {
                    if shows.isEmpty {
                        AutoEmpty(symbol: "tv", title: "Not following anything yet",
                                  message: "Search to follow a show, or look in Suggestions for the ones you have been picking in the browser.")
                    } else {
                        LazyVGrid(columns: columns, alignment: .leading, spacing: 24) {
                            ForEach(shows, id: \.stableID) { show in
                                Button { model.openShow(show.id) } label: { AutoShowCard(show: show) }
                                    .buttonStyle(AutoCardButtonStyle())
                                    .help("Open \(show.title)")
                                    .contextMenu {
                                        Button("Open") { model.openShow(show.id) }
                                        Button("Stop Following") { confirmUnfollow = show }
                                    }
                            }
                        }
                    }
                }
            }
            .padding(24)
        }
        .confirmationDialog("Stop following \(confirmUnfollow?.title ?? "")?", isPresented: Binding(
            get: { confirmUnfollow != nil }, set: { if !$0 { confirmUnfollow = nil } })) {
            Button("Stop Following", role: .destructive) {
                if let s = confirmUnfollow { Task { await model.unfollow(s) } }
            }
        } message: {
            Text("New episodes stop downloading. Nothing already downloaded is deleted.")
        }
    }

    private var searchField: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.secondary)
            TextField("Follow a show", text: $query)
                .textFieldStyle(.plain).font(.system(size: 12))
                .onSubmit { Task { await model.search(query) } }
            if searchingNow {
                Button { query = ""; model.searchResults = [] } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.tertiary)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 8)
        .frame(width: 240, height: 26)
        .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(Theme.pillFill))
    }

    @ViewBuilder private var results: some View {
        if model.searching {
            ProgressView().controlSize(.small).frame(maxWidth: .infinity).padding(40)
        } else if let err = model.searchError {
            AutoBanner(symbol: "exclamationmark.triangle", text: err, tint: Tint.bad)
        } else if model.searchResults.isEmpty {
            Text("Press Return to search for \u{201C}\(query)\u{201D}.").font(.system(size: 12)).foregroundStyle(.secondary)
        } else {
            VStack(spacing: 0) {
                ForEach(model.searchResults, id: \.stableID) { show in
                    AutoSearchRow(model: model, show: show)
                    Divider().overlay(Theme.hairline)
                }
            }
        }
    }
}

private struct AutoShowCard: View {
    let show: AutoShow
    var action: AnyView? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            AutoPoster(url: show.poster)
            Text(show.title).font(.system(size: 12.5, weight: .semibold)).lineLimit(2)
            nextLine
            levelLine
            if let why = show.why {
                Text(why).font(.system(size: 10.5)).foregroundStyle(.secondary).lineLimit(2)
            }
            if let action { action.padding(.top, 2) }
        }
        .frame(width: 140, alignment: .leading)
    }

    /// Only what differs from the usual: a show that waits for 4K or Dolby Vision, or
    /// one Magnet's scoring does not cover.
    @ViewBuilder private var levelLine: some View {
        if show.quality == "4k" {
            AutoChip(text: "4K only", tint: Tint.busy)
        } else if show.quality == "dv" {
            AutoChip(text: "Dolby Vision only", tint: Tint.check)
        } else if show.magnetProfile == false && show.why == nil {
            AutoChip(text: "Not Magnet's scoring", tint: Tint.warn)
        }
    }

    @ViewBuilder private var nextLine: some View {
        if let next = show.nextDate {
            Text("Next \(AutoFormat.relativeDay(next)), \(AutoFormat.airTime(next))")
                .font(.system(size: 10.5)).foregroundStyle(.secondary)
        } else if show.status == "upcoming" {
            Text("Premiere not announced").font(.system(size: 10.5)).foregroundStyle(.secondary)
        } else {
            Text("Between seasons").font(.system(size: 10.5)).foregroundStyle(.tertiary)
        }
    }
}

private struct AutoSearchRow: View {
    @ObservedObject var model: AutomaticModel
    let show: AutoShow

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            AutoPoster(url: show.poster, width: 46)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(show.title).font(.system(size: 13, weight: .semibold))
                    if let y = show.year, y > 0 { Text(String(y)).font(.system(size: 12)).foregroundStyle(.secondary) }
                }
                Text([show.network, show.status?.capitalized].compactMap { $0 }.joined(separator: " \u{00B7} "))
                    .font(.system(size: 10.5)).foregroundStyle(.secondary)
                if let o = show.overview, !o.isEmpty {
                    Text(o).font(.system(size: 11.5)).foregroundStyle(.secondary).lineLimit(2)
                }
            }
            Spacer(minLength: 12)
            if show.following == true {
                AutoChip(text: "Following", tint: Tint.ok, symbol: "checkmark")
            } else if show.status == "ended" {
                AutoChip(text: "Ended")
            } else if model.busy.contains(show.stableID) {
                ProgressView().controlSize(.small)
            } else {
                Button("Follow") { Task { await model.follow(show) } }.controlSize(.small)
            }
        }
        .padding(.vertical, 9)
    }
}

// MARK: - Coming Up

private struct AutoComingUpView: View {
    @ObservedObject var model: AutomaticModel

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                AutoHeader(title: "Coming Up", subtitle: "The last three days and the next four weeks of the shows you follow.")
                let eps = (model.overview?.upcoming ?? []).sorted { ($0.airDate ?? .distantFuture) < ($1.airDate ?? .distantFuture) }
                if model.overview != nil && eps.isEmpty {
                    AutoEmpty(symbol: "calendar", title: "Nothing scheduled",
                              message: model.health?.sonarr == false
                                ? (model.health?.sonarrError ?? "Sonarr is not answering.")
                                : "None of the shows you follow has an episode in the next four weeks.")
                }
                ForEach(groups(eps), id: \.0) { day, items in
                    VStack(alignment: .leading, spacing: 0) {
                        Text(day).font(.system(size: 13, weight: .semibold)).padding(.bottom, 6)
                        ForEach(items) { ep in
                            AutoEpisodeRow(model: model, ep: ep, seedbox: onSeedbox(ep))
                            Divider().overlay(Theme.hairline)
                        }
                    }
                }
            }
            .padding(24)
        }
    }

    private func groups(_ eps: [AutoEpisode]) -> [(String, [AutoEpisode])] {
        var out: [(String, [AutoEpisode])] = []
        for ep in eps {
            let day = ep.airDate.map { AutoFormat.relativeDay($0) } ?? "Date not announced"
            if out.last?.0 == day { out[out.count - 1].1.append(ep) } else { out.append((day, [ep])) }
        }
        return out
    }

    // An episode on the seedbox is not in Sonarr's library until it is brought to the
    // NAS, so it is matched up here by show and episode number.
    private func onSeedbox(_ ep: AutoEpisode) -> AutoTorrent? {
        model.overview?.seedbox.torrents.first {
            $0.series == ep.series && $0.season == ep.season && $0.episode == ep.episode && $0.verdict != "rejected"
        }
    }
}

private struct AutoEpisodeRow: View {
    @ObservedObject var model: AutomaticModel
    let ep: AutoEpisode
    let seedbox: AutoTorrent?

    /// Aired, followed, and nothing for it yet: the one case a search by hand helps.
    private var waiting: Bool { !ep.hasFile && seedbox == nil && (ep.airDate.map { $0 < Date() } ?? false) }

    var body: some View {
        HStack(spacing: 12) {
            Text(ep.airDate.map(AutoFormat.airTime) ?? "")
                .font(.system(size: 11.5).monospacedDigit()).foregroundStyle(.secondary)
                .frame(width: 64, alignment: .leading)
            Button { model.openShow(ep.seriesId) } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(ep.series ?? "").font(.system(size: 12.5, weight: .semibold))
                    Text([ep.code, ep.title].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: "  "))
                        .font(.system(size: 11.5)).foregroundStyle(.secondary)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Open \(ep.series ?? "the show")")
            Spacer(minLength: 12)
            status
            if waiting, let id = ep.episodeId, !model.paused {
                AutoSearchButton(model: model, episodeId: id, hasCopy: false,
                                 label: [ep.series, ep.code].compactMap { $0 }.joined(separator: " "))
            }
        }
        .padding(.vertical, 7)
    }

    @ViewBuilder private var status: some View {
        if ep.hasFile {
            AutoChip(text: "In the library", tint: Tint.ok, symbol: "checkmark")
        } else if let t = seedbox {
            if t.isComplete { AutoChip(text: "On the seedbox", tint: Tint.busy, symbol: "tray.full") }
            else { AutoChip(text: "Downloading \(Int((t.progress ?? 0) * 100))%", tint: Tint.busy, symbol: "arrow.down") }
        } else if let d = ep.airDate, d < Date() {
            AutoChip(text: "Aired, waiting for a release", tint: Tint.warn, symbol: "clock")
        } else {
            AutoChip(text: "Not aired yet")
        }
    }
}

private struct AutoTorrentRow: View {
    @ObservedObject var model: AutomaticModel
    let t: AutoTorrent
    let failure: String?

    var body: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                if let id = model.showID(named: t.series), model.openShowID != id {
                    Button { model.openShow(id) } label: {
                        Text(title).font(.system(size: 12.5, weight: .semibold)).lineLimit(1)
                    }
                    .buttonStyle(.plain)
                    .help("Open \(t.series ?? "the show")")
                } else {
                    Text(title).font(.system(size: 12.5, weight: .semibold)).lineLimit(1)
                }
                Text(t.name ?? t.hash).font(.system(size: 10.5)).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle)
                if !t.badges.isEmpty || t.lookingUntil != nil {
                    HStack(spacing: 5) {
                        ForEach(t.badges, id: \.self) { b in
                            AutoChip(text: b.text, tint: b.isDV ? Tint.check : .secondary)
                        }
                        if let until = t.lookingUntil {
                            Text("Looking for a better copy until \(AutoFormat.relativeDay(until))")
                                .font(.system(size: 10.5)).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.top, 1)
                }
                if let failure {
                    Text(failure).font(.system(size: 10.5)).foregroundStyle(Tint.bad).lineLimit(2)
                }
                if !t.isComplete && t.verdict == "approved" && t.checking != true {
                    ProgressView(value: t.progress ?? 0).progressViewStyle(.linear).frame(maxWidth: 300).padding(.top, 2)
                }
            }
            Spacer(minLength: 12)
            Text(AutoFormat.bytes(t.size)).font(.system(size: 11).monospacedDigit()).foregroundStyle(.secondary)
            status
            if t.canBringToNAS {
                if model.busy.contains(t.hash) {
                    ProgressView().controlSize(.small).frame(width: 96)
                } else {
                    Button("Bring to NAS") { Task { await model.bringToNAS(t) } }
                        .controlSize(.small).buttonStyle(.borderedProminent)
                }
            }
        }
        .padding(.vertical, 9)
    }

    private var title: String {
        if let s = t.series {
            return [s, AutoFormat.code(t.season, t.episode), t.episodeTitle].compactMap { $0 }
                .filter { !$0.isEmpty }.joined(separator: "  ")
        }
        return t.name ?? t.hash
    }

    @ViewBuilder private var status: some View {
        switch t.verdict {
        case "held": AutoChip(text: "Checking the files", tint: Tint.check, symbol: "doc.text.magnifyingglass")
        case "waiting": AutoChip(text: "Waiting for space", tint: Tint.warn, symbol: "externaldrive.badge.exclamationmark")
        case "rejected": AutoChip(text: "Blocked", tint: Tint.bad, symbol: "hand.raised")
        default:
            if t.onNAS { AutoChip(text: "On the NAS", tint: Tint.ok, symbol: "checkmark") }
            else if t.transferring { AutoChip(text: "Copying to the NAS", tint: Tint.busy, symbol: "arrow.right") }
            else if t.checking == true {
                AutoChip(text: t.progressText ?? "Checking", tint: Tint.check, symbol: "checkmark.circle.badge.questionmark")
            }
            else if t.isComplete && t.copyStatus == "waiting" {
                AutoChip(text: failure == nil ? "Copying soon" : "Will try again", tint: Tint.busy, symbol: "clock")
            }
            else if t.isComplete && t.copyStatus == "skipped" {
                AutoChip(text: "Library copy kept", tint: .secondary, symbol: "checkmark")
                    .help(t.copyMessage ?? "")
            }
            else if t.isComplete { AutoChip(text: "Ready", tint: Tint.ok, symbol: "tray.full") }
            else { downloadingChip }
        }
    }

    /// While it is not finished, the word qBittorrent's own list would show.
    @ViewBuilder private var downloadingChip: some View {
        let pct = "\(Int((t.progress ?? 0) * 100))%"
        switch t.stateLabel ?? "Downloading" {
        case "Stalled":
            AutoChip(text: "Stalled \(pct)", tint: Tint.warn, symbol: "pause.circle")
        case "Queued":
            AutoChip(text: "Queued \(pct)", symbol: "clock")
        case "Stopped":
            AutoChip(text: "Stopped \(pct), restarting", tint: Tint.warn, symbol: "playpause")
        case "Errored", "Missing Files", "Unknown":
            AutoChip(text: "\(t.stateLabel ?? "Errored"), rechecking", tint: Tint.bad, symbol: "exclamationmark.triangle")
        case let label where label.contains("metadata"):
            AutoChip(text: "Fetching the file list", tint: Tint.check, symbol: "doc.text.magnifyingglass")
        default:
            AutoChip(text: [pct, AutoFormat.eta(t.eta)].compactMap { $0 }.joined(separator: " \u{00B7} "),
                     tint: Tint.busy, symbol: "arrow.down")
        }
    }
}

// MARK: - Blocked

// MARK: - Suggestions

private struct AutoSuggestionsView: View {
    @ObservedObject var model: AutomaticModel
    private let columns = [GridItem(.adaptive(minimum: 140, maximum: 170), spacing: 20, alignment: .top)]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(alignment: .bottom) {
                    AutoHeader(title: "Suggestions",
                               subtitle: "Shows still airing that you picked by hand in the browser, or have been watching in Plex.")
                    if model.suggestionsLoaded && !model.suggestionsLoading {
                        ChromeButton(symbol: "arrow.clockwise", help: "Look again") {
                            Task { await model.loadSuggestions() }
                        }
                    }
                }
                if model.suggestionsLoading && model.suggestions.isEmpty {
                    ProgressView("Matching your picks to shows\u{2026}").controlSize(.small)
                        .frame(maxWidth: .infinity).padding(40)
                } else if let err = model.suggestionsError {
                    AutoBanner(symbol: "exclamationmark.triangle", text: err, tint: Tint.bad,
                               action: ("Try Again", { Task { await model.loadSuggestions() } }))
                } else if model.suggestionsLoaded && model.suggestions.isEmpty {
                    AutoEmpty(symbol: "sparkles.tv", title: "You are following everything you watch",
                              message: "New picks in the browser and new shows in Plex will turn up here.")
                } else {
                    LazyVGrid(columns: columns, alignment: .leading, spacing: 24) {
                        ForEach(model.suggestions, id: \.stableID) { show in
                            AutoShowCard(show: show, action: AnyView(followButton(show)))
                        }
                    }
                }
            }
            .padding(24)
        }
        .task { if !model.suggestionsLoaded { await model.loadSuggestions() } }
    }

    @ViewBuilder private func followButton(_ show: AutoShow) -> some View {
        if model.busy.contains(show.stableID) {
            ProgressView().controlSize(.small)
        } else {
            Button("Follow") { Task { await model.follow(show) } }.controlSize(.small)
        }
    }
}

// MARK: - Shared pieces

/// A card that answers the pointer: a light wash under it, a little dimmer pressed.
private struct AutoCardButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        AutoCardBody(configuration: configuration)
    }

    private struct AutoCardBody: View {
        let configuration: ButtonStyle.Configuration
        @State private var hovering = false

        var body: some View {
            configuration.label
                .padding(6)
                .background(RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(Color.primary.opacity(configuration.isPressed ? 0.09 : hovering ? 0.05 : 0)))
                .padding(-6)
                .contentShape(Rectangle())
                .onHover { hovering = $0 }
        }
    }
}

/// Search for one episode at once. With a copy there, only a better one is taken.
private struct AutoSearchButton: View {
    @ObservedObject var model: AutomaticModel
    let episodeId: Int
    let hasCopy: Bool
    let label: String

    var body: some View {
        if model.busy.contains("search-\(episodeId)") {
            HStack(spacing: 6) {
                ProgressView().controlSize(.small)
                Text("Searching\u{2026}").font(.system(size: 11)).foregroundStyle(.secondary)
            }
            .frame(minWidth: 96)
        } else {
            Button(hasCopy ? "Find a Better Copy" : "Search Now") {
                Task { await model.searchNow(episodeId: episodeId, label: label) }
            }
            .controlSize(.small)
            .help(hasCopy ? "Search the sites now and take a release only if it beats the copy there is"
                          : "Search the sites now and take the best release there is")
        }
    }
}

private extension AutoActivity.Category {
    var tint: Color {
        switch self {
        case .library: return Tint.ok
        case .downloading: return Tint.busy
        case .refused: return Tint.bad
        case .problem: return Tint.warn
        case .control: return .secondary
        }
    }
}

private extension AutoActivity {
    var symbol: String {
        switch kind {
        case "transferred": return upgrade == true ? "arrow.up.circle.fill" : "checkmark.circle.fill"
        case "imported", "superseded": return "tray.and.arrow.up"
        case "held": return "doc.text.magnifyingglass"
        case "approved": return "arrow.down.circle"
        case "rejected", "blocklisted": return "hand.raised.fill"
        case "stalled", "stuck": return "pause.circle"
        case "transfer": return category == .problem ? "exclamationmark.triangle.fill" : "arrow.right.circle"
        case "kept", "settled": return "checkmark.seal"
        case "season": return "folder"
        case "follow": return "plus.circle"
        case "unfollow": return "minus.circle"
        case "quality": return "slider.horizontal.3"
        case "paused": return subject == nil ? "pause.fill" : "pause.circle"
        case "resumed": return "play.fill"
        case "login": return "key"
        default: return "circle"
        }
    }
}

/// One line of history: when, what, and the release it was about.
private struct AutoActivityLine: View {
    let e: AutoActivity
    /// What the line is about, before what happened: the episode code on a show's
    /// page; nothing inside an episode's own card.
    var label: String? = nil

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(e.date.map(AutoFormat.airTime) ?? "")
                .font(.system(size: 10.5).monospacedDigit()).foregroundStyle(.tertiary)
                .frame(width: 52, alignment: .leading)
            Image(systemName: e.symbol).font(.system(size: 11)).foregroundStyle(e.category.tint)
                .frame(width: 14)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    if let label {
                        Text(label).font(.system(size: 11.5, weight: .semibold).monospacedDigit())
                    }
                    Text(e.text).font(.system(size: 11.5))
                        .foregroundStyle(e.category == .refused ? Tint.bad : .primary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if e.kind == "transferred" && !e.badges.isEmpty {
                    HStack(spacing: 4) {
                        ForEach(e.badges, id: \.self) { b in AutoChip(text: b.text, tint: b.isDV ? Tint.check : .secondary) }
                    }
                }
                if let subject = e.subject, !subject.isEmpty, e.category != .control {
                    Text(subject).font(.system(size: 10.5)).foregroundStyle(.tertiary)
                        .lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 3)
    }
}

private extension Array where Element == String {
    var nonEmptyJoined: String? {
        let s = filter { !$0.isEmpty }.joined(separator: " ")
        return s.isEmpty ? nil : s
    }
}

// MARK: - Activity

/// An episode's history, or one event that belongs to no episode.
private struct AutoStory: Identifiable {
    let id: String
    let seriesId: Int?
    let title: String
    let subtitle: String?
    let events: [AutoActivity]        // newest first

    var latest: AutoActivity { events[0] }

    /// Episode by episode, the most recent first; what belongs to none stands alone.
    static func group(_ events: [AutoActivity]) -> [AutoStory] {
        var order: [String] = []
        var bucket: [String: [AutoActivity]] = [:]
        for e in events {
            let key: String
            if let sid = e.seriesId, let season = e.season {
                key = "s\(sid)-\(season)-\(e.episode.map(String.init) ?? "pack")"
            } else {
                key = "e\(e.id)"
            }
            if bucket[key] == nil { order.append(key) }
            bucket[key, default: []].append(e)
        }
        return order.map { key in
            let evs = bucket[key]!
            let e = evs[0]
            let title = [e.series, e.code].compactMap { $0 }.nonEmptyJoined
                ?? (e.category == .control ? "Automatic" : e.subject ?? "Automatic")
            return AutoStory(id: key, seriesId: e.seriesId, title: title,
                             subtitle: evs.lazy.compactMap(\.episodeTitle).first, events: evs)
        }
    }

    enum State { case library, upgraded, working, refused, problem, note }

    var state: State {
        if events.contains(where: { $0.kind == "transferred" && $0.upgrade == true }) { return .upgraded }
        if events.contains(where: { $0.kind == "transferred" }) { return .library }
        switch latest.category {
        case .problem: return .problem
        case .refused: return events.contains(where: { $0.kind == "approved" }) ? .working : .refused
        case .downloading: return .working
        case .library: return .library
        case .control: return .note
        }
    }
}

private struct AutoActivityView: View {
    @ObservedObject var model: AutomaticModel
    @State private var filter: Filter = .all
    @AppStorage("automatic.activity.filter") private var savedFilter = Filter.all.rawValue

    enum Filter: String, CaseIterable, Identifiable {
        case all = "All", library = "In the library", refused = "Refused", problems = "Problems"
        var id: String { rawValue }
    }

    private var stories: [AutoStory] {
        let all = AutoStory.group(model.activity?.events ?? [])
        switch filter {
        case .all: return all
        case .library: return all.filter { [.library, .upgraded].contains($0.state) && $0.seriesId != nil }
        case .refused: return all.filter { $0.events.contains { $0.category == .refused } }
        case .problems: return all.filter { $0.events.contains { $0.category == .problem } }
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(alignment: .bottom, spacing: 16) {
                    AutoHeader(title: "Activity",
                               subtitle: "Everything Automatic has done, episode by episode: releases found and refused, downloads, better copies, and what reached the library.")
                    Picker("Show", selection: $filter) {
                        ForEach(Filter.allCases) { Text($0.rawValue).tag($0) }
                    }
                    .pickerStyle(.segmented).labelsHidden().fixedSize()
                }
                if model.activity == nil {
                    if let err = model.activityError {
                        AutoBanner(symbol: "exclamationmark.triangle", text: err, tint: Tint.bad,
                                   action: ("Try Again", { Task { await model.loadActivity() } }))
                    } else {
                        ProgressView().controlSize(.small).frame(maxWidth: .infinity).padding(40)
                    }
                } else if stories.isEmpty {
                    AutoEmpty(symbol: "list.bullet.rectangle", title: filter == .all ? "Nothing yet" : "Nothing here",
                              message: filter == .all
                                ? "Releases found, downloads and arrivals in the library appear here as they happen."
                                : "Nothing in the history so far matches \u{201C}\(filter.rawValue)\u{201D}.")
                } else {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        ForEach(stories) { story in AutoStoryCard(model: model, story: story) }
                    }
                }
            }
            .padding(24)
        }
        .onAppear { filter = Filter(rawValue: savedFilter) ?? .all }
        .onChange(of: filter) { _, f in savedFilter = f.rawValue }
        .task { await model.loadActivity() }
    }
}

private struct AutoStoryCard: View {
    @ObservedObject var model: AutomaticModel
    let story: AutoStory
    @State private var expanded = false
    private let shown = 4

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                if let sid = story.seriesId {
                    Button { model.openShow(sid) } label: { heading }
                        .buttonStyle(.plain).help("Open the show")
                } else {
                    heading
                }
                Spacer(minLength: 10)
                chip
                if let d = story.latest.date {
                    Text(AutoFormat.relativeDay(d)).font(.system(size: 10.5)).foregroundStyle(.secondary)
                }
            }
            if story.events.count > 1 || story.seriesId != nil {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(expanded ? story.events : Array(story.events.prefix(shown))) { e in
                        AutoActivityLine(e: e)
                    }
                }
                if story.events.count > shown {
                    Button(expanded ? "Show less" : "Show all \(story.events.count)") { expanded.toggle() }
                        .buttonStyle(.link).font(.system(size: 10.5))
                }
            }
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color.primary.opacity(0.035)))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Theme.hairline))
    }

    private var heading: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            if story.seriesId == nil {
                Image(systemName: story.latest.symbol).foregroundStyle(story.latest.category.tint)
            }
            Text(story.seriesId == nil && story.events.count == 1
                 ? [story.latest.subject, story.latest.text].compactMap { $0 }.joined(separator: " \u{00B7} ")
                 : story.title)
                .font(.system(size: 13, weight: .semibold))
            if let sub = story.subtitle, !sub.isEmpty {
                Text(sub).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(1)
            }
        }
    }

    @ViewBuilder private var chip: some View {
        switch story.state {
        case .upgraded: AutoChip(text: "Upgraded", tint: Tint.check, symbol: "arrow.up")
        case .library: AutoChip(text: "In the library", tint: Tint.ok, symbol: "checkmark")
        case .working: AutoChip(text: "In progress", tint: Tint.busy, symbol: "arrow.down")
        case .refused: AutoChip(text: "Refused", tint: Tint.bad, symbol: "hand.raised")
        case .problem: AutoChip(text: "Needs a look", tint: Tint.warn, symbol: "exclamationmark.triangle")
        case .note: EmptyView()
        }
    }
}

// MARK: - A show

private struct AutoShowPage: View {
    @ObservedObject var model: AutomaticModel
    let showID: Int
    /// The page it lies over; nil in the panel beside Files.
    var back: String?
    /// Laid out for the panel beside Files rather than a whole pane.
    var compact = false
    @State private var confirmUnfollow = false
    @State private var opened: Set<Int>?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                Button { model.closeShow() } label: {
                    HStack(spacing: 4) {
                        Image(systemName: back == nil ? "xmark" : "chevron.left")
                            .font(.system(size: 10, weight: .semibold))
                        Text(back ?? "Close")
                    }
                    .font(.system(size: 12)).foregroundStyle(.secondary)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.cancelAction)

                if let d = model.showDetail, d.show.id == showID {
                    header(d)
                    quality(d)
                    if !d.seedbox.isEmpty { seedbox(d) }
                    seasons(d)
                    if !d.activity.isEmpty { history(d) }
                } else if let err = model.showError {
                    AutoBanner(symbol: "exclamationmark.triangle", text: err, tint: Tint.bad,
                               action: ("Try Again", { Task { await model.loadShow(showID) } }))
                } else {
                    ProgressView().controlSize(.small).frame(maxWidth: .infinity).padding(60)
                }
            }
            .padding(compact ? 16 : 24)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .confirmationDialog("Stop following \(model.showDetail?.show.title ?? "")?", isPresented: $confirmUnfollow) {
            Button("Stop Following", role: .destructive) {
                if let s = model.showDetail?.show {
                    Task { await model.unfollow(s); model.closeShow() }
                }
            }
        } message: {
            Text("New episodes stop downloading. Nothing already downloaded is deleted.")
        }
    }

    // MARK: Header

    private func header(_ d: AutoShowDetail) -> some View {
        let eps = d.seasons.filter { $0.season > 0 }.flatMap(\.episodes)
        let aired = eps.filter(\.aired).count
        let held = eps.filter(\.hasFile).count
        return HStack(alignment: .top, spacing: compact ? 14 : 20) {
            AutoPoster(url: d.show.poster, width: compact ? 84 : 128)
            VStack(alignment: .leading, spacing: 7) {
                Text(d.show.title).font(.system(size: compact ? 19 : 24, weight: .bold))
                Text([d.show.year.flatMap { $0 > 0 ? String($0) : nil }, d.show.network, d.show.status?.capitalized]
                        .compactMap { $0 }.joined(separator: " \u{00B7} "))
                    .font(.system(size: 12)).foregroundStyle(.secondary)
                if let next = d.show.nextDate {
                    Text("Next episode \(AutoFormat.relativeDay(next)), \(AutoFormat.airTime(next))")
                        .font(.system(size: 12, weight: .medium))
                }
                if let o = d.show.overview, !o.isEmpty {
                    Text(o).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(4)
                        .frame(maxWidth: 560, alignment: .leading)
                }
                let chip = AutoChip(text: compact ? "\(held) of \(aired) aired in the library"
                                                  : "\(held) of \(aired) aired episodes in the library",
                                    tint: held >= aired && aired > 0 ? Tint.ok : .secondary, symbol: "film.stack")
                let stop = Button("Stop Following", role: .destructive) { confirmUnfollow = true }.controlSize(.small)
                if compact {
                    VStack(alignment: .leading, spacing: 8) {
                        chip
                        if d.show.monitored == true { stop }
                    }
                    .padding(.top, 4)
                } else {
                    HStack(spacing: 8) {
                        chip
                        if d.show.monitored == true { stop }
                    }
                    .padding(.top, 4)
                }
            }
            Spacer(minLength: 0)
        }
    }

    // MARK: Quality

    private static let levelNames = ["first": "First good copy", "4k": "4K only", "dv": "Dolby Vision only"]
    private static let levelHelp = [
        "first": "Takes the first good copy as soon as one exists, then a better one for a week, Dolby Vision first.",
        "4k": "Waits for a 4K release: nothing below 4K downloads, however long that takes.",
        "dv": "Waits for a Dolby Vision release: nothing without it downloads, however long that takes.",
    ]

    private func quality(_ d: AutoShowDetail) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("New episodes").font(.system(size: 13, weight: .semibold))
            HStack(spacing: 10) {
                Picker("New episodes", selection: Binding(
                    get: { d.show.quality ?? "" },
                    set: { level in
                        guard !level.isEmpty else { return }
                        Task { await model.setQuality(d.show, level: level) }
                    })) {
                    // A pop-up needs something to show for a show on Sonarr's own profile.
                    if compact && d.show.quality == nil {
                        Text("Sonarr\u{2019}s \u{201C}\(d.profile ?? "own")\u{201D}").tag("")
                    }
                    ForEach(d.levels) { l in Text(Self.levelNames[l.id] ?? l.title).tag(l.id) }
                }
                .modifier(LevelPickerStyle(compact: compact))
                .disabled(model.busy.contains("quality-\(showID)"))
                if model.busy.contains("quality-\(showID)") { ProgressView().controlSize(.small) }
            }
            Text(d.show.quality.flatMap { Self.levelHelp[$0] }
                 ?? "Uses Sonarr's \u{201C}\(d.profile ?? "own")\u{201D} profile, so Magnet's scoring does not apply. Choose one to switch it to Magnet's.")
                .font(.system(size: 11)).foregroundStyle(d.show.quality == nil ? Tint.warn : .secondary)
        }
    }

    // MARK: Seedbox

    private func seedbox(_ d: AutoShowDetail) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("On the seedbox").font(.system(size: 13, weight: .semibold))
            VStack(spacing: 0) {
                ForEach(d.seedbox) { t in
                    AutoTorrentRow(model: model, t: t, failure: nil)
                    Divider().overlay(Theme.hairline)
                }
            }
        }
    }

    // MARK: Seasons

    private func seasons(_ d: AutoShowDetail) -> some View {
        let open = opened ?? Set(d.seasons.prefix(1).map(\.season))
        return VStack(alignment: .leading, spacing: 10) {
            ForEach(d.seasons) { season in
                let held = season.episodes.filter(\.hasFile).count
                DisclosureGroup(isExpanded: Binding(
                    get: { open.contains(season.season) },
                    set: { on in
                        var next = open
                        if on { next.insert(season.season) } else { next.remove(season.season) }
                        opened = next
                    })) {
                    VStack(spacing: 0) {
                        if let id = d.show.id, (season.match?.groups.count ?? 0) > 1 || !season.beingMatched.isEmpty {
                            AutoSeasonFormatsBar(model: model, season: season, seriesId: id, show: d.show.title,
                                                 paused: d.paused)
                                .padding(.bottom, 6)
                        }
                        ForEach(season.episodes) { ep in
                            AutoShowEpisodeRow(model: model, ep: ep, show: d.show.title,
                                               seedbox: d.seedbox.first {
                                                   $0.season == ep.season && $0.episode == ep.episode && $0.verdict != "rejected"
                                               },
                                               paused: d.paused, compact: compact)
                            Divider().overlay(Theme.hairline)
                        }
                    }
                    .padding(.top, 4)
                } label: {
                    HStack(spacing: 8) {
                        Text(season.title).font(.system(size: 13, weight: .semibold))
                        Text("\(held) of \(season.episodes.count) in the library")
                            .font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    // MARK: History

    private func history(_ d: AutoShowDetail) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("Recent activity").font(.system(size: 13, weight: .semibold))
                Spacer()
                Button("All Activity") { model.closeShow(); model.filesPane = .activity }
                    .buttonStyle(.link).font(.system(size: 11))
            }
            VStack(alignment: .leading, spacing: 0) {
                ForEach(d.activity.prefix(15)) { e in AutoActivityLine(e: e, label: e.code) }
            }
        }
    }
}

private struct AutoShowEpisodeRow: View {
    @ObservedObject var model: AutomaticModel
    let ep: AutoShowEpisode
    let show: String
    let seedbox: AutoTorrent?
    let paused: Bool
    var compact = false
    @State private var hovering = false

    /// Aired and missing while still followed: always worth a button.
    private var waiting: Bool { ep.aired && !ep.hasFile && seedbox == nil && ep.monitored }

    var body: some View {
        if compact { stacked } else { wide }
    }

    /// The panel beside Files: what it is above, where it stands below.
    private var stacked: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                code
                details
                Spacer(minLength: 8)
                searchButton
            }
            status.padding(.leading, 46)
        }
        .padding(.vertical, 7)
        .contentShape(Rectangle())
        .onHover { hovering = $0 }
    }

    private var code: some View {
        Text(ep.episode.map { String(format: "E%02d", $0) } ?? "")
            .font(.system(size: 11.5, weight: .medium).monospacedDigit()).foregroundStyle(.secondary)
            .frame(width: 36, alignment: .leading)
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(ep.title?.isEmpty == false ? ep.title! : "TBA").font(.system(size: 12.5))
            HStack(spacing: 8) {
                if let d = ep.airDate {
                    Text(d.formatted(date: .abbreviated, time: .omitted)).font(.system(size: 10.5)).foregroundStyle(.tertiary)
                        .fixedSize()
                }
                if let until = ep.lookingUntil {
                    Text("Looking for a better copy until \(AutoFormat.relativeDay(until))")
                        .font(.system(size: 10.5)).foregroundStyle(.secondary)
                }
                if let fmt = ep.format {
                    Text([fmt, ep.file?.size.map { AutoFormat.bytes($0) }].compactMap { $0 }
                        .joined(separator: " \u{00B7} "))
                        .font(.system(size: 10.5))
                        .foregroundStyle(ep.formatState == "off" ? AnyShapeStyle(Tint.warn) : AnyShapeStyle(.tertiary))
                }
            }
        }
    }

    @ViewBuilder private var searchButton: some View {
        if ep.aired && !paused && (waiting || hovering || model.busy.contains("search-\(ep.id)")) {
            AutoSearchButton(model: model, episodeId: ep.id, hasCopy: ep.hasFile, label: "\(show) \(ep.code)")
        }
    }

    private var wide: some View {
        HStack(spacing: 12) {
            code
            details
            Spacer(minLength: 12)
            status
            searchButton
        }
        .padding(.vertical, 7)
        .contentShape(Rectangle())
        .onHover { hovering = $0 }
    }

    @ViewBuilder private var status: some View {
        if let f = ep.file {
            HStack(spacing: 4) {
                if ep.matching == true {
                    AutoChip(text: "Matching", tint: Tint.busy, symbol: "arrow.triangle.2.circlepath")
                        .help("A copy in the season's format is on its way; it replaces this file when it arrives.")
                } else if ep.formatState == "off" {
                    AutoChip(text: "Not like the rest", tint: Tint.warn)
                }
                ForEach(f.badges.prefix(3), id: \.self) { b in AutoChip(text: b.text, tint: b.isDV ? Tint.check : .secondary) }
                if f.badges.isEmpty, let q = f.quality { AutoChip(text: q) }
                AutoChip(text: "In the library", tint: Tint.ok, symbol: "checkmark")
                    .help([f.path, f.size.map { AutoFormat.bytes($0) }].compactMap { $0 }.joined(separator: " \u{00B7} "))
            }
        } else if let t = seedbox {
            if t.isComplete { AutoChip(text: "On the seedbox", tint: Tint.busy, symbol: "tray.full") }
            else { AutoChip(text: "Downloading \(Int((t.progress ?? 0) * 100))%", tint: Tint.busy, symbol: "arrow.down") }
        } else if waiting {
            AutoChip(text: "Aired, waiting for a release", tint: Tint.warn, symbol: "clock")
        } else if !ep.aired {
            AutoChip(text: "Not aired yet")
        } else {
            AutoChip(text: "Not in the library").opacity(0.7)
        }
    }
}

/// The show page's level picker: segmented across a pane, a pop-up in the panel.
private struct LevelPickerStyle: ViewModifier {
    let compact: Bool
    func body(content: Content) -> some View {
        if compact {
            content.pickerStyle(.menu).labelsHidden().fixedSize()
        } else {
            content.pickerStyle(.segmented).labelsHidden().fixedSize()
        }
    }
}

/// A season whose episodes are not all in one format: which are in which, and a button
/// that brings the odd ones to the format of the biggest -- or to another of the
/// season's formats, from its menu.
private struct AutoSeasonFormatsBar: View {
    @ObservedObject var model: AutomaticModel
    let season: AutoSeason
    let seriesId: Int
    let show: String
    let paused: Bool
    @State private var asking: String?

    private var groups: [AutoFormatGroup] { season.match?.groups ?? [] }
    private var target: String? { season.match?.target }
    private var busy: Bool { model.busy.contains("match-\(seriesId)-\(season.season)") }

    /// "E01-E09", "E10", "E01, E03-E05".
    static func codes(_ numbers: [Int]) -> String {
        var runs: [(Int, Int)] = []
        for n in numbers.sorted() {
            if let last = runs.last, last.1 + 1 == n { runs[runs.count - 1].1 = n } else { runs.append((n, n)) }
        }
        return runs.map { a, b in
            a == b ? String(format: "E%02d", a) : String(format: "E%02d\u{2013}E%02d", a, b)
        }.joined(separator: ", ")
    }

    private func line(_ g: AutoFormatGroup) -> String {
        let one = g.numbers.count == 1
        return "\(Self.codes(g.numbers)) \(one ? "is" : "are") \(g.label), "
            + (one ? AutoFormat.bytes(g.size) : "about \(AutoFormat.bytes(g.size)) each")
    }

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            Image(systemName: "rectangle.stack").font(.system(size: 14)).foregroundStyle(Tint.warn)
            VStack(alignment: .leading, spacing: 2) {
                ForEach(groups, id: \.label) { g in
                    Text(line(g)).font(.system(size: 11.5))
                        .foregroundStyle(g.label == target ? AnyShapeStyle(.primary) : AnyShapeStyle(Tint.warn))
                }
                if !season.beingMatched.isEmpty, let t = target {
                    let n = season.beingMatched.count
                    Text("Matching \(Self.codes(season.beingMatched.compactMap(\.episode))) to \(t). "
                         + (n == 1 ? "It replaces the file when it arrives." : "Each replaces its file when it arrives."))
                        .font(.system(size: 11)).foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 8)
            if busy {
                ProgressView().controlSize(.small)
            } else if !paused, let t = target, !season.notIn(t).isEmpty {
                Menu {
                    ForEach(groups.filter { $0.label != t }, id: \.label) { g in
                        Button("Match to \(g.label)") { asking = g.label }
                    }
                } label: {
                    Text("Match Season")
                } primaryAction: {
                    asking = t
                }
                .menuStyle(.button)
                .fixedSize()
                .help("Replace the episodes not in \(t) with \(t) copies")
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 9)
        .background(Tint.warn.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
        .confirmationDialog(question, isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
                            titleVisibility: .visible) {
            if let t = asking {
                let n = season.notIn(t).count
                Button("Replace \(n) Episode\(n == 1 ? "" : "s")") {
                    Task { await model.matchSeason(seriesId: seriesId, season: season.season, target: t,
                                                   label: "\(show) \(season.title)") }
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Magnet takes a \(asking ?? "") release of each, checks its files like any download, and replaces "
                 + "the file in your library once it finishes. Episodes you don't have are left alone.")
        }
    }

    private var question: String {
        guard let t = asking else { return "" }
        let eps = season.notIn(t).compactMap(\.episode)
        return "Replace \(Self.codes(eps)) with \(eps.count == 1 ? "a \(t) copy" : "\(t) copies")?"
    }
}
