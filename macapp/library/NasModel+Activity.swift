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
        await change([.message], no: "Your AI\u{2019}s message is still there", open: ("your AI\u{2019}s message is closed", {
            self.waits(message) ? nil : .good("Your AI\u{2019}s message is closed.")
        })) { nas in
            try await self.unless(["it is answered already", "it is closed already"]) { try await nas.messageDo(["do": "close", "id": message.id]) }
        }
    }

    func answer(_ message: NasMessage, _ words: String) async {
        let arrived = await change([.message], no: "Your answer didn\u{2019}t arrive", open: ("your answer arrived", {
            self.waits(message) ? nil : .good("Your answer arrived.")
        })) { nas in
            try await self.unless(["it is answered already"]) { try await nas.messageDo(["do": "answer", "id": message.id, "answer": words]) }
        }
        if arrived, asking == .message(message) { asking = nil }
    }

    /// Whether the NAS still waits for a word about it.
    func waits(_ message: NasMessage) -> Bool { writing?.message?.id == message.id }

    /// A no that says that it is done already is none.
    private func unless(_ done: [String], _ call: () async throws -> Void) async throws {
        do { try await call() } catch where done.contains(error.localizedDescription) {}
    }

    private func titles(for about: NasMessage.About) -> [NasTitle] {
        titles?.filter { ($0.kind, $0.title, $0.year) == (about.kind, about.title, about.year) } ?? []
    }

    /// The title a message is about. With two editions of it there, nobody knows which.
    func title(for about: NasMessage.About) -> NasTitle? {
        let all = titles(for: about)
        return all.count == 1 ? all[0] : nil
    }

    /// Whose picture it shows: any edition's.
    func picture(for about: NasMessage.About) -> NasTitle? { titles(for: about).first }

    // MARK: Run Now

    /// What the NAS does next.
    var jobs: [NextJob] { ActivityDays.next(decider, writing, trash, canLeave: canLeave) }

    func run(_ lever: NextLever) async {
        switch lever {
        case .runRows:
            let next = decider?.rows.next
            await change([.decider], no: "The rows weren\u{2019}t ordered", open: ("your rows are being ordered", {
                self.decider.map { $0.rows.running || $0.rows.next != next } == true ? .good("Your rows are being ordered.") : nil
            })) { try await $0.runRows() }
        case .runChoose:
            let next = decider?.choose.next
            await change([.decider], no: "Nothing was chosen", open: ("your AI is choosing", {
                self.decider.map { $0.choose.running || $0.choose.next != next } == true ? .good("Your AI is choosing.") : nil
            })) { try await $0.runChoose() }
        case .runMessage:
            let last = writing?.message?.id
            await change([.message], no: "Your AI wasn\u{2019}t asked", open: ("your AI was asked", {
                self.writing.map { $0.running || $0.message.map { $0.id != last } == true } == true ? .good("Your AI was asked.") : nil
            })) { try await $0.messageDo(["do": "now"]) }
        }
    }
}
