import Foundation

extension NasModel {
    // MARK: What the AI wrote

    /// A message nobody has seen yet, while no other dialog is open or about to.
    var unseen: NasMessage? {
        guard asking == nil, wondering == 0, let message = writing?.message, message.seen == nil, message.id != shownMessage else { return nil }
        return message
    }

    func openUnseen() async {
        guard let message = unseen else { return }
        shownMessage = message.id
        asking = .message(message)
        // When this doesn't arrive, the strip goes on counting it. That is all there is to say.
        try? await service()?.messageDo(["do": "seen", "id": message.id])
        await refresh([.message])
    }

    func close(_ message: NasMessage) async {
        if asking == .message(message) { asking = nil }
        await change([.message], no: "Your AI\u{2019}s message is still there") { try await $0.messageDo(["do": "close", "id": message.id]) }
    }

    func answer(_ message: NasMessage, _ words: String) async {
        let arrived = await change([.message], no: "Your answer didn\u{2019}t arrive") {
            try await $0.messageDo(["do": "answer", "id": message.id, "answer": words])
        }
        if arrived, asking == .message(message) { asking = nil }
    }

    func title(for about: NasMessage.About) -> NasTitle? {
        titles?.first { ($0.kind, $0.title, $0.year) == (about.kind, about.title, about.year) }
    }

    // MARK: Run Now

    func run(_ lever: NextLever) async {
        switch lever {
        case .runRows: await change([.decider], no: "The rows weren\u{2019}t ordered") { try await $0.runRows() }
        case .runChoose: await change([.decider], no: "Nothing was chosen") { try await $0.runChoose() }
        case .runMessage: await change([.message], no: "Your AI wasn\u{2019}t asked") { try await $0.messageDo(["do": "now"]) }
        }
    }
}
