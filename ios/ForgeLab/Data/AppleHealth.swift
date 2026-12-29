import Foundation
import HealthKit
import OSLog

private let healthLog = Logger(subsystem: "com.schwim23.forgelab", category: "health")

/// The daily numbers read from Apple Health.
typealias HeartMetric = Schemas.HeartDayIn.MetricPayload

/// Where heart data comes from: Apple Health, or a stand-in for tests.
protocol HeartSource: Sendable {
    /// Shows iOS's sheet the first time. It never says what was allowed: a refusal looks like having no data.
    func ask() async throws
    /// When the first reading was; nil without any (or without permission).
    func first(_ metric: HeartMetric) async throws -> Date?
    /// Each day's average, total or highest, by "2026-12-16", from one day to another, both included.
    func daily(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double]
    /// Workouts saved or deleted since an earlier answer's `anchor`; nil: every workout there is.
    func activities(after anchor: Data?) async throws -> ActivityChanges
    /// The average and highest heart rate between two times.
    func heartRate(from: Date, to: Date) async throws -> (average: Double, highest: Double)?
    /// Heart rate by the minute, for a workout's chart.
    func heartLine(from: Date, to: Date) async throws -> [ChartPoint]
    /// Calls `changed` when there may be something new, also while the app is closed: iOS then starts it in the background,
    /// for workouts right away, for the rest about hourly. It gets some seconds, until `changed` returns.
    /// Only types iOS has asked about. Answers with a way to stop.
    func watch(_ metrics: [HeartMetric], workouts: Bool, _ changed: @escaping @Sendable (_ workouts: Bool) async -> Void) -> @Sendable () -> Void
}

struct ActivityChanges: Sendable {
    var added: [Schemas.ActivityIn]
    var deleted: [String]
    var anchor: Data
}

struct ChartPoint: Equatable, Sendable { var date: Date; var value: Double }

/// Reads only, and only what's in `types`.
struct AppleHealth: HeartSource {
    private let store = HKHealthStore()

    func ask() async throws {
        try await store.requestAuthorization(toShare: [], read: Self.types)
    }

    static let types: Set<HKObjectType> = Set(HeartMetric.allCases.map(\.type)).union(distances).union([HKObjectType.workoutType()])
    /// What a workout's distance can be made of.
    private static let distances = [HKQuantityType(.distanceWalkingRunning), HKQuantityType(.distanceCycling), HKQuantityType(.distanceSwimming)]

    func first(_ metric: HeartMetric) async throws -> Date? {
        let query = HKSampleQueryDescriptor(predicates: [.quantitySample(type: metric.type)],
                                            sortDescriptors: [SortDescriptor(\.startDate)], limit: 1)
        return try await Self.orNone { try await query.result(for: store).first?.startDate } ?? nil
    }

    func daily(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double] {
        let calendar = Calendar.current
        let start = calendar.startOfDay(for: from)
        guard let end = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: to)) else { return [:] }
        let query = HKStatisticsCollectionQueryDescriptor(
            predicate: .quantitySample(type: metric.type, predicate: HKQuery.predicateForSamples(withStart: start, end: end, options: .strictStartDate)),
            options: metric.how, anchorDate: start, intervalComponents: DateComponents(day: 1))
        return try await Self.orNone {
            var days: [String: Double] = [:]
            for day in try await query.result(for: store).statistics() {
                if let found = day.sumQuantity() ?? day.averageQuantity() ?? day.maximumQuantity() {
                    days[day.startDate.day] = found.doubleValue(for: metric.unit)
                }
            }
            return days
        } ?? [:]
    }

    func activities(after anchor: Data?) async throws -> ActivityChanges {
        let old = try anchor.flatMap { try NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: $0) }
        let found = try await HKAnchoredObjectQueryDescriptor(predicates: [.workout()], anchor: old).result(for: store)
        return ActivityChanges(added: found.addedSamples.map(Self.activity), deleted: found.deletedObjects.map(\.uuid.uuidString),
                               anchor: try NSKeyedArchiver.archivedData(withRootObject: found.newAnchor, requiringSecureCoding: true))
    }

    private static func activity(_ workout: HKWorkout) -> Schemas.ActivityIn {
        let source = workout.sourceRevision.source
        let heart = workout.statistics(for: HeartMetric.avgHr.type)
        // Apps that save the old way give only totals.
        let old = workout as any OldTotals
        let distance = distances.compactMap { workout.statistics(for: $0)?.sumQuantity() }.max { $0.compare($1) == .orderedAscending } ?? old.totalDistance
        let energy = workout.statistics(for: HeartMetric.activeKcal.type)?.sumQuantity() ?? old.totalEnergyBurned
        return .init(
            id: workout.uuid.uuidString, _type: workout.workoutActivityType.word, source: source.name,
            own: source.bundleIdentifier.hasPrefix(ours), startedAt: workout.startDate, endedAt: workout.endDate, seconds: workout.duration,
            distanceMi: distance.flatMap { $0.is(compatibleWith: .mile()) ? $0.doubleValue(for: .mile()) : nil },
            kcal: energy.flatMap { $0.is(compatibleWith: .kilocalorie()) ? $0.doubleValue(for: .kilocalorie()) : nil },
            avgHr: heart?.averageQuantity()?.doubleValue(for: HeartMetric.avgHr.unit),
            maxHr: heart?.maximumQuantity()?.doubleValue(for: HeartMetric.avgHr.unit))
    }

    /// The start of the iPhone app's and the Watch app's bundle ids.
    private static let ours = Bundle.main.bundleIdentifier ?? "com.schwim23.forgelab"

    func heartRate(from: Date, to: Date) async throws -> (average: Double, highest: Double)? {
        let query = HKStatisticsQueryDescriptor(predicate: .quantitySample(type: HeartMetric.avgHr.type, predicate: HKQuery.predicateForSamples(withStart: from, end: to)),
                                                options: [.discreteAverage, .discreteMax])
        guard let found = try await Self.orNone({ try await query.result(for: store) }) ?? nil,
              let average = found.averageQuantity(), let highest = found.maximumQuantity() else { return nil }
        return (average.doubleValue(for: HeartMetric.avgHr.unit), highest.doubleValue(for: HeartMetric.avgHr.unit))
    }

    func heartLine(from: Date, to: Date) async throws -> [ChartPoint] {
        let query = HKStatisticsCollectionQueryDescriptor(
            predicate: .quantitySample(type: HeartMetric.avgHr.type, predicate: HKQuery.predicateForSamples(withStart: from, end: to)),
            options: .discreteAverage, anchorDate: from, intervalComponents: DateComponents(minute: 1))
        return try await Self.orNone {
            try await query.result(for: store).statistics().compactMap { minute in
                minute.averageQuantity().map { ChartPoint(date: minute.startDate, value: $0.doubleValue(for: HeartMetric.avgHr.unit)) }
            }
        } ?? []
    }

    func watch(_ metrics: [HeartMetric], workouts: Bool, _ changed: @escaping @Sendable (Bool) async -> Void) -> @Sendable () -> Void {
        let types: [HKSampleType] = Set(metrics.map(\.type)) + (workouts ? [.workoutType()] : [])
        let queries = types.map { type in
            HKObserverQuery(sampleType: type, predicate: nil) { _, done, error in
                nonisolated(unsafe) let done = done  // called once, from the task
                Task {
                    if error == nil { await changed(type == .workoutType()) }
                    done()  // always: iOS gives up on an app that doesn't answer three times
                }
            }
        }
        for (type, query) in zip(types, queries) {
            store.execute(query)
            store.enableBackgroundDelivery(for: type, frequency: type == .workoutType() ? .immediate : .hourly) { _, error in
                if let error { healthLog.error("background \(type.identifier, privacy: .public): \(error.localizedDescription, privacy: .public)") }
            }
        }
        return { [store] in
            queries.forEach(store.stop)
            store.disableAllBackgroundDelivery { _, _ in }
        }
    }

    /// HealthKit can answer "nothing there" with an error.
    private static func orNone<T>(_ read: () async throws -> T) async throws -> T? {
        do { return try await read() } catch let error as HKError where error.code == .errorNoData { return nil }
    }
}

/// Deprecated, but the only totals some apps save.
private protocol OldTotals {
    var totalDistance: HKQuantity? { get }
    var totalEnergyBurned: HKQuantity? { get }
}
extension HKWorkout: OldTotals {}

extension HeartMetric {
    /// What readiness uses. These are sent first.
    static let core: [HeartMetric] = [.restingHr, .hrv, .vo2Max]

    var how: HKStatisticsOptions {
        switch self {
        case .steps, .activeKcal, .exerciseMin, .walkRunMi: .cumulativeSum  // iOS counts the iPhone's and the Watch's once
        case .maxHr: .discreteMax
        case .restingHr, .hrv, .vo2Max, .avgHr, .respiratoryRate, .weightLb: .discreteAverage
        }
    }

    var type: HKQuantityType {
        switch self {
        case .restingHr: HKQuantityType(.restingHeartRate)
        case .hrv: HKQuantityType(.heartRateVariabilitySDNN)
        case .vo2Max: HKQuantityType(.vo2Max)
        case .avgHr, .maxHr: HKQuantityType(.heartRate)
        case .steps: HKQuantityType(.stepCount)
        case .activeKcal: HKQuantityType(.activeEnergyBurned)
        case .exerciseMin: HKQuantityType(.appleExerciseTime)
        case .walkRunMi: HKQuantityType(.distanceWalkingRunning)
        case .respiratoryRate: HKQuantityType(.respiratoryRate)
        case .weightLb: HKQuantityType(.bodyMass)
        }
    }

    var unit: HKUnit {
        switch self {
        case .restingHr, .avgHr, .maxHr, .respiratoryRate: .count().unitDivided(by: .minute())
        case .hrv: .secondUnit(with: .milli)
        case .vo2Max: .literUnit(with: .milli).unitDivided(by: .gramUnit(with: .kilo).unitMultiplied(by: .minute()))
        case .steps: .count()
        case .activeKcal: .kilocalorie()
        case .exerciseMin: .minute()
        case .walkRunMi: .mile()
        case .weightLb: .pound()
        }
    }
}

extension HKWorkoutActivityType {
    /// How the server and MCP name it. Anything rarer is "other".
    var word: String {
        switch self {
        case .running: "running"
        case .walking: "walking"
        case .cycling: "cycling"
        case .hiking: "hiking"
        case .swimming: "swimming"
        case .rowing: "rowing"
        case .elliptical: "elliptical"
        case .stairClimbing: "stair_climbing"
        case .stairs: "stairs"
        case .stepTraining: "step_training"
        case .functionalStrengthTraining: "functional_strength_training"
        case .traditionalStrengthTraining: "traditional_strength_training"
        case .highIntensityIntervalTraining: "high_intensity_interval_training"
        case .crossTraining: "cross_training"
        case .coreTraining: "core_training"
        case .mixedCardio: "mixed_cardio"
        case .jumpRope: "jump_rope"
        case .yoga: "yoga"
        case .pilates: "pilates"
        case .barre: "barre"
        case .flexibility: "flexibility"
        case .mindAndBody: "mind_and_body"
        case .taiChi: "tai_chi"
        case .cooldown: "cooldown"
        case .preparationAndRecovery: "preparation_and_recovery"
        case .cardioDance: "cardio_dance"
        case .socialDance: "social_dance"
        case .boxing: "boxing"
        case .kickboxing: "kickboxing"
        case .martialArts: "martial_arts"
        case .golf: "golf"
        case .tennis: "tennis"
        case .pickleball: "pickleball"
        case .tableTennis: "table_tennis"
        case .badminton: "badminton"
        case .squash: "squash"
        case .racquetball: "racquetball"
        case .basketball: "basketball"
        case .soccer: "soccer"
        case .baseball: "baseball"
        case .softball: "softball"
        case .americanFootball: "american_football"
        case .volleyball: "volleyball"
        case .hockey: "hockey"
        case .lacrosse: "lacrosse"
        case .rugby: "rugby"
        case .climbing: "climbing"
        case .skatingSports: "skating"
        case .downhillSkiing: "downhill_skiing"
        case .crossCountrySkiing: "cross_country_skiing"
        case .snowboarding: "snowboarding"
        case .surfingSports: "surfing"
        case .paddleSports: "paddling"
        case .sailing: "sailing"
        case .waterFitness: "water_fitness"
        case .equestrianSports: "horse_riding"
        case .play: "play"
        case .swimBikeRun: "swim_bike_run"
        case .trackAndField: "track_and_field"
        default: "other"
        }
    }
}

#if DEBUG
/// Two years of made-up readings ending in a tired week, for the UI test: the simulator has no Health data.
struct MadeUpHealth: HeartSource {
    func ask() async throws {}
    func first(_ metric: HeartMetric) async throws -> Date? { Calendar.current.date(byAdding: .day, value: -730, to: Date()) }

    func daily(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double] {
        var days: [String: Double] = [:]
        let today = Calendar.current.startOfDay(for: Date())
        for back in 0...730 {
            guard let day = Calendar.current.date(byAdding: .day, value: -back, to: today), day >= Calendar.current.startOfDay(for: from), day <= to else { continue }
            let (years, wave) = (Double(back) / 365, sin(Double(back) * 1.7))
            switch metric {
            case .restingHr: days[day.day] = 55 + 2 * years + wave + (back < 7 ? 6 : 0)
            case .hrv: days[day.day] = 50 - 3 * years + 4 * wave - (back < 7 ? 10 : 0)
            case .vo2Max: if back % 5 == 0 { days[day.day] = 43 - 1.5 * years + 0.3 * wave }
            case .avgHr: days[day.day] = 74 + 4 * wave
            case .maxHr: days[day.day] = 150 + 20 * wave
            case .steps: days[day.day] = (8200 + 2500 * wave).rounded()
            case .activeKcal: days[day.day] = 620 + 180 * wave
            case .exerciseMin: days[day.day] = (42 + 20 * wave).rounded()
            case .walkRunMi: days[day.day] = 4.1 + 1.4 * wave
            case .respiratoryRate: break  // none, as without a Watch at night
            case .weightLb: if back % 3 == 0 { days[day.day] = 200 + 2 * years + wave }
            }
        }
        return days
    }

    func activities(after anchor: Data?) async throws -> ActivityChanges {
        guard anchor == nil else { return .init(added: [], deleted: [], anchor: Data([1])) }
        let kinds = [("running", "Strava", 3.2, 31.0), ("cycling", "Zwift", 11.4, 45), ("walking", "Apple\u{a0}Watch", 1.6, 28)]
        let added = (0..<80).map { i in
            let (kind, source, miles, minutes) = kinds[i % 3]
            let start = Calendar.current.startOfDay(for: Date()).addingTimeInterval(-86400 * Double(i * 2 + 1) + 7 * 3600)
            return Schemas.ActivityIn(id: UUID().uuidString, _type: kind, source: source, own: false, startedAt: start,
                                      endedAt: start.addingTimeInterval(minutes * 60), seconds: minutes * 60, distanceMi: miles,
                                      kcal: minutes * 9, avgHr: 141, maxHr: 168)
        }
        return .init(added: added, deleted: [], anchor: Data([1]))
    }

    func heartRate(from: Date, to: Date) async throws -> (average: Double, highest: Double)? { nil }
    func heartLine(from: Date, to: Date) async throws -> [ChartPoint] {
        stride(from: 0, to: to.timeIntervalSince(from), by: 60).map { .init(date: from + $0, value: 140 + 18 * sin($0 / 240)) }
    }
    func watch(_ metrics: [HeartMetric], workouts: Bool, _ changed: @escaping @Sendable (Bool) async -> Void) -> @Sendable () -> Void { {} }
}
#endif
