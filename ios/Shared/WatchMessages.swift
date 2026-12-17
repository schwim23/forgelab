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
    /// Phone → Watch, at the start: max heart rate from Settings, for the zone on the wrist.
    case zones(maxHR: Double)

    var data: Data { (try? JSONEncoder().encode(self)) ?? Data() }
    static func from(_ data: Data) -> WatchMessage? { try? JSONDecoder().decode(WatchMessage.self, from: data) }
}
