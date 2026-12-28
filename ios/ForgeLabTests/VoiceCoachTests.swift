import AVFoundation
import Foundation
import Testing
@testable import ForgeLab

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)
private func at(_ seconds: Double) -> Date { t0.addingTimeInterval(seconds) }

private func lift(_ name: String, sets: Int = 3, reps: (Int, Int) = (8, 10), weight: Double? = 50,
                  swaps: [SwapChoice] = []) -> PlanShape.Step {
    .init(type: .lift, exerciseId: name.lowercased().replacingOccurrences(of: " ", with: "_"), name: name, sets: sets,
          repsLow: reps.0, repsHigh: reps.1, weight: weight, swapOptions: swaps)
}
private let rest = PlanShape.Step(type: .rest, name: "Rest", seconds: 90)
private let run = PlanShape.Step(type: .run, name: "Run", distanceMi: 0.5, zone: "moderate", targetMph: 7.5)

/// Strength (bench and plank, row and plank), a 3-round circuit with a run, a 2-round finisher.
private func plan() -> PlanShape {
    PlanShape(focus: "upper", minutes: 45, parts: [
        .init(kind: "strength", minutes: 20, rounds: 1, steps: [
            lift("Bench press", swaps: [.init(exerciseId: "db_press", name: "Dumbbell press"), .init(exerciseId: "pushup", name: "Push-up")]),
            .init(type: .hold, exerciseId: "plank", name: "Plank", seconds: 30), rest,
            lift("Row"), .init(type: .hold, exerciseId: "plank", name: "Plank", seconds: 30), rest,
        ]),
        .init(kind: "circuit", minutes: 15, rounds: 3, steps: [lift("Curl", sets: 3, reps: (12, 12), weight: 20), run, .init(type: .rest, name: "Rest", seconds: 60)]),
        .init(kind: "finisher", minutes: 6, rounds: 2, steps: [.init(type: .run, name: "Hard", seconds: 60, zone: "hard", targetMph: 8.5), .init(type: .run, name: "Walk", seconds: 60, zone: "walk", targetMph: 3.5)]),
    ])
}

/// The engine behind the voice commands, as the Workout screen's controller does it.
@MainActor
private final class FakeTarget: VoiceTarget {
    var workout: Workout
    var now: Date
    var heartRate: Int?
    var reps = 10
    var weight: Double? = 50
    var notes: [String] = []
    init(_ w: Workout, now: Date) { (workout, self.now) = (w, now) }
    func done(reps: Int?, weight: Double?, rir: Int?) { _ = workout.done(reps: reps ?? self.reps, weight: weight ?? self.weight, rir: rir, at: now) }
    func next() { _ = workout.next(at: now) }
    func skip() { _ = workout.skip(at: now) }
    func swap(to choice: SwapChoice) { _ = workout.swap(to: choice, at: now) }
    func moreRest(seconds: Int) { workout.moreRest(Double(seconds), at: now) }
    func startClock() { workout.startClock(at: now) }
    func setSpeed(mph: Double) { workout.setSpeed(mph, at: now) }
    func pause() { workout.pause(at: now) }
    func resume() { workout.resume(at: now) }
    func note(_ text: String) { notes.append(text) }
    func end() { _ = workout.end(at: now) }
    func shorten() -> String? { workout.shorten(at: now) }
}

@Suite struct Cues {
    @Test func aLiftSaysTheSetAndTarget() {
        let card = Card.cards(from: plan())[0]
        #expect(Cue.intro(card) == "Bench press, set one of three. Eight to ten at fifty.")
    }

    @Test func aWarmUpStepSaysItsTimeSpeedInclineAndFeel() {
        let cards = Card.cards(from: PlanShape(focus: "upper", minutes: 30, parts: [.init(kind: "warmup", minutes: 5, rounds: 1, steps: [
            .init(type: .run, name: "Incline walk", seconds: 80, distanceMi: 0.078, zone: "walk", targetMph: 3.5, inclinePct: 8),
            .init(type: .stretch, exerciseId: "inchworm", name: "Inchworm", cue: "Feel the hamstrings", repsLow: 5, repsHigh: 5, seconds: 30),
            .init(type: .stretch, exerciseId: "leg_swing", name: "Leg swing", cue: "Feel the hip loosen", repsLow: 10, repsHigh: 10, seconds: 15),
            .init(type: .stretch, exerciseId: "bench", name: "Light ramp set: Bench", cue: "Light and smooth", repsLow: 8, repsHigh: 8, weight: 45, seconds: 30),
        ])])).filter { !$0.isChange }
        #expect(cards.map(Cue.intro) == [
            "Incline walk, eighty seconds at three point five, eight percent incline.",
            "Inchworm. Five reps. Feel the hamstrings.",
            "Leg swing. Left side first. Ten reps. Feel the hip loosen.",
            "Now the right side. Ten reps.",
            "Light ramp set: Bench. Eight reps at forty-five. Light and smooth.",
        ])
        #expect(cards.map(\.target) == ["3.5 mph · 8% incline", "5 reps", "10 reps", "10 reps", "8 reps · 45 lb"])
    }

    @Test func aCoolDownStretchSaysItsHoldFeelAndBreath() {
        let cards = Card.cards(from: PlanShape(focus: "upper", minutes: 30, parts: [.init(kind: "cooldown", minutes: 5, rounds: 1, steps: [
            .init(type: .run, name: "Cool-down walk", seconds: 120, distanceMi: 0.1, zone: "walk", targetMph: 3),
            .init(type: .stretch, exerciseId: "quad_stretch", name: "Quad stretch", cue: "Feel the thigh. Breathe slowly", seconds: 30),
            .init(type: .stretch, exerciseId: "childs_pose", name: "Child's pose", cue: "Once more. Breathe slowly", seconds: 30),
        ])])).filter { !$0.isChange }
        #expect(cards.map(Cue.intro) == [
            "Cool-down walk, two minutes at three.",
            "Quad stretch. Left side first. Thirty seconds. Feel the thigh. Breathe slowly.",
            "Now the right side. Thirty seconds.",
            "Once more. Breathe slowly.",
        ])
    }

    @Test func aRunSaysDistanceAndSpeed() throws {
        let card = try #require(Card.cards(from: plan()).first { $0.kind == .run })
        #expect(Cue.intro(card) == "Run: half a mile at seven point five.")
    }

    @Test func aBikeIntervalSaysEffortAndTime() {
        let card = Card(part: 0, partKind: "finisher", step: 0, round: 1, rounds: 1, setNo: 1, sets: 1, kind: .run,
                        name: "Bike, steady", seconds: 240, zone: "moderate", mode: "bike")
        #expect(Cue.intro(card) == "Bike, moderate effort, four minutes.")
    }

    @Test func restsAndDurations() {
        #expect(Cue.duration(90) == "ninety seconds")
        #expect(Cue.duration(45) == "forty-five seconds")
        #expect(Cue.duration(60) == "one minute")
        #expect(Cue.duration(150) == "two and a half minutes")
        #expect(Cue.duration(240) == "four minutes")
        #expect(Cue.logged(reps: 10, weight: 52.5) == "Ten at fifty-two and a half, logged.")
        #expect(Cue.logged(reps: 12, weight: nil) == "Twelve, logged.")
    }

    @Test func theToneIsAPlayableSound() throws {
        let player = try AVAudioPlayer(data: Speaker.toneData())
        #expect(abs(player.duration - 0.12) < 0.01)
    }

    /// The mic's session is active all workout, so if it ducked your music, the music would stay down.
    @MainActor @Test func theCoachDucksInASessionOfItsOwn() throws {
        let speaker = Speaker()
        #expect(!speaker.synth.usesApplicationAudioSession)
        try AudioRoute.activate()
        defer { AudioRoute.deactivate() }
        speaker.say("Ten seconds.")
        let options = AVAudioSession.sharedInstance().categoryOptions
        #expect(options.contains(.mixWithOthers) && !options.contains(.duckOthers))
        speaker.stop()
    }

    @MainActor @Test func theAudioTraceSaysWhenTheMusicStopped() throws {
        let file = URL.temporaryDirectory.appending(path: "trace-\(UUID().uuidString).txt")
        defer { try? FileManager.default.removeItem(at: file) }
        var music = true
        let trace = AudioTrace(file: file, otherPlaying: { music })
        func lines() throws -> [Substring] { try String(contentsOf: file, encoding: .utf8).split(separator: "\n") }
        trace.note("session active")
        trace.check()
        #expect(try lines().count == 1)  // nothing changed
        music = false
        trace.check()
        trace.check()
        let now = try lines()
        #expect(now.count == 2 && now[0].contains("PLAYING | session active") && now[1].contains("silent | other audio stopped"))
        for _ in 0..<(AudioTrace.longest + 10) { trace.note("coach speaks") }
        #expect(try lines().count == AudioTrace.longest)
    }

    @Test func countdownMarks() throws {
        let cards = Card.cards(from: plan())
        let runCard = try #require(cards.first { $0.kind == .run })
        let restCard = try #require(cards.first { $0.kind == .rest })
        #expect(Cue.countdown(runCard, from: 31, to: 29.5) == "Thirty seconds.")
        #expect(Cue.countdown(runCard, from: 10.4, to: 9.9) == "Ten seconds.")
        #expect(Cue.countdown(runCard, from: 50, to: 49) == nil)
        #expect(Cue.countdown(restCard, from: 10.2, to: 9.7) == "Ten seconds.")
        #expect(Cue.countdown(restCard, from: 31, to: 29) == nil)  // rests only call the last ten
    }

    @Test func theTrackerSaysEachCardOnceAndTheMarks() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        var tracker = CueTracker()
        #expect(tracker.cues(w, at: at(0)) == ["Bench press, set one of three. Eight to ten at fifty."])
        #expect(tracker.cues(w, at: at(1)).isEmpty)
        _ = w.done(reps: 10, weight: 50, at: at(30))
        #expect(tracker.cues(w, at: at(30)) == ["Plank, thirty seconds."])
        w.startClock(at: at(31))
        #expect(tracker.cues(w, at: at(50)).isEmpty)
        #expect(tracker.cues(w, at: at(52)) == ["Ten seconds."])
        #expect(tracker.cues(w, at: at(53)).isEmpty)
    }
}

@MainActor @Suite struct Commands {
    @Test func doneLogsWhatWasSaidAndConfirms() {
        let t = FakeTarget(Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0), now: at(30))
        let reply = CommandRunner().run(.done(reps: 8, weight: 55, rir: 3), on: t)
        #expect(reply == "Eight at fifty-five, logged.")
        #expect(t.workout.sets.last?.reps == 8 && t.workout.sets.last?.weight == 55)
    }

    @Test func doneWithNothingSaidLogsTheSteppers() {
        let t = FakeTarget(Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0), now: at(30))
        #expect(CommandRunner().run(.done(reps: nil, weight: nil, rir: nil), on: t) == "Ten at fifty, logged.")
    }

    @Test func swapOffersTwoThenPicks() {
        let t = FakeTarget(Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0), now: at(5))
        let runner = CommandRunner()
        #expect(runner.run(.pick(1), on: t) == "Say swap first.")
        #expect(runner.run(.swap, on: t) == "Dumbbell press or Push-up?")
        #expect(runner.run(.pick(2), on: t) == "Push-up.")
        #expect(t.workout.current?.name == "Push-up")
    }

    @Test func speedStartsTheRunAndIsLogged() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        while let c = w.current, c.kind != .run { _ = w.next(at: at(1)) }
        let t = FakeTarget(w, now: at(10))
        #expect(CommandRunner().run(.speed(mph: 7.8), on: t) == "Seven point eight.")
        #expect(t.workout.isRunning && t.workout.mph == 7.8)
        #expect(CommandRunner().run(.speed(mph: 7.8), on: FakeTarget(Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0), now: at(1)))
                == "Not on the treadmill.")
    }

    @Test func pauseResumeAndMoreRest() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        _ = w.done(reps: 10, weight: 50, at: at(10))
        _ = w.next(at: at(11))  // past the plank to the rest
        let t = FakeTarget(w, now: at(20))
        let runner = CommandRunner()
        #expect(t.workout.current?.kind == .rest)
        #expect(runner.run(.moreRest(seconds: 30), on: t) == "Thirty seconds more.")
        #expect(runner.run(.pause, on: t) == "Paused.")
        #expect(runner.run(.pause, on: t) == "Already paused.")
        #expect(runner.run(.start, on: t) == "Resuming.")
        #expect(!t.workout.isPaused)
    }

    @Test func questionsGetSpokenAnswers() {
        let t = FakeTarget(Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0), now: at(60))
        t.heartRate = 128
        let runner = CommandRunner()
        let status = runner.run(.status, on: t, at: t.now) ?? ""
        #expect(status.hasPrefix("Heart rate one hundred twenty-eight. Forty-four minutes left. Zero of nine sets done"))
        #expect(runner.run(.whatsNext, on: t) == "Next: Plank, thirty seconds.")
        #expect(runner.run(.howManyLeft, on: t, at: t.now) == "Three sets of this one left, this one included. Forty-four minutes left in the session.")
    }

    @Test func unknownChangesNothing() {
        let t = FakeTarget(Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0), now: at(5))
        let before = t.workout.cardsLeft
        #expect(CommandRunner().run(VoiceGrammar.parse("what's the weather"), on: t) == "Didn't catch that.")
        #expect(t.workout.cardsLeft == before && t.workout.sets.isEmpty)
    }

    @Test func notesAndEnd() {
        let t = FakeTarget(Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0), now: at(5))
        #expect(CommandRunner().run(VoiceGrammar.parse("shoulder feels tight"), on: t) == "Noted. Say swap if you want another move.")
        #expect(t.notes == ["Shoulder feels tight"])
        #expect(CommandRunner().run(.end, on: t) == "Workout over. Nice work.")
        #expect(t.workout.isFinished)
    }
}

@Suite struct Shorter {
    @Test func theFinisherGoesFirstThenCircuitRoundsThenStrengthSets() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: plan(), startedAt: t0)
        let total = w.cards.count
        #expect(w.shorten(at: at(5)) == "the finisher")
        #expect(!w.cards.contains { $0.partKind == "finisher" })
        #expect(w.cards.count == total - 4)

        #expect(w.shorten(at: at(6)) == "a round of the circuit")
        let circuit = w.cards.filter { $0.partKind == "circuit" }
        #expect(circuit.map(\.round).max() == 2)
        #expect(circuit.allSatisfy { $0.rounds == 2 })
        #expect(circuit.last?.kind != .rest)  // no rest left dangling after the last round
        #expect(circuit.filter { $0.name == "Curl" }.allSatisfy { $0.sets == 2 })

        #expect(w.shorten(at: at(7)) == "a round of the circuit")
        #expect(w.cards.filter { $0.partKind == "circuit" }.map(\.round).max() == 1)

        #expect(w.shorten(at: at(8)) == "a set of each lift")
        let strength = w.cards.filter { $0.partKind == "strength" }
        #expect(strength.filter { $0.name == "Bench press" }.count == 2)
        #expect(strength.filter { $0.name == "Row" }.count == 2)
        #expect(strength.filter { $0.name == "Row" }.allSatisfy { $0.sets == 2 })
        #expect(strength.last?.kind != .rest)
    }

    @Test func theCardYoureOnIsNeverCut() {
        var w = Workout(sessionId: UUID(), planId: "p", plan: PlanShape(focus: "upper", minutes: 10, parts: [
            .init(kind: "strength", minutes: 10, rounds: 1, steps: [lift("Bench press", sets: 2)]),
        ]), startedAt: t0)
        _ = w.done(reps: 10, weight: 50, at: at(10))  // now on set 2, the last
        #expect(w.shorten(at: at(11)) == nil)
        #expect(w.current?.setNo == 2)
    }
}
