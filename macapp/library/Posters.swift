import AppKit

/// The pictures of titles, asked of the NAS service with its token and kept while Magnet runs. The Mac asks
/// Plex for nothing and has no token of it.
@MainActor
final class Posters: ObservableObject {
    static let shared = Posters { AutoClient.current() }

    /// Set by the tool that draws the pages.
    var service: () -> NasService?
    private let cache = NSCache<NSString, NSImage>()
    private var asking: [String: Task<NSImage?, Never>] = [:]
    /// Pictures the NAS said it doesn't have.
    private var missing: Set<String> = []
    private var free = 6
    private var waiting: [CheckedContinuation<Void, Never>] = []

    init(service: @escaping () -> NasService?) {
        self.service = service
        cache.totalCostLimit = 200_000_000
    }

    /// The width to ask for: the smallest one that fills its place.
    nonisolated static func size(_ pixels: Int) -> Int { [160, 320].first { pixels <= $0 } ?? 640 }

    private func name(_ key: String, _ pixels: Int) -> String { "\(key) \(Self.size(pixels))" }

    func kept(_ key: String, pixels: Int) -> NSImage? { key.isEmpty ? nil : cache.object(forKey: name(key, pixels) as NSString) }

    func image(_ key: String, pixels: Int) async -> NSImage? {
        let name = name(key, pixels)
        if key.isEmpty || missing.contains(key) { return nil }
        if let kept = kept(key, pixels: pixels) { return kept }
        if let asked = asking[name] { return await asked.value }
        let task = Task { await fetch(key, Self.size(pixels)) }
        asking[name] = task
        let image = await task.value
        asking[name] = nil
        if let image { cache.setObject(image, forKey: name as NSString, cost: Int(image.size.width * image.size.height) * 4) }
        return image
    }

    private func fetch(_ key: String, _ width: Int) async -> NSImage? {
        if free > 0 { free -= 1 } else { await withCheckedContinuation { waiting.append($0) } }
        defer { if waiting.isEmpty { free += 1 } else { waiting.removeFirst().resume() } }
        do {
            guard let data = try await service()?.picture(key, width: width) else { return nil }
            return NSImage(data: data)
        } catch {
            if (error as? AutoClientError)?.status == 404 { missing.insert(key) }
            return nil
        }
    }
}
