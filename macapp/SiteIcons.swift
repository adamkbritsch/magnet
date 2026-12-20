import AppKit
import SwiftUI
import WebKit

/// Each site's icon, for the tabs and the bookmarks bar.
///
/// Read by the page itself once it has loaded: the request goes out on the page's own
/// connection, so it takes the NAS route like everything else; nothing here talks to
/// the network. Saved to disk per site (every mirror of a site shares one), so the bar
/// shows icons from launch. A site without one keeps its letter tile.
@MainActor
final class SiteIcons: ObservableObject {
    static let shared = SiteIcons()

    /// Bumped when an icon arrives, so the views showing it redraw.
    @Published private(set) var version = 0

    private var cache: [String: NSImage] = [:]
    /// Sites whose disk copy was looked for and is missing.
    private var missing: Set<String> = []
    /// Sites already read this session (or being read): once is enough.
    private var asked: Set<String> = []
    /// A read that failed (a Cloudflare check was on screen, say) is tried again on a
    /// later page, not left until the next launch; a minute apart at most.
    private var retryAt: [String: Date] = [:]
    private static let retryDelay: TimeInterval = 60
    private let folder: URL
    private static let maxAge: TimeInterval = 7 * 24 * 3600
    private static let pixels = 32

    private init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        folder = support.appendingPathComponent("Magnet/SiteIcons", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    }

    /// One name per site: the mirror set's, else the registrable domain.
    func key(for url: URL) -> String? {
        if let set = MirrorDirectory.shared.set(owning: url) { return "set-" + set.id }
        guard let host = url.host?.lowercased(), !host.isEmpty else { return nil }
        return registrableDomain(host)
    }

    private func file(_ key: String) -> URL {
        let safe = key.replacingOccurrences(of: "/", with: "_")
        return folder.appendingPathComponent(safe + ".png")
    }

    func image(for url: URL) -> NSImage? {
        guard let key = key(for: url) else { return nil }
        if let image = cache[key] { return image }
        guard !missing.contains(key) else { return nil }
        if let image = NSImage(contentsOf: file(key)) {
            cache[key] = image
            return image
        }
        missing.insert(key)
        return nil
    }

    /// After a page finishes: reads its icon unless this site's is fresh on disk.
    func capture(from webView: WKWebView) {
        guard let page = webView.url, ["http", "https"].contains(page.scheme?.lowercased() ?? ""),
              let key = key(for: page), !asked.contains(key),
              (retryAt[key] ?? .distantPast) <= Date() else { return }
        asked.insert(key)
        if let date = (try? file(key).resourceValues(forKeys: [.contentModificationDateKey]))?
            .contentModificationDate, Date().timeIntervalSince(date) < Self.maxAge { return }
        webView.callAsyncJavaScript(Self.script, arguments: [:], in: nil, in: .defaultClient) { [weak self] result in
            guard let self else { return }
            guard case .success(let value) = result, let dataURL = value as? String,
                  let comma = dataURL.firstIndex(of: ","),
                  let data = Data(base64Encoded: String(dataURL[dataURL.index(after: comma)...])),
                  // Only a plain picture: NSImage would also open a PDF or an SVG.
                  IconBytes.isBitmap(data),
                  let image = NSImage(data: data), let png = Self.scaled(image) else {
                self.asked.remove(key)
                self.retryAt[key] = Date().addingTimeInterval(Self.retryDelay)
                return
            }
            self.retryAt[key] = nil
            try? png.write(to: self.file(key), options: .atomic)
            self.cache[key] = NSImage(data: png)
            self.missing.remove(key)
            self.version += 1
        }
    }

    /// A square PNG of the icon, at the size the bar draws it on a Retina screen.
    private static func scaled(_ image: NSImage) -> Data? {
        let side = pixels
        guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side,
                                         bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                         isPlanar: false, colorSpaceName: .deviceRGB,
                                         bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        NSGraphicsContext.current?.imageInterpolation = .high
        image.draw(in: NSRect(x: 0, y: 0, width: side, height: side),
                   from: .zero, operation: .copy, fraction: 1)
        NSGraphicsContext.restoreGraphicsState()
        return rep.representation(using: .png, properties: [:])
    }

    /// Finds the page's icon (the declared one closest to 32 px, else /favicon.ico),
    /// fetches it on the page's connection and returns it as a data URL. Run in an
    /// isolated world, so the page cannot answer in its place.
    private static let script = """
    const links = [...document.querySelectorAll('link[rel]')].filter(l =>
        /(^|\\s)(icon|shortcut icon|apple-touch-icon)(\\s|$)/i.test(l.getAttribute('rel') || '') && l.getAttribute('href'));
    const size = l => { const m = /(\\d+)x\\d+/.exec(l.getAttribute('sizes') || ''); return m ? +m[1] : 0; };
    links.sort((a, b) => Math.abs((size(a) || 32) - 32) - Math.abs((size(b) || 32) - 32));
    const tries = links.map(l => new URL(l.getAttribute('href'), document.baseURI).href);
    tries.push(new URL('/favicon.ico', location.origin).href);
    for (const href of tries) {
        try {
            const r = await fetch(href, { credentials: 'include' });
            if (!r.ok) continue;
            const blob = await r.blob();
            if (!blob.size || blob.size > 400000) continue;
            return await new Promise(done => {
                const reader = new FileReader();
                reader.onload = () => done(reader.result);
                reader.onerror = () => done(null);
                reader.readAsDataURL(blob);
            });
        } catch (e) { }
    }
    return null;
    """
}

/// A site's icon, or a tile with its first letter until the icon is known.
struct SiteIconView: View {
    let url: URL
    var size: CGFloat = 14
    @ObservedObject private var icons = SiteIcons.shared

    var body: some View {
        let _ = icons.version
        if let image = icons.image(for: url) {
            Image(nsImage: image)
                .resizable()
                .interpolation(.high)
                .frame(width: size, height: size)
                .clipShape(RoundedRectangle(cornerRadius: size * 0.2))
        } else {
            RoundedRectangle(cornerRadius: size * 0.25)
                .fill(Theme.pillFill)
                .frame(width: size, height: size)
                .overlay(
                    Text(letter)
                        .font(.system(size: size * 0.62, weight: .semibold))
                        .foregroundStyle(.secondary)
                )
        }
    }

    private var letter: String {
        var host = (url.host ?? "?").lowercased()
        if host.hasPrefix("www.") { host.removeFirst(4) }
        return String(host.prefix(1)).uppercased()
    }
}
