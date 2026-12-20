import Foundation
import WebKit

/// Decides what happens to a top-level navigation.
///
/// Two heuristics were tried and both were outflanked, so this inverts the model: it
/// is an ALLOW-LIST. Anything leaving the sites you actually use is stopped unless you
/// ask for it twice. A block-list can only ever chase the current technique --
/// `window.open`, a scripted `location`, an on-site redirector 302ing out, a link that
/// simply lies about where it goes -- and each fix reaches exactly the one variant it
/// was written for. The set of places you meant to visit is small and knowable; the
/// set of tricks is not.
///
/// The cost is real and deliberate: a genuine outbound link is stopped too, the first
/// time. A dialog asks; a host approved there is not asked about again this session.
///
/// Why a dialog, and not click-it-again: the click-again design was bypassed in the
/// wild. "Clicked" is not evidence of a person -- a script calling click() on an
/// anchor it just made reports as a link activation, indistinguishable from a real
/// one -- and the confirmation state it armed was honoured for ANY later navigation
/// to the same URL. So an advert fired twice and confirmed itself. A modal dialog is
/// the one surface a page cannot click.
enum RedirectGuard {
    enum Decision: Equatable {
        /// Somewhere you know, or somewhere you approved.
        case allow
        /// Leaving for somewhere unknown with no person behind it, or somewhere
        /// already refused this session.
        case block
        /// A link activation leaving for somewhere unknown: put the question to a
        /// person, in a dialog the page cannot answer.
        case confirm
    }

    struct Chain {
        /// True when the app asked for the navigation. Trusted through every redirect,
        /// which is what lets a mirror 302 to its canonical domain.
        var appInitiated: Bool
        /// The registrable domain the chain was aimed at. Redirects may move within it.
        var anchorDomain: String?
    }

    /// - Parameters:
    ///   - known: registrable domains of the sites in the bar, plus their mirrors.
    ///   - approved: domains a person approved in the dialog this session.
    ///   - denied: domains a person refused in the dialog this session. Blocked
    ///     silently from then on, so a hijack firing on every click does not turn
    ///     into a dialog on every click.
    static func decide(from current: URL?,
                       to destination: URL,
                       navigationType: NavigationKind,
                       chain: Chain,
                       known: Set<String>,
                       approved: Set<String>,
                       denied: Set<String>) -> Decision {
        explain(from: current, to: destination, navigationType: navigationType, chain: chain,
                known: known, approved: approved, denied: denied).decision
    }

    /// The decision, and which rule made it -- for the navigation log, since a block
    /// is silent on screen.
    static func explain(from current: URL?,
                        to destination: URL,
                        navigationType: NavigationKind,
                        chain: Chain,
                        known: Set<String>,
                        approved: Set<String>,
                        denied: Set<String>) -> (decision: Decision, reason: String) {
        guard let scheme = destination.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let destHost = destination.host else { return (.allow, "not a web address") }
        let dest = registrableDomain(destHost)

        // Somewhere already refused, before anything else. Approving one destination
        // makes the chain app-initiated, and an app-initiated chain used to short-
        // circuit to allow above this line -- so a host you approved could 302 the
        // window onward to one you had explicitly refused.
        if denied.contains(dest) { return (.block, "\(dest) was refused this session") }
        // The app asked for it, and so did every redirect it triggers.
        if chain.appInitiated { return (.allow, "the app asked for it") }
        // Where the chain was aimed, including that site's own redirects.
        if let anchor = chain.anchorDomain, anchor == dest { return (.allow, "where the click was aimed") }
        // Still on the site being read.
        if let current, let host = current.host, registrableDomain(host) == dest {
            return (.allow, "same site as the page")
        }
        // A site in the bar, or one of its mirrors: somewhere you already go.
        if known.contains(dest) { return (.allow, "a site in the bar or its mirror") }
        // Somewhere a person already said yes to, in the dialog.
        if approved.contains(dest) { return (.allow, "approved this session") }

        // Leaving for somewhere unknown. A link activation earns the question -- even
        // a scripted one, since the dialog is where the person answers -- and a page
        // moving itself outright earns nothing.
        return navigationType == .userLink
            ? (.confirm, "\(dest) is unknown; ask")
            : (.block, "\(dest) is unknown and no click led there")
    }

    /// Whether a real pointer was recently on a link to this destination.
    ///
    /// WebKit reports a script calling click() on an anchor as a link activation --
    /// there is no way to tell it from a person at the navigation layer. The page's
    /// own event system CAN tell: `event.isTrusted` is set by the engine and cannot
    /// be forged, so a capture-phase listener records what real clicks actually
    /// landed on. A "link activation" with no matching real click behind it is a
    /// script navigation wearing a costume, and is judged as one.
    ///
    /// Matching is by registrable domain rather than exact URL: sites rewrite their
    /// outbound hrefs in flight (tracking parameters, http to https), and the domain
    /// is the part that decides anything here anyway.
    static func clickMatches(destination: URL,
                             clicks: [(key: String, at: Date)],
                             now: Date,
                             window: TimeInterval = 2.0) -> Bool {
        guard let dest = clickKey(for: destination) else { return false }
        return clicks.contains { click in
            click.key == dest && now.timeIntervalSince(click.at) <= window
                && now.timeIntervalSince(click.at) >= 0
        }
    }

    /// What a click and a navigation are compared BY.
    ///
    /// For an ordinary link that is the registrable domain: sites rewrite outbound
    /// hrefs in flight and the domain is the part that decides anything. A magnet has
    /// no host at all, which is why magnet clicks were never recorded and the magnet
    /// handoff had nothing better to trust than `navigationType` -- the signal a
    /// scripted `click()` forges. Its identity is the info hash, which is the one part
    /// of a magnet that names the torrent.
    static func clickKey(for url: URL) -> String? {
        if url.scheme?.lowercased() == "magnet" {
            let raw = url.absoluteString.lowercased()
            guard let range = raw.range(of: "xt=urn:bt") else { return nil }
            let rest = raw[range.upperBound...]
            // ih:<hash> or mh:<hash>, up to the next field.
            let hash = rest.drop(while: { $0 != ":" }).dropFirst()
                .prefix(while: { $0 != "&" })
            return hash.isEmpty ? nil : "magnet:" + hash
        }
        guard let host = url.host else { return nil }
        return registrableDomain(host)
    }

    /// What started the navigation, reduced to what actually matters here.
    enum NavigationKind {
        /// A link the user clicked, or a form they submitted.
        case userLink
        /// Back, forward, reload: always the user, never an advert.
        case history
        /// Script, meta refresh, or a server redirect.
        case script
    }
}

/// A click that a tab-under advert cancelled, so it can be replayed.
///
/// The advert answers a real click on a link by opening the current page in a new
/// window and sending this one to itself. The popup is dropped and the redirect is
/// blocked, but STARTING that redirect has already cancelled the navigation you
/// asked for: the click did nothing, and the link took a second click (41 times in
/// ten days of the navigation log, all on one tracker). When the page you clicked
/// is cancelled and a redirect is blocked within a moment of each other, in either
/// order, the click is replayed, once.
struct EatenClick {
    /// How close together the cancel and the blocked redirect must fall.
    static let pairing: TimeInterval = 1.0
    /// A click older than this is not replayed: whatever happened, it is history.
    static let freshness: TimeInterval = 3.0

    let url: URL
    let at: Date
    private var cancelledAt: Date?
    private var blockedAt: Date?
    private(set) var replayed = false

    init(url: URL, at: Date) {
        self.url = url
        self.at = at
    }

    /// The navigation for `failing` was cancelled. Returns the page to load again
    /// if this completes the pair. A cancel for some other page (a click since, a
    /// redirect) is not this click's.
    mutating func cancelled(_ failing: URL?, now: Date) -> URL? {
        guard let failing, Self.samePage(failing, url) else { return nil }
        cancelledAt = now
        return due(now)
    }

    /// A redirect the page started was blocked. Returns the page to load again if
    /// this completes the pair.
    mutating func blocked(now: Date) -> URL? {
        blockedAt = now
        return due(now)
    }

    private mutating func due(_ now: Date) -> URL? {
        guard !replayed, let c = cancelledAt, let b = blockedAt,
              abs(c.timeIntervalSince(b)) <= Self.pairing,
              now.timeIntervalSince(at) <= Self.freshness else { return nil }
        replayed = true
        return url
    }

    /// The same page, ignoring the fragment, which never reaches the network.
    static func samePage(_ a: URL, _ b: URL) -> Bool {
        func key(_ u: URL) -> String {
            var c = URLComponents(url: u, resolvingAgainstBaseURL: false)
            c?.fragment = nil
            return c?.string ?? u.absoluteString
        }
        return key(a) == key(b)
    }
}

/// Records what real clicks land on, from inside the page.
///
/// Runs in its own content world: the page cannot see the listeners, and -- the part
/// that matters -- cannot reach the message handler to forge a click. A hostile page
/// in the shared world could simply call postMessage itself and invent a trusted
/// click on any URL it liked.
enum TrustedClicks {
    static let handlerName = "magnetTrustedClick"

    static func userScript() -> WKUserScript {
        let source = """
        (function () {
          function report(e) {
            if (!e.isTrusted) return;
            if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return;
            var el = (e.composedPath ? e.composedPath()[0] : e.target);
            var a = el && el.closest ? el.closest('a[href]') : null;
            if (!a) return;
            var href = '';
            try { href = new URL(a.getAttribute('href'), location.href).href; } catch (err) {}
            if (!href) return;
            try { window.webkit.messageHandlers.\(handlerName).postMessage(href); } catch (err) {}
          }
          var opts = { capture: true, passive: true };
          document.addEventListener('mousedown', report, opts);
          document.addEventListener('click', report, opts);
          document.addEventListener('auxclick', report, opts);
          document.addEventListener('keydown', report, opts);
        })();
        """
        return WKUserScript(source: source,
                            injectionTime: .atDocumentStart,
                            forMainFrameOnly: false,
                            in: .defaultClient)
    }
}

/// Hides self-hosted banner ads, which filter lists structurally cannot catch.
///
/// EasyList and friends block ad NETWORKS by hostname. A tracker's own affiliate
/// banner is served from the tracker's own domain, so no list contains it and no
/// amount of filter updating will.
///
/// What gives it away is shape and destination: display banners are standardised —
/// 728x90, 970x90, 468x60, 320x50 — so they are wide and short in a way real content
/// is not, and they point somewhere else. A poster is tall, a screenshot is roughly
/// square, and neither leaves the site. Requiring BOTH conditions is what keeps a
/// site's own wide announcement banner visible.
///
/// Independent of the restyling: this runs whether or not a theme is applied.
enum BannerBlocker {
    /// Standard display-ad ratios start around 5:1; 3 is deliberately generous while
    /// still far from any poster or screenshot.
    static let minRatio = 3.0
    static let minWidth = 300.0

    static func userScript() -> WKUserScript {
        let source = """
        (function () {
          // Mirrors registrableDomain in Domains.swift, including the shared-platform
          // suffixes -- a page on one of those is not the same site as its neighbour.
          var SHARED = ['pages.dev','workers.dev','github.io','gitlab.io','netlify.app',
            'netlify.com','vercel.app','web.app','firebaseapp.com','herokuapp.com',
            'glitch.me','blogspot.com','wordpress.com','surge.sh','onrender.com',
            'fly.dev','repl.co','replit.app','codeberg.page','sourceforge.io',
            'translate.goog','s3.amazonaws.com','cloudfront.net','azurewebsites.net',
            'appspot.com','r2.dev','trycloudflare.com','ngrok.io','ngrok-free.app'];
          function reg(host) {
            var h = String(host || '').toLowerCase();
            if (h.indexOf('www.') === 0) h = h.slice(4);
            var p = h.split('.');
            for (var d = 3; d >= 2; d--) {
              if (p.length > d && SHARED.indexOf(p.slice(-d).join('.')) >= 0) {
                return p.slice(-(d + 1)).join('.');
              }
            }
            if (p.length >= 3 && p[p.length - 2].length <= 3 && p[p.length - 1].length <= 3) {
              return p.slice(-3).join('.');
            }
            return p.length >= 2 ? p.slice(-2).join('.') : h;
          }

          var pageDomain = reg(location.hostname);

          function offsite(url) {
            if (!url) return false;
            try {
              var u = new URL(url, location.href);
              if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
              return reg(u.hostname) !== pageDomain;
            } catch (e) { return false; }
          }

          // A full-window transparent link. The whole page becomes one advert: any
          // click is a real link activation, so it looks entirely legitimate to a
          // navigation policy and only its SHAPE gives it away -- covering the view,
          // holding nothing, and leaving the site.
          function sweepCatchers() {
            // A challenge page is mostly one big interactive surface; nothing on it is
            // an advert, and hiding any of it strands the page.
            if (isVerification(location.href)) return;
            var vw = window.innerWidth || 1280, vh = window.innerHeight || 800;
            var links = document.querySelectorAll('a');
            for (var i = 0; i < links.length; i++) {
              var a = links[i];
              if (a.getAttribute('data-x-catcher')) continue;
              var r = a.getBoundingClientRect();
              if (r.width < vw * 0.55 || r.height < vh * 0.55) continue;
              // Real content that big has text or pictures in it.
              if ((a.textContent || '').trim().length > 0) continue;
              if (a.querySelector('img, video, svg, picture')) continue;
              var cs = getComputedStyle(a);
              if (cs.position !== 'absolute' && cs.position !== 'fixed') continue;
              a.setAttribute('data-x-catcher', '1');
              a.style.setProperty('display', 'none', 'important');
            }
          }

          // The standard display sizes. A wide-and-short test only ever caught the
          // leaderboard; the box shapes -- 300x250 above all, the commonest unit on
          // these sites -- are neither wide nor short and sailed straight past it.
          var SLOTS = [[728,90],[970,90],[970,250],[468,60],[320,50],[300,250],[336,280],
                       [300,600],[160,600],[120,600],[250,250],[200,200],[240,400],[580,400]];
          // Anything that verifies a person is not a robot. Never touched.
          //
          // Cloudflare's Turnstile is an off-domain IFRAME about 300x65, and 300/65 is
          // 4.6 -- wide and short, which the leaderboard rule below reads as an advert.
          // Hiding it leaves the challenge unanswerable, so every protected site spins
          // on "Performing security verification" for ever. That is the entire app,
          // stopped, by a heuristic aimed at banners.
          var VERIFIERS = ['challenges.cloudflare.com', 'hcaptcha.com', 'recaptcha.net',
            'google.com/recaptcha', 'gstatic.com/recaptcha', 'turnstile', 'arkoselabs.com',
            'funcaptcha.com', 'geetest.com', 'friendlycaptcha.com', 'captcha-delivery.com',
            'perimeterx.net', 'datadome.co', 'imperva.com', 'incapsula.com'];
          function isVerification(url) {
            if (!url) return false;
            var u = String(url).toLowerCase();
            // Cloudflare serves the challenge from the SITE'S OWN origin under this
            // path, so a host check alone would miss it.
            if (u.indexOf('/cdn-cgi/') >= 0) return true;
            for (var i = 0; i < VERIFIERS.length; i++) {
              if (u.indexOf(VERIFIERS[i]) >= 0) return true;
            }
            return false;
          }

          function adShaped(w, h, exactOnly) {
            if (w < 100 || h < 20) return false;
            for (var i = 0; i < SLOTS.length; i++) {
              // Slots are served at nominal size, but a wrapper can pad by a pixel or two.
              if (Math.abs(w - SLOTS[i][0]) <= 4 && Math.abs(h - SLOTS[i][1]) <= 4) return true;
            }
            // The leaderboard rule is for ARTWORK only. Applied to a frame it catches
            // any wide, short widget -- which is what a verification box looks like.
            if (exactOnly) return false;
            return w >= \(Int(minWidth)) && h >= 20 && (w / h) >= \(minRatio);
          }

          function bgURL(el) {
            try {
              var bg = getComputedStyle(el).backgroundImage || '';
              var m = bg.match(/url\\(["']?([^"')]+)/);
              return m ? m[1] : '';
            } catch (e) { return ''; }
          }

          function sweep() {
            sweepCatchers();
            // Images, frames, and elements wearing their advert as a background. An
            // ad served in an iframe was untouched by an image-only sweep, and that is
            // how most networks deliver.
            var nodes = document.querySelectorAll('img, iframe, video, ins, [style*="background"]');
            for (var i = 0; i < nodes.length; i++) {
              var el = nodes[i];
              if (el.getAttribute('data-x-banner')) continue;
              var tag = el.tagName;
              var src = tag === 'IMG' ? (el.getAttribute('src') || '')
                      : tag === 'IFRAME' ? (el.getAttribute('src') || '')
                      : bgURL(el);
              // Before any measurement: a verifier is never an advert, whatever shape
              // it happens to be.
              if (isVerification(src) || isVerification(location.href)) continue;
              var r = el.getBoundingClientRect();
              // A frame must match a real ad slot exactly; only artwork gets judged by
              // the wide-and-short rule.
              if (!adShaped(r.width, r.height, tag !== 'IMG')) continue;

              var link = el.closest ? el.closest('a') : null;
              // Either the destination or the artwork itself belongs to someone else.
              var leaves = (link && offsite(link.getAttribute('href'))) || offsite(src);
              if (!leaves) continue;
              // A frame that is an advert has no text of yours in it to lose.
              el.setAttribute('data-x-banner', '1');
              var kill = link || el;
              kill.style.setProperty('display', 'none', 'important');
            }
          }

          // Scroll locks only. Nothing here HIDES anything.
          //
          // This once also hid any large, high-z-index, positioned element, on the
          // theory that such a thing is an anti-adblock wall. On a real page that
          // description fits the page's own content wrapper, so it blanked every site
          // it was pointed at -- the whole app, dark, with no error to explain it. A
          // wall and a layout are not distinguishable by shape, and the cost of being
          // wrong is the entire page, so the guess is not worth making.
          function unlock() {
            try {
              var docs = [document.documentElement, document.body];
              for (var i = 0; i < docs.length; i++) {
                if (!docs[i]) continue;
                var cs = getComputedStyle(docs[i]);
                if (cs.overflow === 'hidden' || cs.overflowY === 'hidden') {
                  docs[i].style.setProperty('overflow', 'auto', 'important');
                }
              }
            } catch (e) {}
          }

          function start() {
            try { sweep(); } catch (e) {}
            try { unlock(); } catch (e) {}
            if (window.MutationObserver && !document.documentElement.getAttribute('data-x-bwatch')) {
              document.documentElement.setAttribute('data-x-bwatch', '1');
              var t = null;
              new MutationObserver(function () {
                if (t) clearTimeout(t);
                // Banners are commonly injected after load, and rotated afterwards.
                t = setTimeout(function () {
                  try { sweep(); } catch (e) {}
                  try { unlock(); } catch (e) {}
                }, 150);
              }).observe(document.documentElement, { childList: true, subtree: true });
            }
          }

          document.addEventListener('DOMContentLoaded', start);
          window.addEventListener('load', start);
        })();
        """
        return WKUserScript(source: source,
                            injectionTime: .atDocumentEnd,
                            forMainFrameOnly: false)
    }
}
