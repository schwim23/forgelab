import Foundation

/// What the Watch and the phone send each other over the mirrored workout session
/// (HKWorkoutSession.sendToRemoteWorkoutSession). Compiled into both apps.
enum WatchMessage: Codable, Equatable, Sendable {
    /// Watch → phone, every few seconds: heart rate and active calories so far.
    case pulse(bpm: Double?, kcal: Double?, at: Date)
    /// Phone → Watch: the current rest ends at this time (nil: no rest running). The Watch taps your wrist 5 s before.
    case restEnds(Date?)
    /// Watch → phone: you tapped Done on the wrist; log the set as suggested.
    case doneSet
    /// Phone → Watch: the workout's over; end and save it to Health.
    case end
    /// Phone → Watch: the workout's over and the phone already saved it (the Watch was out of reach): end, save nothing.
    case discard
    /// Phone → Watch: the move on the phone's screen ("Side plank", "Left side · Set 1 of 3") and what its button does.
    case now(move: String, detail: String?, button: String)
    /// Phone → Watch: the clock of the set or rest you're on; nil with none. A Watch app from before this ignores it.
    case clock(WristClock?)
    /// Phone → Watch, at the start: max heart rate from Settings, for the zone on the wrist.
    case zones(maxHR: Double)

    var data: Data { (try? JSONEncoder().encode(self)) ?? Data() }
    static func from(_ data: Data) -> WatchMessage? { try? JSONDecoder().decode(WatchMessage.self, from: data) }
}

/// The countdown beside the workout's timer on the wrist. The Watch counts down to a time by itself, so the phone sends
/// one only when it changes.
struct WristClock: Codable, Equatable, Sendable {
    /// When a running clock reaches zero.
    var ends: Date?
    /// Seconds on one that stands still: paused, or waiting for Start.
    var left: Double?

    /// Seconds to show, or nil once it's over and nothing newer came.
    func seconds(at now: Date) -> Int? {
        guard let ends else { return left.map { Int($0.rounded(.up)) } }
        let left = ends.timeIntervalSince(now)
        return left > -2 ? max(0, Int(left.rounded(.up))) : nil
    }

    /// The same clock, give or take the second it takes to send.
    func isSame(as other: WristClock?) -> Bool {
        guard let other else { return false }
        if let a = ends, let b = other.ends { return abs(a.timeIntervalSince(b)) < 1 }
        return ends == nil && other.ends == nil && left?.rounded() == other.left?.rounded()
    }
}

/// When the Watch's workout should stop by itself. A running workout session keeps the Watch awake and its
/// heart-rate sensor on, so one that outlives the phone's workout drains the battery.
enum WatchLife {
    /// How long the Watch carries on alone after losing the phone.
    static let alone: TimeInterval = 30 * 60
    /// No session is this long; it was forgotten.
    static let longest: TimeInterval = 3 * 3600
    /// The Watch can take this long to open and start, by when the phone's workout may be over.
    static let slowStart: TimeInterval = 120

    /// On the Watch: why to stop now, or nil to carry on. `lostSince`: when the phone dropped out, nil while it's there.
    static func stopReason(startedAt: Date, lostSince: Date?, now: Date) -> String? {
        if now.timeIntervalSince(startedAt) >= longest { return "it ran for 3 hours" }
        if let lostSince, now.timeIntervalSince(lostSince) >= alone { return "no iPhone for 30 minutes" }
        return nil
    }

    /// On the phone, when a Watch workout turns up: does it belong to a workout that's already over here?
    /// One started on the wrist, with none on the phone, is left alone.
    static func isLeftOver(sessionStart: Date, lastFinish: Date?, phoneRunning: Bool) -> Bool {
        guard !phoneRunning, let lastFinish else { return false }
        return sessionStart < lastFinish.addingTimeInterval(slowStart)
    }
}

/// Health never tells an app that reading was refused: the numbers just don't come. So a running workout
/// with no heart rate after a while says where to look, on the Watch and on the phone.
enum NoHeartRate {
    /// The sensor usually gives its first reading within 15 seconds.
    static let patience: TimeInterval = 30

    static let note = "No heart rate. On iPhone: Health app > your picture > Apps > Forge Lab, turn on Heart Rate and Active Energy."

    static func note(waited: TimeInterval, bpm: Double?) -> String? {
        bpm == nil && waited >= patience ? note : nil
    }
}

/// Who's signed in, sent from the phone with WatchConnectivity (updateApplicationContext: only the latest
/// counts, and it's delivered when the Watch app next runs). The mirrored workout doesn't use it.
struct WatchAccount: Codable, Equatable, Sendable {
    var token: String
    var userId: Int?
    var name: String?

    private static let key = "account"

    /// nil: signed out. Said outright, so the Watch forgets the last person.
    static func context(_ account: WatchAccount?) -> [String: Any] {
        [key: account.flatMap { try? JSONEncoder().encode($0) } ?? Data()]
    }

    enum News: Equatable { case signedIn(WatchAccount), signedOut, nothing }

    static func read(_ context: [String: Any]) -> News {
        guard let data = context[key] as? Data else { return .nothing }
        if data.isEmpty { return .signedOut }
        return (try? JSONDecoder().decode(WatchAccount.self, from: data)).map(News.signedIn) ?? .nothing
    }
}
