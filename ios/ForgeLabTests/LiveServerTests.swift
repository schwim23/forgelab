import Foundation
import SwiftData
import Testing
@testable import ForgeLab

/// A whole 30-minute session against a real server: build, run it in simulated time, sync, read it back.
/// Skipped unless you pass a server and token, e.g. a local copy of the stack (ios/README.md, "Tests"):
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

        // M5: the coach's review of the session (the rules write it when the coach is off), and the CSV export.
        guard case .ok(let recap) = try await client.recapSessionsSessionIdRecapPost(path: .init(sessionId: id)) else {
            Issue.record("POST /sessions/{id}/recap failed"); return
        }
        let review = try recap.body.json
        #expect(review.sessionId == id)
        #expect(!review.headline.isEmpty)
        guard case .ok(let export) = try await client.exportCsvExportWorkoutsCsvGet(query: .init(days: 7)) else {
            Issue.record("GET /export/workouts.csv failed"); return
        }
        let csv = String(decoding: try await Data(collecting: export.body.csv, upTo: 1 << 20), as: UTF8.self)
        #expect(csv.hasPrefix("date,type,focus,minutes,run_miles,avg_hr,calories,effort,energy,notes"))
        #expect(csv.contains("Forge Lab,Upper"))
    }

    /// Travel mode: a room-only profile, a 20-minute plan on it with bodyweight intervals, the session
    /// synced with distance-0 runs, then the profile deleted.
    @Test func aTravelSessionOnARoomOnlyProfile() async throws {
        let client = try #require(Server.client(token: token, url: server))
        let id = "app-test-\(UUID().uuidString.prefix(8).lowercased())"
        guard case .ok(let put) = try await client.putProfileProfilesProfileIdPut(
            path: .init(profileId: id), body: .json(.init(name: "App test room", items: .empty))) else {
            Issue.record("PUT /profiles failed"); return
        }
        let saved = try put.body.json
        #expect(saved.isTravel && saved.cardio == .bodyweight)
        #expect(saved.items == .empty)
        defer { Task { _ = try? await client.deleteProfileProfilesProfileIdDelete(path: .init(profileId: id)) } }

        guard case .ok(let listed) = try await client.listProfilesProfilesGet() else { Issue.record("GET /profiles failed"); return }
        let profiles = try listed.body.json
        #expect(profiles.first?.id == "home")
        #expect(profiles.contains { $0.id == id })

        let request = Schemas.PlanRequest(focus: .full, minutes: ._20, profile: id, run: true, intensity: .standard, skip: [])
        guard case .created(let created) = try await client.createPlanPlansPost(body: .json(request)) else {
            Issue.record("POST /plans with a profile failed"); return
        }
        let plan = try created.body.json
        // The length is the planner's estimate for the moves it picked, which vary by day: within a couple of minutes.
        #expect((18...22).contains(plan.plan.minutes))
        let cards = Card.cards(from: plan.plan.shape)
        let runs = cards.filter { $0.kind == .run }
        #expect(!runs.isEmpty)
        #expect(runs.allSatisfy { $0.mode == "bodyweight" && $0.targetMph == nil && $0.isTimed })

        // The whole session in simulated time, an hour ago.
        let t0 = Date().addingTimeInterval(-3600)
        var now = t0
        var workout = Workout(sessionId: UUID(), planId: plan.id, plan: plan.plan.shape, startedAt: t0, travel: saved.name)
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
        #expect(workout.runMiles == 0)
        #expect((workout.intervalSeconds ?? 0) > 0)

        let container = try ModelContainer(for: Outbox.self, Cached.self, configurations: ModelConfiguration(isStoredInMemoryOnly: true))
        let session = workout.sessionId.uuidString.lowercased()
        let queue = SyncQueue(context: container.mainContext) { APIUploader(client: client) }
        queue.start(.init(planId: plan.id, id: session, startedAt: t0))
        events.map(\.payload).forEach { queue.event(session: session, $0) }
        queue.finish(session: session, .init(endedAt: now, effortRpe: 6, energy: 3, sore: []))
        await queue.flush()
        #expect(queue.lastError == nil)
        #expect(queue.dropped == 0)  // distance-0 runs with no speed are accepted

        guard case .ok(let ok) = try await client.historyHistoryGet(query: .init(days: 7)) else { Issue.record("GET /history failed"); return }
        let row = try #require(try ok.body.json.sessions.first { $0.id == session })
        #expect(row.runMi == 0)
        #expect(row.planMinutes == 20)
    }

    /// Quick setup: a sentence becomes a draft checklist, and nothing is saved.
    @Test func describingAGymDraftsAChecklist() async throws {
        let client = try #require(Server.client(token: token, url: server, timeout: 45))
        guard case .ok(let ok) = try await client.describeGymProfilesDescribePost(
            body: .json(.init(text: "dumbbells 5 to 50, a treadmill, a spin bike, a cable crossover, kettlebells", name: "Test hotel"))) else {
            Issue.record("POST /profiles/describe failed"); return
        }
        let draft = try ok.body.json
        #expect(draft.name == "Test hotel")
        #expect(draft.items.dumbbells?.maxLb == 50)
        #expect(draft.items.treadmill == true)
        #expect(draft.items.dumbbellProblem == nil)
        #expect(!draft.coverage.additionalProperties.isEmpty)
        guard case .ok(let listed) = try await client.listProfilesProfilesGet() else { Issue.record("GET /profiles failed"); return }
        #expect(!(try listed.body.json).contains { $0.name == "Test hotel" })
    }

    /// The coach: status, a shaped day (the rules build it when the coach is off), and the reviews.
    @Test func theCoachShapesADayAndListsReviews() async throws {
        let client = try #require(Server.client(token: token, url: server, timeout: 45))
        guard case .ok(let status) = try await client.statusCoachStatusGet() else { Issue.record("GET /coach/status failed"); return }
        let on = try status.body.json.enabled

        var answers = DayAnswers()
        answers.minutes = ._20
        answers.energy = 2
        answers.sore = [.legs]
        answers.focus = .upper
        guard case .created(let created) = try await client.coachDayCoachDayPost(body: .json(answers.request(profile: "home"))) else {
            Issue.record("POST /coach/day failed"); return
        }
        let plan = try created.body.json
        #expect(plan.plan.focus == .upper)  // a named focus wins
        #expect((15...20).contains(plan.plan.minutes))  // the planner fits the parts inside the time asked
        if !on {
            #expect(plan.builtBy == .rules)
            #expect(plan.coachNote?.fallback != nil)
        }

        guard case .created(let weekly) = try await client.weeklyCoachReviewsWeeklyPost() else {
            Issue.record("POST /coach/reviews/weekly failed"); return
        }
        let review = try weekly.body.json
        #expect(review.kind == .weekly)
        #expect(!review.headline.isEmpty)
        guard case .ok(let listed) = try await client.reviewsCoachReviewsGet(query: .init(limit: 20)) else {
            Issue.record("GET /coach/reviews failed"); return
        }
        #expect(try listed.body.json.contains { $0.id == review.id })
    }
}
