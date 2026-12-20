import Foundation
import SwiftData
import Testing
@testable import ForgeLab

/// Records what reached "Prometheus", and can be told to be down or to turn things away.
private actor FakeServer: Uploader {
    var calls: [String] = []
    var batches: [[String]] = []  // client ids per events call
    var downFor = 0
    var rejectStatus: Int?

    func setDown(_ n: Int) { downFor = n }
    func setReject(_ status: Int?) { rejectStatus = status }

    private func gate() throws {
        if downFor > 0 { downFor -= 1; throw URLError(.cannotConnectToHost) }
        if let rejectStatus { throw APIError.status(rejectStatus) }
    }

    func start(_ body: Schemas.SessionCreate) async throws {
        try gate()
        calls.append("start \(body.id ?? "")")
    }

    func events(session: String, _ events: [Schemas.EventsIn.EventsPayloadPayload]) async throws {
        try gate()
        calls.append("events \(session) \(events.count)")
        batches.append(events.map(\.clientId))
    }

    func finish(session: String, _ body: Schemas.FinishIn) async throws -> Schemas.FinishOut {
        try gate()
        calls.append("finish \(session)")
        return .init(sessionId: session, newBests: [], nextWeights: [])
    }

    func delete(session: String) async throws {
        try gate()
        calls.append("delete \(session)")
    }
}

extension Schemas.EventsIn.EventsPayloadPayload {
    var clientId: String {
        switch self {
        case .set(let e): e.clientId
        case .run(let e): e.clientId
        case .skip(let e): e.clientId
        case .swap(let e): e.clientId
        case .note(let e): e.clientId
        }
    }
}

@MainActor
private func makeQueue(_ server: FakeServer) throws -> SyncQueue {
    let container = try ModelContainer(for: Outbox.self, Cached.self, configurations: ModelConfiguration(isStoredInMemoryOnly: true))
    let queue = SyncQueue(context: container.mainContext) { server }
    retained.append(container)
    return queue
}
@MainActor private var retained: [ModelContainer] = []

@MainActor
private func set(_ n: Int) -> Schemas.EventsIn.EventsPayloadPayload {
    WorkoutEvent.set(exerciseId: "bench", setNo: n, reps: 8, weight: 50, at: Date()).payload
}

@MainActor @Suite struct SyncQueueTests {
    @Test func startThenEventsThenFinishInOrder() async throws {
        let server = FakeServer()
        let queue = try makeQueue(server)
        queue.start(.init(planId: "p1", id: "s1", startedAt: Date()))
        for n in 1...3 { queue.event(session: "s1", set(n)) }
        queue.finish(session: "s1", .init(endedAt: Date(), effortRpe: 7))
        #expect(queue.waiting == 5)
        await queue.flush()
        #expect(await server.calls == ["start s1", "events s1 3", "finish s1"])
        #expect(queue.waiting == 0)
        #expect(queue.finished["s1"] != nil)
    }

    @Test func nothingIsLostWhileTheServerIsDownAndRetriesResendTheSameIds() async throws {
        let server = FakeServer()
        let queue = try makeQueue(server)
        queue.start(.init(planId: "p1", id: "s1", startedAt: Date()))
        queue.event(session: "s1", set(1))
        await server.setDown(1)
        await queue.flush()
        #expect(await server.calls.isEmpty)
        #expect(queue.waiting == 2)
        #expect(queue.lastError == "Can't reach Prometheus. Is Tailscale on?")

        queue.event(session: "s1", set(2))
        await queue.flush()
        #expect(await server.calls == ["start s1", "events s1 2"])
        #expect(queue.waiting == 0)
        #expect(queue.lastError == nil)
    }

    @Test func aBatchThatFailsIsSentAgainWithTheSameClientIds() async throws {
        let server = FakeServer()
        let queue = try makeQueue(server)
        let queued = [set(1), set(2)]
        queued.forEach { queue.event(session: "s1", $0) }
        await server.setDown(2)
        await queue.flush()
        await queue.flush()
        #expect(await server.batches.isEmpty)
        await queue.flush()
        // The server ignores an id it has seen, so a resend after a lost reply never logs twice.
        #expect(await server.batches == [queued.map(\.clientId)])
    }

    @Test func aDeleteWaitsItsTurnAndIsKnownUntilItsSent() async throws {
        let server = FakeServer()
        let queue = try makeQueue(server)
        queue.start(.init(planId: "p1", id: "s1", startedAt: Date()))
        queue.event(session: "s1", set(1))
        queue.delete(session: "s1")
        await server.setDown(1)
        await queue.flush()
        #expect(queue.deleting == ["s1"])
        #expect(queue.starting == ["p1"])
        await queue.flush()
        #expect(await server.calls == ["start s1", "events s1 1", "delete s1"])
        #expect(queue.deleting.isEmpty && queue.starting.isEmpty)
    }

    @Test func somethingTheServerTurnsDownForGoodDoesntBlockTheRest() async throws {
        let server = FakeServer()
        let queue = try makeQueue(server)
        queue.start(.init(planId: "gone", id: "s1", startedAt: Date()))
        queue.event(session: "s1", set(1))
        await server.setReject(422)
        await queue.flush()
        #expect(queue.waiting == 0)
        #expect(queue.dropped == 2)
    }

    @Test func aWrongTokenWaitsInsteadOfDropping() async throws {
        let server = FakeServer()
        let queue = try makeQueue(server)
        queue.event(session: "s1", set(1))
        await server.setReject(401)
        await queue.flush()
        #expect(queue.waiting == 1)
        #expect(queue.dropped == 0)
    }

    @Test func eventsGoInBatchesAndNeverMixSessions() async throws {
        let server = FakeServer()
        let queue = try makeQueue(server)
        for n in 1...450 { queue.event(session: "s1", set(n)) }
        queue.event(session: "s2", set(1))
        await queue.flush()
        #expect(await server.calls == ["events s1 200", "events s1 200", "events s1 50", "events s2 1"])
    }
}
