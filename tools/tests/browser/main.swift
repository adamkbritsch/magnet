import Foundation

// Page translation's language check: what decides whether a page is translated at all.
var failures = 0
func check(_ name: String, _ cond: Bool, _ detail: @autoclosure () -> String = "") {
    if cond { print("  PASS  \(name)") } else { failures += 1; print("  FAIL  \(name)   \(detail())") }
}

let spanish = ["Bienvenido a nuestra biblioteca de películas",
               "Aquí encontrarás las mejores películas y series de televisión, ordenadas por fecha de estreno."]
let english = ["Welcome to our film library",
               "Here you will find the best films and television series, sorted by release date."]
let es = PageTranslator.language(of: spanish)
check("a Spanish page is Spanish", es?.languageCode?.identifier == "es", "\(String(describing: es))")
let en = PageTranslator.language(of: english)
check("an English page is English", en?.languageCode?.identifier == "en", "\(String(describing: en))")
check("so an English page is not translated into English",
      en.map { PageTranslator.sameLanguage($0, Locale.Language(identifier: "en-US")) } == true)
check("a Spanish page is", es.map { !PageTranslator.sameLanguage($0, Locale.Language(identifier: "en-US")) } == true)
check("too little text to tell is left alone", PageTranslator.language(of: ["OK", "Menu"]) == nil)

// MARK: - Plain HTTP opened over HTTPS

func up(_ s: String, _ method: String? = "GET", allowed: Set<String> = ["192.0.2.9", "nas.example"]) -> String? {
    HTTPSUpgrade.target(for: URL(string: s)!, method: method, allowedHTTP: allowed)?.absoluteString
}
check("AudiobookBay's after-sign-in page opens over HTTPS",
      up("http://audiobookbay.lu/member/users") == "https://audiobookbay.lu/member/users")
check("the path and query are kept", up("http://example.org/a/b?q=1&p=2#x") == "https://example.org/a/b?q=1&p=2#x")
check("an explicit port 80 is dropped with the scheme", up("http://example.org:80/x") == "https://example.org/x")
check("an HTTPS page is left alone", up("https://example.org/") == nil)
check("a form posted to plain HTTP is not resent without its data", up("http://example.org/login", "POST") == nil)
check("a host the build allows plain HTTP keeps it", up("http://nas.example/x") == nil)
check("an IP address keeps plain HTTP", up("http://198.51.100.10/") == nil && up("http://192.0.2.9:8080/") == nil)
check("a local name keeps plain HTTP", up("http://printer.local/") == nil && up("http://router/") == nil)
check("a magnet is not a web page", up("magnet:?xt=urn:btih:abc") == nil)

print(failures == 0 ? "\nbrowser: all passed" : "\nbrowser: \(failures) FAILED")
exit(failures == 0 ? 0 : 1)
