import Foundation
import Network

/// A web server on this Mac that gives back what `answer` says, once per connection.
final class LocalServer: @unchecked Sendable {
    private let listener: NWListener
    private let lock = NSLock()
    private var _seen: [String] = []
    var seen: [String] { lock.withLock { _seen } }

    init(_ answer: @escaping @Sendable (String) -> String) throws {
        listener = try NWListener(using: .tcp, on: .any)
        listener.newConnectionHandler = { [weak self] c in
            c.start(queue: .global())
            self?.read(c, Data(), answer)
        }
    }

    private func read(_ c: NWConnection, _ sofar: Data, _ answer: @escaping @Sendable (String) -> String) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 65_536) { [weak self] data, _, done, _ in
            let all = sofar + (data ?? Data())
            let text = String(decoding: all, as: UTF8.self)
            let length = text.range(of: #"(?i)content-length: (\d+)"#, options: .regularExpression)
                .flatMap { Int(text[$0].drop { !$0.isNumber }) } ?? 0
            guard let end = text.range(of: "\r\n\r\n"), text[end.upperBound...].utf8.count >= length || done else {
                if !done { self?.read(c, all, answer) }
                return
            }
            self?.lock.withLock { self?._seen.append(text) }
            c.send(content: Data(answer(text).utf8), completion: .contentProcessed { _ in c.cancel() })
        }
    }

    func start() async -> URL {
        await withCheckedContinuation { go in
            listener.stateUpdateHandler = { state in if case .ready = state { go.resume() } }
            listener.start(queue: .global())
        }
        listener.stateUpdateHandler = nil
        return URL(string: "http://127.0.0.1:\(listener.port!.rawValue)")!
    }

    func stop() { listener.cancel() }

    static func reply(_ status: String, _ body: String, _ headers: String...) -> String {
        "HTTP/1.1 \(status)\r\n" + (headers + ["Content-Length: \(body.utf8.count)", "Connection: close"]).joined(separator: "\r\n") + "\r\n\r\n" + body
    }
}

@MainActor func clientTests() async {
    let server = try! LocalServer { asked in
        let first = asked.prefix { $0 != "\r" }
        if first.hasPrefix("GET /v1/titles") {
            return asked.contains("If-None-Match: \"one\"") ? LocalServer.reply("304 Not Modified", "", "ETag: \"one\"")
                : LocalServer.reply("200 OK", #"{"titles":[],"reading":false}"#, "ETag: \"one\"")
        }
        if first.hasPrefix("PUT /v1/decider/key") { return LocalServer.reply("307 Temporary Redirect", "", "Location: /elsewhere") }
        if first.hasPrefix("POST /v1/decider/test") { return LocalServer.reply("202 Accepted", #"{"running":true}"#) }
        if first.hasPrefix("GET /v1/nfo/links") {
            return LocalServer.reply("200 OK", #"{"target":"/queue/Disk3/Movies/Example Movie (2020)","links":[{"id":"made-up-id","#
                                     + #""infohash":"0102030405060708090a0b0c0d0e0f1020304050","name":"Example Movie (2020) [1080p]","size":4300000000,"seeders":5,"checked":"","#
                                     + #""covers":"all","status":"alive","match":"exact","how":"original-download","used":true,"chosen":"","removed":"","list":"","place":0,"fake":""}],"#
                                     + #""units":[{"unit":"","file":"","order":["made-up-id"]}],"seen":"","saving":false,"again":false}"#)
        }
        if first.hasPrefix("GET /v1/decider ") {
            return LocalServer.reply("200 OK", #"{"rows":{"on":false,"running":false,"next":null},"choose":{"stage":"off","limit":"off","running":false,"next":null},"#
                                     + #""connection":null,"tokens":{"month":"2026-12","used":0,"limit":0},"keys":true}"#)
        }
        return LocalServer.reply("404 Not Found", #"{"error":"no such endpoint"}"#)
    }
    let client = AutoClient(base: await server.start(), token: "made-up")
    defer { server.stop() }

    do {
        let first = try await client.titles(since: nil)
        check("the list comes with its tag", first?.tag == "\"one\"" && first?.list.titles.isEmpty == true)
        let again = try await client.titles(since: "\"one\"")
        check("asked with it, an unchanged list is no list", again == nil)
    } catch { check("the list is read", false, "\(error)") }
    check("the token goes along", server.seen.allSatisfy { $0.contains("Authorization: Bearer made-up") })
    do {
        _ = try await client.week()
        check("a route the NAS doesn't have is a 404", false)
    } catch { check("a route the NAS doesn't have is a 404", (error as? AutoClientError)?.status == 404, "\(error)") }

    do {
        _ = try await client.setKey("sk-made-up", for: "https://ai.example.com/v1")
        check("the key follows no redirect", false)
    } catch {
        check("the key follows no redirect", !server.seen.contains { $0.contains("/elsewhere") }, "\(server.seen.count)")
        check("and isn't in the error", !"\(error) \(error.localizedDescription)".contains("sk-made-up"))
    }
    do {
        try await client.testAI()
        check("a look says whether a key may be sent", try await client.decider().keys == true)
    } catch { check("a look says whether a key may be sent", false, "\(error)") }
    _ = try? await client.setWords("Nothing sad", was: "Only Westerns")
    check("the owner's lines go with the ones they were made of", server.seen.last.map { $0.hasPrefix("PUT /v1/decider/words") && $0.contains(#""text":"Nothing sad""#)
        && $0.contains(#""was":"Only Westerns""#) } == true)
    _ = try? await client.keep(Made.title("Example Movie"), false)
    check("keep names the folder and the title", server.seen.last.map { $0.hasPrefix("POST /v1/decider/keep") && $0.contains(#""title":"Example Movie""#)
        && $0.contains(#""keep":false"#) } == true)
    _ = try? await client.page("/queue/Disk3/Movies/Example Movie & More (2020)")
    check("a folder's name is written so that it arrives whole", server.seen.last?.hasPrefix("GET /v1/title?id=/queue/Disk3/Movies/Example%20Movie%20%26%20More%20(2020) ") == true,
          server.seen.last.map { String($0.prefix(120)) } ?? "")
    do {
        let got = try await client.links("/queue/Disk3/Movies/Example Movie (2020)")
        check("links come with their unit and what works", got.links.count == 1 && got.working == 1)
        check("links ask for the folder whole", server.seen.last?.hasPrefix("GET /v1/nfo/links?target=/queue/Disk3/Movies/Example%20Movie%20(2020) ") == true,
              server.seen.last.map { String($0.prefix(120)) } ?? "")
    } catch { check("links come with their unit and what works", false, "\(error)") }
}
