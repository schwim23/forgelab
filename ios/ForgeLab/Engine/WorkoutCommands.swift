import Foundation

/// Everything you can tell a running workout to do. The Workout screen's buttons call these;
/// the voice grammar (VoiceGrammar) turns what you say into the same calls ("Ten at fifty" is `done(reps: 10, weight: 50)`).
@MainActor
protocol WorkoutCommands: AnyObject {
    /// Log a set of the current lift. Nil means "as suggested"; `rir` is reps in reserve, if said.
    func done(reps: Int?, weight: Double?, rir: Int?)
    func next()
    func skip()
    func swap(to choice: SwapChoice)
    func moreRest(seconds: Int)
    func startClock()
    func setSpeed(mph: Double)
    func pause()
    func resume()
    func note(_ text: String)
    func end()
}

extension WorkoutCommands {
    func done(reps: Int?, weight: Double?) { done(reps: reps, weight: weight, rir: nil) }
}
