import Foundation
import Observation
import UIKit

/// Runs the engine for the Workout screen: the clock, the commands, the queue, and a copy on disk
/// so a closed app picks the workout up where it was.
@MainActor @Observable
final class WorkoutController: VoiceTarget {
    private(set) var workout: Workout
    private(set) var now = Date()
    /// The reps and weight the steppers show for the current lift.
    var reps = 10
    var weight: Double?
    /// Set once you've saved the summary.
    var summarySaved = false
    /// The Watch's heart-rate summary, taken when the workout ends.
    private(set) var hr: Schemas.HrIn?
    /// Set once the end has been handed on: heart rate taken, the workout saved to Apple Health.
    private(set) var wrappedUp = false
    private weak var app: AppModel?
    private var timer: Timer?
    private var shownCard: Int = -1

    init(app: AppModel, workout: Workout) {
        self.app = app
        self.workout = workout
        prepareSteppers()
    }

    /// Starts the clock ticking and keeps the screen awake. The Workout screen calls this when it appears.
    func attach() {
        UIApplication.shared.isIdleTimerDisabled = true
        app?.liveActivity.start(workout)
        app?.watch.now(workout.current, running: workout.isRunning, paused: workout.isPaused)
        app?.watch.clock(workout.wristClock(at: Date()))
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
    }

    /// The Workout screen went away but the workout goes on: its clocks keep running, for the bar at the
    /// bottom of the other screens, the Live Activity and the Watch. The screen may sleep again.
    func hide() {
        UIApplication.shared.isIdleTimerDisabled = false
        if workout.isFinished { detach() }
    }

    func detach() {
        UIApplication.shared.isIdleTimerDisabled = false
        timer?.invalidate()
        timer = nil
    }

    /// Moves the clocks on. The Workout screen's timer calls it; so does the voice coach's, with the screen hidden or locked.
    func tick() {
        now = Date()
        apply { $0.tick(at: now) }
    }

    // MARK: WorkoutCommands

    func done(reps: Int?, weight: Double?, rir: Int?) {
        let reps = reps ?? self.reps
        let weight = weight ?? self.weight
        apply { $0.done(reps: reps, weight: weight, rir: rir, at: Date()) }
    }

    /// "Make today shorter": one cut in the planner's order. Says what went.
    func shorten() -> String? {
        var cut: String?
        change { cut = $0.shorten(at: Date()) }
        return cut
    }

    /// The button on the wrist (`watchButton`): resumes, starts a waiting clock, or finishes what's on the screen.
    func wristDone() {
        if workout.isPaused { resume() }
        else if let card = workout.current, card.isTimed, !workout.isRunning { startClock() }
        else if let card = workout.current, card.isPaced, !card.logsReps { next() }
        else { done(reps: nil, weight: nil) }
    }

    /// Heart rate from the Watch, when it's running.
    var heartRate: Int? { app?.heartRate.map { Int($0.rounded()) } }
    var heartZone: Int? { app?.watch.log.currentZone }

    /// A heart-rate update from the Watch.
    func pulse() {
        now = Date()
        showOnLockScreen()
    }

    func next() { apply { $0.next(at: Date()) } }
    func skip() { apply { $0.skip(at: Date()) } }
    func swap(to choice: SwapChoice) { apply { $0.swap(to: choice, at: Date()) }; prepareSteppers(force: true) }
    func moreRest(seconds: Int) { change { $0.moreRest(Double(seconds), at: Date()) } }
    func startClock() { change { $0.startClock(at: Date()) } }
    func setSpeed(mph: Double) { change { $0.setSpeed(mph, at: Date()) } }
    func pause() { change { $0.pause(at: Date()) } }
    func resume() { change { $0.resume(at: Date()) } }
    func note(_ text: String) { apply { $0.note(text, at: Date()) } }

    func end() {
        apply { $0.end(at: Date()) }
        detach()
        wrapUp()
    }

    /// Once per workout, however it ended (End, or the last move done): the Watch saves it to Apple
    /// Health, or the phone does when no Watch workout is running.
    private func wrapUp() {
        guard let app, !wrappedUp, workout.isFinished else { return }
        wrappedUp = true
        detach()
        app.openWorkout()  // the summary, even if the last move was finished from the wrist
        hr = app.watch.finish(start: workout.startedAt, end: workout.finishedAt ?? Date())
        save()
    }

    /// Effort, energy and sore spots from the summary. Queued, then sent if Prometheus answers.
    func finish(effort: Int?, energy: Int?, sore: [String]) async {
        guard let app, !summarySaved else { return }
        let body = Schemas.FinishIn(endedAt: workout.finishedAt ?? Date(), effortRpe: effort, energy: energy, sore: sore, hr: hr)
        app.queue.finish(session: sessionId, body)
        summarySaved = true
        save()
        await app.queue.flush()
    }

    var sessionId: String { workout.sessionId.uuidString.lowercased() }
    var result: Schemas.FinishOut? { app?.queue.finished[sessionId] }

    // MARK: Plumbing

    private func change(_ body: (inout Workout) -> Void) {
        body(&workout)
        now = Date()
        save()
        showOnLockScreen()
    }

    /// Keeps the Live Activity in step; at the end, takes it down.
    private func showOnLockScreen() {
        guard let app else { return }
        if workout.isFinished {
            app.liveActivity.end(workout)
            app.watch.restEnds(nil)
            app.watch.clock(nil)
            app.cast.update(nil, focus: workout.focus)
            wrapUp()
            return
        }
        app.liveActivity.update(workout, heartRate: heartRate, heartZone: heartZone.map(String.init))
        app.cast.update(workout.activityState(at: now, heartRate: heartRate, heartZone: heartZone.map(String.init)), focus: workout.focus)
        app.watch.now(workout.current, running: workout.isRunning, paused: workout.isPaused)
        app.watch.clock(workout.wristClock(at: now))
        // The Watch taps your wrist 5 seconds before a running rest ends.
        let resting = workout.current?.kind == .rest && !workout.isPaused
        app.watch.restEnds(resting ? workout.remaining(at: now).map { now.addingTimeInterval($0) } : nil)
    }

    private func apply(_ body: (inout Workout) -> [WorkoutEvent]) {
        let events = body(&workout)
        now = Date()
        guard !events.isEmpty || shownCard != workout.cardsLeft else { return }
        for event in events { app?.queue.event(session: sessionId, event.payload) }
        prepareSteppers()
        save()
        showOnLockScreen()
        if !events.isEmpty, let app { Task { await app.queue.flush() } }
    }

    /// A new card starts the steppers at its suggestion, or at what you did on the last set.
    private func prepareSteppers(force: Bool = false) {
        guard force || shownCard != workout.cardsLeft else { return }
        shownCard = workout.cardsLeft
        guard let card = workout.current, card.kind == .lift || (card.isPaced && card.getsReady && card.repsLow != nil) else { return }
        // Steppers on a rest are for the set before it, when that's still to be logged.
        guard card.kind == .lift || workout.unlogged == nil else { return }
        reps = card.repsHigh ?? card.repsLow ?? 10
        weight = card.weight ?? lastWeight(card.exerciseId)
        if card.side == .right, let left = workout.leftHalf { (reps, weight) = (left.reps, left.weight) }  // match the left
    }

    /// What you used last time, from History, for a move the planner has no weight for.
    private func lastWeight(_ exercise: String?) -> Double? {
        guard let exercise, let move = app?.history?.moves.first(where: { $0.exerciseId == exercise }) else { return nil }
        return move.days.first?.sets.compactMap(\.weightLb).max()
    }

    // MARK: Saved copy

    /// One each; "workout.json" is from before the app had users.
    static func file(_ person: Int) -> URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(person == 0 ? "workout.json" : "workout-\(person).json")
    }

    static func adopt(_ owner: Int) {
        let (old, new) = (file(0), file(owner))
        guard FileManager.default.fileExists(atPath: old.path) else { return }
        if FileManager.default.fileExists(atPath: new.path) {
            try? FileManager.default.removeItem(at: old)
        } else {
            try? FileManager.default.moveItem(at: old, to: new)
        }
    }

    private struct Saved: Codable {
        var workout: Workout
        var summarySaved: Bool
        var hr: Schemas.HrIn?
        var wrappedUp: Bool?
    }

    func save() {
        let url = Self.file(app?.person ?? 0)
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? JSONEncoder.api.encode(Saved(workout: workout, summarySaved: summarySaved, hr: hr, wrappedUp: wrappedUp)).write(to: url, options: .atomic)
    }

    static func restore(app: AppModel) -> WorkoutController? {
        guard let data = try? Data(contentsOf: file(app.person)), let saved = try? JSONDecoder.api.decode(Saved.self, from: data) else { return nil }
        let controller = WorkoutController(app: app, workout: saved.workout)
        controller.summarySaved = saved.summarySaved
        controller.hr = saved.hr
        // A copy saved before this flag existed: a finished one was already handed on.
        controller.wrappedUp = saved.wrappedUp ?? saved.workout.isFinished
        return controller
    }

    static func clearSaved(_ person: Int) { try? FileManager.default.removeItem(at: file(person)) }
}
