import Foundation
import WebKit

/// Saves the passwords you sign in to sites with, and fills them in next time.
///
/// A script in an isolated world -- the page cannot see it or call it -- notices a
/// sign-in being sent (a form submitted, a button pressed or Return in a password
/// field) and passes the user name and password here. They are kept in Magnet's one
/// Keychain item (`SecretVault`), by the page's exact origin. When a page from that
/// origin shows a password field, now or later, the latest sign-in is filled in;
/// fields that already hold something, and new-password fields, are left alone.
@MainActor
final class SitePasswords: NSObject {
    nonisolated static let world = WKContentWorld.world(name: "magnet-passwords")
    nonisolated static let handlerName = "magnetPasswords"

    /// Told when a sign-in is saved for the first time or changed.
    var onSaved: ((String) -> Void)?

    static func userScript() -> WKUserScript {
        WKUserScript(source: script, injectionTime: .atDocumentEnd, forMainFrameOnly: true, in: world)
    }

    // MARK: - The store

    static func origin(_ o: WKSecurityOrigin) -> String {
        let port = o.port == 0 ? "" : ":\(o.port)"
        return "\(o.protocol)://\(o.host.lowercased())\(port)"
    }

    nonisolated static func login(for origin: String) -> SiteLogin? {
        (SecretVault.contents().sites ?? []).filter { $0.origin == origin }.max { $0.saved < $1.saved }
    }

    /// Saves a sign-in; true when it is new or different from the one kept.
    @discardableResult
    nonisolated static func save(origin: String, user: String, pass: String, at now: Date = Date()) -> Bool {
        guard !pass.isEmpty else { return false }
        var changed = false
        SecretVault.update { c in
            var sites = c.sites ?? []
            if let i = sites.firstIndex(where: { $0.origin == origin && $0.user == user }) {
                changed = sites[i].pass != pass
                sites[i].pass = pass
                sites[i].saved = now
            } else {
                sites.append(SiteLogin(origin: origin, user: user, pass: pass, saved: now))
                changed = true
            }
            c.sites = sites
        }
        return changed
    }

    // MARK: - The page side

    /// Runs in the isolated world. A user name is the field the page marks as one,
    /// else the nearest text or email field before the password. Values are set the
    /// way typing sets them, so scripted sign-in forms see them too.
    static let script = #"""
    (function () {
      if (window.__mpw) return;
      const post = (m) => { try { window.webkit.messageHandlers.magnetPasswords.postMessage(m); } catch (e) {} };
      const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
      function userFieldFor(pw) {
        const inputs = Array.from((pw.form || document).querySelectorAll('input')).filter((i) => !i.disabled);
        const marked = inputs.find((i) => /username|email/.test(i.autocomplete || ''));
        if (marked) return marked;
        for (let i = inputs.indexOf(pw) - 1; i >= 0; i--) {
          const t = (inputs[i].type || 'text').toLowerCase();
          if (['text', 'email', 'tel'].includes(t) && shown(inputs[i])) return inputs[i];
        }
        return null;
      }
      let last = '';
      function capture(pw) {
        if (!pw || !pw.value) return;
        const u = userFieldFor(pw);
        const user = u ? u.value.trim() : '';
        const key = user + '\u0000' + pw.value;
        if (key === last) return;
        last = key;
        post({ kind: 'save', user: user, pass: pw.value });
      }
      const filledPassword = (root) => Array.from(root.querySelectorAll('input[type=password]')).find((i) => i.value);
      document.addEventListener('submit', (e) => capture(filledPassword(e.target)), true);
      document.addEventListener('click', (e) => {
        const b = e.target.closest && e.target.closest('button, input[type=submit], input[type=button], [role=button]');
        if (b) capture(filledPassword(b.form || document));
      }, true);
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && e.target && e.target.type === 'password') capture(e.target);
      }, true);
      const setValue = (el, v) => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v);
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      };
      let saved = null;
      function fill() {
        if (!saved) return;
        for (const pw of document.querySelectorAll('input[type=password]')) {
          if (pw.value || pw.autocomplete === 'new-password' || !shown(pw)) continue;
          const u = userFieldFor(pw);
          if (u && !u.value && saved.user) setValue(u, saved.user);
          setValue(pw, saved.pass);
        }
      }
      window.__mpw = { fill: (user, pass) => { saved = { user: user, pass: pass }; fill(); } };
      let asked = false;
      const ask = () => { if (!asked && document.querySelector('input[type=password]')) { asked = true; post({ kind: 'ask' }); } };
      ask();
      new MutationObserver(() => { if (saved) fill(); else ask(); })
        .observe(document.documentElement, { childList: true, subtree: true });
    })();
    """#
}

extension SitePasswords: WKScriptMessageHandler {
    nonisolated func userContentController(_ userContentController: WKUserContentController,
                                           didReceive message: WKScriptMessage) {
        MainActor.assumeIsolated {
            guard message.name == Self.handlerName, let body = message.body as? [String: Any],
                  let kind = body["kind"] as? String else { return }
            // The origin is WebKit's, never the page's word for it.
            let frame = message.frameInfo
            let origin = Self.origin(frame.securityOrigin)
            let web = message.webView
            switch kind {
            case "save":
                guard let user = body["user"] as? String, let pass = body["pass"] as? String else { return }
                if Self.save(origin: origin, user: user, pass: pass) {
                    onSaved?(frame.securityOrigin.host)
                }
            case "ask":
                guard let login = Self.login(for: origin) else { return }
                web?.callAsyncJavaScript("window.__mpw.fill(user, pass)",
                                         arguments: ["user": login.user, "pass": login.pass],
                                         in: frame, in: Self.world) { _ in }
            default:
                break
            }
        }
    }
}
