import Foundation
import SwiftData
import Testing
@testable import ForgeLab

/// A whole 30-minute session against a real server: build, run it in simulated time, sync, read it back.
/// Skipped unless you pass a server and token, e.g. a local copy of the stack (README, "iPhone app"):
///   TEST_RUNNER_FORGE_TEST_SERVER=http://127.0.0.1:8081 TEST_RUNNER_FORGE_TEST_TOKEN=… xcodebuild test …
private let env = ProcessInfo.processInfo.environment
private let server = env["FORGE_TEST_SERVER"].flatMap(URL.init(string:))
private let token = env["FORGE_TEST_TOKEN"]

@MainActor @Suite(.enabled(if: server != nil && token != nil, "Set FORGE_TEST_SERVER and FORGE_TEST_TOKEN to run"))
struct LiveServerTests {
    @Test func aWholeSessionReachesTheServer() async throws {
        let client = try #require(Server.client(token: token, url: server))

        // Build: an Upper, 30-minute plan.
        let request = Schemas.PlanRequest(focus: .upper, minutes: ._30, run: true, runDistanceMi: 0.5, intensity: .standard, skip: [])
        guard case .created(let created) = try await client.createPlanPlansPost(body: .json(request)) else {
            Issue.record("POST /plans failed"); return
        }
        let plan = try created.body.json

        // Workout: every set done at the top of its range, every clock run out. An hour ago, so the times are past.
        let t0 = Date().addingTimeInterval(-3600)
        var now = t0
        var workout = Workout(sessionId: UUID(), planId: plan.id, plan: plan.plan.shape, startedAt: t0)
        var events: [WorkoutEvent] = []
        while let card = workout.current {
            now += 5
            if card.kind == .lift && !card.isTimed {
                events += workout.done(reps: card.repsHigh ?? card.repsLow ?? 10, weight: card.weight, at: now)
            } else if card.isTimed {
                workout.startClock(at: now)
                now += (workout.remaining(at: now) ?? 0) + 0.5
                events += workout.tick(at: now)
            } else {
                events += workout.next(at: now)
            }
        }
        events += workout.end(at: now)
        let lifts = events.filter { if case .set = $0 { true } else { false } }.count
        #expect(lifts > 0)
        let planned = Card.cards(from: plan.plan.shape).filter { $0.kind == .run }.compactMap(\.distanceMi)
            .map { ($0 * 100).rounded() / 100 }.reduce(0, +)
        #expect(planned > 0)
        #expect(abs(workout.runMiles - planned) < 0.001)  // every run done in full

        // Sync: start, the events, the finish, through the queue and the real uploader.
        let container = try ModelContainer(for: Outbox.self, Cached.self, configurations: ModelConfiguration(isStoredInMemoryOnly: true))
        let id = workout.sessionId.uuidString.lowercased()
        let queue = SyncQueue(context: container.mainContext) { APIUploader(client: client) }
        queue.start(.init(planId: plan.id, id: id, startedAt: t0))
        let payloads = events.map(\.payload)
        payloads.forEach { queue.event(session: id, $0) }
        queue.finish(session: id, .init(endedAt: now, effortRpe: 7, energy: 4, sore: ["Shoulders"]))
        await queue.flush()
        #expect(queue.lastError == nil)
        #expect(queue.waiting == 0)
        #expect(queue.dropped == 0)
        let result = try #require(queue.finished[id])
        #expect(!result.nextWeights.isEmpty)

        // The same batch again changes nothing.
        guard case .ok(let again) = try await client.postEventsSessionsSessionIdEventsPost(
            path: .init(sessionId: id), body: .json(.init(events: payloads))) else { Issue.record("resend failed"); return }
        #expect(try again.body.json.duplicates == payloads.count)

        // History has it, with every set and the runs.
        guard case .ok(let ok) = try await client.historyHistoryGet(query: .init(days: 7)) else { Issue.record("GET /history failed"); return }
        let session = try #require(try ok.body.json.sessions.first { $0.id == id })
        #expect(session.sets == lifts)
        #expect(abs(session.runMi - workout.runMiles) < 0.01)
        #expect(session.effortRpe == 7)
    }
}
