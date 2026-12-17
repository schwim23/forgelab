import HealthKit
import Observation
import WatchKit

/// A Functional Strength Training workout, mirrored to the iPhone. Each time the builder collects
/// heart rate or calories it sends them to the phone; the phone sends when each rest ends (for the
/// wrist tap) and when the workout's over (to save it to Health). From the M0 spike.
@MainActor @Observable
final class WatchWorkout: NSObject {
    static let shared = WatchWorkout()

    let store = HKHealthStore()
    private(set) var session: HKWorkoutSession?
    private(set) var builder: HKLiveWorkoutBuilder?
    private(set) var heartRate: Double?
    private(set) var calories: Double?
    private(set) var zone: Int?
    private(set) var startedAt: Date?
    private(set) var state = "Start a workout on your iPhone"
    private(set) var running = false
    /// Max heart rate for zones, from the phone's Settings via the start message; Apple's zones otherwise.
    var zones: HeartZones?
    private var haptic: Task<Void, Never>?

    static let readTypes: Set<HKObjectType> = [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)]
    static let shareTypes: Set<HKSampleType> = [HKObjectType.workoutType(), HKQuantityType(.activeEnergyBurned), HKQuantityType(.heartRate)]

    func start() async {
        guard !running else { return }
        do { try await store.requestAuthorization(toShare: Self.shareTypes, read: Self.readTypes) } catch {
            state = "Health: \(error.localizedDescription)"
            return
        }
        let config = HKWorkoutConfiguration()
        config.activityType = .functionalStrengthTraining
        config.locationType = .indoor
        do {
            let session = try HKWorkoutSession(healthStore: store, configuration: config)
            let builder = session.associatedWorkoutBuilder()
            builder.dataSource = HKLiveWorkoutDataSource(healthStore: store, workoutConfiguration: config)
            attach(session, builder)
            let now = Date()
            session.startActivity(with: now)
            try await builder.beginCollection(at: now)
            (running, startedAt, state) = (true, now, "Running")
            try await session.startMirroringToCompanionDevice()
        } catch {
            state = "Couldn't start: \(error.localizedDescription)"
        }
    }

    /// watchOS relaunched the app mid-workout: pick the session back up.
    func recover() async {
        guard let session = try? await store.recoverActiveWorkoutSession() else { return }
        attach(session, session.associatedWorkoutBuilder())
        (running, startedAt, state) = (true, builder?.startDate ?? Date(), "Running")
        try? await session.startMirroringToCompanionDevice()
    }

    private func attach(_ session: HKWorkoutSession, _ builder: HKLiveWorkoutBuilder) {
        session.delegate = self
        builder.delegate = self
        (self.session, self.builder) = (session, builder)
    }

    /// Ends the workout and saves it to Health: one Functional Strength Training workout.
    func end() async {
        guard let session, let builder, running else { return }
        haptic?.cancel()
        session.end()
        do {
            try await builder.endCollection(at: Date())
            _ = try await builder.finishWorkout()
            state = "Saved to Health"
        } catch {
            state = "Couldn't save: \(error.localizedDescription)"
        }
        (running, self.session, self.builder) = (false, nil, nil)
    }

    func doneSet() {
        WKInterfaceDevice.current().play(.click)
        send(.doneSet)
    }

    private func send(_ message: WatchMessage) {
        guard let session else { return }
        let data = message.data
        Task { try? await session.sendToRemoteWorkoutSession(data: data) }
    }

    fileprivate func collected() {
        guard let builder else { return }
        let bpm = HKUnit.count().unitDivided(by: .minute())
        let hr = builder.statistics(for: HKQuantityType(.heartRate))?.mostRecentQuantity()?.doubleValue(for: bpm)
        let kcal = builder.statistics(for: HKQuantityType(.activeEnergyBurned))?.sumQuantity()?.doubleValue(for: .kilocalorie())
        heartRate = hr ?? heartRate
        calories = kcal ?? calories
        if let hr { zone = zones?.zone(hr) }
        send(.pulse(bpm: hr, kcal: kcal, at: Date()))
    }

    fileprivate func received(_ message: WatchMessage) {
        switch message {
        case .restEnds(let end):
            haptic?.cancel()
            guard let end else { return }
            // A tap on the wrist 5 seconds before the rest ends.
            let wait = end.timeIntervalSinceNow - 5
            guard wait > 0 else { return }
            haptic = Task {
                try? await Task.sleep(for: .seconds(wait))
                guard !Task.isCancelled else { return }
                WKInterfaceDevice.current().play(.notification)
            }
        case .end:
            Task { await end() }
        case .zones(let max):
            zones = HeartZones(maxHR: max)
            if let heartRate { zone = zones?.zone(heartRate) }
        case .pulse, .doneSet:
            break
        }
    }
}

extension WatchWorkout: HKWorkoutSessionDelegate, HKLiveWorkoutBuilderDelegate {
    nonisolated func workoutBuilder(_ builder: HKLiveWorkoutBuilder, didCollectDataOf types: Set<HKSampleType>) {
        Task { @MainActor in self.collected() }
    }

    nonisolated func workoutBuilderDidCollectEvent(_ builder: HKLiveWorkoutBuilder) {}

    nonisolated func workoutSession(_ s: HKWorkoutSession, didChangeTo to: HKWorkoutSessionState, from: HKWorkoutSessionState, date: Date) {}

    nonisolated func workoutSession(_ s: HKWorkoutSession, didFailWithError error: Error) {
        let text = error.localizedDescription
        Task { @MainActor in self.state = "Failed: \(text)" }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didReceiveDataFromRemoteWorkoutSession data: [Data]) {
        let messages = data.compactMap(WatchMessage.from)
        Task { @MainActor in messages.forEach(self.received) }
    }
}
