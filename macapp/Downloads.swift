import AppKit
import Foundation
import WebKit

/// Captures direct downloads from any site the app knows about and files them into
/// an archive on the NAS.
///
/// This is deliberately not wired to one site. A page counts as a download source if
/// it is in the bookmark bar -- which is read live from Firefox -- so a new site is
/// covered the moment it is bookmarked, with no code change. Where a file lands is
/// decided by what the file IS, falling back to what the site is for.
///
/// Downloads land on the Mac first and move to the NAS once whole: a download writes
/// incrementally, and doing that over SMB is slow and leaves half-written files when
/// the link drops.
///
/// The share is mounted when a download STARTS -- not when a page opens -- so the NAS
/// is only ever touched because something is genuinely on its way in. A failed mount
/// notifies once and then stops being retried for the session; clicking a chip in the
/// bar re-arms it.
///
/// **Point the archive root at a folder nothing else manages.** Everything lands
/// under one configurable root rather than beside an existing media library: if the
/// root is a directory a media pipeline watches -- an *arr import folder, a music
/// library -- captured files get picked up, renamed and moved out from under you.
/// The default root is a folder of its own for exactly that reason.
@MainActor
final class DownloadManager: NSObject, ObservableObject {
    static let shared = DownloadManager()

    /// SMB coordinates of the share holding the archive. Empty until configured, in
    /// which case downloads simply stay on this Mac.
    nonisolated static var share: String { Config.nasShare }
    nonisolated static var nasHost: String { Config.nasHost }
    nonisolated static var nasUser: String { Config.nasUser }

    /// Root folder on the share that this app owns.
    nonisolated static var archiveRoot: String { Config.archiveRoot }

    /// Local staging. Mirrors the archive layout, so filing a file is a move to the
    /// same relative path and needs no second mapping.
    nonisolated static var localRoot: URL { Config.localRoot }

    /// text, isError
    var onMessage: ((String, Bool) -> Void)?

    /// Supplied by the UI, so this stays decoupled from the bookmark store. Every
    /// site in the bar is a download source -- this is what makes future sites work
    /// without touching code.
    var knownSources: () -> Set<String> = { [] }

    private var names: [WKDownload: String] = [:]
    private var pages: [WKDownload: URL] = [:]
    /// .torrent downloads, parked in a temporary file until they are sent to the
    /// seedbox: they never become a file in the library.
    private var torrents: [WKDownload: URL] = [:]
    private let seedbox = MagnetSender()
    private var mounting = false

    /// Set when a mount attempt fails. The app then stops trying for the rest of the
    /// session rather than retrying on every navigation and every finished download.
    /// Clicking a chip in the bar is the ONE thing that clears it -- an in-page
    /// navigation does not count, because the point is that a deliberate act asks
    /// for another try.
    ///
    /// In memory on purpose: "this session" ends when the app quits.
    private var mountBlocked = false

    private override init() {
        super.init()
        watchForDisconnect()
    }

    // MARK: - What a file is

    enum FileKind {
        case comic, ebook, video, audio, software, unknown
    }

    nonisolated static func kind(of filename: String) -> FileKind {
        switch (filename as NSString).pathExtension.lowercased() {
        case "cbz", "cbr", "cb7", "cbt":
            return .comic
        case "epub", "mobi", "azw", "azw3", "fb2", "djvu", "djv", "lit", "prc", "pdf":
            return .ebook
        case "mkv", "mp4", "avi", "m4v", "mov", "webm", "ts", "m2ts", "wmv", "mpg", "mpeg":
            return .video
        case "flac", "mp3", "m4a", "m4b", "aac", "ogg", "opus", "wav", "wv", "ape":
            return .audio
        case "iso", "exe", "msi", "dmg", "pkg", "zip", "rar", "7z", "tar", "gz", "bin", "apk":
            return .software
        default:
            return .unknown
        }
    }

    /// Which folder a download belongs in, as a path relative to both the staging
    /// root and the archive root.
    ///
    /// What the SITE is decides it. A site in the bar is already classified for the
    /// bookmark bar's own grouping, so the same answer routes its downloads and
    /// there is nothing extra to maintain. Only when the site covers several types
    /// (or nobody has classified it) does the file's own extension break the tie.
    nonisolated static func folder(for filename: String, siteCategory: BookmarkCategory?) -> String {
        switch siteCategory {
        case .books, .moviesAndTV, .games:
            return Config.categoryFolder(siteCategory!.rawValue)
        default:
            // The site covers several types, so let the file break the tie.
            let implied: BookmarkCategory
            switch kind(of: filename) {
            case .comic, .ebook: implied = .books
            case .video:         implied = .moviesAndTV
            case .software:      implied = .games
            // Audio is left unsorted rather than filed as a library: a music
            // collection is almost always managed by something else.
            case .audio:         implied = .other
            case .unknown:       implied = .other
            }
            return Config.categoryFolder(implied.rawValue)
        }
    }

    // MARK: - Capture decision

    /// Whether a response should be pulled out of the web view and written to disk.
    ///
    /// Keyed on the PAGE, not the file's host: sites routinely hand the actual bytes
    /// to partner or CDN hosts on unrelated domains, so matching the response host
    /// would miss most real downloads.
    /// What to do with a response: take it, refuse it outright, or let the page have
    /// it. Refusing is its own answer because allowing an unrenderable response is not
    /// neutral -- WebKit paints the raw bytes and the window fills with junk.
    enum Disposition: Equatable {
        case capture
        case refuse(String)
        case allow
    }

    func disposition(_ response: WKNavigationResponse,
                     pageURL: URL?, userInitiated: Bool) -> Disposition {
        let header = (response.response as? HTTPURLResponse)?
            .value(forHTTPHeaderField: "Content-Disposition")?.lowercased() ?? ""
        let fileURL = response.response.url
        return Self.disposition(
            canShowMIMEType: response.canShowMIMEType,
            isAttachment: header.contains("attachment"),
            filename: fileURL?.lastPathComponent ?? "",
            fromKnownSource: pageURL.map(isKnownSource) ?? false,
            fileFromTrustedHost: isTrustedFileHost(fileURL, pageURL: pageURL),
            fileHost: fileURL?.host ?? "somewhere else",
            userInitiated: userInitiated,
            isForMainFrame: response.isForMainFrame,
            framePreApproved: isPreApproved(fileURL))
    }

    /// An advert frame offering a file is not a download anyone asked for.
    ///
    /// Measured in a live WKWebView: an iframe navigating to an attachment reaches the
    /// response step with `isForMainFrame` false and becomes a WKDownload like any
    /// other -- and the page URL handed alongside it is the MAIN page, so a frame's
    /// drop was being judged against an origin that had nothing to do with it.


    /// The other door.
    ///
    /// A download that begins as a navigation ACTION never reaches the response
    /// policy step -- WebKit turns it straight into a download -- so a gate placed
    /// only there is not a gate. `<a download>` and a script-synthesised click both
    /// come through here, which is exactly what a first-click hijack uses: you click
    /// anything at all, a handler you did not know was listening starts a download,
    /// and no policy step ever sees it.
    ///
    /// Returns the reason to refuse, or nil to let it proceed.
    /// True when this host has been approved once and asked not to be asked again.
    /// By exact host, never by registrable domain.
    ///
    /// A domain-wide grant is far larger than it looks: approving `tracker.tld` once
    /// also approves every subdomain of it forever, and the payload that started all
    /// of this was served from the tracker's own domain. One tick would have made it
    /// silent for good.
    func isPreApproved(_ fileURL: URL?) -> Bool {
        guard let host = fileURL?.host?.lowercased() else { return false }
        return Config.allowedDownloadHosts.contains(host)
    }

    func refusalReason(forDownloadOf fileURL: URL?, page: URL?, userInitiated: Bool) -> String? {
        let outcome = Self.disposition(
            canShowMIMEType: false,          // it is already a download
            isAttachment: true,
            filename: fileURL?.lastPathComponent ?? "",
            fromKnownSource: page.map(isKnownSource) ?? false,
            fileFromTrustedHost: isTrustedFileHost(fileURL, pageURL: page),
            fileHost: fileURL?.host ?? "somewhere else",
            userInitiated: userInitiated)
        if case .refuse(let why) = outcome { return why }
        return nil
    }

    /// Whether this host has any business handing over a file: a site in the bar, the
    /// site being read, or one added by hand after being refused once.
    func isTrustedFileHost(_ fileURL: URL?, pageURL: URL?) -> Bool {
        guard let fileURL, let host = fileURL.host?.lowercased() else { return false }
        if isKnownSource(fileURL) { return true }
        // The EXACT host of the page, not its registrable domain. Same-domain was too
        // generous in the one case that matters: a dropper on a subdomain of the site
        // being read counted as the site itself, which is how five copies of an
        // installer were filed under Games without anything looking wrong.
        if let pageHost = pageURL?.host?.lowercased(), pageHost == host { return true }
        return Config.allowedDownloadHosts.contains(host)
    }

    /// Asks, in a dialog, before anything is written.
    ///
    /// Every origin rule failed against the real thing: the payload was served from
    /// the SAME domain as the site being read, which makes it a trusted host under any
    /// definition drawn from where it came from. Five copies landed under Games --
    /// identical size, all different hashes, which is a dropper stamping a tracking id
    /// per download -- and the last arrived with every one of those rules in force.
    ///
    /// So the decision moves to the only place that cannot be spoofed by a page: a
    /// person looking at the filename. Nothing is written without an answer here.
    @MainActor
    static func approve(filename: String, host: String, bytes: Int64?) -> Bool {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "Download \(filename.isEmpty ? "this file" : filename)?"
        var detail = "From \(host)."
        if let bytes, bytes > 0 {
            detail += " " + ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file) + "."
        }
        detail += "\n\nIf you did not just ask for this file, say no. Sites here start "
            + "downloads from a click on anything at all."
        alert.informativeText = detail
        // Cancel first, so it is the default and Return does not accept a download
        // that appeared while you were reading.
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Download")
        alert.showsSuppressionButton = true
        alert.suppressionButton?.title = "Always allow downloads from \(host)"

        let response = alert.runModal()
        let approved = response == .alertSecondButtonReturn
        if approved, alert.suppressionButton?.state == .on, !host.isEmpty {
            var hosts = AppSettings.shared.allowedDownloadHosts
            let exact = host.lowercased()
            if !hosts.contains(exact) {
                hosts.append(exact)
                AppSettings.shared.allowedDownloadHosts = hosts
            }
        }
        return approved
    }

    /// Extensions that run code on the machine they land on.
    ///
    /// Not blocked as a class: a repack site's whole purpose is to hand you an
    /// installer, and those are filed under Games on purpose. It is the COMBINATION
    /// of "runs code" and "came from a host with nothing to do with the site you are
    /// reading" that has no legitimate reading.
    nonisolated static func isExecutable(_ filename: String) -> Bool {
        switch (filename as NSString).pathExtension.lowercased() {
        case "exe", "msi", "dmg", "pkg", "apk", "app", "scr", "bat", "cmd", "com",
             "jar", "vbs", "js", "jse", "wsf", "hta", "ps1", "sh", "dll", "deb", "rpm":
            return true
        default:
            return false
        }
    }

    /// The decision, separated from WebKit so the truth table can be tested.
    ///
    /// Ordering matters, and has been wrong before. Whether the PAGE is a site we know
    /// governs WHERE a file is filed; it must never govern whether we take it at all,
    /// or an unrenderable response gets rendered as text. What governs whether we take
    /// it is where the FILE came from, which is a different question and was not being
    /// asked at all: a decoy download button among the real ones served an installer
    /// from an advert's own host, and it was captured and filed like anything else.
    nonisolated static func disposition(canShowMIMEType: Bool,
                                        isAttachment: Bool,
                                        filename: String,
                                        fromKnownSource: Bool,
                                        fileFromTrustedHost: Bool,
                                        fileHost: String,
                                        userInitiated: Bool,
                                        isForMainFrame: Bool = true,
                                        framePreApproved: Bool = false) -> Disposition {
        let offered = !canShowMIMEType || isAttachment

        // A frame may load a PAGE; it may not hand over a FILE.
        //
        // The order here is the whole thing. Asked before `offered`, this refused every
        // subframe response there is -- so no iframe on any site could load at all,
        // including the one Cloudflare puts its challenge in. Every protected site sat
        // on "Performing security verification" for ever, and the toast said a download
        // had been blocked, which was true of nothing.
        if offered, !isForMainFrame, !framePreApproved {
            return .refuse("Blocked a download started by a frame on this page.")
        }

        if !fileFromTrustedHost, offered {
            // A click is no longer evidence of anything. The hijack listens for the
            // first click ANYWHERE on the page and starts the download from it, so
            // "the user clicked" is true of the fake ones too -- which is why scoping
            // this to executables was not enough.
            //
            // So: a host with no relationship to the site being read does not get to
            // put a file on this Mac. Naming it is the whole escape hatch -- a real
            // file host is added once in Settings and never asks again, and an
            // advert's host is simply never added.
            let name = filename.isEmpty ? "a file" : filename
            if isExecutable(filename) {
                return .refuse("Blocked an app download (\(name)) from \(fileHost). "
                               + "It did not come from this site.")
            }
            if !userInitiated {
                return .refuse("Blocked \(name) from \(fileHost) — it started on its own.")
            }
            return .refuse("Blocked \(name) from \(fileHost). If you meant it, add "
                           + "that host in Settings \u{2192} Downloads.")
        }

        // Unrenderable, from a host with a reason to be handing it over. Taking it
        // always beats showing the bytes.
        if !canShowMIMEType { return .capture }
        if isAttachment { return .capture }
        // Below here is a guess about something WebKit COULD display, so it is scoped
        // to sites we actually know -- and to the main frame. A guess is a poor reason
        // to take a file at all; it is no reason whatsoever when the thing making the
        // request is a frame the page put there.
        guard fromKnownSource, isForMainFrame else { return .allow }
        return kind(of: filename) != .unknown ? .capture : .allow
    }

    /// A link opened from a known source that could plausibly be a file.
    /// Intentionally loose -- the real gate is `shouldCapture`, which sees the
    /// response headers; this only decides whether a new-tab link is worth following.
    func mayBeDownload(_ url: URL, pageURL: URL?) -> Bool {
        guard let pageURL, isKnownSource(pageURL) else { return false }
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return false }
        // It has to look like a FILE.
        //
        // This used to answer yes to any http address opened from a page in the bar,
        // and that answer is what let `window.open` through: the popup was dropped as
        // designed, and then the URL was loaded into the main view instead, arriving
        // as an ordinary navigation nobody had judged. It was the one redirect
        // technique of twelve that still worked. A redirect advert points at a page;
        // a download link points at a file, and only the second is followed.
        let name = url.lastPathComponent
        return Self.kind(of: name) != .unknown || url.pathExtension.lowercased() == "torrent"
    }

    /// Any site in the bar, or any mirror of one.
    func isKnownSource(_ url: URL) -> Bool {
        guard let host = url.host else { return false }
        let domains = knownSources()
        guard !domains.isEmpty else { return false }
        if domains.contains(registrableDomain(host)) { return true }
        if let set = MirrorDirectory.shared.set(owning: url) {
            return set.candidates.contains { candidate in
                candidate.host.map { domains.contains(registrableDomain($0)) } ?? false
            }
        }
        return false
    }

    // MARK: - Mounting

    /// A deliberate click on a bar chip. This only lifts a mount block -- it does
    /// not mount anything. The volume is wanted when a file is actually coming down,
    /// not because a page was opened, so the attempt itself waits for a download.
    func userOpenedFromBar(_ url: URL) {
        guard isKnownSource(url) else { return }
        mountBlocked = false
    }

    /// Only fires while a download is actually in flight: a volume dropping out when
    /// nothing is being written is not this app's business.
    private func watchForDisconnect() {
        NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didUnmountNotification,
            object: nil,
            queue: .main
        ) { [weak self] note in
            let url = note.userInfo?[NSWorkspace.volumeURLUserInfoKey] as? URL
            let path = (note.userInfo?["NSDevicePath"] as? String).map { URL(fileURLWithPath: $0) }
            guard (url ?? path)?.lastPathComponent == Self.share else { return }
            Task { @MainActor in
                guard let self, !self.names.isEmpty else { return }
                self.mountAndSweep()
            }
        }
    }

    nonisolated static func existingMount() -> URL? {
        guard !share.isEmpty else { return nil }
        let path = URL(fileURLWithPath: "/Volumes/\(share)")
        return FileManager.default.fileExists(atPath: path.path) ? path : nil
    }

    /// osascript rather than mount_smbfs: /Volumes is root-owned so creating the
    /// mountpoint directly needs sudo, whereas NetAuth makes it and takes the
    /// password from the login Keychain, which keeps this non-interactive. Run as a
    /// subprocess rather than NSAppleScript because this is called off the main
    /// thread and NSAppleScript is not thread-safe.
    nonisolated static func ensureMounted() -> URL? {
        if let up = existingMount() { return up }
        // Nothing to mount until the share is described.
        guard Config.nasConfigured else { return nil }

        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        task.arguments = ["-e", "mount volume \"smb://\(nasUser)@\(nasHost)/\(share)\""]
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            task.waitUntilExit()
        } catch {
            return nil
        }
        return existingMount()
    }

    /// Gets the volume if it is already up, otherwise attempts one mount -- unless a
    /// previous attempt failed this session, in which case it does nothing at all.
    ///
    /// `silent` lets a caller own the wording so one action never produces two
    /// toasts; the block flag is still set either way, because that is state rather
    /// than messaging.
    private func mountAndSweep(silent: Bool = false, completion: ((URL?) -> Void)? = nil) {
        if let up = Self.existingMount() {
            sweep(volume: up, silent: silent, completion: completion)
            return
        }
        guard !mountBlocked, !mounting else { completion?(nil); return }

        mounting = true
        DispatchQueue.global(qos: .utility).async {
            let volume = Self.ensureMounted()
            let moved = volume == nil ? 0 : Self.sweepPending()
            DispatchQueue.main.async {
                self.mounting = false
                if volume == nil {
                    self.mountBlocked = true
                    if !silent {
                        self.announce("Couldn't reach \(Self.share) \u{2014} files stay on this Mac. "
                                      + "Open a site from the bar to try again.", isError: true)

                    }
                } else if moved > 0, !silent {
                    self.announceMoved(moved)
                }
                completion?(volume)
            }
        }
    }

    private func sweep(volume: URL, silent: Bool, completion: ((URL?) -> Void)?) {
        DispatchQueue.global(qos: .utility).async {
            let moved = Self.sweepPending()
            DispatchQueue.main.async {
                if moved > 0, !silent { self.announceMoved(moved) }
                completion?(volume)
            }
        }
    }

    private func announceMoved(_ count: Int) {
        announce("Filed \(count) file\(count == 1 ? "" : "s") to \(Self.share)", isError: false)
    }

    // MARK: - Filing

    /// Everything staged locally, with the relative path it should keep on the NAS.
    nonisolated static func pendingFiles() -> [(file: URL, relative: String)] {
        let root = localRoot
        guard let walker = FileManager.default.enumerator(at: root,
                                                          includingPropertiesForKeys: [.isRegularFileKey],
                                                          options: [.skipsHiddenFiles]) else { return [] }
        var out: [(URL, String)] = []
        for case let url as URL in walker {
            let isFile = (try? url.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile ?? false
            guard isFile else { continue }
            let relative = url.path.replacingOccurrences(of: root.path + "/", with: "")
            guard relative != url.path else { continue }
            out.append((url, relative))
        }
        return out
    }

    /// Moves everything staged on the Mac to the NAS. Returns how many made it.
    @discardableResult
    nonisolated static func sweepPending() -> Int {
        guard let volume = existingMount() else { return 0 }
        let root = volume.appendingPathComponent(archiveRoot)
        return pendingFiles().reduce(into: 0) { count, entry in
            if move(entry.file, toRelative: entry.relative, on: root) { count += 1 }
        }
    }

    nonisolated static func move(_ file: URL, toRelative relative: String, on root: URL) -> Bool {
        let target = root.appendingPathComponent(relative)
        let dir = target.deletingLastPathComponent()
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try FileManager.default.moveItem(at: file, to: unique(target))
            return true
        } catch {
            return false
        }
    }

    nonisolated static func localDestination(for filename: String, siteCategory: BookmarkCategory?) -> URL? {
        let name = sanitised(filename)
        let dir = localRoot.appendingPathComponent(folder(for: name, siteCategory: siteCategory))
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        } catch {
            return nil
        }
        return unique(dir.appendingPathComponent(name))
    }

    /// Filenames from these sites are long and carry punctuation that is fine on
    /// ext4 but not over SMB, and a path separator would escape the folder entirely.
    nonisolated static func sanitised(_ filename: String) -> String {
        var name = filename
            .components(separatedBy: CharacterSet(charactersIn: "/\\:\u{0}"))
            .joined(separator: "-")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty { name = "download" }
        let ext = (name as NSString).pathExtension
        var stem = (name as NSString).deletingPathExtension
        if stem.isEmpty { stem = "download" }
        if stem.count > 180 { stem = String(stem.prefix(180)) }
        return ext.isEmpty ? stem : "\(stem).\(ext)"
    }

    /// WKDownload refuses a destination that already exists.
    nonisolated static func unique(_ url: URL) -> URL {
        guard FileManager.default.fileExists(atPath: url.path) else { return url }
        let dir = url.deletingLastPathComponent()
        let ext = url.pathExtension
        let stem = url.deletingPathExtension().lastPathComponent
        for n in 2...999 {
            let name = ext.isEmpty ? "\(stem) (\(n))" : "\(stem) (\(n)).\(ext)"
            let candidate = dir.appendingPathComponent(name)
            if !FileManager.default.fileExists(atPath: candidate.path) { return candidate }
        }
        return dir.appendingPathComponent("\(stem)-\(UUID().uuidString).\(ext)")
    }

    /// Records which page a download came from, so its destination can fall back to
    /// what that site is for when the filename says nothing.
    func attach(_ download: WKDownload, page: URL?) {
        download.delegate = self
        if let page { pages[download] = page }
    }

    /// A .torrent goes to the seedbox's qBittorrent, not into the library. Something
    /// that only claims to be a torrent is thrown away: it was let through without the
    /// usual download question because a real one never touches this disk.
    nonisolated static func isTorrent(filename: String, mime: String?) -> Bool {
        filename.lowercased().hasSuffix(".torrent") || mime?.lowercased() == "application/x-bittorrent"
    }

    private func sendToSeedbox(_ temp: URL, name: String) {
        let data = (try? Data(contentsOf: temp)) ?? Data()
        try? FileManager.default.removeItem(at: temp)
        guard MagnetSender.isTorrentData(data) else {
            announce("\(name) is not a real torrent file \u{2014} not sent or saved", isError: true)
            return
        }
        guard let base = AppSettings.shared.qbBase else {
            announce("No torrent client configured \u{2014} open Settings", isError: true)
            return
        }
        announce("Sending \(name) to the seedbox\u{2026}", isError: false)
        QBCredentialStore.withCredentials { [weak self] creds in
            guard let self else { return }
            guard let creds else {
                self.announce("No qBittorrent sign-in saved \u{2014} open Settings", isError: true)
                return
            }
            Task {
                let result = await self.seedbox.sendTorrent(data, filename: name, base: base, credentials: creds)
                await MainActor.run {
                    switch result {
                    case .added(let n): self.announce("Added to the seedbox: \(n)", isError: false)
                    case .failed(let why): self.announce("Couldn't add \(name) to the seedbox: \(why)", isError: true)
                    }
                }
            }
        }
    }

    fileprivate func announce(_ text: String, isError: Bool) {
        onMessage?(text, isError)
    }
}

extension DownloadManager: WKDownloadDelegate {
    /// A download that redirects somewhere untrusted is a different download.
    ///
    /// The host is checked when the download starts, and a 302 afterwards moves the
    /// bytes to an address nobody judged -- so a link on a site you trust could hand
    /// the actual file to anyone. The dialog would also have named the first host
    /// while the file came from the second.
    func download(_ download: WKDownload,
                  willPerformHTTPRedirection response: HTTPURLResponse,
                  newRequest request: URLRequest,
                  decisionHandler: @escaping (WKDownload.RedirectPolicy) -> Void) {
        let page = pages[download]
        guard let destination = request.url else { decisionHandler(.cancel); return }
        if isTrustedFileHost(destination, pageURL: page) || isPreApproved(destination) {
            decisionHandler(.allow)
            return
        }
        decisionHandler(.cancel)
        onMessage?("Blocked a download that redirected to "
                   + "\(destination.host ?? "another host") part way through.", true)
    }

    func download(_ download: WKDownload,
                  decideDestinationUsing response: URLResponse,
                  suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        names[download] = suggestedFilename
        if Self.isTorrent(filename: suggestedFilename, mime: response.mimeType), AppSettings.shared.qbBase != nil {
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("magnet-torrents", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let temp = dir.appendingPathComponent(UUID().uuidString + ".torrent")
            torrents[download] = temp
            completionHandler(temp)
            return
        }
        let category = pages[download].map { Categoriser.category(for: $0) }
        // Local, so this never blocks on a mount and never half-writes over SMB.
        let target = Self.localDestination(for: suggestedFilename, siteCategory: category)
        if target == nil {
            announce("Couldn't create the local library folder \u{2014} download cancelled", isError: true)
        } else {
            announce("Downloading \(suggestedFilename)\u{2026}", isError: false)
            // THIS is the cue to get the volume ready: a file is now actually coming
            // down. Silent, and in the background, so it neither delays the download
            // nor talks over it -- the one message the user needs comes at the end,
            // saying where the file actually went.
            mountAndSweep(silent: true)
        }
        completionHandler(target)
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let temp = torrents.removeValue(forKey: download) {
            pages.removeValue(forKey: download)
            sendToSeedbox(temp, name: names.removeValue(forKey: download) ?? "Torrent")
            return
        }
        let name = names.removeValue(forKey: download) ?? "File"
        let category = pages.removeValue(forKey: download).map { Categoriser.category(for: $0) }
        let folder = Self.folder(for: name, siteCategory: category)
        // Silent, so the one message the user sees says where the file actually is.
        mountAndSweep(silent: true) { volume in
            if volume != nil {
                self.announce("Saved \(name) to \(Self.share)/\(Self.archiveRoot)/\(folder)", isError: false)
            } else {
                let where_ = Self.share.isEmpty ? "no archive configured" : "\(Self.share) unreachable"
                self.announce("Saved \(name) to this Mac \u{2014} \(where_)", isError: false)
            }
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let name = names.removeValue(forKey: download) ?? "Download"
        pages.removeValue(forKey: download)
        if let temp = torrents.removeValue(forKey: download) { try? FileManager.default.removeItem(at: temp) }
        announce("\(name) failed: \(error.localizedDescription)", isError: true)
    }
}
