import HealthKit
import SwiftUI
import WatchKit

@main
struct SpikesWatchApp: App {
    @WKApplicationDelegateAdaptor private var delegate: WatchDelegate

    var body: some Scene {
        WindowGroup { WatchView(workout: WatchWorkout.shared) }
    }
}

final class WatchDelegate: NSObject, WKApplicationDelegate {
    /// The iPhone's "Start the workout on the Watch" lands here.
    func handle(_ configuration: HKWorkoutConfiguration) {
        Task { await WatchWorkout.shared.start() }
    }
}

struct WatchView: View {
    let workout: WatchWorkout

    var body: some View {
        VStack(spacing: 6) {
            Text(workout.heartRate.map { String(format: "%.0f", $0) } ?? "–")
                .font(.system(size: 48, weight: .bold, design: .rounded))
            Text("bpm").font(.footnote)
            Text(workout.calories.map { String(format: "%.0f kcal", $0) } ?? "– kcal")
            Text(workout.state).font(.footnote).foregroundStyle(.secondary)
            if workout.running {
                Button("End", role: .destructive) { Task { await workout.end() } }
            } else {
                Button("Start") { Task { await workout.start() } }
            }
        }
    }
}
