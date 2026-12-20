import Foundation
import Testing
@testable import ForgeLab

/// Quick 10 and Stretch 5, as the server's planner built them (Fixtures/short.json, by style).
private final class Marker {}
private func plan(_ style: String) throws -> PlanShape {
    let url = try #require(Bundle(for: Marker.self).url(forResource: "short", withExtension: "json"))
    let all = try JSONDecoder().decode([String: Schemas.Plan].self, from: Data(contentsOf: url))
    return try #require(all[style]).shape
}

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)
private func at(_ seconds: Double) -> Date { t0.addingTimeInterval(seconds) }
private func start(_ style: String) throws -> Workout {
    Workout(sessionId: UUID(), planId: "p", plan: try plan(style), startedAt: t0)
}
private func clockRuns(_ w: inout Workout, to end: Double, from begin: Double = 0, every: Double = 0.25) -> [WorkoutEvent] {
    stride(from: begin, through: end, by: every).flatMap { w.tick(at: at($0)) }
}

@Suite struct ShortSessions {
    @Test(arguments: ["strength", "bursts", "circuit", "primer", "cooldown", "reset"])
    func theClockAloneRunsItToTheSecond(_ style: String) throws {
        var w = try start(style)
        let total = Double(w.plannedMinutes * 60)
        #expect(w.timeLeft(at: t0) == total && w.isRunning)
        _ = clockRuns(&w, to: total - 0.5, every: 0.37)  // ticks that never land on a change
        #expect(!w.isFinished && abs(w.timeLeft(at: at(total - 0.5)) - 0.5) < 0.001)
        _ = w.tick(at: at(total + 0.2))
        #expect(w.isFinished && abs(w.finishedAt!.timeIntervalSince(t0) - total) < 0.001)
    }

    @Test func eachSideIsAStepOfThePlanNotSplitAgain() throws {
        let cards = Card.cards(from: try plan("cooldown"))
        #expect(cards.prefix(4).map(\.name) == ["Next: Quad stretch", "Quad stretch", "Switch sides", "Quad stretch"])
        #expect(cards.prefix(4).map(\.side) == [nil, .left, nil, .right])
        #expect(cards.filter { $0.name == "Child's pose" }.map(\.setLine) == ["Hold 1 of 2", "Hold 2 of 2"])
    }

    @Test func doneEarlyGivesTheTimeToTheRest() throws {
        var w = try start("strength")
        _ = clockRuns(&w, to: 140)  // two minutes of warm-up, then twenty seconds to get ready
        #expect(w.current?.name == "PowerBlock front squat" && w.current?.setLine == "Set 1 of 2" && w.isRunning)
        let events = w.done(reps: 10, weight: 50, at: at(165))
        #expect(events == [.set(exerciseId: "powerblock_front_squat", setNo: 1, reps: 10, weight: 50, at: at(165))])
        #expect(w.current?.name == "Next: PowerBlock bench press" && w.remaining(at: at(165)) == 20)
        #expect(w.timeLeft(at: at(165)) == 600 - 165)
        #expect(w.cards.filter { $0.exerciseId == "powerblock_front_squat" && $0.setNo == 2 }.allSatisfy { $0.weight == 50 })
    }

    @Test func aSetWhoseTimeRanOutCanStillBeLogged() throws {
        var w = try start("strength")
        #expect(clockRuns(&w, to: 178).isEmpty)  // nothing is made up for it
        #expect(w.current?.kind == .rest && w.unlogged?.name == "PowerBlock front squat")
        #expect(w.done(reps: 9, weight: 45, at: at(179)) == [.set(exerciseId: "powerblock_front_squat", setNo: 1, reps: 9, weight: 45, at: at(179))])
        #expect(w.current?.kind == .rest && w.unlogged == nil && w.timeLeft(at: at(179)) == 600 - 179)
        // Until the next lift starts.
        var late = try start("strength")
        _ = clockRuns(&late, to: 186)
        #expect(late.current?.name == "PowerBlock bench press" && late.unlogged == nil && late.sets.isEmpty)
    }

    @Test func theLastSetCanBeLoggedOnTheWalk() throws {
        var w = try start("strength")
        _ = clockRuns(&w, to: 545)
        #expect(w.current?.name == "Cool-down walk" && w.unlogged?.setNo == 2)
        #expect(w.done(reps: 8, weight: 40, at: at(546)).count == 1 && w.current?.name == "Cool-down walk")
    }

    @Test func aSwapWhileGettingReadyChangesEverySetOfIt() throws {
        var w = try start("strength")
        _ = clockRuns(&w, to: 125)
        let choice = try #require(w.current?.swapOptions.first)
        _ = w.swap(to: choice, at: at(126))
        #expect(w.current?.name == "Next: \(choice.name)" && w.remaining(at: at(126)) == 14)
        let sets = w.cards.dropFirst(w.index).filter { $0.exerciseId == choice.exerciseId }
        #expect(sets.count == 4 && sets.allSatisfy { $0.weight == nil })  // two sets, each with its get-ready
        #expect(w.timeLeft(at: at(126)) == 600 - 126)
        #expect(w.current?.swapOptions.last?.name == "PowerBlock front squat")
    }

    @Test func skippingAMoveTakesItsGetReadyToo() throws {
        var w = try start("strength")
        _ = clockRuns(&w, to: 141)
        _ = w.skip(at: at(142))
        #expect(w.current?.name == "Next: PowerBlock bench press" && w.isRunning)
        #expect(!w.cards.dropFirst(w.index).contains { $0.exerciseId == "powerblock_front_squat" })
    }

    @Test func sprintsAreLoggedAndTheSpeedComesTenSecondsEarly() throws {
        var w = try start("bursts"), tracker = CueTracker(), said: [(Double, String)] = []
        var events: [WorkoutEvent] = []
        for s in stride(from: 0.0, through: 600, by: 0.25) {
            events += w.tick(at: at(s))
            said += tracker.cues(w, at: at(s)).map { (s, $0) }
        }
        #expect(said.filter { $0.1 == "Ten seconds. Set ten." }.map(\.0) == [150, 270, 390])
        #expect(said.contains { $0.0 == 160 && $0.1 == "Sprint 1 of 3, ten. Very hard: about 9 out of 10." })
        #expect(said.contains { $0.1 == "Ten seconds. Then six." })
        let sprints = events.compactMap { if case let .run("sprint", _, target, actual, seconds, _) = $0 { (target, actual, seconds) } else { nil } }
        #expect(sprints.count == 3 && sprints.allSatisfy { $0.0 == 10 && $0.1 == 10 && $0.2 == 20 })
    }

    @Test func theCoachSaysTheSetupThenTheFeel() throws {
        let cards = Card.cards(from: try plan("cooldown"))
        #expect(Cue.intro(cards[0]) == "Next: Quad stretch. Hold something for balance and bring one heel to the glute.")
        #expect(Cue.intro(cards[1]).hasPrefix("Left side first. Knees together"))
        #expect(Cue.intro(cards[2]) == "Switch sides." && Cue.intro(cards[3]) == "Right side.")
        let lifts = Card.cards(from: try plan("strength")).filter { $0.exerciseId == "powerblock_front_squat" && $0.partKind == "strength" }
        #expect(Cue.intro(lifts[0]) == "Next: PowerBlock front squat. Bells on the shoulders. Eight to twelve at forty-five.")
        #expect(Cue.intro(lifts[2]) == "Next: PowerBlock front squat. Eight to twelve at forty-five.")
        #expect(lifts[0].target == "8–12 reps · 45 lb")
    }

    @Test func closedPastItsEndItWaitsWhereItWas() throws {
        var w = try start("cooldown")
        _ = clockRuns(&w, to: 12)
        #expect(w.tick(at: at(5000)).isEmpty && w.isPaused && w.current?.side == .left)
        w.resume(at: at(5000))
        _ = w.tick(at: at(5001))
        #expect(w.current?.name == "Switch sides" && abs(w.timeLeft(at: at(5001)) - 259) < 0.001)
        // A shorter sleep catches up.
        var nap = try start("cooldown")
        _ = nap.tick(at: at(100))
        #expect(abs(nap.timeLeft(at: at(100)) - 200) < 0.001)
    }

    @Test func pausingAndMoreRestMoveTheEnd() throws {
        var w = try start("reset")
        w.pause(at: at(3)); w.resume(at: at(63))
        w.moreRest(30, at: at(64))
        #expect(w.timeLeft(at: at(64)) == 300 - 4 + 30)
        let copy = try JSONDecoder().decode(Workout.self, from: JSONEncoder().encode(w))
        #expect(copy.isExact && copy.timeLeft(at: at(64)) == 326)
    }

    @Test func theWristButtonNeverLogsASetThatWasNotOne() throws {
        let cards = Card.cards(from: try plan("strength"))
        #expect(cards.first { $0.logsReps }?.watchButton(running: true) == "Done set")
        let circuit = Card.cards(from: try plan("circuit")).filter { $0.partKind == "circuit" && $0.kind == .lift }
        #expect(!circuit.isEmpty && circuit.allSatisfy { !$0.logsReps && $0.isTimed })
        var w = try start("circuit")
        _ = clockRuns(&w, to: 145)
        #expect(w.current?.partKind == "circuit" && w.done(reps: 10, weight: 20, at: at(146)).isEmpty && w.sets.isEmpty)
    }

    @Test func thePreviewPutsAMovesSetsAndSidesTogether() throws {
        let parts = try plan("strength").parts
        #expect(ShortLine.lines(parts[1]).map(\.detail) == ["2 × 8–12 @ 45 lb", "2 × 8–12 @ 40 lb", "2 × 8–12 @ 45 lb", "2 × 8–12 @ 40 lb"])
        let holds = ShortLine.lines(try plan("cooldown").parts[0])
        #expect(holds.map(\.detail) == ["0:30 each side", "0:30 each side", "0:30 each side", "2 × 0:30"])
    }
}

@MainActor @Suite(.serialized) struct BuildingAShortSession {
    @Test func aStretchLeavesTheWorkoutYouBuiltAlone() async throws {
        try await KeychainLock.shared.run {
            let before = Keychain.token
            Keychain.save("")
            defer { Keychain.save(before ?? "") }
            let url = try #require(Bundle(for: Marker.self).url(forResource: "short", withExtension: "json"))
            let all = try #require(try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
            func answer(_ style: String, _ id: String) throws -> FakePrometheus.Answer {
                let out: [String: Any] = ["id": id, "plan_date": "2026-12-19", "seed": 1, "created_at": "2026-12-19T12:00:00Z", "plan": all[style]!]
                return .json(201, String(decoding: try JSONSerialization.data(withJSONObject: out), as: UTF8.self))
            }
            let phone = try TestPhone(), app = phone.launch()
            await phone.server.answer("/plans", try answer("circuit", "11111111-1111-1111-1111-111111111111"))
            await phone.server.answer("/plans/short", try answer("primer", "22222222-2222-2222-2222-222222222222"))
            app.enter(token: "b", me: TestPhone.me(9004, "Bo"))
            try await app.buildPlan()
            try await app.buildShort(.stretch, style: .primer, skip: ["cat_cow"])
            let asked = String(decoding: await phone.server.asked("/plans/short").last!.body, as: UTF8.self)
            #expect(asked.contains("\"stretch\"") && asked.contains("\"primer\"") && asked.contains("cat_cow"))
            #expect(app.plan?.plan.style == .circuit && app.short?.plan.style == .primer)
            await app.signOut()
            #expect(app.short == nil)
        }
    }
}
