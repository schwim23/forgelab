import HealthKit
import SwiftUI

/// Test 1: the Watch runs the workout and mirrors it here. Each update it sends is logged with the gap since the last.
@Observable
final class WorkoutMirror: NSObject, HKWorkoutSessionDelegate {
    let store = HKHealthStore()
    let log = Log("1-heart-rate")
    var session: HKWorkoutSession?
    var state = "No workout yet"
    var heartRate: Double?
    var calories: Double?
    var lastUpdate: Date?
    var lastGap: TimeInterval?
    var gaps: [TimeInterval] = []
    var started: Date?

    func listen() {
        store.workoutSessionMirroringStartHandler = { [weak self] session in
            DispatchQueue.main.async { self?.attach(session) }
        }
    }

    func askForHealth() async {
        let read: Set = [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)]
        try? await store.requestAuthorization(toShare: [HKObjectType.workoutType()], read: read)
    }

    /// Wakes the Watch app and has it start the workout.
    func startOnWatch() async {
        await askForHealth()
        let config = HKWorkoutConfiguration()
        config.activityType = .functionalStrengthTraining
        config.locationType = .indoor
        do {
            try await store.startWatchApp(toHandle: config)
            state = "Asked the Watch to start"
        } catch {
            state = "Couldn't reach the Watch: \(error.localizedDescription)"
        }
    }

    func stop() async {
        guard let session else { return }
        do { try await session.sendToRemoteWorkoutSession(data: Data("stop".utf8)) } catch { state = "Stop didn't reach the Watch: \(error.localizedDescription)" }
    }

    private func attach(_ session: HKWorkoutSession) {
        self.session = session
        session.delegate = self
        (gaps, lastUpdate, lastGap, started) = ([], nil, nil, Date())
        state = "Mirroring"
        log.write("MIRROR STARTED")
    }

    private func received(_ data: Data) {
        guard let update = try? JSONDecoder().decode(Update.self, from: data) else { return }
        let now = Date()
        let gap = lastUpdate.map { now.timeIntervalSince($0) }
        if let gap { gaps.append(gap) }
        (heartRate, calories, lastUpdate, lastGap) = (update.bpm ?? heartRate, update.kcal ?? calories, now, gap)
        let sent = Log.stamp.string(from: update.at)
        log.write(String(format: "hr %@  kcal %@  gap %@  watch-sent %@",
                         update.bpm.map { String(format: "%.0f", $0) } ?? "-",
                         update.kcal.map { String(format: "%.1f", $0) } ?? "-",
                         gap.map { String(format: "%.1fs", $0) } ?? "first",
                         sent), at: now)
    }

    var summary: String {
        guard !gaps.isEmpty else { return "No updates yet" }
        let within = gaps.filter { $0 <= 5 }.count
        let minutes = started.map { Date().timeIntervalSince($0) / 60 } ?? 0
        return String(format: "%d updates in %.0f min · longest gap %.1fs · %d%% within 5s",
                      gaps.count + 1, minutes, gaps.max() ?? 0, within * 100 / gaps.count)
    }

    func workoutSession(_ s: HKWorkoutSession, didReceiveDataFromRemoteWorkoutSession data: [Data]) {
        DispatchQueue.main.async { data.forEach(self.received) }
    }

    func workoutSession(_ s: HKWorkoutSession, didChangeTo to: HKWorkoutSessionState, from: HKWorkoutSessionState, date: Date) {
        DispatchQueue.main.async {
            self.state = "Workout \(to.name)"
            self.log.write("STATE \(to.name)", at: date)
            if to == .ended { self.log.write("SUMMARY \(self.summary)") }
        }
    }

    func workoutSession(_ s: HKWorkoutSession, didFailWithError error: Error) {
        DispatchQueue.main.async { self.state = "Failed: \(error.localizedDescription)"; self.log.write("FAILED \(error)") }
    }

    func workoutSession(_ s: HKWorkoutSession, didDisconnectFromRemoteDeviceWithError error: Error?) {
        DispatchQueue.main.async { self.state = "Watch disconnected"; self.log.write("DISCONNECTED \(String(describing: error))") }
    }
}

/// What the Watch sends: the same shape in Watch/WatchWorkout.swift.
struct Update: Codable {
    var bpm: Double?
    var kcal: Double?
    var at: Date
}

extension HKWorkoutSessionState {
    var name: String {
        switch self {
        case .notStarted: "not started"
        case .prepared: "prepared"
        case .running: "running"
        case .paused: "paused"
        case .stopped: "stopped"
        case .ended: "ended"
        @unknown default: "unknown"
        }
    }
}

struct HeartRateTest: View {
    let mirror: WorkoutMirror

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(mirror.heartRate.map { String(format: "%.0f bpm", $0) } ?? "– bpm")
                        .font(.system(size: 64, weight: .bold, design: .rounded)).monospacedDigit()
                    Text(mirror.calories.map { String(format: "%.1f active kcal", $0) } ?? "– active kcal").font(.title2)
                    if let last = mirror.lastUpdate {
                        Text("Last update \(Log.stamp.string(from: last))").monospacedDigit()
                    }
                    if let gap = mirror.lastGap { Text(String(format: "Gap %.1f s", gap)).monospacedDigit() }
                    Text(mirror.summary)
                    Text(mirror.state).foregroundStyle(.secondary)
                }
                Section {
                    Button("Allow Health access") { Task { await mirror.askForHealth() } }
                    Button("Start the workout on the Watch") { Task { await mirror.startOnWatch() } }
                    Button("Stop the workout") { Task { await mirror.stop() } }.disabled(mirror.session == nil)
                }
                Section { ShareLog(log: mirror.log) }
            }
            .navigationTitle("1. Heart rate")
        }
    }
}
