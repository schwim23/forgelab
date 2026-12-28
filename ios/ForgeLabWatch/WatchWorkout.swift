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
    /// The phone's current move, its side and set, and what the button does.
    private(set) var move: String?
    private(set) var detail: String?
    private(set) var button = "Done set"
    /// Which of the phone's screens that is, for the taps made on it.
    private var screen: UUID?
    private var taps = TapOutbox()
    /// Sends a tap until the phone answers.
    private var delivering: Task<Void, Never>?
    /// About a tap that's taking its time or didn't arrive, in place of the button's words.
    private(set) var tapNote: String?
    /// When mirroring was last asked for: it takes a moment, and asking again meanwhile doesn't help.
    private var askedToMirror: Date?
    /// The clock of the set or rest you're on.
    private(set) var clock: WristClock?
    private(set) var startedAt: Date?
    private var collectingSince: Date?
    private(set) var state = "Start a workout on your iPhone"
    private(set) var running = false
    /// A start or a recovery is under way (the Health sheet can keep one waiting), so a second start,
    /// from the phone or the Start button, doesn't replace its session.
    private var starting = false
    /// Max heart rate for zones, from the phone's Settings via the start message; Apple's zones otherwise.
    var zones: HeartZones?
    private var haptic: Task<Void, Never>?
    /// While a workout runs: gets the phone back if it dropped out, and stops a forgotten workout.
    private var keeper: Task<Void, Never>?
    /// The phone has been heard from since the link was last lost. Only that proves there is one.
    private var mirrored = false
    /// Since when nothing gets through to the phone. watchOS doesn't report a phone app that died, so
    /// failed sends count too, and so does a phone that never answered.
    private var lostSince: Date?
    private var needsPhone = false

    static let readTypes: Set<HKObjectType> = [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)]
    static let shareTypes: Set<HKSampleType> = [HKObjectType.workoutType(), HKQuantityType(.activeEnergyBurned), HKQuantityType(.heartRate)]

    /// `fromPhone`: the phone asked for it, so without the phone it's only kept for a while.
    func start(fromPhone: Bool = false) async {
        if fromPhone { needsPhone = true }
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
        needsPhone = true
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
        (move, detail, button, clock, screen) = (nil, nil, "Done set", nil, nil)
        dropTap()
        (running, startedAt, state) = (true, start, "Running")
        collectingSince = Date()
        (mirrored, lostSince, askedToMirror) = (false, Date(), nil)
        keeper?.cancel()
        keeper = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(30))
                guard !Task.isCancelled else { return }
                await self?.check()
            }
        }
    }

    /// Without the phone in reach the workout still runs here.
    private func mirror() async {
        guard let session, askedToMirror.map({ Date().timeIntervalSince($0) > 10 }) ?? true else { return }
        askedToMirror = Date()
        do {
            try await session.startMirroringToCompanionDevice()
            collected()  // this can succeed with no phone there; the phone answers with where it is (WatchLink.attach)
        } catch {
            log.error("Mirroring: \(error.localizedDescription, privacy: .public)")
        }
    }

    /// The phone, once back, ends this workout if its own finished meanwhile.
    private func check() async {
        guard running, let startedAt else { return }
        if let reason = WatchLife.stopReason(startedAt: startedAt, lostSince: needsPhone ? lostSince : nil, now: Date()) {
            // Its own task: ending cancels this one.
            Task { await end(stopped: reason) }
        } else if !mirrored {
            await mirror()
        } else {
            collected()  // also finds out whether the phone is still there
        }
    }

    fileprivate func disconnected(_ id: ObjectIdentifier) {
        guard let session, ObjectIdentifier(session) == id, running else { return }
        if mirrored { log.info("iPhone out of reach") }
        (mirrored, lostSince) = (false, lostSince ?? Date())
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
    /// `save` is off when the phone already saved this workout.
    func end(stopped: String? = nil, save: Bool = true) async {
        guard let session, let builder, running else { return }
        // Over at once on the screen: saving can take a while, and a new workout may start meanwhile.
        (running, self.session, self.builder, startedAt, needsPhone) = (false, nil, nil, nil, false)
        state = save ? "Saving…" : "Ended"
        defer { withExtendedLifetime(session) {} }  // kept until it's saved
        haptic?.cancel()
        keeper?.cancel()
        dropTap()
        session.end()  // first, so the Watch can sleep even if saving fails
        do {
            try await builder.endCollection(at: Date())
            if save { _ = try await builder.finishWorkout() } else { builder.discardWorkout() }
            guard !running else { return }
            state = !save ? "Ended on iPhone" : stopped.map { "Stopped: \($0). Saved to Health." } ?? "Saved to Health"
        } catch {
            log.error("Save: \(error.localizedDescription, privacy: .public)")
            if !running { state = "Couldn't save: \(error.localizedDescription)" }
        }
    }

    /// The phone's workout is over, heard by the other way (WatchSignIn) in case its session didn't say so.
    func phoneFinished(_ over: WorkoutOver) {
        guard running, let startedAt, over.ends(startedAt: startedAt, fromPhone: needsPhone) else { return }
        Task { await end(save: !over.dropped) }
    }

    /// The session failed or watchOS ended it (another app started a workout): stop, so the timer
    /// doesn't count on over a workout that no longer collects anything.
    fileprivate func stopped(_ id: ObjectIdentifier, _ reason: String) {
        guard let session, ObjectIdentifier(session) == id else { return }
        log.error("Session stopped: \(reason, privacy: .public)")
        if running { Task { await end(stopped: reason) } } else { state = "Failed: \(reason)" }
    }

    func doneSet() {
        WKInterfaceDevice.current().play(.click)
        let tap = taps.tap(on: screen)
        tapNote = nil
        delivering?.cancel()
        delivering = Task {
            let start = Date()
            while !Task.isCancelled, taps.waiting == tap {
                if Date().timeIntervalSince(start) >= TapOutbox.patience {
                    taps.clear()
                    tapNote = "Not sent, tap again"
                    WKInterfaceDevice.current().play(.failure)
                    return
                }
                if !mirrored { Task { await mirror() } }
                // An iPhone app from before taps were confirmed names no screen and never answers: sent is all there is.
                send(.doneSet(tap)) { if tap.screen == nil { self.answered(tap.id) } }
                try? await Task.sleep(for: .seconds(TapOutbox.every))
                if !Task.isCancelled, taps.waiting == tap { tapNote = "Sending…" }
            }
        }
    }

    private func answered(_ id: UUID) {
        taps.answered(id)
        if taps.waiting == nil { dropTap() }
    }

    private func dropTap() {
        delivering?.cancel()
        taps.clear()
        tapNote = nil
    }

    private func send(_ message: WatchMessage, sent: @escaping @MainActor () -> Void = {}) {
        guard let session else { return }
        let (data, id) = (message.data, ObjectIdentifier(session))
        Task {
            do {
                try await session.sendToRemoteWorkoutSession(data: data)
                if self.session === session { lostSince = nil }
                sent()
            } catch { disconnected(id) }
        }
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
        (mirrored, lostSince) = (true, nil)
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
        case .discard:
            Task { await end(save: false) }
        case .zones(let max):
            zones = HeartZones(maxHR: max)
            if let heartRate { zone = zones?.zone(heartRate) }
        case let .now(move, detail, button, screen):
            if screen != self.screen {
                taps.showing(screen)
                if taps.waiting == nil { dropTap() }
            }
            (self.move, self.detail, self.button, self.screen) = (move, detail, button, screen)
        case .gotTap(let id):
            answered(id)
        case .clock(let clock):
            self.clock = clock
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
        let id = ObjectIdentifier(s)
        switch to {
        case .ended: Task { @MainActor in self.stopped(id, "watchOS ended it") }
        case .stopped: Task { @MainActor in self.stopped(id, "ended on iPhone") }  // the phone's fallback when .end didn't arrive
        default: break
        }
    }

    nonisolated func workoutSession(_ s: HKWorkoutSession, didDisconnectFromRemoteDeviceWithError error: Error?) {
        let id = ObjectIdentifier(s)
        Task { @MainActor in self.disconnected(id) }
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
