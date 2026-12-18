import HealthKit
import SwiftUI
import WatchKit

@main
struct ForgeLabWatchApp: App {
    @WKApplicationDelegateAdaptor private var delegate: WatchDelegate

    var body: some Scene {
        WindowGroup { WatchView(workout: WatchWorkout.shared) }
    }
}

final class WatchDelegate: NSObject, WKApplicationDelegate {
    /// Starting a workout on the phone opens the app here (HKHealthStore.startWatchApp).
    func handle(_ configuration: HKWorkoutConfiguration) {
        Task { @MainActor in await WatchWorkout.shared.start() }
    }

    /// The workout keeps running if watchOS relaunches the app mid-session.
    func handleActiveWorkoutRecovery() {
        Task { @MainActor in await WatchWorkout.shared.recover() }
    }
}

/// Heart rate, zone, the session timer and a Done button; the phone runs the workout itself.
struct WatchView: View {
    let workout: WatchWorkout

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            VStack(spacing: 4) {
                let note = workout.note(at: context.date)
                if let note {
                    Text(note).font(.caption2).multilineTextAlignment(.center).minimumScaleFactor(0.7)
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 4) {
                        Image(systemName: "heart.fill").foregroundStyle(zoneColor(workout.zone))
                        Text(workout.heartRate.map { String(format: "%.0f", $0) } ?? "–")
                            .font(.system(size: 44, weight: .bold, design: .rounded)).monospacedDigit()
                    }
                    Text(workout.zone.map { "Zone \($0)" } ?? "bpm").font(.footnote).foregroundStyle(zoneColor(workout.zone))
                }
                if let start = workout.startedAt {
                    Text(Duration.seconds(context.date.timeIntervalSince(start)).formatted(.time(pattern: .minuteSecond)))
                        .font(.title3).monospacedDigit()
                }
                if note == nil || workout.calories != nil {
                    Text(workout.calories.map { String(format: "%.0f kcal", $0) } ?? "– kcal").font(.footnote)
                }
                if workout.running {
                    Button("Done set") { workout.doneSet() }
                        .tint(Color(red: 1.0, green: 0.42, blue: 0.17))
                } else {
                    Text(workout.state).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    Button("Start") { Task { await workout.start() } }
                }
            }
        }
    }

    private func zoneColor(_ zone: Int?) -> Color {
        switch zone {
        case 1: .gray
        case 2: .green
        case 3: .yellow
        case 4: .orange
        case 5: .red
        default: Color(red: 1.0, green: 0.42, blue: 0.17)
        }
    }
}
