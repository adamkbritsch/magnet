import SwiftUI

/// How Files is divided: two sides, under them the line that says what is sent where, under that the transfers.
/// A side is its heading, its folders and its list.
enum FilesLayout {
    static let head: CGFloat = 76, send: CGFloat = 56, footer: CGFloat = 27, tabs: CGFloat = 40
    /// The names the dividers' places are saved under: the page, its two sides, the left side, the right side.
    static let keys = ["files.rows", "files.sides", "files.left", "files.right"]
    /// Which part of a side its folders are, and which part of the page the transfers are.
    static let tree = 1, queue = 2
    /// The room beside a side's text: more at the window's edge than at the line between the sides.
    static let edge: CGFloat = 24, inner: CGFloat = 14
    private static let queueSeed: CGFloat = 170

    static func insets(left: Bool) -> EdgeInsets {
        EdgeInsets(top: 0, leading: left ? edge : inner, bottom: 0, trailing: left ? inner : edge)
    }

    static func page(left: SplitNode, right: SplitNode, send line: some View, queue: some View) -> SplitNode {
        let half = SplitPaneSpec(min: ShuttleTheme.paneMinWidth, holdingPriority: ShuttleTheme.Hold.absorbs)
        return .split(axis: .rows, key: keys[0], children: [
            SplitChild(SplitPaneSpec(min: ShuttleTheme.browseMin, holdingPriority: ShuttleTheme.Hold.absorbs),
                       .split(axis: .columns, key: keys[1], children: [SplitChild(half, left), SplitChild(half, right)])),
            SplitChild(SplitPaneSpec(min: send, max: send, holdingPriority: ShuttleTheme.Hold.holdsFirmly, seed: send)) {
                // As high as its part: a view with a height of its own would set the part's.
                line.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).background(Theme.surface)
            },
            SplitChild(SplitPaneSpec(min: ShuttleTheme.queueMin, canCollapse: true, holdingPriority: ShuttleTheme.Hold.holdsFirmly,
                                     seed: queueSeed)) { queue },
        ])
    }

    /// The folders can be hidden but are always one of the parts: SplitTree updates them by their place.
    static func side(_ key: String, head heading: some View, tree: some View, list: some View) -> SplitNode {
        .split(axis: .rows, key: key, children: [
            SplitChild(SplitPaneSpec(min: head, max: head, holdingPriority: ShuttleTheme.Hold.holdsFirmly, seed: head)) { heading },
            // Closed at first: reading the seedbox's folders costs seconds, which nobody has asked for yet.
            SplitChild(SplitPaneSpec(min: ShuttleTheme.treeMin, canCollapse: true, holdingPriority: ShuttleTheme.Hold.holds,
                                     startsCollapsed: true, seed: ShuttleTheme.treeSeed)) { tree },
            SplitChild(SplitPaneSpec(min: ShuttleTheme.listMin, holdingPriority: ShuttleTheme.Hold.absorbs)) { list },
        ])
    }
}
