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

print(failures == 0 ? "\nbrowser: all passed" : "\nbrowser: \(failures) FAILED")
exit(failures == 0 ? 0 : 1)
