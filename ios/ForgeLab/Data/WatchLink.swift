import HealthKit
import Observation
import UIKit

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
    /// The workout's over (nil: a new one started), for the Watch by the other way there (WatchAccountLink).
    var onOver: (WorkoutOver?) -> Void = { _ in }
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
        onOver(nil)
        guard HKHealthStore.isHealthDataAvailable() else { return }
        do {
            await authorize()
            guard phoneRunning() else { return }  // ended already: the Watch would start one nobody ends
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

    /// What the wrist shows. Each gets an id of its own, for the taps made on it.
    private struct Screen: Equatable { var move: String, detail: String?, button: String }
    private var lastNow: Screen?
    private(set) var screen: UUID?
    private var taps = TapInbox()

    /// The move you're on, for the wrist. Sent only when it changes.
    func now(_ card: Card?, running: Bool, paused: Bool) {
        guard let card else { return }
        let now = Screen(move: card.name, detail: [card.sideLine, card.setLine].compactMap { $0 }.joined(separator: " · ").nilIfEmpty,
                         button: card.watchButton(running: running, paused: paused))
        guard now != lastNow else { return }
        (lastNow, screen) = (now, UUID())
        if let nowMessage { send(nowMessage) }
    }

    private var nowMessage: WatchMessage? {
        lastNow.map { .now(move: $0.move, detail: $0.detail, button: $0.button, screen: screen) }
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
            tellOver()
            keptByWatch = true
            healthLine = "Saved to Apple Health by your Watch"
        } else if UserDefaults.standard.flag("watchEnabled") {  // off only in the UI test: no Health sheet
            saving = Task {
                await saveOnPhone(start: start, end: end)
                tellOver()  // now it's known who saves
            }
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

    private func tellOver() { onOver(over) }

    /// The last workout here, if it's over.
    var over: WorkoutOver? { Self.lastFinish.map { WorkoutOver(finishedAt: $0, dropped: Self.savedHere) } }

    /// Takes the phone's own save back out of Apple Health, and has a Watch still going save nothing.
    func discard() {
        Task {
            await saving?.value
            guard !phoneRunning() else { return }  // a new one has started since
            Self.savedHere = true
            if session != nil { stopWatch(.discard) }
            tellOver()
        }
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

    /// When the last workout here ended, and whether the phone saved it (or it was discarded): kept on disk, as the Watch can
    /// come back after the app was closed.
    private static var lastFinish: Date? {
        get { UserDefaults.standard.object(forKey: "watchLastFinish") as? Date }
        set { UserDefaults.standard.set(newValue, forKey: "watchLastFinish") }
    }
    private static var savedHere: Bool {
        get { UserDefaults.standard.bool(forKey: "watchSavedHere") }
        set { UserDefaults.standard.set(newValue, forKey: "watchSavedHere") }
    }

    private var stopping: Task<Void, Never>?
    var isStopping: Bool { stopping != nil }

    /// Tells the Watch to end until its session has ended: a message can be sent and still not arrive.
    private func stopWatch(_ message: WatchMessage = .end) {
        guard let session else { return }
        let data = message.data
        stopping?.cancel()
        // The phone is often put away right after End.
        var background = UIBackgroundTaskIdentifier.invalid
        let done = {
            UIApplication.shared.endBackgroundTask(background)
            background = .invalid
        }
        background = UIApplication.shared.beginBackgroundTask { MainActor.assumeIsolated { done() } }
        stopping = Task {
            defer { done() }
            for _ in 0..<5 where !Task.isCancelled && isCurrent(ObjectIdentifier(session)) && session.state != .ended {
                try? await session.sendToRemoteWorkoutSession(data: data)
                try? await Task.sleep(for: .seconds(2))
            }
            guard !Task.isCancelled else { return }
            // The Watch ends and saves when it sees this.
            if isCurrent(ObjectIdentifier(session)), session.state != .ended { session.stopActivity(with: Date()) }
            stopping = nil
        }
    }

    /// The Watch is still in a workout that's over here.
    private var watchIsLeftOver: Bool {
        guard let session else { return false }
        return WatchLife.isLeftOver(sessionStart: session.startDate ?? Date(), lastFinish: Self.lastFinish, phoneRunning: phoneRunning())
    }

    private func stopLeftOver() {
        guard !isStopping else { return }
        Task {
            await saving?.value  // whether the Watch should save depends on how that went
            if watchIsLeftOver, !isStopping { stopWatch(Self.savedHere ? .discard : .end) }
        }
    }

    func attach(_ session: HKWorkoutSession) {
        self.session = session
        catchUp?.cancel()
        catchUp = nil
        session.delegate = self
        problem = nil
        // It dropped out and came back, or started late, after the workout ended here.
        if watchIsLeftOver {
            stopping?.cancel()  // that was for its last session
            stopping = nil
            return stopLeftOver()
        }
        watchSaved = false
        everything.forEach(send)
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
        Task {
            do { try await session.sendToRemoteWorkoutSession(data: data) } catch { sendAgain() }
        }
    }

    /// All the Watch needs to show where the workout is.
    private var everything: [WatchMessage] {
        [log.zones.map { .zones(maxHR: $0.maxHR) }, .restEnds(lastRestEnd), nowMessage, .clock(lastClock)].compactMap { $0 }
    }

    private var catchUp: Task<Void, Never>?

    /// Something didn't get through. The Watch would go on showing the last move, so it gets where things stand by
    /// then, until that arrives. After a disconnect, `attach` does it.
    private func sendAgain() {
        guard catchUp == nil, let session else { return }
        catchUp = Task {
            for _ in 0..<30 {
                try? await Task.sleep(for: .seconds(2))
                guard !Task.isCancelled else { return }
                guard self.session === session, phoneRunning() else { break }
                do {
                    for message in everything { try await session.sendToRemoteWorkoutSession(data: message.data) }
                    break
                } catch { continue }
            }
            if !Task.isCancelled { catchUp = nil }
        }
    }

    func received(_ message: WatchMessage) {
        switch message {
        case let .pulse(bpm, kcal, at):
            if watchIsLeftOver { return stopLeftOver() }  // it missed the end
            log.add(bpm: bpm, kcal: kcal, at: at)
            if log.current != nil, problem == NoHeartRate.note { problem = nil }
            onPulse()
        case .doneSet(let tap):
            guard phoneRunning() else { return }
            let answer = taps.take(tap, showing: screen)
            if answer == .act { onDoneSet() }
            if let tap { send(.gotTap(tap.id)) }
            // The Watch was behind: show it where the workout is.
            if answer != .act { everything.forEach(send) }
        case .restEnds, .end, .discard, .zones, .now, .clock, .gotTap:
            break
        }
    }

    private func isCurrent(_ id: ObjectIdentifier) -> Bool { session.map(ObjectIdentifier.init) == id }

    /// Each reconnection is a session of its own, and news of the old one can come after the new one is here.
    func ended(_ id: ObjectIdentifier) {
        guard isCurrent(id) else { return }
        waiting?.cancel()
        watchSaved = true
        if problem == NoHeartRate.note { problem = nil }
        session = nil
    }

    func disconnected(_ id: ObjectIdentifier) {
        guard isCurrent(id) else { return }  // it ended, or it's back already: nothing was lost
        waiting?.cancel()
        session = nil
        guard phoneRunning() else { return }
        problem = "The Watch disconnected. The workout carries on here."
    }
}

extension WatchLink: HKWorkoutSessionDelegate {
    nonisolated func workoutSession(_ s: HKWorkoutSession, didReceiveDataFromRemoteWorkoutSession data: [Data]) {
        let messages = data.compactMap(WatchMessage.from)
        Task { @MainActor in messages.forEach(self.received) }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didChangeTo to: HKWorkoutSessionState, from: HKWorkoutSessionState, date: Date) {
        let id = ObjectIdentifier(s)
        if to == .ended { Task { @MainActor in self.ended(id) } }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didFailWithError error: Error) {
        let (id, text) = (ObjectIdentifier(s), error.localizedDescription)
        Task { @MainActor in if self.isCurrent(id) { self.problem = "Watch: \(text)" } }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didDisconnectFromRemoteDeviceWithError error: Error?) {
        let id = ObjectIdentifier(s)
        Task { @MainActor in self.disconnected(id) }
    }
}
