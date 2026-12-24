import AppKit
import SwiftUI

// What a key does in a dialog, with real key events in a window that is never ordered in.

@MainActor private func press(_ code: UInt16, _ characters: String, typing: Bool, in view: some View) async -> Bool {
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 640, height: 640), styleMask: [.titled], backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    let host = NSHostingView(rootView: view.frame(width: 640, height: 640))
    window.contentView = host
    func settle() async { for _ in 0..<6 { host.layoutSubtreeIfNeeded(); try? await Task.sleep(for: .milliseconds(30)) } }
    func field(_ v: NSView) -> NSTextField? { (v as? NSTextField).flatMap { $0.isEditable ? $0 : nil } ?? v.subviews.lazy.compactMap(field).first }
    await settle()
    let there = typing ? field(host).map(window.makeFirstResponder) == true && window.firstResponder is NSTextView : window.makeFirstResponder(nil)
    await settle()      // until SwiftUI knows where the keyboard is
    let key = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                               context: nil, characters: characters, charactersIgnoringModifiers: characters, isARepeat: false, keyCode: code)!
    window.sendEvent(key)
    await settle()
    return there
}

@MainActor func keyTests() async {
    print("keys")
    _ = NSApplication.shared
    let fake = Fake()
    fake.titles = [Made.title("Example Movie", stays: false), Made.title("Another Example", stays: false)]
    let model = NasModel { fake }
    model.settles = .zero
    await model.refresh(Set(NasPart.allCases))
    var closed = 0
    let dialog = ChooseDialog(model: model, film: true, leave: true) { closed += 1 }
    let field = await press(53, "\u{1b}", typing: true, in: dialog)
    check("Escape closes a dialog while the keyboard is in its field, once", field && closed == 1, "field \(field), closed \(closed)")
    closed = 0
    _ = await press(53, "\u{1b}", typing: false, in: dialog)
    check("and it does so when it is not", closed == 1, "closed \(closed)")
}
