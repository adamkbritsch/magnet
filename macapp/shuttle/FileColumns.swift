import SwiftUI

/// How wide the list's columns are. The names take what the others leave; the others keep the width they are given.
enum FileColumns {
    static let ideal: [String: CGFloat] = ["Name": 240, "Size": 58, "Category": 92, "Type": 110, "Changed": 60]
    static let least: [String: CGFloat] = ["Name": 92, "Size": 46, "Type": 60, "Changed": 53]
    /// Between two columns, and what the system's list leaves beside a row's text at both ends.
    static let gap: CGFloat = 10, side: CGFloat = 16
    static let head: CGFloat = 28, row: CGFloat = 28
    /// A side narrower than this has no room for the dates: the names would be cut to a few letters.
    static let narrow: CGFloat = 400

    /// The first is the name's. When it is tight the others give way, each by its part of what it can spare.
    static func share(_ room: CGFloat, wanted: [CGFloat], least: [CGFloat]) -> [CGFloat] {
        let spare = zip(wanted, least).dropFirst().map { max(0, $0 - $1) }, all = spare.reduce(0, +)
        let short = max(0, least[0] + zip(wanted, least).dropFirst().reduce(0) { $0 + max($1.0, $1.1) } - room)
        let part = all > 0 ? min(1, short / all) : 0
        let others = zip(least.dropFirst(), spare).map { $0 + $1 * (1 - part) }
        return [max(least[0], room - others.reduce(0, +))] + others
    }
}

/// What SwiftUI's Table has no words for: less room between the columns, column heads on the page's own ground, and
/// the widths above. It finds the system's list it lies behind; without one it does nothing.
struct ColumnFit: NSViewRepresentable {
    /// The widths the owner has dragged are saved under it.
    let key: String
    /// Changes when the columns do.
    let columns: Int

    func makeNSView(context: Context) -> Fitter { Fitter() }
    func updateNSView(_ view: Fitter, context: Context) { view.key = key; view.fitSoon() }

    final class Fitter: NSView {
        var key = ""
        private weak var table: NSTableView?
        private var resized: NSObjectProtocol?
        private var waiting = false, fitting = false

        override func setFrameSize(_ size: NSSize) { super.setFrameSize(size); fitSoon() }
        override func viewDidMoveToWindow() { super.viewDidMoveToWindow(); fitSoon() }
        deinit { resized.map(NotificationCenter.default.removeObserver) }

        /// A turn later: SwiftUI may be in the middle of laying the list out.
        func fitSoon() {
            guard !waiting else { return }
            waiting = true
            DispatchQueue.main.async { [weak self] in self?.waiting = false; self?.fit() }
        }

        private func fit() {
            guard window != nil, let table = table ?? find(), let room = table.enclosingScrollView?.contentView.bounds.width, room > 0 else { return }
            // While a column is being dragged the others stay where they are.
            guard (table.headerView?.resizedColumn ?? -1) < 0 else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { [weak self] in self?.fitSoon() }
                return
            }
            let shown = table.tableColumns.filter { !$0.isHidden }
            guard shown.count > 1 else { return }
            let kept = UserDefaults.standard.dictionary(forKey: key) as? [String: Double] ?? [:]
            let widths = FileColumns.share(room - 2 * FileColumns.side - CGFloat(shown.count - 1) * FileColumns.gap,
                                           wanted: shown.map { c in min(c.maxWidth, kept[c.title].map { CGFloat($0) } ?? FileColumns.ideal[c.title] ?? c.width) },
                                           least: shown.map(\.minWidth))
            fitting = true
            for (c, w) in zip(shown, widths) where abs(c.width - w) > 0.5 { c.width = w }
            fitting = false
        }

        private func find() -> NSTableView? {
            guard let table = NSTableView.near(self) else { return nil }
            self.table = table
            table.intercellSpacing.width = FileColumns.gap
            table.columnAutoresizingStyle = .firstColumnOnlyAutoresizingStyle
            if let heads = table.headerView, let clip = heads.superview {
                // Opaque: the rows scroll under it.
                let ground = NSBox(frame: NSRect(x: -100, y: 0, width: 5000, height: heads.frame.height))
                (ground.boxType, ground.borderWidth, ground.fillColor) = (.custom, 0, Theme.surfaceNS)
                clip.addSubview(ground, positioned: .below, relativeTo: heads)
            }
            resized = NotificationCenter.default.addObserver(forName: table is NSOutlineView ? NSOutlineView.columnDidResizeNotification : NSTableView.columnDidResizeNotification, object: table, queue: nil) { [weak self] note in
                guard let self, !self.fitting else { return }
                // By hand: that is its width from now on. By SwiftUI, which shares out the room its own way: again.
                if let i = table.headerView?.resizedColumn, i > 0, note.userInfo?["NSTableColumn"] as? NSTableColumn === table.tableColumns[i] {
                    let c = table.tableColumns[i]
                    var kept = UserDefaults.standard.dictionary(forKey: self.key) ?? [:]
                    kept[c.title] = Double(c.width)
                    UserDefaults.standard.set(kept, forKey: self.key)
                }
                self.fitSoon()
            }
            return table
        }
    }
}

extension NSTableView {
    /// The list a view lies behind: walks up from it and looks through each of its parents, so that it is this one and
    /// not whichever comes first in the window.
    static func near(_ view: NSView) -> NSTableView? {
        func inside(_ v: NSView) -> NSTableView? { (v as? NSTableView) ?? v.subviews.lazy.compactMap(inside).first }
        var node: NSView? = view
        for _ in 0..<8 {
            guard let v = node else { return nil }
            if let found = inside(v) { return found }
            node = v.superview
        }
        return nil
    }
}

/// A row's symbol and name. The name gives way, never its ending: a file's kind and a folder's year stay in sight.
struct NameCell: View {
    let entry: Entry
    /// On a chosen row the ground is blue itself.
    @Environment(\.backgroundProminence) private var ground

    init(_ entry: Entry) { self.entry = entry }

    static func parts(_ e: Entry) -> (stem: String, ending: String) {
        let name = e.name
        let cut: Range<String.Index>? = e.isDir
            ? name.range(of: #" \((19|20)\d{2}\)$"#, options: .regularExpression)
            : name.range(of: #"\.[A-Za-z0-9]{1,8}$"#, options: .regularExpression)
        guard let cut, cut.lowerBound > name.startIndex else { return (name, "") }
        return (String(name[..<cut.lowerBound]), String(name[cut]))
    }

    var body: some View {
        let up = entry.name == "..", (stem, ending) = Self.parts(entry)
        HStack(spacing: 8) {
            Image(systemName: up ? "arrow.up" : entry.symbol).font(.system(size: 11.5)).frame(width: 14)
                .foregroundStyle(ground == .increased ? Color.primary : entry.isDir && !up ? Theme.accent : Ink.faint)
            HStack(spacing: 0) {
                Text(stem).lineLimit(1).truncationMode(.tail)
                if !ending.isEmpty { Text(ending).opacity(entry.isDir ? 1 : 0.62).fixedSize() }
            }
            .font(.system(size: 12.5))
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(up ? "Enclosing folder" : entry.name + (entry.isDir ? ", folder" : ""))
    }
}
