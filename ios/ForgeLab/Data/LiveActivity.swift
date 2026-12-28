import ActivityKit
import Foundation

extension Card {
    /// The target under the move's name: "8–10 reps · 50 lb", "0.5 mi at 7.5 mph", "Bike, moderate effort".
    var target: String? {
        switch kind {
        case .run:
            if let effort { return effort }
            guard let d = distanceMi, let mph = targetMph else { return nil }
            if isPaced || isByTime {
                return ["\(ForgeLab.mph(mph)) mph", inclinePct.map { "\($0)% incline" }].compactMap { $0 }.joined(separator: " · ")
            }
            return "\(miles(d)) mi at \(ForgeLab.mph(mph)) mph"
        case .lift:
            return [reps, weight.map { "\(number($0)) lb" }].compactMap { $0 }.joined(separator: " · ").nilIfEmpty
        case .rest where getsReady, .stretch where !isPaced:
            return [reps, weight.map { "\(number($0)) lb" }].compactMap { $0 }.joined(separator: " · ").nilIfEmpty
        case .stretch where isPaced, .hold where isPaced:
            return weight.map { "\(number($0)) lb" }
        default:
            return nil
        }
    }

    /// The button that finishes this card, on the phone.
    var doneLabel: String { side.map { "\($0.label) done" } ?? "Done" }

    /// The same on the Watch, where one button does whatever comes next.
    func watchButton(running: Bool, paused: Bool = false) -> String {
        if paused { return "Resume" }
        if kind == .rest || kind == .stretch { return isTimed ? "Next" : "Done" }
        if isTimed && !(isPaced && logsReps) { return running ? "Done" : "Start" }
        return side == nil ? "Done set" : doneLabel
    }

    /// "Circuit, round 2 of 3".
    var partLine: String { partKind.partName + (rounds > 1 ? ", round \(round) of \(rounds)" : "") }

    /// "Set 2 of 3", "Round 2 of 3", or nil for a one-off.
    var setLine: String? {
        guard kind != .rest, sets > 1 else { return nil }
        return "\(partKind == "strength" ? "Set" : partKind == "stretch" ? "Hold" : "Round") \(setNo) of \(sets)"
    }
}

extension Workout {
    /// What comes after this, unless the card says so itself ("Next: Goblet squat").
    var nextName: String? { current?.getsReady == true ? nil : upNext?.fullName }

    /// The countdown on the wrist: a clock that runs, or one that's paused or waits for Start. Nil with no clock.
    func wristClock(at now: Date) -> WristClock? {
        guard !isFinished, let card = current, card.isTimed else { return nil }
        guard let left = remaining(at: now) else { return WristClock(left: card.plannedSeconds) }
        return isPaused ? WristClock(left: left) : WristClock(ends: now.addingTimeInterval(left))
    }

    /// What the Lock Screen shows right now. Pure, so it's tested; the clock's end is a date, so the
    /// system counts it down without the app waking up.
    func activityState(at now: Date, heartRate: Int? = nil, heartZone: String? = nil) -> WorkoutActivityAttributes.ContentState {
        let card = current
        let left = remaining(at: now)
        let running = !isPaused && left != nil
        return .init(
            part: card?.partLine ?? "Done",
            move: card?.name ?? "Workout done",
            detail: card.map { [$0.sideLine, $0.setLine, $0.target].compactMap { $0 }.joined(separator: " · ") }?.nilIfEmpty,
            clockEnd: running ? now.addingTimeInterval(left ?? 0) : nil,
            clockSeconds: running ? nil : card.flatMap { $0.isTimed ? (left ?? $0.plannedSeconds) : nil },
            paused: isPaused,
            next: nextName,
            heartRate: heartRate,
            zone: card?.kind == .run ? card?.zone : heartZone,
            sessionEnd: isPaused ? nil : now.addingTimeInterval(timeLeft(at: now)),
            sessionSecondsLeft: timeLeft(at: now)
        )
    }
}

/// Starts, updates and ends the workout's Live Activity. Updates only when what it shows changes.
@MainActor
final class LiveActivityController {
    private var activity: Activity<WorkoutActivityAttributes>?
    private var last: WorkoutActivityAttributes.ContentState?

    func start(_ workout: Workout, at now: Date = Date()) {
        guard activity == nil, ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        // A workout restored after the app closed may still have its activity up.
        activity = Activity<WorkoutActivityAttributes>.activities.first
        if activity != nil { update(workout, at: now); return }
        let state = workout.activityState(at: now)
        do {
            activity = try Activity.request(
                attributes: .init(focus: workout.focus, travel: workout.travel),
                content: .init(state: state, staleDate: nil))
            last = state
        } catch {
            activity = nil  // Live Activities off, or too many: the workout runs the same without one
        }
    }

    func update(_ workout: Workout, heartRate: Int? = nil, heartZone: String? = nil, at now: Date = Date()) {
        guard let activity else { return }
        let state = workout.activityState(at: now, heartRate: heartRate, heartZone: heartZone)
        guard state.differs(from: last) else { return }
        last = state
        let id = activity.id
        // Activity isn't Sendable: find it again inside the task by its id.
        Task.detached {
            for a in Activity<WorkoutActivityAttributes>.activities where a.id == id {
                await a.update(.init(state: state, staleDate: nil))
            }
        }
    }

    func end(_ workout: Workout?) {
        let final = workout?.activityState(at: Date())
        (activity, last) = (nil, nil)
        Task.detached {
            for activity in Activity<WorkoutActivityAttributes>.activities {
                await activity.end(final.map { .init(state: $0, staleDate: nil) }, dismissalPolicy: .immediate)
            }
        }
    }
}

extension WorkoutActivityAttributes.ContentState {
    /// Changed enough to send: anything but the dates drifting by under two seconds.
    func differs(from other: Self?) -> Bool {
        guard let other else { return true }
        func near(_ a: Date?, _ b: Date?) -> Bool {
            switch (a, b) {
            case (nil, nil): true
            case let (a?, b?): abs(a.timeIntervalSince(b)) < 2
            default: false
            }
        }
        var a = self, b = other
        guard near(a.clockEnd, b.clockEnd), near(a.sessionEnd, b.sessionEnd) else { return true }
        (a.clockEnd, a.sessionEnd, b.clockEnd, b.sessionEnd) = (nil, nil, nil, nil)
        a.sessionSecondsLeft = 0; b.sessionSecondsLeft = 0
        a.clockSeconds = a.clockSeconds.map { $0.rounded() }; b.clockSeconds = b.clockSeconds.map { $0.rounded() }
        return a != b
    }
}
