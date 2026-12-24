import SwiftUI

@MainActor func drawStrip() async {
    await draw("strip", height: 260) {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 23) {
                StripTab(title: "Files", symbol: "folder", on: false) {}
                ForEach(AutoPane.allCases) { StripTab(title: $0.title, symbol: $0.symbol, needs: $0 == .departures ? 2 : 0, on: $0 == .departures) {} }
                Spacer(minLength: 0)
                StripTab(title: "Pause", symbol: "pause.fill", on: false) {}
            }
            .padding(.horizontal, 24).frame(height: 35).background(Theme.chrome)
            Rule()
            NoticeLine(symbol: "pause.circle", text: "Automatic is paused.", tint: Theme.orange, action: ("Resume", {}))
            VStack(alignment: .leading, spacing: 0) {
                PageHeading(title: "Movies", note: "43 GB") { PlainAction("Move a Movie\u{2026}") {} }
                KeyRow(key: "Space", rule: Theme.border) { Text("43 GB on Disk3") } actions: { PlainAction("Keep") {} }
                KeyRow(key: "Goal") { Text("90%") } actions: { Steps(of: "goal for Disk3", up: {}, down: {}) }
                HStack { Toggle("Ask me before offloading", isOn: .constant(true)).toggleStyle(NasSwitch()); Spacer(); SolidButton("Offload 3 Titles") {} }
            }
            .padding(.horizontal, 24).padding(.top, 14)
            Spacer(minLength: 0)
        }
    }
}
