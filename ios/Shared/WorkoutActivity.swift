import ActivityKit
import Foundation

/// The Live Activity for a running workout: Lock Screen and Dynamic Island show the move, the countdown
/// and heart rate, so a locked phone still coaches. Compiled into the app and the widget extension.
struct WorkoutActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable, Sendable {
        /// "Circuit, round 2 of 3".
        var part: String
        var move: String
        /// "Set 2 of 3 · 8–10 reps · 50 lb", "0.5 mi at 7.5 mph", "Bike, moderate effort".
        var detail: String?
        /// When the running clock (rest, run, hold) reaches zero; nil when no clock is running.
        var clockEnd: Date?
        /// Seconds the clock shows while it isn't running (paused, or waiting for Start).
        var clockSeconds: Double?
        var paused: Bool
        var next: String?
        var heartRate: Int?
        /// A pace or heart-rate zone name ("easy", "hard"), for the colour.
        var zone: String?
        /// When the session's planned time runs out; nil while paused.
        var sessionEnd: Date?
        var sessionSecondsLeft: Double
    }

    /// What a tap on it opens: the running workout's screen.
    static let openURL = URL(string: "forgelab://workout")!

    /// "upper", "lower" …
    var focus: String
    /// The travel profile's name, if any.
    var travel: String?
}
