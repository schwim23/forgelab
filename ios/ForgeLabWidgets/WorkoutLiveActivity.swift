import ActivityKit
import SwiftUI
import WidgetKit

@main
struct ForgeLabWidgets: WidgetBundle {
    var body: some Widget { WorkoutLiveActivity() }
}

private let ember = Color(red: 1.0, green: 0.42, blue: 0.17)
private let ash = Color(white: 0.62)

private func zoneColor(_ zone: String?) -> Color {
    switch zone {
    case "walk", "1": Color(white: 0.7)
    case "easy", "2": .green
    case "moderate", "3": .yellow
    case "hard", "4": .orange
    case "sprint", "5": .red
    default: ember
    }
}

/// The Lock Screen and Dynamic Island while a workout runs.
struct WorkoutLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: WorkoutActivityAttributes.self) { context in
            LockScreen(state: context.state, travel: context.attributes.travel)
                .activityBackgroundTint(Color.black.opacity(0.85))
                .activitySystemActionForegroundColor(ember)
                .widgetURL(WorkoutActivityAttributes.openURL)
        } dynamicIsland: { context in
            let s = context.state
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(s.part).font(.caption).foregroundStyle(ember).lineLimit(1)
                        HeartRate(bpm: s.heartRate, zone: s.zone).font(.caption)
                    }
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Clock(state: s).font(.title2.bold()).foregroundStyle(zoneColor(s.zone))
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(s.move).font(.headline).lineLimit(1)
                        if let detail = s.detail { Text(detail).font(.subheadline).foregroundStyle(ash).lineLimit(1).minimumScaleFactor(0.7) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            } compactLeading: {
                Image(systemName: s.paused ? "pause.fill" : "dumbbell.fill").foregroundStyle(ember)
            } compactTrailing: {
                Clock(state: s).frame(maxWidth: 52).foregroundStyle(zoneColor(s.zone))
            } minimal: {
                Clock(state: s).foregroundStyle(ember)
            }
            .keylineTint(ember)
            .widgetURL(WorkoutActivityAttributes.openURL)
        }
    }
}

struct LockScreen: View {
    let state: WorkoutActivityAttributes.ContentState
    let travel: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(state.part).font(.subheadline.bold()).foregroundStyle(ember).lineLimit(1)
                if let travel { Text("· \(travel)").font(.subheadline).foregroundStyle(ash).lineLimit(1) }
                Spacer()
                if state.paused {
                    Text("Paused").font(.subheadline.bold()).foregroundStyle(ember)
                } else if let end = state.sessionEnd {
                    Text(timerInterval: Date.now...max(end, .now), countsDown: true).monospacedDigit()
                        .font(.subheadline).foregroundStyle(ash).multilineTextAlignment(.trailing).frame(width: 64)
                }
            }
            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(state.move).font(.title2.bold()).lineLimit(2).minimumScaleFactor(0.7)
                    if let detail = state.detail { Text(detail).font(.subheadline).lineLimit(1).minimumScaleFactor(0.7) }
                    if let next = state.next { Text("Next: \(next)").font(.caption).foregroundStyle(ash).lineLimit(1) }
                }
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 2) {
                    Clock(state: state).font(.system(size: 34, weight: .heavy)).foregroundStyle(zoneColor(state.zone))
                    HeartRate(bpm: state.heartRate, zone: state.zone).font(.subheadline)
                }
            }
        }
        .padding()
        .foregroundStyle(.white)
    }
}

/// The running countdown, or the time it will run for, or nothing for a counted set.
struct Clock: View {
    let state: WorkoutActivityAttributes.ContentState

    var body: some View {
        if let end = state.clockEnd, !state.paused {
            Text(timerInterval: Date.now...max(end, .now), countsDown: true).monospacedDigit().multilineTextAlignment(.trailing)
        } else if let seconds = state.clockSeconds {
            Text(Duration.seconds(seconds.rounded(.up)).formatted(.time(pattern: .minuteSecond))).monospacedDigit()
        } else {
            Image(systemName: "figure.strengthtraining.traditional")
        }
    }
}

struct HeartRate: View {
    let bpm: Int?
    let zone: String?

    var body: some View {
        if let bpm {
            Label("\(bpm)", systemImage: "heart.fill").monospacedDigit().foregroundStyle(zoneColor(zone))
        }
    }
}
