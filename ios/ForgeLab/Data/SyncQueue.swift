import Foundation
import Observation
import SwiftData

/// One thing waiting to reach Prometheus: a session start, an event, a finish or a delete. Kept in SwiftData,
/// so a dropped connection, a server restart or a closed app loses nothing.
@Model
final class Outbox {
    var order: Int
    var sessionId: String
    var kind: String  // start, event, finish, delete
    var payload: Data
    var createdAt: Date
    /// Whose it is: their user id. 0 was queued before the app had users, and is the owner's.
    var person: Int = 0

    init(order: Int, sessionId: String, kind: String, payload: Data, person: Int) {
        (self.order, self.sessionId, self.kind, self.payload, self.createdAt) = (order, sessionId, kind, payload, Date())
        self.person = person
    }
}

/// The calls the queue makes. The real one is `APIUploader`; tests use a fake.
protocol Uploader: Sendable {
    func start(_ body: Schemas.SessionCreate) async throws
    func events(session: String, _ events: [Schemas.EventsIn.EventsPayloadPayload]) async throws
    func finish(session: String, _ body: Schemas.FinishIn) async throws -> Schemas.FinishOut
    func delete(session: String) async throws
}

/// Sends the outbox in order: a session's start, then its events in batches, then its finish.
/// Every event carries a client id, so sending a batch twice never logs anything twice.
/// Only the signed-in person's entries are sent or counted; anyone else's wait for them to come back.
@MainActor @Observable
final class SyncQueue {
    private let context: ModelContext
    private let uploader: @MainActor () -> Uploader?
    private(set) var person: Int
    private(set) var waiting = 0
    private(set) var lastError: String?
    private(set) var dropped = 0
    /// What the server said when a session finished: new bests and next weights.
    private(set) var finished: [String: Schemas.FinishOut] = [:]
    private var flushing = false
    static let batch = 200

    init(context: ModelContext, person: Int = 0, uploader: @escaping @MainActor () -> Uploader?) {
        self.context = context
        self.person = person
        self.uploader = uploader
        count()
    }

    func start(_ body: Schemas.SessionCreate) {
        add(session: body.id ?? "", kind: "start", body)
    }

    func event(session: String, _ event: Schemas.EventsIn.EventsPayloadPayload) {
        add(session: session, kind: "event", event)
    }

    func finish(session: String, _ body: Schemas.FinishIn) {
        add(session: session, kind: "finish", body)
    }

    /// Deletes a session for good. It waits its turn behind whatever else is queued for it, so a session thrown
    /// away with no connection still reaches the server whole and then goes.
    func delete(session: String) {
        add(session: session, kind: "delete", session)
    }

    /// Sessions whose delete hasn't reached the server yet.
    var deleting: Set<String> { Set(queued("delete").map(\.sessionId)) }

    /// Plans whose start hasn't reached the server yet.
    var starting: Set<String> {
        Set(queued("start").compactMap { (try? decode($0.payload) as Schemas.SessionCreate)?.planId })
    }

    private func queued(_ kind: String) -> [Outbox] {
        let person = person
        return (try? context.fetch(FetchDescriptor<Outbox>(predicate: #Predicate { $0.person == person && $0.kind == kind }))) ?? []
    }

    /// Someone else is signed in now (or nobody: 0).
    func switchTo(_ person: Int) {
        guard person != self.person else { return }
        self.person = person
        (lastError, dropped, finished) = (nil, 0, [:])
        count()
    }

    /// Gives entries from before the app had users to the owner.
    func adopt(_ owner: Int) {
        for item in (try? context.fetch(FetchDescriptor<Outbox>(predicate: #Predicate { $0.person == 0 }))) ?? [] { item.person = owner }
        try? context.save()
        if person == 0 { person = owner }
        count()
    }

    /// Sends whatever's waiting. Stops at the first failure that a retry could fix, and tries again next time.
    func flush() async {
        guard !flushing else { return }
        flushing = true
        defer { flushing = false; count() }
        guard let uploader = uploader() else { return }
        let person = person
        while self.person == person, let first = pending(limit: 1).first {
            do {
                switch first.kind {
                case "start":
                    try await uploader.start(try decode(first.payload))
                    remove([first])
                case "finish":
                    let out = try await uploader.finish(session: first.sessionId, try decode(first.payload))
                    if self.person == person { finished[first.sessionId] = out }
                    remove([first])
                case "delete":
                    try await uploader.delete(session: first.sessionId)
                    remove([first])
                default:
                    let items = pending(limit: Self.batch).prefix { $0.kind == "event" && $0.sessionId == first.sessionId }
                    let events: [Schemas.EventsIn.EventsPayloadPayload] = try items.map { try decode($0.payload) }
                    try await uploader.events(session: first.sessionId, events)
                    remove(Array(items))
                }
                if self.person == person { lastError = nil }
            } catch let error as APIError where error.isPermanent {
                // The server turned it down for good; holding it would block everything behind it.
                if self.person != person { remove([first]); return }
                dropped += 1
                lastError = "Prometheus turned down a \(first.kind) (\(describe(error))); it was dropped."
                remove([first])
            } catch is DecodingError {
                dropped += 1
                remove([first])
            } catch {
                if self.person == person { lastError = describe(error) }
                return
            }
        }
    }

    private func add(session: String, kind: String, _ value: some Encodable) {
        guard let data = try? JSONEncoder.api.encode(value) else { return }
        let last = (try? context.fetch(FetchDescriptor<Outbox>(sortBy: [SortDescriptor(\.order, order: .reverse)])))?.first
        context.insert(Outbox(order: (last?.order ?? 0) + 1, sessionId: session, kind: kind, payload: data, person: person))
        try? context.save()
        count()
    }

    private func pending(limit: Int) -> [Outbox] {
        let person = person
        var fetch = FetchDescriptor<Outbox>(predicate: #Predicate { $0.person == person }, sortBy: [SortDescriptor(\.order)])
        fetch.fetchLimit = limit
        return (try? context.fetch(fetch)) ?? []
    }

    private func remove(_ items: [Outbox]) {
        items.forEach(context.delete)
        try? context.save()
    }

    private func count() {
        let person = person
        waiting = (try? context.fetchCount(FetchDescriptor<Outbox>(predicate: #Predicate { $0.person == person }))) ?? 0
    }

    private func decode<T: Decodable>(_ data: Data) throws -> T { try JSONDecoder.api.decode(T.self, from: data) }
}

extension JSONEncoder {
    static let api: JSONEncoder = {
        let e = JSONEncoder()
        e.dateEncodingStrategy = .iso8601
        return e
    }()
}

extension JSONDecoder {
    static let api: JSONDecoder = {
        let d = JSONDecoder()
        d.dateDecodingStrategy = .iso8601
        return d
    }()
}

/// The real uploader: the generated client.
struct APIUploader: Uploader {
    let client: Client

    func start(_ body: Schemas.SessionCreate) async throws {
        switch try await client.startSessionSessionsPost(body: .json(body)) {
        case .created: return
        case .undocumented(let code, _) where (200..<300).contains(code): return  // a repeat start
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    func events(session: String, _ events: [Schemas.EventsIn.EventsPayloadPayload]) async throws {
        switch try await client.postEventsSessionsSessionIdEventsPost(path: .init(sessionId: session), body: .json(.init(events: events))) {
        case .ok: return
        case .undocumented(let code, _) where (200..<300).contains(code): return
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    func finish(session: String, _ body: Schemas.FinishIn) async throws -> Schemas.FinishOut {
        switch try await client.finishSessionsSessionIdFinishPost(path: .init(sessionId: session), body: .json(body)) {
        case .ok(let ok): return try ok.body.json
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    func delete(session: String) async throws {
        switch try await client.deleteSessionSessionsSessionIdDelete(path: .init(sessionId: session)) {
        case .noContent, .undocumented(404, _): return  // gone already
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }
}
