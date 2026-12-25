import Foundation

/// The arrival pages' words and odds. Their texts live in `arrivalTexts`, not `allTexts`: this is where
/// the NAS is allowed to say that a title that left can return.
@MainActor func arrivalTests() async {
    // The odds of coming back (extraction: odds(), base 97).
    func link(_ removed: String = "", _ seeders: Int? = 5) -> ArrLink {
        ArrLink(id: "made-up-id", infohash: "0102030405060708090a0b0c0d0e0f1020304050", name: "Example Movie (2020) [1080p]",
                size: 4_300_000_000, seeders: seeders, checked: "", covers: "all", status: "alive", match: "exact",
                how: "original-download", used: true, chosen: "", removed: removed, list: "", place: 0, fake: "")
    }
    // The odds from what GET /v1/nfo/links says, where `order` already holds only usable links.
    func units(_ pairs: [(String, Int)]) -> [NasLinkUnit] { pairs.map { NasLinkUnit(unit: $0.0, file: "", order: Array(repeating: "made-up-id", count: $0.1)) } }
    check("odds, all links well", ArrOdds.certainty(links: [link(), link(), link()], partLinkCounts: ["/queue/Media": 3]) == 97)
    check("odds, a link put aside", ArrOdds.certainty(links: [link(), link(), link("2026-12-01")], partLinkCounts: ["/queue/Media": 3]) == 96)
    check("odds, a part left short", ArrOdds.certainty(links: [link(), link()], partLinkCounts: ["S01": 1]) == 85)
    check("odds, and floored at nothing", ArrOdds.certainty(links: [], partLinkCounts: ["a": 0, "b": 0, "c": 0, "d": 0, "e": 0, "f": 0, "g": 0, "h": 0, "i": 0, "j": 0]) == 0)
    check("odds, under the safe line", ArrOdds.certainty(links: [link(), link()], partLinkCounts: ["S01": 1]) < ArrOdds.safe)
    check("odds, from the links answer", ArrOdds.certainty(NasLinks(links: [link(), link()], units: units([("", 2), ("S01", 1)]))) == 85)
    // The working count, as the NAS's usable() counts it: alive or unchecked, and not put aside.
    let dead = ArrLink(id: "made-up-id", infohash: "0102030405060708090a0b0c0d0e0f1020304050", name: "Example Movie (2020) [1080p]",
                       size: 4_300_000_000, seeders: 5, checked: "", covers: "all", status: "abandoned", match: "exact",
                       how: "original-download", used: true, chosen: "", removed: "", list: "", place: 0, fake: "")
    check("links that work, and the ones that don't", NasLinks(links: [link(), link("2026-12-01"), dead], units: []).working == 1)

    // The quality bars, as the NAS's bars.py keeps them.
    check("bars", ArrBars.movie == 90 && ArrBars.season == 95 && ArrBars.episode == 97)

    // The last-legs reading.
    check("last legs, one link alive", ArrLever.isLastLegs(linksLeft: 1, underBar: false, faded: false))
    check("last legs, under its bar", ArrLever.isLastLegs(linksLeft: 3, underBar: true, faded: false))
    check("last legs, seeders gone", ArrLever.isLastLegs(linksLeft: 3, underBar: false, faded: true))
    check("not last legs", !ArrLever.isLastLegs(linksLeft: 3, underBar: false, faded: false))

    // The one action a title on its way gets (extraction: lever()).
    check("a new one is kept", ArrLever.kinds(state: "new", isNew: true, workingLinks: 2) == [.keep])
    check("a kept one only stops being kept", ArrLever.kinds(state: "staying", isNew: true, workingLinks: 2) == [.stopKeeping])
    check("one downloading can only be stopped", ArrLever.kinds(state: "downloading", isNew: false, workingLinks: 2) == [.stop])
    check("one with nothing working is looked for again", ArrLever.kinds(state: "", isNew: false, workingLinks: 0) == [.lookAgain, .stop])
    check("one with links working is fetched", ArrLever.kinds(state: "", isNew: false, workingLinks: 2) == [.getItNow])

    // The lines.
    check("one working link", NasWords.arrivalLinks(1) == "1 working link")
    check("working links", NasWords.arrivalLinks(3) == "3 working links")
    check("no certainty, the NAS answered or not", NasWords.arrivalLinksNone(answered: true) == "No links work any more"
          && NasWords.arrivalLinksNone(answered: false) == "The NAS hasn't answered about links")
    check("the ring's unknown, the same two states", NasWords.arrivalRingUnknown(answered: true) == "Nothing can come back yet"
          && NasWords.arrivalRingUnknown(answered: false) == "The NAS hasn't answered about links")
    check("a ring says its certainty", NasWords.arrivalRing(96) == "Can come back: 96% sure")
    check("what a round of asking turned up", NasWords.arrivalFound(3) == "Found 3 more")
    check("looking", NasWords.arrivalLooking == "Looking for links")
    check("nothing found yet", NasWords.arrivalNoneYet == "None yet")
    check("unhealthy to leave", NasWords.arrivalUnhealthy == "Unhealthy to leave")
    check("checked yesterday", NasWords.arrivalCheckedYesterday == "Checked yesterday")
    check("checked just now", NasWords.arrivalCheckedJustNow == "Checked just now")
    let newer = NasWords.arrivalNewVersion("season 2")
    check("a new version's line", newer.contains("season 2") && newer.contains("stays in Plex"))
    let tab = NasWords.arrivalOffloaded
    check("the Offloaded tab says how one returns", tab.contains("Bring one back") && tab.contains("comes back for good"))

    // The Incoming column, and the Get a title dialog (extraction: the dialog's empty states).
    let back = try! JSONDecoder().decode(ArrItem.self, from: Data(#"{"path":"/queue/Media/Example Movie (2020)","title":"Example Movie (2020)","year":2020,"type":"movie","days_since_play":12,"health":"One link still strong","state":"last-legs"}"#.utf8))
    check("the column's heading and its button", NasWords.incoming == "Incoming" && NasWords.getTitleAction(film: false) == "Get a Show\u{2026}")
    check("a row on its way says so", NasWords.incomingState("arriving") == "On its way")
    check("a row says when it was last watched", NasWords.incomingRow(back).contains("12 days"))
    check("the dialog's head and sentence", NasWords.getTitleHead(film: true) == "Get a Movie" && NasWords.getTitleText(film: false).contains("Search for any show"))
    check("the dialog's empty states", NasWords.nothingOffloaded(film: true).contains("None of your movies") && NasWords.nothingByName(film: false) == "No show by that name.")

    arrivalTexts += [NasWords.arrivalWorking, NasWords.arrivalUnhealthy, NasWords.arrivalNoneYet, NasWords.arrivalLooking,
                     NasWords.arrivalCheckedYesterday, NasWords.arrivalCheckedJustNow, NasWords.arrivalStaysUntilHere,
                     NasWords.arrivalOffloaded, NasWords.arrivalLinks(1), NasWords.arrivalLinks(3), NasWords.arrivalRing(96),
                     NasWords.arrivalLinksNone(answered: true), NasWords.arrivalLinksNone(answered: false),
                     NasWords.arrivalRingUnknown(answered: true), NasWords.arrivalRingUnknown(answered: false),
                     NasWords.arrivalFound(3), newer, tab,
                     NasWords.incoming, NasWords.getTitleAction(film: true), NasWords.nothingIncoming(film: true),
                     NasWords.nothingIncoming(film: false), NasWords.incomingState("arriving"), NasWords.incomingRow(back),
                     NasWords.getTitleHead(film: true), NasWords.getTitleHead(film: false),
                     NasWords.getTitleText(film: true), NasWords.getTitleText(film: false),
                     NasWords.getTitleField, NasWords.offloadedSection, NasWords.newSection, NasWords.youHaveIt,
                     NasWords.nothingOffloaded(film: true), NasWords.nothingOffloaded(film: false),
                     NasWords.nothingByName(film: true), NasWords.nothingByName(film: false),
                     NasWords.nothingElse, NasWords.searchUnanswered, NasWords.thenIt, NasWords.thenVisiting, NasWords.thenStaying]
}