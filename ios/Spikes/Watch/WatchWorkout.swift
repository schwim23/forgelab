import HealthKit

/// Test 1, Watch side: a Functional Strength Training workout, mirrored to the iPhone.
/// Each time the builder collects heart rate or calories, it sends them to the phone.
@Observable
final class WatchWorkout: NSObject, HKWorkoutSessionDelegate, HKLiveWorkoutBuilderDelegate {
    static let shared = WatchWorkout()

    let store = HKHealthStore()
    var session: HKWorkoutSession?
    var builder: HKLiveWorkoutBuilder?
    var heartRate: Double?
    var calories: Double?
    var state = "Ready"
    var running = false

    func start() async {
        guard !running else { return }
        let read: Set = [HKQuantityType(.heartRate), HKQuantityType(.activeEnergyBurned)]
        let share: Set = [HKObjectType.workoutType(), HKQuantityType(.activeEnergyBurned)]
        do { try await store.requestAuthorization(toShare: share, read: read) } catch { state = "Health: \(error.localizedDescription)"; return }

        let config = HKWorkoutConfiguration()
        config.activityType = .functionalStrengthTraining
        config.locationType = .indoor
        do {
            let session = try HKWorkoutSession(healthStore: store, configuration: config)
            let builder = session.associatedWorkoutBuilder()
            builder.dataSource = HKLiveWorkoutDataSource(healthStore: store, workoutConfiguration: config)
            session.delegate = self
            builder.delegate = self
            (self.session, self.builder) = (session, builder)
            let now = Date()
            session.startActivity(with: now)
            try await builder.beginCollection(at: now)
            running = true
            state = "Running, mirroring…"
            try await session.startMirroringToCompanionDevice()
            state = "Running, mirrored"
        } catch {
            state = "Start: \(error.localizedDescription)"
        }
    }

    func end() async {
        guard let session, let builder else { return }
        session.end()
        do {
            try await builder.endCollection(at: Date())
            _ = try await builder.finishWorkout()  // saved to Health as Functional Strength Training
            state = "Saved to Health"
        } catch {
            state = "End: \(error.localizedDescription)"
        }
        running = false
    }

    func workoutBuilder(_ builder: HKLiveWorkoutBuilder, didCollectDataOf types: Set<HKSampleType>) {
        let bpm = HKUnit.count().unitDivided(by: .minute())
        let hr = builder.statistics(for: HKQuantityType(.heartRate))?.mostRecentQuantity()?.doubleValue(for: bpm)
        let kcal = builder.statistics(for: HKQuantityType(.activeEnergyBurned))?.sumQuantity()?.doubleValue(for: .kilocalorie())
        let update = Update(bpm: hr, kcal: kcal, at: Date())
        DispatchQueue.main.async {
            self.heartRate = hr ?? self.heartRate
            self.calories = kcal ?? self.calories
        }
        guard let data = try? JSONEncoder().encode(update), let session else { return }
        Task { try? await session.sendToRemoteWorkoutSession(data: data) }
    }

    func workoutBuilderDidCollectEvent(_ builder: HKLiveWorkoutBuilder) {}

    func workoutSession(_ s: HKWorkoutSession, didChangeTo to: HKWorkoutSessionState, from: HKWorkoutSessionState, date: Date) {}

    func workoutSession(_ s: HKWorkoutSession, didFailWithError error: Error) {
        DispatchQueue.main.async { self.state = "Failed: \(error.localizedDescription)" }
    }

    /// The phone's Stop button.
    func workoutSession(_ s: HKWorkoutSession, didReceiveDataFromRemoteWorkoutSession data: [Data]) {
        if data.contains(Data("stop".utf8)) { Task { await end() } }
    }
}

/// Same shape as the phone's Update in Phone/HeartRateTest.swift.
struct Update: Codable {
    var bpm: Double?
    var kcal: Double?
    var at: Date
}
