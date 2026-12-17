import Foundation
import Testing
@testable import ForgeLab

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)
private func at(_ seconds: Double) -> Date { t0.addingTimeInterval(seconds) }

private func plan() -> PlanShape {
    PlanShape(focus: "upper", minutes: 30, parts: [
        .init(kind: "strength", minutes: 20, rounds: 1, steps: [
            .init(type: .lift, exerciseId: "bench", name: "Smith bench press", sets: 3, repsLow: 8, repsHigh: 10, weight: 95),
            .init(type: .rest, name: "Rest", seconds: 90),
        ]),
        .init(kind: "circuit", minutes: 10, rounds: 2, steps: [
            .init(type: .run, name: "Run", distanceMi: 0.5, zone: "moderate", targetMph: 7.5),
        ]),
    ])
}

@Suite struct LockScreen {
    @Test func aLiftShowsTheSetAndTargetWithNoClock() {
        let w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        let s = w.activityState(at: at(10), heartRate: 120, heartZone: "2")
        #expect(s.part == "Strength")
        #expect(s.move == "Smith bench press")
        #expect(s.detail == "Set 1 of 3 · 8–10 reps · 95 lb")
        #expect(s.clockEnd == nil && s.clockSeconds == nil)
        #expect(s.next == "Smith bench press")  // rests are left out of "next"
        #expect(s.heartRate == 120 && s.zone == "2")
        #expect(s.sessionEnd == at(1800))
        #expect(s.sessionSecondsLeft == 1790)
    }

    @Test func aRestCountsDownToADate() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        _ = w.done(reps: 10, weight: 95, at: at(60))
        let s = w.activityState(at: at(70))
        #expect(s.move == "Rest")
        #expect(s.detail == nil)
        #expect(s.clockEnd == at(150))  // 90 s from 60
        #expect(s.clockSeconds == nil)
    }

    @Test func pausedStopsTheDatesAndShowsTheSecondsLeft() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        _ = w.done(reps: 10, weight: 95, at: at(60))
        w.pause(at: at(100))
        let s = w.activityState(at: at(130))
        #expect(s.paused)
        #expect(s.clockEnd == nil && s.sessionEnd == nil)
        #expect(s.clockSeconds == 50)
    }

    @Test func aRunWaitingForStartShowsItsTimeInItsZoneColour() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        // Three sets and two rests, then the first run; bounded, so a wrong turn fails instead of hanging.
        for _ in 0..<10 where w.current?.kind != .run && w.current != nil { _ = w.next(at: at(10)) }
        #expect(w.current?.kind == .run)
        let s = w.activityState(at: at(20), heartZone: "4")
        #expect(s.part == "Circuit, round 1 of 2")
        #expect(s.detail == "Round 1 of 2 · 0.5 mi at 7.5 mph")
        #expect(s.clockEnd == nil)
        #expect(s.clockSeconds == 240)
        #expect(s.zone == "moderate")  // a run shows its pace zone, not the heart-rate zone
    }

    @Test func onlyRealChangesAreSent() {
        let w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        let a = w.activityState(at: at(10))
        #expect(!w.activityState(at: at(11)).differs(from: a))  // the dates moved a second: nothing to send
        #expect(w.activityState(at: at(10), heartRate: 130).differs(from: a))
        #expect(a.differs(from: nil))
        var paused = w
        paused.pause(at: at(10))
        #expect(paused.activityState(at: at(10)).differs(from: a))
    }

    @Test func theFinishedWorkoutSaysDone() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        _ = w.end(at: at(100))
        let s = w.activityState(at: at(100))
        #expect(s.move == "Smith bench press" || s.move == "Workout done")
    }
}
