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
    /// Says so if the Watch's workout sends no heart rate.
    private var waiting: Task<Void, Never>?
    /// Called on the main actor with each update, and when Done is tapped on the wrist.
    var onPulse: () -> Void = {}
    var onDoneSet: () -> Void = {}
    /// Is a workout running on this phone? A Watch workout that turns up without one may be left over.
    var phoneRunning: () -> Bool = { false }
    /// The Watch ended this workout itself and saved it, so the phone doesn't save it again.
    private var watchSaved = false
    /// The phone's own save, while it runs.
    private var saving: Task<Void, Never>?
    /// What the phone saved, so a discarded workout can be taken back out.
    private var phoneSave: HKWorkout?
    /// The Watch has saved this workout to Apple Health: only the Health app can take it out.
    private(set) var keptByWatch = false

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
        healthLine = nil
        watchSaved = false
        (phoneSave, keptByWatch) = (nil, false)
        guard HKHealthStore.isHealthDataAvailable() else { return }
        do {
            await authorize()
            try await store.startWatchApp(toHandle: Self.configuration)
            problem = nil
        } catch {
            problem = "Watch: \(error.localizedDescription)"
        }
    }

    /// Asks for Health access (only the first time shows a sheet).
    func authorize() async {
        guard HKHealthStore.isHealthDataAvailable() else { return }
        do {
            try await store.requestAuthorization(toShare: [HKObjectType.workoutType()], read: Self.reads)
        } catch {
            problem = "Health: \(error.localizedDescription)"
        }
    }

    private static let reads: Set<HKObjectType> = [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)]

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

    private var lastNow: WatchMessage?

    /// The move you're on, for the wrist. Sent only when it changes.
    func now(_ card: Card?, running: Bool) {
        guard let card else { return }
        let message = WatchMessage.now(move: card.name, detail: [card.sideLine, card.setLine].compactMap { $0 }.joined(separator: " · ").nilIfEmpty,
                                       button: card.watchButton(running: running))
        guard message != lastNow else { return }
        lastNow = message
        send(message)
    }

    private var lastClock: WristClock?

    /// The running set's or rest's clock, for the small countdown on the wrist. Sent only when it changes.
    func clock(_ clock: WristClock?) {
        guard clock != lastClock, clock?.isSame(as: lastClock) != true else { return }
        lastClock = clock
        send(.clock(clock))
    }

    /// Where this workout went in Apple Health, for the summary.
    private(set) var healthLine: String?

    /// Ends the workout and returns the heart-rate summary for the server. A running Watch workout
    /// saves itself to Apple Health; with none (no Watch, it never started, it dropped out), the
    /// phone saves one Functional Strength Training workout for the same time.
    func finish(start: Date, end: Date) -> Schemas.HrIn? {
        log.close(at: end)
        (Self.lastFinish, Self.savedHere) = (end, false)
        if session != nil || watchSaved {
            stopWatch()
            keptByWatch = true
            healthLine = "Saved to Apple Health by your Watch"
        } else if UserDefaults.standard.flag("watchEnabled") {  // off only in the UI test: no Health sheet
            saving = Task { await saveOnPhone(start: start, end: end) }
        }
        guard let s = log.summary else { return nil }
        return Schemas.HrIn(avgHr: s.avg, maxHr: s.max, kcalActive: s.kcal, zoneSeconds: s.zoneSeconds)
    }

    private func saveOnPhone(start: Date, end: Date) async {
        guard HKHealthStore.isHealthDataAvailable(), end.timeIntervalSince(start) >= 60 else { return }
        do {
            await authorize()
            guard store.authorizationStatus(for: .workoutType()) == .sharingAuthorized else {
                healthLine = "Not saved to Apple Health: allow Workouts in Settings > Health > Data Access"
                return
            }
            let builder = HKWorkoutBuilder(healthStore: store, configuration: Self.configuration, device: .local())
            try await builder.beginCollection(at: start)
            try await builder.endCollection(at: end)
            try await builder.addMetadata([HKMetadataKeyIndoorWorkout: true])
            phoneSave = try await builder.finishWorkout()
            Self.savedHere = true
            healthLine = "Saved to Apple Health"
        } catch {
            healthLine = "Not saved to Apple Health: \(error.localizedDescription)"
        }
    }

    /// Takes the phone's own save back out of Apple Health.
    func discardPhoneSave() {
        Task {
            await saving?.value
            guard let phoneSave else { return }
            self.phoneSave = nil
            try? await store.delete(phoneSave)
        }
    }

    static var configuration: HKWorkoutConfiguration {
        let config = HKWorkoutConfiguration()
        config.activityType = .functionalStrengthTraining
        config.locationType = .indoor
        return config
    }

    /// When the last workout here ended, and whether the phone saved it: kept on disk, as the Watch can
    /// come back after the app was closed.
    private static var lastFinish: Date? {
        get { UserDefaults.standard.object(forKey: "watchLastFinish") as? Date }
        set { UserDefaults.standard.set(newValue, forKey: "watchLastFinish") }
    }
    private static var savedHere: Bool {
        get { UserDefaults.standard.bool(forKey: "watchSavedHere") }
        set { UserDefaults.standard.set(newValue, forKey: "watchSavedHere") }
    }

    /// Tells the Watch to end, a few times if it doesn't get through: a missed one leaves its workout running.
    private func stopWatch(_ message: WatchMessage = .end) {
        guard let session else { return }
        let data = message.data
        Task {
            for _ in 0..<5 {
                if (try? await session.sendToRemoteWorkoutSession(data: data)) != nil { return }
                try? await Task.sleep(for: .seconds(2))
                if session.state == .ended { return }
            }
            session.stopActivity(with: Date())  // the Watch ends and saves when it sees this
        }
    }

    private func attach(_ session: HKWorkoutSession) {
        self.session = session
        session.delegate = self
        problem = nil
        // It dropped out and came back, or started late, after the workout ended here.
        if WatchLife.isLeftOver(sessionStart: session.startDate ?? Date(), lastFinish: Self.lastFinish, phoneRunning: phoneRunning()) {
            Task {
                await saving?.value  // whether the Watch should save depends on how that went
                stopWatch(Self.savedHere ? .discard : .end)
            }
            return
        }
        watchSaved = false
        if let max = log.zones?.maxHR { send(.zones(maxHR: max)) }
        if let end = lastRestEnd { send(.restEnds(end)) }
        if let lastNow { send(lastNow) }
        if let lastClock { send(.clock(lastClock)) }
        waiting?.cancel()
        waiting = Task { [weak self] in
            try? await Task.sleep(for: .seconds(NoHeartRate.patience))
            guard !Task.isCancelled, let self, self.session != nil else { return }
            if let note = NoHeartRate.note(waited: NoHeartRate.patience, bpm: self.log.current) { self.problem = note }
        }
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
            if log.current != nil, problem == NoHeartRate.note { problem = nil }
            onPulse()
        case .doneSet:
            onDoneSet()
        case .restEnds, .end, .discard, .zones, .now, .clock:
            break
        }
    }

    private func ended() {
        waiting?.cancel()
        if session != nil { watchSaved = true }
        if problem == NoHeartRate.note { problem = nil }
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
            guard self.session != nil else { return }  // it ended: nothing was lost
            self.waiting?.cancel()
            self.session = nil
            guard self.phoneRunning() else { return }
            self.problem = "The Watch disconnected. The workout carries on here."
        }
    }
}
