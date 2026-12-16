import Foundation
import Testing
@testable import ForgeLab

/// Plans the server's own planner built (Fixtures/, from server/app/planner with seed 7).
private func fixture(_ name: String) throws -> PlanShape {
    let url = try #require(Bundle(for: Marker.self).url(forResource: name, withExtension: "json"))
    return try JSONDecoder().decode(Schemas.Plan.self, from: Data(contentsOf: url)).shape
}
private final class Marker {}

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)
private func at(_ seconds: Double) -> Date { t0.addingTimeInterval(seconds) }

private func step(_ type: Card.Kind, _ name: String, id: String? = nil, sets: Int? = nil, reps: Int? = nil,
                  weight: Double? = nil, seconds: Int? = nil, miles: Double? = nil, mph: Double? = nil,
                  swaps: [SwapChoice] = []) -> PlanShape.Step {
    PlanShape.Step(type: type, exerciseId: id ?? (type == .lift || type == .hold ? name.lowercased() : nil), name: name, cue: nil,
                   sets: sets, repsLow: reps, repsHigh: reps, weight: weight, seconds: seconds, distanceMi: miles,
                   zone: type == .run ? "moderate" : nil, targetMph: mph, swapOptions: swaps)
}

private func workout(_ parts: [PlanShape.Part], minutes: Int = 30) -> Workout {
    Workout(sessionId: UUID(), planId: "p1", plan: PlanShape(focus: "upper", minutes: minutes, parts: parts), startedAt: t0)
}

@Suite struct Flattening {
    @Test func aCircuitRepeatsItsMovesEachRound() throws {
        let cards = Card.cards(from: try fixture("upper30"))
        #expect(cards.count == 5 + 3 * 4 + 5)  // warm-up, 3 rounds of 4, cool-down
        let bench = cards.filter { $0.name == "Smith bench press" }
        #expect(bench.map(\.setNo) == [1, 2, 3])
        #expect(bench.allSatisfy { $0.sets == 3 && $0.itemId == "1.0" && $0.partKind == "circuit" })
        #expect(cards[5...8].map(\.name) == ["Smith bench press", "Neutral-grip pulldown", "Hollow hold", "Run 0.5 mi"])
    }

    @Test func strengthDoesEachGroupSetBySetWithItsPairAndRest() throws {
        let cards = Card.cards(from: try fixture("lower45")).filter { $0.partKind == "strength" }
        #expect(cards.prefix(4).map(\.name) == ["Smith squat", "Side plank", "Rest", "Smith squat"])
        #expect(cards.filter { $0.name == "Smith squat" }.map(\.setNo) == [1, 2, 3])
        // 3 × (squat, plank, rest) + 3 × (deadlift, cable lift, rest), less the part's last rest.
        #expect(cards.count == 9 + 8)
        #expect(cards.last?.name == "Half-kneeling cable lift")
    }

    @Test func aFinisherRepeatsItsIntervals() throws {
        let cards = Card.cards(from: try fixture("full60")).filter { $0.partKind == "finisher" }
        #expect(cards.map(\.name) == ["Hard", "Walk", "Hard", "Walk", "Hard", "Walk"])
    }

    @Test func aTrailingRestIsOnlyBetweenRounds() {
        let part = PlanShape.Part(kind: "circuit", minutes: 10, rounds: 2,
                                  steps: [step(.lift, "Row", reps: 10), step(.rest, "Rest", seconds: 60)])
        let cards = Card.cards(from: PlanShape(focus: "upper", minutes: 10, parts: [part]))
        #expect(cards.map(\.name) == ["Row", "Rest", "Row"])
    }

    @Test func aRunCountsDownItsDistanceAtItsSpeed() {
        let run = Card.cards(from: PlanShape(focus: "upper", minutes: 5, parts: [
            .init(kind: "circuit", minutes: 5, rounds: 1, steps: [step(.run, "Run", miles: 0.5, mph: 7.5)]),
        ]))[0]
        #expect(run.plannedSeconds == 240)  // 0.5 mi at 7.5 mph is 4:00
    }
}

@Suite struct Running {
    let lifts = PlanShape.Part(kind: "strength", minutes: 10, rounds: 1, steps: [
        step(.lift, "Bench", sets: 2, reps: 8, weight: 50, swaps: [SwapChoice(exerciseId: "incline", name: "Incline press")]),
        step(.rest, "Rest", seconds: 90),
        step(.lift, "Row", sets: 2, reps: 10, weight: 40),
        step(.rest, "Rest", seconds: 90),
    ])

    @Test func doneLogsTheSetAndCarriesTheWeightToTheNextSet() {
        var w = workout([lifts])
        let events = w.done(reps: 8, weight: 55, at: at(30))
        #expect(events == [.set(exerciseId: "bench", setNo: 1, reps: 8, weight: 55, at: at(30))])
        #expect(w.current?.name == "Rest")
        #expect(w.cards.first { $0.name == "Bench" && $0.setNo == 2 }?.weight == 55)
        #expect(w.totalWeight == 440)
    }

    @Test func aRestStartsByItselfAndEndsByItself() {
        var w = workout([lifts])
        _ = w.done(reps: 8, weight: 50, at: at(30))
        #expect(w.remaining(at: at(60)) == 60)
        #expect(w.tick(at: at(119)).isEmpty)
        #expect(w.current?.name == "Rest")
        _ = w.tick(at: at(120))
        #expect(w.current?.name == "Bench")
        #expect(w.current?.setNo == 2)
    }

    @Test func thirtyMoreSecondsLengthensTheRest() {
        var w = workout([lifts])
        _ = w.done(reps: 8, weight: 50, at: at(0))
        w.moreRest(30, at: at(10))
        _ = w.tick(at: at(100))
        #expect(w.current?.name == "Rest")
        _ = w.tick(at: at(120))
        #expect(w.current?.name == "Bench")
    }

    @Test func pausingStopsEveryClock() {
        var w = workout([lifts])
        _ = w.done(reps: 8, weight: 50, at: at(0))
        w.pause(at: at(30))
        #expect(w.tick(at: at(500)).isEmpty)
        #expect(w.current?.name == "Rest")
        w.resume(at: at(600))
        #expect(w.remaining(at: at(600)) == 60)
        #expect(w.timeLeft(at: at(600)) == 30 * 60 - 30)
    }

    @Test func skipDropsTheRestOfThatMoveInThePart() {
        var w = workout([lifts])
        let events = w.skip(at: at(5))
        #expect(events == [.skip(itemId: "0.0", exerciseId: "bench", at: at(5))])
        #expect(!w.cards.contains { $0.name == "Bench" })
        #expect(w.current?.name == "Rest")
    }

    @Test func swapChangesThisMoveAndItsLaterSets() {
        var w = workout([lifts])
        let events = w.swap(to: SwapChoice(exerciseId: "incline", name: "Incline press"), at: at(5))
        #expect(events == [.swap(itemId: "0.0", from: "bench", to: "incline", at: at(5))])
        let swapped = w.cards.filter { $0.itemId == "0.0" }
        #expect(swapped.allSatisfy { $0.name == "Incline press" && $0.weight == nil })
        #expect(swapped.first?.swapOptions == [SwapChoice(exerciseId: "bench", name: "Bench")])
        _ = w.done(reps: 8, weight: 45, at: at(40))
        #expect(w.sets.last?.exerciseId == "incline")
    }

    @Test func aWorkoutSurvivesBeingSavedAndOpenedAgain() throws {
        var w = workout([lifts])
        _ = w.done(reps: 8, weight: 50, at: at(30))
        let copy = try JSONDecoder().decode(Workout.self, from: JSONEncoder().encode(w))
        #expect(copy.current == w.current)
        #expect(copy.remaining(at: at(60)) == 60)
        #expect(copy.sets == w.sets)
    }
}

@Suite struct Treadmill {
    let runs = PlanShape.Part(kind: "circuit", minutes: 10, rounds: 1, steps: [
        step(.hold, "Plank", seconds: 30),
        step(.run, "Run 0.5 mi", miles: 0.5, mph: 7.5),
        step(.run, "Walk", seconds: 60, miles: 0.058, mph: 3.5),
    ])

    @Test func aRunWaitsForStartThenCountsDown() {
        var w = workout([runs])
        _ = w.next(at: at(0))  // past the plank
        #expect(w.current?.name == "Run 0.5 mi")
        #expect(w.remaining(at: at(30)) == nil)
        w.startClock(at: at(30))
        #expect(w.remaining(at: at(30)) == 240)
        #expect(w.remaining(at: at(150)) == 120)
    }

    @Test func sayingTheSpeedRecountsTheTimeLeft() throws {
        var w = workout([runs])
        _ = w.next(at: at(0))
        w.startClock(at: at(0))
        w.setSpeed(7.8, at: at(120))  // a quarter mile done at 7.5
        let left = try #require(w.remaining(at: at(120)))
        #expect(abs(left - 0.25 / 7.8 * 3600) < 0.01)
        let events = w.tick(at: at(120 + left))
        guard case let .run(zone, miles, target, actual, seconds, _) = events.first else {
            Issue.record("expected a run event"); return
        }
        #expect((zone, miles, target, actual) == ("moderate", 0.5, 7.5, 7.8))
        #expect(seconds == 235)
        #expect(w.runMiles == 0.5)
    }

    @Test func aRunStraightAfterARunStartsByItself() {
        var w = workout([runs])
        _ = w.next(at: at(0))
        w.startClock(at: at(0))
        _ = w.tick(at: at(240))
        #expect(w.current?.name == "Walk")
        #expect(w.isRunning)
        #expect(w.remaining(at: at(270)) != nil)
    }

    @Test func endingMidRunLogsHowFarItGot() {
        var w = workout([runs])
        _ = w.next(at: at(0))
        w.startClock(at: at(0))
        let events = w.end(at: at(120))
        guard case let .run(_, miles, _, _, seconds, _) = events.first else { Issue.record("expected a run event"); return }
        #expect(miles == 0.25)
        #expect(seconds == 120)
        #expect(w.isFinished)
    }

    @Test func aHoldWaitsForStart() {
        var w = workout([runs])
        #expect(w.current?.name == "Plank")
        #expect(!w.isRunning)
        w.startClock(at: at(10))
        _ = w.tick(at: at(40))
        #expect(w.current?.name == "Run 0.5 mi")
    }
}
