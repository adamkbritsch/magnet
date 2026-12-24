import Foundation

extension FilesHooks {
    /// Answers Files' questions about the NAS's titles from the store behind the Library page. `closeShow`: a show's own page lies over a title's.
    @MainActor static func connect(nas: NasModel, closeShow: @escaping @MainActor () -> Void) {
        nas.took = { FileTags.took($0.id, film: $0.film, stays: $1) }
        nasTitle = { [weak nas] path in
            guard let nas, nas.service() != nil else { return nil }
            return nas.title(in: path).map { NasEntry(id: $0.id, film: $0.film, stays: $0.stays, made: $0.made, split: $0.folders.count > 1) }
        }
        showNasTitle = { [weak nas] path in
            guard let nas, let title = nas.title(in: path) else { return }
            closeShow()
            // What was said last may be about another title.
            nas.said = nil
            nas.open = NasOpen(id: title.id, back: "Files")
        }
        canMoveNasTitle = { [weak nas] path in
            guard let nas, let service = nas.service(), let title = nas.title(in: path) else { return nil }
            // One that waits for the Trash is busy, but staying takes that back; the NAS says no once it has begun.
            if !title.stays, nas.trash?.items.contains(where: { $0.state == "moving" && title.folders.contains($0.from) }) == true { return "" }
            do { return try await service.page(title.id).move?.why } catch {
                return (error as? AutoClientError)?.status == 404 ? nil : error.localizedDescription
            }
        }
        keepNasTitle = { [weak nas] path, stays in
            guard let nas, let title = nas.title(in: path), let said = await nas.move(title, stays: stays) else {
                return NasKept(said: "\((path as NSString).lastPathComponent) isn\u{2019}t in the NAS\u{2019}s library now, so it wasn\u{2019}t moved", done: false)
            }
            return NasKept(said: said.text, done: !said.bad)
        }
    }
}
