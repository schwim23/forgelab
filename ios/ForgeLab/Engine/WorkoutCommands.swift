import Foundation

/// Everything you can tell a running workout to do. The Workout screen's buttons call these;
/// in M3 the voice grammar turns what you say into the same calls ("Ten at fifty" is `done(reps: 10, weight: 50)`).
@MainActor
protocol WorkoutCommands: AnyObject {
    /// Log a set of the current lift. Nil means "as suggested".
    func done(reps: Int?, weight: Double?)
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
