import Foundation
import HealthKit

/// The three numbers read from Apple Health for readiness and trends.
typealias HeartMetric = Schemas.HeartDayIn.MetricPayload

/// Where heart data comes from: Apple Health, or a stand-in for tests.
protocol HeartSource: Sendable {
    /// Shows iOS's sheet the first time. It never says what was allowed: a refusal looks like having no data.
    func ask() async throws
    /// When the first reading was; nil without any (or without permission).
    func first(_ metric: HeartMetric) async throws -> Date?
    /// Each day's average, by "2026-12-16", from one day to another, both included.
    func averages(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double]
}

/// Reads only, and only these three types.
struct AppleHealth: HeartSource {
    private let store = HKHealthStore()

    func ask() async throws {
        try await store.requestAuthorization(toShare: [], read: Set(HeartMetric.allCases.map(\.type)))
    }

    func first(_ metric: HeartMetric) async throws -> Date? {
        let query = HKSampleQueryDescriptor(predicates: [.quantitySample(type: metric.type)],
                                            sortDescriptors: [SortDescriptor(\.startDate)], limit: 1)
        return try await Self.orNone { try await query.result(for: store).first?.startDate } ?? nil
    }

    func averages(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double] {
        let calendar = Calendar.current
        let start = calendar.startOfDay(for: from)
        guard let end = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: to)) else { return [:] }
        let query = HKStatisticsCollectionQueryDescriptor(
            predicate: .quantitySample(type: metric.type, predicate: HKQuery.predicateForSamples(withStart: start, end: end, options: .strictStartDate)),
            options: .discreteAverage, anchorDate: start, intervalComponents: DateComponents(day: 1))
        return try await Self.orNone {
            var days: [String: Double] = [:]
            for day in try await query.result(for: store).statistics() {
                if let average = day.averageQuantity() { days[day.startDate.day] = average.doubleValue(for: metric.unit) }
            }
            return days
        } ?? [:]
    }

    /// HealthKit can answer "nothing there" with an error.
    private static func orNone<T>(_ read: () async throws -> T) async throws -> T? {
        do { return try await read() } catch let error as HKError where error.code == .errorNoData { return nil }
    }
}

extension HeartMetric {
    var type: HKQuantityType {
        switch self {
        case .restingHr: HKQuantityType(.restingHeartRate)
        case .hrv: HKQuantityType(.heartRateVariabilitySDNN)
        case .vo2Max: HKQuantityType(.vo2Max)
        }
    }

    var unit: HKUnit {
        switch self {
        case .restingHr: .count().unitDivided(by: .minute())
        case .hrv: .secondUnit(with: .milli)
        case .vo2Max: .literUnit(with: .milli).unitDivided(by: .gramUnit(with: .kilo).unitMultiplied(by: .minute()))
        }
    }
}

#if DEBUG
/// Two years of made-up readings ending in a tired week, for the UI test: the simulator has no Health data.
struct MadeUpHealth: HeartSource {
    func ask() async throws {}
    func first(_ metric: HeartMetric) async throws -> Date? { Calendar.current.date(byAdding: .day, value: -730, to: Date()) }

    func averages(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double] {
        var days: [String: Double] = [:]
        let today = Calendar.current.startOfDay(for: Date())
        for back in 0...730 {
            guard let day = Calendar.current.date(byAdding: .day, value: -back, to: today), day >= Calendar.current.startOfDay(for: from), day <= to else { continue }
            let (years, wave) = (Double(back) / 365, sin(Double(back) * 1.7))
            switch metric {
            case .restingHr: days[day.day] = 55 + 2 * years + wave + (back < 7 ? 6 : 0)
            case .hrv: days[day.day] = 50 - 3 * years + 4 * wave - (back < 7 ? 10 : 0)
            case .vo2Max: if back % 5 == 0 { days[day.day] = 43 - 1.5 * years + 0.3 * wave }
            }
        }
        return days
    }
}
#endif
