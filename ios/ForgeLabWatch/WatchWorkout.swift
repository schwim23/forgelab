import HealthKit
import Observation
import OSLog
import WatchKit

private let log = Logger(subsystem: "com.schwim23.forgelab.app.watchkitapp", category: "workout")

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
    private var collectingSince: Date?
    private(set) var state = "Start a workout on your iPhone"
    private(set) var running = false
    /// A start or a recovery is under way (the Health sheet can keep one waiting), so a second start,
    /// from the phone or the Start button, doesn't replace its session.
    private var starting = false
    private var ending = false
    /// Max heart rate for zones, from the phone's Settings via the start message; Apple's zones otherwise.
    var zones: HeartZones?
    private var haptic: Task<Void, Never>?

    static let readTypes: Set<HKObjectType> = [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)]
    static let shareTypes: Set<HKSampleType> = [HKObjectType.workoutType(), HKQuantityType(.activeEnergyBurned), HKQuantityType(.heartRate)]

    func start() async {
        guard !running, !starting else { return }
        starting = true
        defer { starting = false }
        do { try await store.requestAuthorization(toShare: Self.shareTypes, read: Self.readTypes) } catch {
            log.error("Health access: \(error.localizedDescription, privacy: .public)")
            state = "Health: \(error.localizedDescription)"
            return
        }
        let config = HKWorkoutConfiguration()
        config.activityType = .functionalStrengthTraining
        config.locationType = .indoor
        do {
            let session = try HKWorkoutSession(healthStore: store, configuration: config)
            let builder = session.associatedWorkoutBuilder()
            attach(session, builder)
            let now = Date()
            session.startActivity(with: now)
            try await builder.beginCollection(at: now)
            begin(at: now)
        } catch {
            log.error("Start: \(error.localizedDescription, privacy: .public)")
            session?.end()
            (session, builder) = (nil, nil)
            state = "Couldn't start: \(error.localizedDescription)"
            return
        }
        await mirror()
    }

    /// watchOS relaunched the app mid-workout: pick the session back up.
    func recover() async {
        guard !running, !starting else { return }
        starting = true
        defer { starting = false }
        guard let session = try? await store.recoverActiveWorkoutSession() else { return }
        let builder = session.associatedWorkoutBuilder()
        attach(session, builder)
        begin(at: builder.startDate ?? Date())
        log.info("Recovered the workout")
        collected()  // what it had before the relaunch
        await mirror()
    }

    private func begin(at start: Date) {
        (heartRate, calories, zone) = (nil, nil, nil)
        (running, startedAt, state) = (true, start, "Running")
        collectingSince = Date()
    }

    /// Without the phone in reach the workout still runs here.
    private func mirror() async {
        do { try await session?.startMirroringToCompanionDevice() } catch {
            log.error("Mirroring: \(error.localizedDescription, privacy: .public)")
        }
    }

    /// Why there's no heart rate, once a running workout has gone long enough without any.
    func note(at now: Date) -> String? {
        guard running, let collectingSince else { return nil }
        return NoHeartRate.note(waited: now.timeIntervalSince(collectingSince), bpm: heartRate)
    }

    private func attach(_ session: HKWorkoutSession, _ builder: HKLiveWorkoutBuilder) {
        session.delegate = self
        builder.delegate = self
        // The live data source is what feeds heart rate and calories in. A recovered session comes back
        // without one, so it's set here for both.
        let source = HKLiveWorkoutDataSource(healthStore: store, workoutConfiguration: session.workoutConfiguration)
        for type in [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)] { source.enableCollection(for: type, predicate: nil) }
        builder.dataSource = source
        (self.session, self.builder) = (session, builder)
    }

    /// Ends the workout and saves it to Health: one Functional Strength Training workout.
    /// `stopped`: why, when watchOS ended it rather than you.
    func end(stopped: String? = nil) async {
        guard let session, let builder, running, !ending else { return }
        ending = true
        defer { ending = false }
        haptic?.cancel()
        session.end()
        do {
            try await builder.endCollection(at: Date())
            _ = try await builder.finishWorkout()
            state = stopped.map { "Workout stopped: \($0). Saved to Health so far." } ?? "Saved to Health"
        } catch {
            log.error("Save: \(error.localizedDescription, privacy: .public)")
            state = "Couldn't save: \(error.localizedDescription)"
        }
        (running, self.session, self.builder, startedAt) = (false, nil, nil, nil)
    }

    /// The session failed or watchOS ended it (another app started a workout): stop, so the timer
    /// doesn't count on over a workout that no longer collects anything.
    fileprivate func stopped(_ id: ObjectIdentifier, _ reason: String) {
        guard let session, ObjectIdentifier(session) == id, !ending else { return }
        log.error("Session stopped: \(reason, privacy: .public)")
        if running { Task { await end(stopped: reason) } } else { state = "Failed: \(reason)" }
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
        if heartRate == nil, hr != nil { log.info("First heart rate") }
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

    nonisolated func workoutSession(_ s: HKWorkoutSession, didChangeTo to: HKWorkoutSessionState, from: HKWorkoutSessionState, date: Date) {
        guard to == .ended else { return }
        let id = ObjectIdentifier(s)
        Task { @MainActor in self.stopped(id, "watchOS ended it") }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didFailWithError error: Error) {
        let (id, text) = (ObjectIdentifier(s), error.localizedDescription)
        Task { @MainActor in self.stopped(id, text) }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didReceiveDataFromRemoteWorkoutSession data: [Data]) {
        let messages = data.compactMap(WatchMessage.from)
        Task { @MainActor in messages.forEach(self.received) }
    }
}
