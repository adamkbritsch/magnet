import SwiftUI

@MainActor func drawLibrary() async {
    func page(_ tab: LibraryTab, _ change: (Fake) -> Void = { _ in }) async -> (fake: Fake, model: NasModel) {
        let it = await stocked(change)
        it.model.libraryTab = tab
        return it
    }
    let all = await page(.all)
    await draw("library-all") { LibraryView(model: all.model) }
    let staying = await page(.staying)
    await draw("library-staying") { LibraryView(model: staying.model) }
    let visiting = await page(.visiting)
    await draw("library-visiting", mouse: CGPoint(x: 220, y: 260)) { LibraryView(model: visiting.model) }
    let offloaded = await page(.offloaded)
    await draw("library-offloaded") { LibraryView(model: offloaded.model) }
    await draw("library-offloaded-narrow", width: 740) { LibraryView(model: offloaded.model) }
    for (name, gone) in zip(["gone-film", "gone-show"], offloaded.model.gone) {
        await draw(name) { GoneView(model: offloaded.model, open: NasOpen(id: NasWords.id(gone), back: "Library", gone: gone), gone: gone) }
    }
    let shut = await page(.visiting) { $0.trashNow = NasTrash(days: 30, off: "a Plex library reads the folder the Trash is in", items: []) }
    await draw("library-shut") { LibraryView(model: shut.model) }
    let empty = await page(.visiting) { fake in fake.titles.removeAll { !$0.stays } }
    await draw("library-empty") { LibraryView(model: empty.model) }

    let fake = Fake()
    fake.reading = true
    let reading = NasModel { fake }
    await reading.refresh([.titles])
    await draw("library-reading") { LibraryView(model: reading) }

    let said = await page(.all)
    let movie = said.fake.titles[0]
    said.fake.titles[0] = Made.title(movie.title, year: movie.year, stays: false, keep: said.fake.titles[4].keep, poster: movie.poster)
    await said.model.send(movie, to: .visiting)
    await draw("library-said") { LibraryView(model: said.model) }
}
