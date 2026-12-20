import Foundation
import SwiftData
import Testing
@testable import ForgeLab

@Suite("History")
struct HistoryTests {
    let move = Schemas.MoveHistory(
        exerciseId: "goblet_squat", name: "Goblet squat", lastDate: "2026-12-16", bestWeightLb: 55,
        days: [
            .init(date: "2026-12-16", sets: [.init(reps: 10, weightLb: 55, rir: 2), .init(reps: 9, weightLb: 50, rir: nil)]),
            .init(date: "2026-12-12", sets: [.init(reps: 12, weightLb: nil, rir: nil)]),
            .init(date: "2026-12-09", sets: [.init(reps: 12, weightLb: 50, rir: 1)]),
        ])

    @Test func chartPointsAreTheHeaviestEachDayOldestFirst() {
        let points = MoveDetail.points(move)
        #expect(points.map(\.weight) == [50, 55])  // the bodyweight day is left out
        #expect(points.first!.date < points.last!.date)
    }

    @Test func setLines() {
        #expect(MoveDetail.line(.init(reps: 10, weightLb: 55, rir: 2)) == "10 @ 55 lb, 2 left")
        #expect(MoveDetail.line(.init(reps: 12, weightLb: nil, rir: nil)) == "12 reps")
    }

    @Test func theDeleteQuestionNamesTheDateAndLength() {
        #expect(session("s1", minutes: 45).deleteTitle == "Delete Upper, \("2026-12-16".shortDay), 45 min?")
        #expect(session("s1", minutes: nil).deleteTitle.hasSuffix("30 min?"))  // never finished: the plan's
    }
}

private func session(_ id: String, minutes: Int?) -> Schemas.HistorySession {
    .init(id: id, date: "2026-12-16", focus: "upper", planMinutes: 30, minutes: minutes, status: "finished", sets: 9,
          totalWeightLb: 1000, runMi: 1)
}

private func planJSON(_ id: String, name: String, profile: String = "home", savedBy: String? = nil) -> String {
    """
    {"id":"\(id)","plan_date":"2026-12-19","seed":1,"created_at":"2026-12-19T10:00:00Z","name":"\(name)","profile":"\(profile)",\(savedBy.map { #""saved_by":"\#($0)","# } ?? "")
     "plan":{"focus":"upper","minutes":30,"parts":[{"kind":"strength","minutes":20,"steps":[
      {"type":"lift","exercise_id":"bench","name":"Bench","sets":2,"reps_low":8,"reps_high":10}]}]}}
    """
}

/// Deleting from History, discarding a false start, and workouts an AI app saved, against a fake server.
@MainActor @Suite(.serialized) struct SavedAndDeletedTests {
    private func signedIn(_ id: Int, _ body: (TestPhone, AppModel) async throws -> Void) async throws {
        try await KeychainLock.shared.run {
            let (before, flags) = (Keychain.token, ["voiceEnabled", "watchEnabled"])
            flags.forEach { UserDefaults.standard.set(false, forKey: $0) }
            Keychain.save("")
            defer {
                Keychain.save(before ?? "")
                flags.forEach { UserDefaults.standard.removeObject(forKey: $0) }
                WorkoutController.clearSaved(id)
            }
            let phone = try TestPhone()
            let app = phone.launch()
            app.enter(token: "t", me: TestPhone.me(id, "Ana"))
            try await body(phone, app)
        }
    }

    private func drain(_ app: AppModel) async throws {
        for _ in 0..<200 where app.queue.waiting > 0 { await app.queue.flush(); try await Task.sleep(for: .milliseconds(10)) }
        #expect(app.queue.waiting == 0)
    }

    @Test func aDeletedWorkoutLeavesAtOnceAndStaysGoneWithNoConnection() async throws {
        try await signedIn(9101) { phone, app in
            app.history = .init(sessions: [session("s1", minutes: 45), session("s2", minutes: 30)], outside: [], moves: [])
            await app.deleteSession("s1")  // offline
            #expect(app.history?.sessions.map(\.id) == ["s2"])
            #expect(app.queue.deleting == ["s1"])

            // The server still has it and answers history first: it doesn't come back.
            let both = String(decoding: try JSONEncoder.api.encode(Schemas.HistoryOut(
                sessions: [session("s1", minutes: 45), session("s2", minutes: 30)], outside: [], moves: [])), as: UTF8.self)
            await phone.server.answer("/history", .json(200, both))
            try await app.loadHistory()
            #expect(app.history?.sessions.map(\.id) == ["s2"])

            await phone.server.answer("/sessions/s1", .empty(204))
            try await drain(app)
            #expect(app.queue.dropped == 0)
            #expect(await phone.server.asked("/sessions/s1").last?.token == "t")
        }
    }

    @Test func aWorkoutAlreadyGoneCountsAsDeletedAndARefusalBringsItBack() async throws {
        try await signedIn(9102) { phone, app in
            await phone.server.answer("/sessions/s1", .json(404, #"{"detail":"No such session"}"#))
            app.queue.delete(session: "s1")
            try await drain(app)
            #expect(app.queue.dropped == 0)

            let one = String(decoding: try JSONEncoder.api.encode(Schemas.HistoryOut(
                sessions: [session("s2", minutes: 30)], outside: [], moves: [])), as: UTF8.self)
            await phone.server.answer("/history", .json(200, one))
            await phone.server.answer("/sessions/s2", .json(405, #"{"detail":"Method Not Allowed"}"#))  // an older server
            app.queue.delete(session: "s2")
            try await drain(app)
            #expect(app.queue.lastError?.contains("turned down a delete") == true)
            try await app.loadHistory()
            #expect(app.history?.sessions.map(\.id) == ["s2"])
        }
    }

    @Test func aWorkoutFromClaudeIsListedOpensAndStarts() async throws {
        try await signedIn(9103) { phone, app in
            await phone.server.answer("/plans/saved", .json(200, "[\(planJSON("c1", name: "Hotel push", profile: "hotel")),\(planJSON("c2", name: "Leg day"))]"))
            await phone.server.answer("/profiles", .json(200, "[]"))
            try await app.loadSaved()
            #expect(app.saved.map(\.title) == ["Hotel push, 30 minutes", "Leg day, 30 minutes"])
            #expect(phone.launch().saved.count == 2)  // kept for no connection

            app.startSaved(app.saved[0])
            let running = try #require(app.workout)
            #expect(running.workout.name == "Hotel push")
            #expect(running.workout.travel == "hotel")
            #expect(app.request.profile == ProfilePick.home)  // the usual equipment is left alone
            #expect(app.saved.map(\.id) == ["c2"])
            #expect(app.queue.starting == ["c1"])
            try await app.loadSaved()  // the server hasn't heard yet
            #expect(app.saved.map(\.id) == ["c2"])

            running.end()
            #expect(running.workout.isBarelyStarted)
            let id = running.sessionId
            app.discardWorkout()
            #expect(app.workout == nil)
            #expect(app.queue.deleting == [id])
            #expect(WorkoutController.restore(app: app) == nil)
        }
    }

    @Test func eachSaysWhichAppSavedIt() async throws {
        try await signedIn(9106) { phone, app in
            let plans = [planJSON("c1", name: "A", savedBy: "Claude"), planJSON("c2", name: "B", savedBy: "ChatGPT"),
                         planJSON("c3", name: "C"), planJSON("c4", name: "D", savedBy: "")]  // c3: no name, or an older server
            await phone.server.answer("/plans/saved", .json(200, "[\(plans.joined(separator: ","))]"))
            try await app.loadSaved()
            let labels = ["From Claude", "From ChatGPT", "From your AI assistant", "From your AI assistant"]
            #expect(app.saved.map(\.savedLabel) == labels)
            #expect(phone.launch().saved.map(\.savedLabel) == labels)
        }
    }

    /// Nothing about a saved plan is lost on the phone: read, kept for no connection, and turned into what the workout runs.
    /// The server's half is test_saved_matches_draft.py.
    @Test func aSavedPlanKeepsEveryDetail() async throws {
        let step = #"""
        {"type":"run","exercise_id":"x","name":"Incline walk","cue":"Tall, short steps","sets":3,"reps_low":10,"reps_high":12,
         "weight_lb":27.5,"seconds":80,"distance_mi":0.75,"zone":"walk","target_mph":3.5,"mode":"bike","incline_pct":8,
         "side":"left","swap_options":[{"exercise_id":"y","name":"Other"}]}
        """#
        let plan = #"""
        {"focus":"upper","minutes":42,"exact":true,"style":"circuit","why":"You slept badly",
         "parts":[{"kind":"warmup","minutes":5,"rounds":3,"steps":[\#(step)]}]}
        """#
        let sent = #"{"id":"c1","plan_date":"2026-12-20","seed":1,"created_at":"2026-12-20T10:00:00Z","name":"Push","profile":"home","plan":\#(plan)}"#
        try await signedIn(9107) { phone, app in
            await phone.server.answer("/plans/saved", .json(200, "[\(sent)]"))
            try await app.loadSaved()
            let want = try #require(JSONSerialization.jsonObject(with: Data(plan.utf8)) as? NSDictionary)
            for saved in [try #require(app.saved.first), try #require(phone.launch().saved.first)] {
                let kept = try JSONSerialization.jsonObject(with: JSONEncoder.api.encode(saved.plan)) as? NSDictionary
                #expect(kept == want)
            }
            let shape = try #require(app.saved.first).plan.shape
            #expect(shape.exact && shape.parts[0].rounds == 3 && shape.parts[0].minutes == 5)
            let run = shape.parts[0].steps[0]
            for field in Mirror(reflecting: run).children {  // every one is set
                let value = Mirror(reflecting: field.value)
                #expect(value.displayStyle != .optional || value.children.count == 1, "\(field.label ?? "") was lost")
            }
            #expect(run.swapOptions.map(\.name) == ["Other"])
            let card = try #require(Card.cards(from: shape).first)
            #expect(card.inclinePct == 8 && card.targetMph == 3.5 && card.seconds == 80 && card.distanceMi == 0.75)
            #expect(card.cue == "Tall, short steps" && card.side == .left && card.mode == "bike" && card.zone == "walk")
            #expect(card.weight == 27.5 && card.repsLow == 10 && card.repsHigh == 12)
        }
    }

    @Test func someoneElseSeesNoneOfThem() async throws {
        try await signedIn(9104) { phone, app in
            await phone.server.answer("/plans/saved", .json(200, "[\(planJSON("c1", name: "Push day"))]"))
            try await app.loadSaved()
            #expect(app.saved.count == 1)
            app.enter(token: "b", me: TestPhone.me(9105, "Bo"))
            #expect(app.saved.isEmpty)
        }
    }

    @Test func discardIsOnlyForAnEarlyEnd() {
        func ended(after seconds: Double, all: Bool = false) -> Workout {
            let start = Date(timeIntervalSince1970: 1_800_000_000)
            var w = Workout(sessionId: UUID(), planId: "p", plan: .init(focus: "upper", minutes: 30, parts: [
                .init(kind: "strength", minutes: 20, rounds: 1, steps: [.init(type: .lift, exerciseId: "bench", name: "Bench", sets: 1, repsLow: 8)])]), startedAt: start)
            if all { _ = w.done(reps: 8, weight: nil, at: start + 10) }
            _ = w.end(at: start + seconds)
            return w
        }
        #expect(ended(after: 120).isBarelyStarted)
        #expect(!ended(after: 301).isBarelyStarted)
        #expect(!ended(after: 120, all: true).isBarelyStarted)  // it was done
    }
}
