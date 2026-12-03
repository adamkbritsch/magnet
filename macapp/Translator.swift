import Foundation
import NaturalLanguage
import SwiftUI
import Translation
import WebKit

/// Translates pages in another language into this Mac's language as they load, when
/// Settings asks for it.
///
/// The page's text is read from an isolated script world the page cannot see into,
/// translated with Apple's on-device Translation (nothing is sent anywhere; macOS asks
/// once to download each language), top of the page first, and written back in place.
/// Text the page adds later -- more results, an expanded comment -- is noticed and
/// translated the same way. Turning the setting off reloads a translated page as it was.
@MainActor
final class PageTranslator: NSObject, ObservableObject {
    nonisolated static let world = WKContentWorld.world(name: "magnet-translate")
    nonisolated static let handlerName = "magnetTranslate"

    /// What `.translationTask` watches. Holds a `TranslationSession.Configuration`;
    /// typed loosely because Magnet still runs on macOS 14, which has no Translation.
    @Published fileprivate(set) var configuration: Any?

    weak var webView: WKWebView?
    private(set) var translatedPage = false
    private var target: Locale.Language { Locale.current.language }
    private var source: Locale.Language?
    private var pending: [(id: Int, text: String)] = []
    private var running = false
    /// Bumped on every new page, so work for the page before is dropped, not applied.
    private var generation = 0

    /// A new page is coming: whatever was queued belonged to the last one.
    func reset() {
        generation += 1
        pending = []
        translatedPage = false
        source = nil
    }

    /// The page has loaded: translate it if it is in another language.
    func pageLoaded() {
        guard Config.translatePages, #available(macOS 15.0, *), let webView else { return }
        let gen = generation
        webView.evaluateJavaScript(Self.script + "; window.__mtx.collect(3000)", in: nil, in: Self.world) { [weak self] result in
            guard let self, gen == self.generation, case .success(let value) = result else { return }
            let items = Self.items(value)
            guard let lang = Self.language(of: items.map(\.text)), !Self.sameLanguage(lang, self.target) else { return }
            self.source = lang
            self.translatedPage = true
            webView.evaluateJavaScript("window.__mtx.watch()", in: nil, in: Self.world) { _ in }
            self.enqueue(items)
        }
    }

    /// The setting was switched. Off puts a translated page back the way it came.
    func settingChanged() {
        if Config.translatePages {
            pageLoaded()
        } else if translatedPage {
            reset()
            webView?.reload()
        }
    }

    /// New text appeared on a page being translated.
    fileprivate func pageChanged() {
        guard translatedPage, Config.translatePages, let webView else { return }
        let gen = generation
        webView.evaluateJavaScript("window.__mtx.collect(1000)", in: nil, in: Self.world) { [weak self] result in
            guard let self, gen == self.generation, case .success(let value) = result else { return }
            self.enqueue(Self.items(value))
        }
    }

    private func enqueue(_ items: [(id: Int, text: String)]) {
        guard !items.isEmpty else { return }
        pending.append(contentsOf: items)
        guard !running, #available(macOS 15.0, *) else { return }
        // A changed configuration, or an invalidated one, is what starts a session.
        if var config = configuration as? TranslationSession.Configuration, config.source == source {
            config.invalidate()
            configuration = config
        } else {
            configuration = TranslationSession.Configuration(source: source, target: target)
        }
    }

    /// Called by `.translationTask` with a session: drains the queue in batches, so
    /// the top of the page is back in place while the rest is still being translated.
    @available(macOS 15.0, *)
    func run(_ session: TranslationSession) async {
        guard !running else { return }
        running = true
        defer { running = false }
        while !pending.isEmpty {
            let gen = generation
            let batch = Array(pending.prefix(60))
            pending.removeFirst(batch.count)
            let requests = batch.map { TranslationSession.Request(sourceText: $0.text, clientIdentifier: String($0.id)) }
            do {
                let responses = try await session.translations(from: requests)
                guard gen == generation else { continue }
                let pairs = responses.compactMap { r in r.clientIdentifier.flatMap(Int.init).map { [$0, r.targetText] as [Any] } }
                _ = try? await webView?.callAsyncJavaScript("window.__mtx.apply(pairs)", arguments: ["pairs": pairs],
                                                             in: nil, contentWorld: Self.world)
            } catch {
                // Declined the language download, or a language macOS cannot translate:
                // the page stays as it is.
                NavigationLog.write("translate", "stopped: \(error.localizedDescription)")
                pending = []
                translatedPage = false
                return
            }
        }
    }

    // MARK: - Reading the page

    private static func items(_ value: Any?) -> [(id: Int, text: String)] {
        (value as? [[Any]] ?? []).compactMap { pair in
            guard pair.count == 2, let id = (pair[0] as? NSNumber)?.intValue, let text = pair[1] as? String else { return nil }
            return (id, text)
        }
    }

    /// The language most of the page is written in, when there is enough text to be
    /// sure; nil when there is not.
    nonisolated static func language(of texts: [String]) -> Locale.Language? {
        var sample = ""
        for t in texts where sample.count < 4000 { sample += t + "\n" }
        guard sample.count >= 40 else { return nil }
        let r = NLLanguageRecognizer()
        r.processString(sample)
        guard let best = r.languageHypotheses(withMaximum: 1).first, best.value >= 0.6 else { return nil }
        return Locale.Language(identifier: best.key.rawValue)
    }

    nonisolated static func sameLanguage(_ a: Locale.Language, _ b: Locale.Language) -> Bool {
        a.languageCode?.identifier == b.languageCode?.identifier
    }

    /// Runs in the isolated world. Keeps each text node it hands out by number, so a
    /// translation goes back to exactly the node it came from; skips code, form fields,
    /// editable text and anything marked translate="no". Its own edits are taken off
    /// the observer's list, so writing a translation never asks for another.
    static let script = #"""
    (function () {
      if (window.__mtx) return;
      const SKIP = new Set(['SCRIPT','STYLE','NOSCRIPT','CODE','PRE','TEXTAREA','INPUT','SELECT','OPTION',
                            'SVG','MATH','KBD','SAMP','VAR','IFRAME','CANVAS','TEMPLATE']);
      const nodes = new Map();
      const seen = new WeakSet();
      let next = 1, timer = null, watching = false;
      function skipped(el) {
        for (let e = el; e && e !== document.documentElement; e = e.parentElement) {
          if (SKIP.has(e.tagName) || e.isContentEditable) return true;
          if (e.getAttribute('translate') === 'no' || e.classList.contains('notranslate')) return true;
        }
        return false;
      }
      function collect(limit) {
        const out = [];
        if (!document.body) return out;
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        let n;
        while ((n = walker.nextNode()) && out.length < limit) {
          if (seen.has(n)) continue;
          seen.add(n);
          const t = n.nodeValue;
          if (!t || t.trim().length < 2 || !/\p{L}/u.test(t) || skipped(n.parentElement)) continue;
          const id = next++;
          nodes.set(id, n);
          out.push([id, t.trim()]);
        }
        return out;
      }
      const observer = new MutationObserver(() => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          try { window.webkit.messageHandlers.magnetTranslate.postMessage('changed'); } catch (e) {}
        }, 700);
      });
      function apply(pairs) {
        for (const [id, text] of pairs) {
          const n = nodes.get(id);
          if (!n) continue;
          const v = n.nodeValue || '';
          n.nodeValue = v.match(/^\s*/)[0] + text + v.match(/\s*$/)[0];
          nodes.delete(id);
        }
        observer.takeRecords();
      }
      function watch() {
        if (watching || !document.body) return;
        watching = true;
        observer.observe(document.body, { childList: true, subtree: true, characterData: true });
      }
      window.__mtx = { collect, apply, watch };
    })()
    """#
}

extension PageTranslator: WKScriptMessageHandler {
    nonisolated func userContentController(_ userContentController: WKUserContentController,
                                           didReceive message: WKScriptMessage) {
        MainActor.assumeIsolated {
            guard message.name == Self.handlerName else { return }
            pageChanged()
        }
    }
}

/// Gives the translator its sessions: `.translationTask` is the only way an app gets
/// one, and it is also what asks, once per language, to download it.
/// Also where the setting being switched reaches the translator.
struct PageTranslationHost: ViewModifier {
    @ObservedObject var translator: PageTranslator
    @ObservedObject var settings: AppSettings

    func body(content: Content) -> some View {
        Group {
            if #available(macOS 15.0, *) {
                content.translationTask(translator.configuration as? TranslationSession.Configuration) { session in
                    await translator.run(session)
                }
            } else {
                content
            }
        }
        .onChange(of: settings.translatePages) { _, _ in translator.settingChanged() }
    }
}
