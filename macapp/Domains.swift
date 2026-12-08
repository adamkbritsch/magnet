import Foundation

/// Suffixes that hand every customer their own subdomain.
///
/// These matter because the length rule below cannot see them: `evil.pages.dev` and
/// `a-mirror.pages.dev` both reduce to `pages.dev`, so a single mirror or bookmark
/// hosted on one of these would vouch for every stranger on the same platform --
/// enough for an advert there to count as a site you already trust. Not the full
/// Public Suffix List, which is a large moving file to bundle; these are the hosts a
/// mirror list realistically lands on.
let multiTenantSuffixes: Set<String> = [
    "pages.dev", "workers.dev", "github.io", "gitlab.io", "netlify.app", "netlify.com",
    "vercel.app", "web.app", "firebaseapp.com", "herokuapp.com", "glitch.me",
    "blogspot.com", "wordpress.com", "surge.sh", "onrender.com", "fly.dev",
    "repl.co", "replit.app", "codeberg.page", "sourceforge.io", "translate.goog",
    "s3.amazonaws.com", "cloudfront.net", "azurewebsites.net", "appspot.com",
    "r2.dev", "trycloudflare.com", "ngrok.io", "ngrok-free.app",
]

/// Registrable domain: the part that identifies who owns a host.
///
/// `search.extto.com` and `extto.com` are one site; `srv1234.example-host.com` reads as
/// `example-host.com`. Used wherever "is this the same site?" is the question — mirror
/// sets, banner destinations, redirect guards, bookmark categories.
///
/// Deliberately dependency-free and in a file of its own: every one of those callers
/// would otherwise have to drag in the settings store to ask a question about a string.
func registrableDomain(_ host: String) -> String {
    var h = host.lowercased()
    if h.hasPrefix("www.") { h = String(h.dropFirst(4)) }
    let parts = h.split(separator: ".").map(String.init)
    guard parts.count >= 2 else { return h }

    // A shared platform is a public suffix, so its tenants keep a label of their own.
    for depth in [3, 2] where parts.count > depth {
        if multiTenantSuffixes.contains(parts.suffix(depth).joined(separator: ".")) {
            return parts.suffix(depth + 1).joined(separator: ".")
        }
    }
    // Two-part suffixes like .co.uk keep one more label.
    if parts.count >= 3, parts[parts.count - 2].count <= 3, parts[parts.count - 1].count <= 3 {
        return parts.suffix(3).joined(separator: ".")
    }
    return parts.suffix(2).joined(separator: ".")
}

/// Plain-HTTP pages, opened over HTTPS instead -- what Chrome and Firefox do by
/// themselves.
///
/// The browser cannot load plain HTTP from the open web at all: App Transport Security
/// allows it only for the hosts the build lists (the tailnet's), and the Via NAS proxy
/// carries nothing but HTTPS. A site that sends you to an `http://` address -- as
/// AudiobookBay does straight after its sign-in, to http://.../member/users -- would
/// otherwise hang there until it gave up, and the sign-in looked as if it had failed.
///
/// Left alone: hosts allowed plain HTTP, local addresses (an IP, a one-word name,
/// `.local`) that may only speak HTTP, and anything but a GET -- a form posted to an
/// `http://` address cannot be sent again without the data that was typed into it.
enum HTTPSUpgrade {
    static func target(for url: URL, method: String?, allowedHTTP: Set<String>) -> URL? {
        guard url.scheme?.lowercased() == "http",
              (method ?? "GET").uppercased() == "GET",
              let host = url.host?.lowercased(), !host.isEmpty,
              !allowedHTTP.contains(host),
              host.contains("."), !host.hasSuffix(".local"),
              !isIPAddress(host),
              var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        parts.scheme = "https"
        if parts.port == 80 { parts.port = nil }
        return parts.url
    }

    /// The hosts this build lets load over plain HTTP (its ATS exceptions).
    static var allowedHTTPHosts: Set<String> {
        let ats = Bundle.main.object(forInfoDictionaryKey: "NSAppTransportSecurity") as? [String: Any]
        let domains = ats?["NSExceptionDomains"] as? [String: Any] ?? [:]
        return Set(domains.keys.map { $0.lowercased() })
    }

    private static func isIPAddress(_ host: String) -> Bool {
        if host.contains(":") { return true }                   // IPv6
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        return parts.count == 4 && parts.allSatisfy { UInt8($0) != nil }
    }
}
