import SwiftUI

/// "Replace on the NAS…" from a new torrent's row: pick the NAS file or folder the
/// torrent takes the place of once it finishes. Files' Replace, decided up front.
///
/// Browses the NAS the way Files' NAS pane does (and starts where that pane was last),
/// with the NAS search for the common case of knowing the name but not the folder. The
/// confirm button names what it will delete, as Files' Replace menu item does, and stays
/// disabled until that item's size is on screen.
///
/// The NAS keeps the decision: when the torrent finishes it copies it into the picked
/// item's folder -- the whole torrent for a folder, its biggest file for a file -- and
/// the relay deletes the picked item only once that copy has landed and checked out.
struct NASReplacePicker: View {
    @ObservedObject var model: NewTorrents
    let row: NewTorrentQueue.Row

    @State private var path = ""
    @State private var entries: [Entry] = []
    @State private var truncated = false
    @State private var loading = false
    @State private var query = ""
    /// The search's matches; nil while browsing.
    @State private var found: [Entry]?
    @State private var foundNote: String?
    @State private var chosen: Entry?
    @State private var chosenStat: StatResult?
    @State private var problem: String?
    @State private var sending = false

    private var backend: RelayBackend? { ShuttleStores.current?.store.nasBackend }
    private var root: String { backend?.root ?? "/queue" }
    private var shown: [Entry] { found ?? entries }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider().overlay(Theme.hairline)
            browser
            Divider().overlay(Theme.hairline)
            footer
        }
        .frame(width: 540, height: 560)
        .background(Theme.popup)
        .task { await start() }
    }

    // MARK: - Header

    private var header: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "arrow.triangle.2.circlepath")
                .font(.system(size: 22, weight: .semibold))
                .foregroundStyle(Theme.accent)
            VStack(alignment: .leading, spacing: 3) {
                Text("Replace on the NAS")
                    .font(.system(size: 15, weight: .semibold))
                Text("Pick what \u{201C}\(row.name)\u{201D} takes the place of when it finishes.")
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
                    .lineLimit(2).truncationMode(.middle)
            }
            Spacer(minLength: 0)
            Button { close() } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(.secondary)
                    .frame(width: 22, height: 22)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Close without replacing anything")
        }
        .padding(.horizontal, 18).padding(.vertical, 15)
    }

    // MARK: - Browsing and searching

    private var browser: some View {
        VStack(alignment: .leading, spacing: 8) {
            searchField
            if found == nil {
                HStack(spacing: 6) {
                    Button { Task { await open(parentOf(path)) } } label: {
                        Image(systemName: "chevron.up")
                            .font(.system(size: 10, weight: .semibold))
                            .frame(width: 22, height: 20)
                            .background(RoundedRectangle(cornerRadius: 5, style: .continuous).fill(Theme.pillFill))
                    }
                    .buttonStyle(.plain)
                    .disabled(path == root || loading)
                    .help("Up one folder")
                    Text(shortPath(path))
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.head)
                    Spacer(minLength: 0)
                    if loading { ProgressView().controlSize(.small) }
                }
            } else if let foundNote {
                Text(foundNote).font(.system(size: 11)).foregroundStyle(.secondary)
            }
            list
        }
        .padding(.horizontal, 18).padding(.vertical, 12)
        .background(Theme.chrome)
    }

    private var searchField: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 11))
                .foregroundStyle(.secondary)
            TextField("Search the NAS by name, then Return", text: $query)
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .onSubmit { Task { await search() } }
            if !query.isEmpty || found != nil {
                Button { clearSearch() } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
                .help("Back to browsing")
            }
        }
        .padding(.horizontal, 8)
        .frame(height: 26)
        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Theme.popup))
        .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).stroke(Theme.border))
    }

    private var list: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(shown) { item($0) }
                if shown.isEmpty && !loading {
                    Text(found == nil ? "Nothing in this folder." : "Nothing on the NAS by that name.")
                        .font(.system(size: 11.5))
                        .foregroundStyle(.tertiary)
                        .padding(.vertical, 10)
                }
                if found == nil && truncated {
                    Text("Only the first part of this folder is listed; search to find the rest.")
                        .font(.system(size: 11))
                        .foregroundStyle(.tertiary)
                        .padding(.vertical, 8)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(Theme.popup))
        .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).stroke(Theme.border))
    }

    private func item(_ e: Entry) -> some View {
        let on = chosen?.path == e.path
        return HStack(spacing: 8) {
            Image(systemName: e.symbol)
                .font(.system(size: 12))
                .foregroundStyle(e.isDir ? ShuttleTheme.folderGold : ShuttleTheme.fileGrey)
                .frame(width: 16)
            VStack(alignment: .leading, spacing: 1) {
                Text(e.name)
                    .font(.system(size: 12))
                    .lineLimit(1).truncationMode(.middle)
                if found != nil {
                    Text(shortPath((e.path as NSString).deletingLastPathComponent))
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(.tertiary)
                        .lineLimit(1).truncationMode(.head)
                }
            }
            Spacer(minLength: 6)
            if let size = e.size, !e.isDir {
                Text(humanBytes(size))
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundStyle(.secondary)
            }
            if e.isDir {
                Button { Task { await open(e.path) } } label: {
                    Image(systemName: "chevron.right")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(.secondary)
                        .frame(width: 22, height: 20)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Open \u{201C}\(e.name)\u{201D}")
            }
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .background(on ? Theme.accent.opacity(0.18) : Color.clear)
        .contentShape(Rectangle())
        .onTapGesture(count: 2) { if e.isDir { Task { await open(e.path) } } }
        .onTapGesture { choose(e) }
    }

    // MARK: - Footer

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let chosen {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Replacing")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(.tertiary)
                    HStack(spacing: 6) {
                        Image(systemName: chosen.symbol)
                            .font(.system(size: 11.5))
                            .foregroundStyle(chosen.isDir ? ShuttleTheme.folderGold : ShuttleTheme.fileGrey)
                        Text(chosen.name)
                            .font(.system(size: 12.5, weight: .medium))
                            .lineLimit(1).truncationMode(.middle)
                    }
                    Text(detail(chosen))
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.head)
                }
                Text((chosen.isDir ? "When it finishes, the whole torrent is copied into this folder. "
                                   : "When it finishes, its biggest file is copied into this folder. ")
                     + "\u{201C}\(chosen.name)\u{201D} is deleted only once that copy has landed and been "
                     + "checked; if the copy fails or comes up short, both are kept.")
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text("Click a file or folder to pick it. Double-click a folder to open it.")
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
            }
            if let problem {
                Text(problem).font(.system(size: 11)).foregroundStyle(Theme.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                if sending { ProgressView().controlSize(.small) }
                Spacer()
                Button("Cancel") { close() }.keyboardShortcut(.cancelAction)
                Button(chosen.map { "Replace \u{201C}\($0.name)\u{201D}" } ?? "Replace") { Task { await confirm() } }
                    .buttonStyle(.borderedProminent)
                    .tint(Theme.red)
                    .lineLimit(1)
                    .frame(maxWidth: 300, alignment: .trailing)
                    .disabled(chosen == nil || chosenStat == nil || sending)
            }
        }
        .padding(.horizontal, 18).padding(.vertical, 14)
    }

    private func detail(_ e: Entry) -> String {
        let parent = shortPath((e.path as NSString).deletingLastPathComponent)
        guard let s = chosenStat else { return parent }
        let what = s.files == 1 ? "1 file" : "\(s.files) files"
        return "\(what) \u{00B7} \(humanBytes(s.bytes))  \u{2014}  \(parent)"
    }

    // MARK: - Doing it

    private func start() async {
        guard let backend else {
            problem = "Files isn't set up, so Magnet can't see the NAS."
            return
        }
        // Where its lookalike is, when it has one; else where Files' NAS pane last was.
        let last = model.asking[row.hash]?.pick.folder
            ?? UserDefaults.standard.string(forKey: backend.pathKey) ?? root
        if !(await open(last.hasPrefix(root) ? last : root)) && last != root {
            await open(root)
        }
    }

    @discardableResult
    private func open(_ dir: String) async -> Bool {
        guard let backend else { return false }
        loading = true
        defer { loading = false }
        switch await backend.browse(dir, limit: 5000) {
        case .listing(let l):
            path = l.path
            entries = l.entries.sorted {
                $0.isDir != $1.isDir ? $0.isDir : $0.name.localizedStandardCompare($1.name) == .orderedAscending
            }
            truncated = l.truncated
            found = nil
            foundNote = nil
            problem = nil
            return true
        case .refused(let why): problem = why
        case .unauthorized: problem = "The Files relay refused Magnet's token."
        case .unreachable(let why): problem = "Can't reach the NAS: \(why)"
        }
        return false
    }

    private func search() async {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let backend, !q.isEmpty else { clearSearch(); return }
        loading = true
        defer { loading = false }
        switch await backend.search(q, limit: 300) {
        case .results(let r):
            found = r.entries
            problem = nil
            if r.timedOut {
                foundNote = "The search stopped early; these are what it found in time."
            } else if r.truncated {
                foundNote = "\(r.entries.count) of \(r.total) matches; add more of the name to narrow it."
            } else {
                foundNote = r.total == 1 ? "1 match" : "\(r.total) matches"
            }
        case .busy: problem = "The NAS is busy with another search; try again in a moment."
        case .refused(let why): problem = why
        case .unauthorized: problem = "The Files relay refused Magnet's token."
        case .unreachable(let why): problem = "Can't reach the NAS: \(why)"
        }
    }

    private func clearSearch() {
        query = ""
        found = nil
        foundNote = nil
    }

    private func choose(_ e: Entry) {
        guard let backend else { return }
        chosen = e
        chosenStat = nil
        problem = nil
        Task {
            switch await backend.stat(e.path) {
            case .stat(let s): if chosen?.path == e.path { chosenStat = s }
            case .refused(let why): if chosen?.path == e.path { problem = why }
            case .unreachable(let why): if chosen?.path == e.path { problem = "Can't reach the NAS: \(why)" }
            }
        }
    }

    private func confirm() async {
        guard let chosen, chosenStat != nil, !sending else { return }
        sending = true
        defer { sending = false }
        if let why = await model.replace(row.hash, with: NASReplacement(path: chosen.path, isDir: chosen.isDir)) {
            problem = why
            return
        }
        close()
    }

    private func close() { model.picking = nil }

    private func parentOf(_ p: String) -> String {
        let up = (p as NSString).deletingLastPathComponent
        return up.count < root.count ? root : up
    }

    /// "/queue/Media/Movies" reads as "Media/Movies": the volume kept, since which one
    /// matters here.
    private func shortPath(_ p: String) -> String {
        guard p.hasPrefix(root + "/") else { return p == root ? "The NAS" : p }
        return String(p.dropFirst(root.count + 1))
    }
}
