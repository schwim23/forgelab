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
    func applicationDidFinishLaunching() { WatchSignIn.shared.listen() }

    /// Starting a workout on the phone opens the app here (HKHealthStore.startWatchApp).
    func handle(_ configuration: HKWorkoutConfiguration) {
        Task { @MainActor in await WatchWorkout.shared.start(fromPhone: true) }
    }

    /// The workout keeps running if watchOS relaunches the app mid-session.
    func handleActiveWorkoutRecovery() {
        Task { @MainActor in await WatchWorkout.shared.recover() }
    }
}

/// An icon close to its text: there's little room on the wrist.
private struct CloseLabel: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 2) { configuration.icon; configuration.title }
    }
}

/// Heart rate, zone, the session timer, the set's countdown, Done and End; the phone runs the workout itself. The screen only
/// redraws each second while a workout runs: otherwise nothing here keeps the Watch awake.
struct WatchView: View {
    let workout: WatchWorkout
    @State private var ending = false

    var body: some View {
        Group {
            if workout.running {
                TimelineView(.periodic(from: .now, by: 1)) { content(at: $0.date) }
            } else {
                ViewThatFits(in: .vertical) {  // it scrolls on a small Watch or with large text
                    content(at: .now)
                    ScrollView { content(at: .now) }
                }
            }
        }
        .confirmationDialog("End on the Watch?", isPresented: $ending, titleVisibility: .visible) {
            Button("End and save", role: .destructive) { Task { await workout.end() } }
        } message: {
            Text("The iPhone carries on without heart rate.")
        }
    }

    private func content(at now: Date) -> some View {
        VStack(spacing: 4) {
            let note = workout.note(at: now)
            // With a move at the top there's less room: the numbers shrink and share lines.
            let compact = workout.running && workout.move != nil
            if compact, let move = workout.move {
                VStack(spacing: 0) {
                    Text(move).font(.footnote.bold())
                    if let detail = workout.detail { Text(detail).font(.caption2).foregroundStyle(zoneColor(nil)) }
                }
                .lineLimit(1).minimumScaleFactor(0.7)
            }
            if let note {
                Text(note).font(.caption2).multilineTextAlignment(.center).minimumScaleFactor(0.7)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Image(systemName: "heart.fill").foregroundStyle(zoneColor(workout.zone))
                    Text(workout.heartRate.map { String(format: "%.0f", $0) } ?? "–")
                        .font(.system(size: compact ? 30 : 44, weight: .bold, design: .rounded)).monospacedDigit()
                    if compact { zone }
                }
                if !compact { zone }
            }
            (compact ? AnyLayout(HStackLayout(spacing: 10)) : AnyLayout(VStackLayout(spacing: 4))) {
                if let start = workout.startedAt {
                    Text(Duration.seconds(now.timeIntervalSince(start)).formatted(.time(pattern: .minuteSecond)))
                        .font(compact ? .footnote : .title3).monospacedDigit()
                }
                if compact, let left = workout.clock?.seconds(at: now) {  // what's left of this set or rest
                    Label(Duration.seconds(left).formatted(.time(pattern: .minuteSecond)), systemImage: "timer")
                        .labelStyle(CloseLabel()).font(.footnote.bold()).monospacedDigit().foregroundStyle(zoneColor(nil))
                        .accessibilityLabel("\(left) seconds left")
                }
                if note == nil || workout.calories != nil {
                    Text(workout.calories.map { String(format: "%.0f kcal", $0) } ?? "– kcal").font(.footnote)
                }
            }
            if workout.running {
                Button(workout.tapNote ?? workout.button) { workout.doneSet() }
                    .tint(Color(red: 1.0, green: 0.42, blue: 0.17))
                Button("End") { ending = true }.font(.footnote).buttonStyle(.plain).foregroundStyle(.secondary).padding(.top, 2)
            } else {
                Text(workout.state).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                if let name = WatchSignIn.shared.name {
                    Text("Signed in as \(name)").font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                }
                Button("Start") { Task { await workout.start() } }
                Text(AppVersion.current.text).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                    .minimumScaleFactor(0.7).accessibilityLabel("Version \(AppVersion.current.text)")
            }
        }
    }

    private var zone: some View {
        Text(workout.zone.map { "Zone \($0)" } ?? "bpm").font(.footnote).foregroundStyle(zoneColor(workout.zone))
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
