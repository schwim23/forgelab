import HealthKit
import Observation

/// The phone's side of the Watch workout: starting the Watch app with the session, the mirrored
/// HKWorkoutSession it sends heart rate and calories over, and what the phone sends back (rest end
/// times for the wrist tap, and "end" to save the workout to Health). From the M0 spike.
@MainActor @Observable
final class WatchLink: NSObject {
    private let store = HKHealthStore()
    private(set) var session: HKWorkoutSession?
    /// Plain words about the Watch, for the Workout screen when something's wrong.
    private(set) var problem: String?
    /// This workout's heart rate so far: current, average, max, minutes per zone, calories.
    private(set) var log = HeartLog(zones: nil)
    private var lastRestEnd: Date?
    /// Called on the main actor with each update, and when Done is tapped on the wrist.
    var onPulse: () -> Void = {}
    var onDoneSet: () -> Void = {}

    var connected: Bool { session != nil }

    /// At launch: a mirrored session from the Watch (started here, or on the wrist) lands here.
    func listen() {
        store.workoutSessionMirroringStartHandler = { [weak self] session in
            Task { @MainActor in self?.attach(session) }
        }
    }

    /// Opens the Watch app and has it start the workout. No Watch, or no Health access: the workout
    /// runs the same on the phone, with no heart rate.
    func start(maxHR: Double?) async {
        log = HeartLog(zones: maxHR.map(HeartZones.init(maxHR:)))
        lastRestEnd = nil
        guard HKHealthStore.isHealthDataAvailable() else { return }
        do {
            try await store.requestAuthorization(toShare: [HKObjectType.workoutType()],
                                                 read: [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)])
            let config = HKWorkoutConfiguration()
            config.activityType = .functionalStrengthTraining
            config.locationType = .indoor
            try await store.startWatchApp(toHandle: config)
            problem = nil
        } catch {
            problem = "Watch: \(error.localizedDescription)"
        }
    }

    /// The current rest ends then (nil: no rest), so the Watch taps 5 s before. Sent only when it changes.
    func restEnds(_ end: Date?) {
        switch (end, lastRestEnd) {
        case (nil, nil): return
        case let (a?, b?) where abs(a.timeIntervalSince(b)) < 1: return
        default: break
        }
        lastRestEnd = end
        send(.restEnds(end))
    }

    /// Ends the Watch workout (it saves it to Health) and returns the heart-rate summary for the server.
    func finish(at end: Date) -> Schemas.HrIn? {
        log.close(at: end)
        send(.end)
        guard let s = log.summary else { return nil }
        return Schemas.HrIn(avgHr: s.avg, maxHr: s.max, kcalActive: s.kcal, zoneSeconds: s.zoneSeconds)
    }

    private func attach(_ session: HKWorkoutSession) {
        self.session = session
        session.delegate = self
        problem = nil
        if let max = log.zones?.maxHR { send(.zones(maxHR: max)) }
        if let end = lastRestEnd { send(.restEnds(end)) }
    }

    private func send(_ message: WatchMessage) {
        guard let session else { return }
        let data = message.data
        Task { try? await session.sendToRemoteWorkoutSession(data: data) }
    }

    private func received(_ message: WatchMessage) {
        switch message {
        case let .pulse(bpm, kcal, at):
            log.add(bpm: bpm, kcal: kcal, at: at)
            onPulse()
        case .doneSet:
            onDoneSet()
        case .restEnds, .end, .zones:
            break
        }
    }

    private func ended() {
        session = nil
    }
}

extension WatchLink: HKWorkoutSessionDelegate {
    nonisolated func workoutSession(_ s: HKWorkoutSession, didReceiveDataFromRemoteWorkoutSession data: [Data]) {
        let messages = data.compactMap(WatchMessage.from)
        Task { @MainActor in messages.forEach(self.received) }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didChangeTo to: HKWorkoutSessionState, from: HKWorkoutSessionState, date: Date) {
        if to == .ended { Task { @MainActor in self.ended() } }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didFailWithError error: Error) {
        let text = error.localizedDescription
        Task { @MainActor in self.problem = "Watch: \(text)" }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didDisconnectFromRemoteDeviceWithError error: Error?) {
        Task { @MainActor in
            self.session = nil
            self.problem = "The Watch disconnected. The workout carries on here."
        }
    }
}
