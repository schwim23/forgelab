import Foundation
import Testing
@testable import ForgeLab

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)
private func at(_ seconds: Double) -> Date { t0.addingTimeInterval(seconds) }

/// The edges and main lift of a workout as the planner sends it: timed moves, a ramp set by reps, a paired plank.
private func plan() -> PlanShape {
    PlanShape(focus: "upper", minutes: 45, parts: [
        .init(kind: "warmup", minutes: 5, rounds: 1, steps: [
            .init(type: .run, name: "Walk", seconds: 60, distanceMi: 3.5 / 60, zone: "walk", targetMph: 3.5),
            .init(type: .stretch, exerciseId: "worlds_greatest_stretch", name: "World's greatest stretch", cue: "Feel the back hip open",
                  repsLow: 5, repsHigh: 5, seconds: 30),
            .init(type: .stretch, exerciseId: "cat_cow", name: "Cat-cow", cue: "Feel the spine round", repsLow: 8, repsHigh: 8, seconds: 40),
            .init(type: .stretch, exerciseId: "bench", name: "Light ramp set: Bench", cue: "Light and smooth", repsLow: 8, repsHigh: 8, weight: 45),
        ]),
        .init(kind: "strength", minutes: 20, rounds: 1, steps: [
            .init(type: .lift, exerciseId: "bench", name: "Bench", sets: 2, repsLow: 8, repsHigh: 10, weight: 90),
            .init(type: .rest, name: "Rest", seconds: 90),
            .init(type: .lift, exerciseId: "row", name: "Row", sets: 2, repsLow: 10, repsHigh: 10, weight: 50),
            .init(type: .rest, name: "Rest", seconds: 90),
        ]),
    ])
}

private func workout() -> Workout { Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0) }

@MainActor
private final class Target: VoiceTarget {
    var workout: Workout
    var now = at(0)
    var heartRate: Int?
    var reps = 10
    var weight: Double? = 90
    init(_ w: Workout) { workout = w }
    func done(reps: Int?, weight: Double?, rir: Int?) { _ = workout.done(reps: reps ?? self.reps, weight: weight ?? self.weight, rir: rir, at: now) }
    func next() { _ = workout.next(at: now) }
    func skip() { _ = workout.skip(at: now) }
    func swap(to choice: SwapChoice) { _ = workout.swap(to: choice, at: now) }
    func moreRest(seconds: Int) { workout.moreRest(Double(seconds), at: now) }
    func startClock() { workout.startClock(at: now) }
    func setSpeed(mph: Double) { workout.setSpeed(mph, at: now) }
    func pause() { workout.pause(at: now) }
    func resume() { workout.resume(at: now) }
    func note(_ text: String) {}
    func end() { _ = workout.end(at: now) }
    func shorten() -> String? { nil }

    /// Through the warm-up, to the first lift.
    func toTheLifts() { while workout.current?.kind != .lift { next() } }
}

@Suite struct TimeToChange {
    @Test func everyTimedMoveAndSideGetsTimeToChangeFirst() {
        let cards = workout().cards.prefix { $0.partKind == "warmup" }
        #expect(cards.map(\.name) == ["Walk", "Next: World's greatest stretch", "World's greatest stretch", "Switch sides", "World's greatest stretch",
                                      "Next: Cat-cow", "Cat-cow", "Light ramp set: Bench"])
        #expect(cards.map(\.seconds) == [60, 10, 30, 5, 30, 10, 40, nil])
        #expect(cards.map(\.kind) == [.run, .rest, .stretch, .rest, .stretch, .rest, .stretch, .stretch])
    }

    @Test func theClockRunsThroughThemAndStopsAtTheRampSet() {
        var w = workout()
        w.startClock(at: at(0))
        func name(_ s: Double) -> String? { _ = w.tick(at: at(s)); return w.current?.name }
        #expect(name(60) == "Next: World's greatest stretch")
        #expect(name(69) == "Next: World's greatest stretch")
        #expect(name(70) == "World's greatest stretch" && w.current?.side == .left)
        #expect(name(100) == "Switch sides")
        #expect(name(105) == "World's greatest stretch" && w.current?.side == .right)
        #expect(name(135) == "Next: Cat-cow")
        #expect(name(145) == "Cat-cow")
        #expect(name(185) == "Light ramp set: Bench")
        // By reps: nothing runs out, however long it takes.
        #expect(w.current?.isTimed == false && w.current?.target == "8 reps · 45 lb")
        #expect(w.current?.watchButton(running: false) == "Done")
        #expect(name(900) == "Light ramp set: Bench")
        // Done, and not logged: it's half the weight, so it must not shape the next one.
        #expect(w.done(reps: 8, weight: 45, at: at(901)).isEmpty && w.sets.isEmpty)
        #expect(w.current?.name == "Bench")
    }

    @Test func aMoveIsIntroducedWhileYouGetIntoIt() {
        var w = workout()
        w.startClock(at: at(0))
        var tracker = CueTracker()
        var said: [String] = []
        for s in stride(from: 0.0, through: 190, by: 0.5) { _ = w.tick(at: at(s)); said += tracker.cues(w, at: at(s)) }
        #expect(said == ["Walk, one minute at three point five.", "Thirty seconds.", "Ten seconds.",
                         "Next: World's greatest stretch. Left side first. Five reps. Feel the back hip open.", "Go.",
                         "Switch sides.", "Right side.", "Next: Cat-cow. Eight reps. Feel the spine round.", "Go.",
                         "Light ramp set: Bench. Eight reps at forty-five. Light and smooth."])
    }

    @Test func skippingAMoveTakesItsOtherSideToo() {
        var w = workout()
        _ = w.next(at: at(1))
        _ = w.next(at: at(2))
        #expect(w.current?.name == "World's greatest stretch")
        _ = w.skip(at: at(3))
        #expect(w.current?.name == "Next: Cat-cow")
    }
}

@MainActor @Suite struct NextAndPause {
    private func say(_ words: String, _ t: Target) -> String? { CommandRunner().run(VoiceGrammar.parse(words), on: t, at: t.now) }

    @Test func nextLogsTheSetAndGoesOnToTheNextOne() {
        let t = Target(workout())
        t.toTheLifts()
        #expect(say("coach next", t) == "Ten at ninety, logged.")
        #expect(t.workout.sets.map(\.reps) == [10])
        #expect(t.workout.current?.name == "Bench" && t.workout.current?.setNo == 2)  // past the rest
        #expect(say("coach, done", t) == "Ten at ninety, logged.")
        #expect(t.workout.current?.kind == .rest)  // "done" keeps it
        #expect(say("coach next set", t) == nil)
        #expect(t.workout.current?.name == "Row" && t.workout.sets.count == 2)
    }

    @Test func nextLeavesTimeToGetIntoATimedMove() {
        let t = Target(workout())
        _ = say("next", t)
        #expect(t.workout.current?.name == "Next: World's greatest stretch")
        _ = say("next", t)
        #expect(t.workout.current?.side == .left && t.workout.isRunning)
        _ = say("next", t)
        #expect(t.workout.current?.name == "Switch sides")
    }

    @Test func pauseAndResumeWorkInEveryPartOfAWorkout() {
        let t = Target(workout())
        var seen: Set<Card.Kind> = []
        while let card = t.workout.current, !t.workout.isFinished {
            seen.insert(card.kind)
            if card.isTimed { t.startClock() }
            let left = t.workout.remaining(at: t.now)
            #expect(say("Coach, pause.", t) == "Paused.")
            t.now += 600
            #expect(t.workout.tick(at: t.now).isEmpty && t.workout.current == card)
            #expect(t.workout.remaining(at: t.now) == left)
            #expect(say("coach résumé", t) == "Resuming.")
            #expect(!t.workout.isPaused && t.workout.remaining(at: t.now) == left)
            t.next()
        }
        #expect(seen == [.run, .rest, .stretch, .lift])
    }

    @Test func nextWhilePausedCarriesOn() {
        let t = Target(workout())
        t.toTheLifts()
        _ = say("pause", t)
        _ = say("next", t)
        #expect(!t.workout.isPaused && t.workout.current?.setNo == 2)
    }
}

/// "Coach, pause" while the coach itself is talking, or the TV is.
@Suite struct TalkingOverTheCoach {
    private let airpods = VoiceRoute.headset("AirPods Pro")

    @Test func theMicStaysOpenUnlessItWouldTakeItsOwnVoice() {
        let gate = VoiceGate()
        func shut(_ route: VoiceRoute, _ mode: ListenMode) -> Bool { gate.muted(speaking: true, holding: false, route: route, mode: mode, at: t0) }
        #expect(!shut(.phone, .wakeWord) && !shut(airpods, .wakeWord) && !shut(airpods, .always))
        #expect(shut(.phone, .always) && shut(.phone, .hold))
    }

    @Test func coachAndAControlWordCountInTheMiddleOfItsOwnLine() {
        var u = Utterances()
        u.partial("step into a long lunge", at: t0)
        #expect(u.interruption(anywhere: true) == nil)
        u.partial("step into a long lunge coach pause hands on", at: at(1))
        #expect(u.interruption(anywhere: true) == "pause")
        #expect(u.interruption(anywhere: true) == nil)  // once
        u.dropEcho()
        #expect(u.due(at: at(9)) == nil)
        u.partial("step into a long lunge coach pause hands on coach resume", at: at(20))
        #expect(u.interruption(anywhere: false) == "resume" || u.due(at: at(22)) == "coach resume")
    }

    @Test func whatTheCoachSaidIsDroppedButNotACoachJustSaid() {
        var u = Utterances()
        u.partial("ten at fifty", at: t0)
        u.dropEcho()
        #expect(u.due(at: at(5)) == nil)
        u.partial("ten at fifty coach", at: at(6))
        u.dropEcho()
        u.partial("ten at fifty coach done", at: at(7))
        #expect(u.due(at: at(9)) == "coach done")
        #expect(u.final("Ten at fifty. Coach, done.") == nil)
    }

    @Test func withoutTheCoachTalkingItHasToStartTheLine() {
        #expect(VoiceGate.interruption(in: ["coach", "next"], anywhere: false) == 1)
        #expect(VoiceGate.interruption(in: ["hey", "coach", "pause"], anywhere: false) == 2)
        #expect(VoiceGate.interruption(in: ["their", "coach", "next", "season"], anywhere: false) == nil)
        #expect(VoiceGate.interruption(in: ["coach", "what's", "next"], anywhere: true) == nil)
    }

    @Test func behindTheTelevisionItHasToEndTheLine() {
        var gate = VoiceGate()
        #expect(gate.judge("what a game coach next set please", route: .phone, mode: .wakeWord, at: t0) == .command("next"))
        #expect(gate.judge("and their coach next season", route: .phone, mode: .wakeWord, at: t0) == .ignored)
    }

    @Test func coachAloneWaitsForTheRestOnAHeadsetToo() {
        var gate = VoiceGate()
        #expect(gate.judge("Coach.", route: airpods, mode: .wakeWord, at: t0) == .armed)
        #expect(gate.judge("pause", route: airpods, mode: .wakeWord, at: at(2)) == .command("pause"))
    }
}

@Suite struct CountdownOnTheWrist {
    @Test func itRunsStandsStillAndGoesAway() {
        var w = workout()
        #expect(w.wristClock(at: at(0)) == WristClock(left: 60))  // a run waiting for Start
        _ = w.next(at: at(0))
        _ = w.next(at: at(0))
        #expect(w.current?.kind == .stretch)
        let clock = w.wristClock(at: at(10))
        #expect(clock == WristClock(ends: at(30)))
        #expect(clock?.seconds(at: at(10)) == 20 && clock?.seconds(at: at(29.5)) == 1 && clock?.seconds(at: at(30)) == 0)
        #expect(clock?.seconds(at: at(40)) == nil)  // over, and the phone went quiet
        w.pause(at: at(12))
        #expect(w.wristClock(at: at(50))?.seconds(at: at(60)) == 18)
        w.resume(at: at(50))
        while w.current?.kind != .lift { _ = w.next(at: at(60)) }
        #expect(w.wristClock(at: at(61)) == nil)  // by reps: no countdown
    }

    @Test func itsSentOnlyWhenItChanges() {
        #expect(WristClock(ends: at(30)).isSame(as: WristClock(ends: at(30.4))))
        #expect(!WristClock(ends: at(60)).isSame(as: WristClock(ends: at(30))))
        #expect(!WristClock(left: 20).isSame(as: WristClock(ends: at(20))) && !WristClock(left: 20).isSame(as: nil))
    }

    @Test func theMessageGetsThereAndAnOldWatchIgnoresWhatItDoesntKnow() {
        for clock in [WristClock(ends: t0), WristClock(left: 12), nil] {
            #expect(WatchMessage.from(WatchMessage.clock(clock).data) == .clock(clock))
        }
        #expect(WatchMessage.from(Data(#"{"fromTheFuture":{}}"#.utf8)) == nil)
    }
}
