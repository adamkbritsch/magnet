import Foundation

// The pages about what is on the NAS, against a stand-in for its service. Every page has its own file here.

var failures = 0
@MainActor func check(_ name: String, _ cond: Bool, _ detail: @autoclosure () -> String = "") {
    if cond { print("  PASS  \(name)") } else { failures += 1; print("  FAIL  \(name)   \(detail())") }
}

/// Every text a page can show, for the checks over all of them. Each page's tests add theirs.
var allTexts: [String] = []

await storeTests()
await lateTests()
await clientTests()
await wordsTests()
await libraryTests()
await titleTests()
await departuresTests()
await storageTests()
await activityTests()
await aiSettingsTests()
await leaveTests()
await keyTests()
await blockTests()

let hints = allTexts.filter { $0.range(of: "come back|bring|link", options: [.regularExpression, .caseInsensitive]) != nil }
check("no text says that a title can come back", !allTexts.isEmpty && hints.isEmpty, hints.joined(separator: " | "))

print(failures == 0 ? "ALL PASS" : "\(failures) FAILED")
exit(failures == 0 ? 0 : 1)
