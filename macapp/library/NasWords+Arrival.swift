import Foundation

/// The arrival lines. Unlike the rest of NasWords, these are allowed to say that a title that left can return.
extension NasWords {
    static let arrivalWorking = "Working"
    static let arrivalUnhealthy = "Unhealthy to leave"
    static let arrivalNoneYet = "None yet"
    static let arrivalLooking = "Looking for links"
    static let arrivalCheckedYesterday = "Checked yesterday"
    static let arrivalCheckedJustNow = "Checked just now"
    static let arrivalStaysUntilHere = "What you have stays in Plex until it's here."

    /// The line over the Offloaded tab.
    static let arrivalOffloaded = "Off the NAS for now. Bring one back whenever you want, or drag it onto Staying so it comes back for good."

    static func arrivalLinks(_ n: Int) -> String { n == 1 ? "1 working link" : "\(n) working links" }

    /// The ring over the name, with the certainty it is sure of. This and its test are why it is spelled with the
    /// arrival's own words: over every other page's text the same phrase would be a leak.
    static func arrivalRing(_ pct: Int) -> String { "Can come back: \(pct)% sure" }

    /// What stands where the working-links line would be when there is no certainty to show: the NAS hasn't answered
    /// about links (`answered` false), or nothing it answered with works.
    static func arrivalLinksNone(answered: Bool) -> String {
        answered ? "No links work any more" : "The NAS hasn't answered about links"
    }

    /// What the ring says when it has no certainty to show, for VoiceOver. The same two states as `arrivalLinksNone`.
    static func arrivalRingUnknown(answered: Bool) -> String {
        answered ? "Nothing can come back yet" : "The NAS hasn't answered about links"
    }

    /// What a round of asking for more links turned up.
    static func arrivalFound(_ n: Int) -> String { "Found \(n) more" }

    /// The line about a part a newer version is on its way for.
    static func arrivalNewVersion(_ part: String) -> String {
        "A new version of \(part) is downloading. " + arrivalStaysUntilHere
    }
}