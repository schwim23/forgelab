import Foundation
import HealthKit
import Observation

/// How far each number has been sent, kept for the person it belongs to, so a sync carries on where it stopped.
struct HeartProgress: Codable, Equatable {
    struct Sent: Codable, Equatable {
        /// Everything from this day to `upTo` is on the server.
        var backTo: String
        var upTo: String
        /// What was last sent for the latest days, to send only what changed.
        var latest: [String: Double]
    }
    var metrics: [String: Sent] = [:]
}

/// Sends the day averages of three numbers in Apple Health to Prometheus: the whole history the first time, a year at
/// a time and newest first, then what's new or changed. Apple Health belongs to the phone, not to whoever is
/// signed in, so it's connected to one person, who said so.
@MainActor @Observable
final class HeartSync {
    enum State: Equatable { case idle, reading(String), nothing, failed(String) }

    static let batch = 365    // days in a request
    static let overlap = 30   // days read again each time: late readings, and deleted ones
    private static let ownerKey = "heartPerson", hiddenKey = "heartCardHidden"

    private(set) var state = State.idle
    /// Who this phone's Apple Health belongs to: a user id, or nil if nobody has connected it.
    private(set) var owner: Int?
    /// Who doesn't want to see the card on Today.
    private(set) var hidden: Set<Int>
    @ObservationIgnored private unowned let app: AppModel
    @ObservationIgnored private let source: (any HeartSource)?
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private var running = false

    /// `source` is nil where there's no Apple Health.
    init(app: AppModel, defaults: UserDefaults, source: (any HeartSource)?) {
        (self.app, self.defaults, self.source) = (app, defaults, source)
        owner = defaults.object(forKey: Self.ownerKey) as? Int
        hidden = Set(defaults.array(forKey: Self.hiddenKey) as? [Int] ?? [])
    }

    static var phoneSource: (any HeartSource)? {
        #if DEBUG
        if ProcessInfo.processInfo.environment["FORGE_MADE_UP_HEALTH"] != nil { return MadeUpHealth() }
        #endif
        return HKHealthStore.isHealthDataAvailable() ? AppleHealth() : nil
    }

    var available: Bool { source != nil && app.person != 0 }
    var connected: Bool { available && owner == app.person }
    /// Someone else's heart data is on this phone.
    var someoneElses: Bool { available && owner != nil && owner != app.person }
    var offered: Bool { available && owner == nil && !hidden.contains(app.person) }

    func hideCard() {
        hidden.insert(app.person)
        defaults.set(hidden.sorted(), forKey: Self.hiddenKey)
    }

    /// This phone's Apple Health is the signed-in person's: asks iOS, then reads all of it.
    func connect() async {
        guard let source, available else { return }
        let visit = app.visit
        do {
            try await source.ask()
            try app.still(visit)
            owner = app.person
            defaults.set(owner, forKey: Self.ownerKey)
            await sync()
        } catch is CancellationError {
        } catch {
            state = .failed(describe(error))
        }
    }

    /// Nothing more is read. What was sent stays on the server.
    func stop() {
        guard connected else { return }
        owner = nil
        defaults.removeObject(forKey: Self.ownerKey)
        app.save("heartProgress", Optional<HeartProgress>.none)
        state = .idle
    }

    #if DEBUG
    static func wipe(_ defaults: UserDefaults) { [ownerKey, hiddenKey].forEach(defaults.removeObject(forKey:)) }
    #endif

    /// Safe to call any time: it does nothing unless the signed-in person connected it, and one runs at a time.
    func sync(now: Date = Date()) async {
        guard let source, connected, app.token != nil, !running else { return }
        running = true
        defer { running = false }
        let visit = app.visit
        do {
            let today = Calendar.current.startOfDay(for: now)
            var firsts: [(metric: HeartMetric, day: Date)] = []
            var changed = false
            // The latest days of all three first: that's what readiness needs.
            for metric in HeartMetric.allCases {
                guard let first = try await source.first(metric) else { continue }  // none yet, or not allowed: look again next time
                let day = Calendar.current.startOfDay(for: first)
                firsts.append((metric, day))
                if try await sendLatest(metric, first: day, today: today, source, visit) { changed = true }
            }
            try check(visit)
            if changed { try? await app.loadRecommendation() }
            // Then back through the years.
            while let next = firsts.first(where: { older($0.metric, than: $0.day) != nil }), let end = older(next.metric, than: next.day) {
                let start = max(next.day, back(end, Self.batch - 1))
                state = .reading(end.formatted(.dateTime.year()))
                try await send(next.metric, start, end, source, visit) { $0.backTo = start.day }
                // Take turns, so all three reach back evenly.
                firsts.append(firsts.remove(at: firsts.firstIndex { $0.metric == next.metric }!))
            }
            try check(visit)
            state = firsts.isEmpty ? .nothing : .idle
        } catch {
            guard visit == app.visit, connected else { state = .idle; return }
            // A new phone, filled from a backup: iOS hasn't asked here yet, so start again from the card.
            if (error as? HKError)?.code == .errorAuthorizationNotDetermined { return stop() }
            state = .failed(describe(error))  // it carries on from here next time
        }
    }

    private func sendLatest(_ metric: HeartMetric, first: Date, today: Date, _ source: any HeartSource, _ visit: Int) async throws -> Bool {
        let sent = progress.metrics[metric.rawValue]
        let start: Date
        if let sent, let upTo = Date(day: sent.upTo), let backTo = Date(day: sent.backTo) {
            start = max(backTo, back(min(upTo, today), Self.overlap))
        } else {
            state = .reading(today.formatted(.dateTime.year()))
            start = min(today, max(first, back(today, Self.batch - 1)))
        }
        return try await send(metric, start, today, source, visit) {
            $0.upTo = today.day
            if sent == nil { $0.backTo = start.day }
        }
    }

    /// Reads some days and sends what the server doesn't have, a batch at a time, then notes how far it got.
    @discardableResult
    private func send(_ metric: HeartMetric, _ start: Date, _ end: Date, _ source: any HeartSource, _ visit: Int,
                      _ note: (inout HeartProgress.Sent) -> Void) async throws -> Bool {
        let found = try await source.averages(metric, from: start, to: end)
        try check(visit)
        let known = progress.metrics[metric.rawValue]?.latest ?? [:]
        var days = found.filter { known[$0.key] != $0.value }.map { Schemas.HeartDayIn(metric: metric, date: $0.key, value: $0.value) }
        let (from, to) = (start.day, end.day)  // "2026-12-16" sorts like the date
        days += known.keys.filter { $0 >= from && $0 <= to && found[$0] == nil }.map { .init(metric: metric, date: $0, value: nil) }
        days.sort { $0.date < $1.date }
        for i in stride(from: 0, to: days.count, by: Self.batch) {
            try check(visit)
            switch try await app.authed().addHeartDaysHeartDaysPost(body: .json(.init(days: Array(days[i..<min(i + Self.batch, days.count)])))) {
            case .ok: break
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        }
        try check(visit)
        var all = progress
        var sent = all.metrics[metric.rawValue] ?? .init(backTo: from, upTo: to, latest: [:])
        note(&sent)
        var latest = sent.latest.filter { $0.key < from || $0.key > to }
        latest.merge(found) { $1 }
        // Only what the next sync reads again.
        if let upTo = Date(day: sent.upTo) { latest = latest.filter { $0.key >= back(upTo, Self.overlap).day } }
        sent.latest = latest
        all.metrics[metric.rawValue] = sent
        app.save("heartProgress", all)
        return !days.isEmpty
    }

    private var progress: HeartProgress { app.load("heartProgress") ?? HeartProgress() }

    /// The last day not sent yet, if there are readings from before what was.
    private func older(_ metric: HeartMetric, than first: Date) -> Date? {
        guard let sent = progress.metrics[metric.rawValue], let backTo = Date(day: sent.backTo), backTo > first else { return nil }
        return back(backTo, 1)
    }

    private func back(_ day: Date, _ days: Int) -> Date { Calendar.current.date(byAdding: .day, value: -days, to: day) ?? day }

    /// Stops if someone signed in or out, or Apple Health was disconnected, meanwhile.
    private func check(_ visit: Int) throws {
        try app.still(visit)
        if !connected { throw CancellationError() }
    }
}

extension AppModel {
    /// Low readiness makes a standard session easier, unless they turned that off today.
    var useReadiness: Bool {
        get { plannedAsNormal != Date().day }
        set { plannedAsNormal = newValue ? nil : Date().day }
    }

    /// Nil: all of it.
    func loadHeartTrends(days: Int?) async throws -> Schemas.HeartTrends {
        let visit = visit
        switch try await authed().getHeartTrendsHeartTrendsGet(query: .init(days: days)) {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            return new
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }
}
