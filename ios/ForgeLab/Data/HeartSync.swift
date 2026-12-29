import Foundation
import HealthKit
import Observation
import UIKit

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

/// Which workouts have been sent: all up to `anchor`, and `since` of those after it.
struct ActivityProgress: Codable, Equatable {
    var anchor: Data?
    var since: Set<String> = []
}

/// Sends the daily numbers and the workouts in Apple Health to Prometheus: the whole history the first time, the numbers
/// a year at a time, newest first, then what's new or changed. Apple Health belongs to the phone, not to whoever is
/// signed in, so it's connected to one person, who said so.
@MainActor @Observable
final class HeartSync {
    enum State: Equatable { case idle, reading(String), nothing, failed(String) }

    static let batch = 365    // days in a request
    static let overlap = 30   // days read again each time: late readings, and deleted ones
    static let activityBatch = 100
    /// New daily numbers wake the app at most this often: with the app open, some change every few seconds.
    static let quiet: TimeInterval = 600
    private static let ownerKey = "heartPerson", hiddenKey = "heartCardHidden", askedKey = "heartAsked"
    /// Goes up when more types are read, so iOS asks again. 1: the three for readiness. 2: every daily number, and workouts.
    private static let asks = 2

    private(set) var state = State.idle
    /// Who this phone's Apple Health belongs to: a user id, or nil if nobody has connected it.
    private(set) var owner: Int?
    /// Who doesn't want to see the card on Today.
    private(set) var hidden: Set<Int>
    /// Which types iOS has asked about.
    private var askedFor: Int
    /// Goes up when the server has something new to show.
    private(set) var sent = 0
    @ObservationIgnored private unowned let app: AppModel
    @ObservationIgnored private let source: (any HeartSource)?
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private var running = false
    /// Wake-ups come several at once, one for each type: wait this long, then read once for all of them.
    @ObservationIgnored var gather = Duration.seconds(2)
    @ObservationIgnored private var stopWatching: (@Sendable () -> Void)?
    @ObservationIgnored private var waking: Task<Void, Never>?
    @ObservationIgnored private var wokenAgain = false
    /// When the latest days were last all sent.
    @ObservationIgnored private var synced: Date?

    /// `source` is nil where there's no Apple Health.
    init(app: AppModel, defaults: UserDefaults, source: (any HeartSource)?) {
        (self.app, self.defaults, self.source) = (app, defaults, source)
        owner = defaults.object(forKey: Self.ownerKey) as? Int
        askedFor = defaults.integer(forKey: Self.askedKey)
        hidden = Set(defaults.array(forKey: Self.hiddenKey) as? [Int] ?? [])
        watch()  // at launch: iOS may have started the app for this
    }

    /// Hears from Apple Health when there's something new, also with the app closed.
    private func watch() {
        stopWatching?()
        stopWatching = nil
        guard let source, owner != nil else { return }
        let all = askedFor >= Self.asks
        stopWatching = source.watch(all ? HeartMetric.allCases : HeartMetric.core, workouts: all) { [weak self] in await self?.woken(workouts: $0) }
    }

    /// Something in Apple Health changed. Returns once it's sent, or can't be: iOS may stop the app after that.
    func woken(workouts: Bool, now: Date = Date()) async {
        guard connected, app.token != nil else { return }
        if app.workout.map({ !$0.workout.isFinished }) ?? false { return }  // the workout comes first; saving it wakes this again
        if !workouts, let synced, now.timeIntervalSince(synced) < Self.quiet { return }
        wokenAgain = true
        if let waking { return await waking.value }
        let task = Task {
            repeat {
                try? await Task.sleep(for: gather)
                while running, !Task.isCancelled { try? await Task.sleep(for: .milliseconds(200)) }
                wokenAgain = false
                if !Task.isCancelled { await sync(latestOnly: true) }
            } while wokenAgain && !Task.isCancelled
            waking = nil
        }
        waking = task
        // Out of time: stop cleanly. It carries on from there next time.
        let time = UIApplication.shared.beginBackgroundTask { task.cancel() }
        await task.value
        UIApplication.shared.endBackgroundTask(time)
    }

    static var phoneSource: (any HeartSource)? {
        #if DEBUG
        if ProcessInfo.processInfo.environment["FORGE_MADE_UP_HEALTH"] != nil { return MadeUpHealth() }
        #endif
        return HKHealthStore.isHealthDataAvailable() ? AppleHealth() : nil
    }

    var available: Bool { source != nil && app.person != 0 }
    var connected: Bool { available && owner == app.person }
    /// Connected before the app read activities: iOS has to ask about those first.
    var canReadMore: Bool { connected && askedFor < Self.asks }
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
            askedFor = Self.asks
            defaults.set(askedFor, forKey: Self.askedKey)
            watch()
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
        askedFor = 0
        defaults.removeObject(forKey: Self.askedKey)
        app.save("heartProgress", Optional<HeartProgress>.none)
        app.save("activityProgress", Optional<ActivityProgress>.none)
        synced = nil
        state = .idle
        watch()
    }

    #if DEBUG
    static func wipe(_ defaults: UserDefaults) { [ownerKey, hiddenKey, askedKey].forEach(defaults.removeObject(forKey:)) }
    #endif

    /// Safe to call any time: it does nothing unless the signed-in person connected it, and one runs at a time.
    /// `latestOnly` leaves the years before for when the app is open: in the background there's little time.
    func sync(now: Date = Date(), latestOnly: Bool = false) async {
        guard let source, connected, app.token != nil, !running else { return }
        running = true
        defer { running = false }
        let visit = app.visit
        do {
            let today = Calendar.current.startOfDay(for: now)
            var firsts: [(metric: HeartMetric, day: Date)] = []
            var changed = false
            func latest(_ metrics: [HeartMetric]) async throws {
                for metric in metrics {
                    guard let first = try await source.first(metric) else { continue }  // none yet, or not allowed: look again next time
                    let day = Calendar.current.startOfDay(for: first)
                    firsts.append((metric, day))
                    if try await sendLatest(metric, first: day, today: today, source, visit) { changed = true }
                }
                try check(visit)
            }
            // The latest days first, and of those what readiness needs.
            try await latest(HeartMetric.core)
            if changed { try? await app.loadRecommendation() }
            var anyActivities = false
            if !canReadMore {
                try await latest(HeartMetric.allCases.filter { !HeartMetric.core.contains($0) })
                sent += 1
                anyActivities = try await sendActivities(source, visit)
            }
            sent += 1
            synced = now
            // Then back through the years.
            while !latestOnly, let next = firsts.first(where: { older($0.metric, than: $0.day) != nil }), let end = older(next.metric, than: next.day) {
                let start = max(next.day, back(end, Self.batch - 1))
                state = .reading(end.formatted(.dateTime.year()))
                try await send(next.metric, start, end, source, visit) { $0.backTo = start.day }
                // Take turns, so they all reach back evenly.
                firsts.append(firsts.remove(at: firsts.firstIndex { $0.metric == next.metric }!))
            }
            try check(visit)
            state = firsts.isEmpty && !anyActivities ? .nothing : .idle
            sent += 1
        } catch {
            guard visit == app.visit, connected else { state = .idle; return }
            // A new phone, filled from a backup: iOS hasn't asked here yet, so start again from the card.
            if (error as? HKError)?.code == .errorAuthorizationNotDetermined { return stop() }
            // Locked, or out of time in the background: nothing is wrong, and it carries on next time.
            if Task.isCancelled || (error as? HKError)?.code == .errorDatabaseInaccessible { state = .idle; return }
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
        let found = try await source.daily(metric, from: start, to: end)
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

    /// Sends workouts saved since the last time, newest first, and says which are gone. True if there have ever been any.
    private func sendActivities(_ source: any HeartSource, _ visit: Int) async throws -> Bool {
        var done: ActivityProgress = app.load("activityProgress") ?? ActivityProgress()
        let changes = try await source.activities(after: done.anchor)
        try check(visit)
        // The first time, only one that was sent before it stopped halfway can be gone.
        let gone = done.anchor == nil ? changes.deleted.filter(done.since.contains) : changes.deleted
        for i in stride(from: 0, to: gone.count, by: 1000) {
            try await send(.init(deleted: Array(gone[i..<min(i + 1000, gone.count)])), visit)
        }
        let new = changes.added.filter { !done.since.contains($0.id) }.sorted { $0.startedAt > $1.startedAt }
        for i in stride(from: 0, to: new.count, by: Self.activityBatch) {
            var batch = Array(new[i..<min(i + Self.activityBatch, new.count)])
            if new.count > Self.activityBatch, let last = batch.last { state = .reading(last.startedAt.formatted(.dateTime.year())) }
            for j in batch.indices where batch[j].avgHr == nil {  // the app that saved it left it out
                guard let heart = try await source.heartRate(from: batch[j].startedAt, to: batch[j].endedAt) else { continue }
                (batch[j].avgHr, batch[j].maxHr) = (heart.average, heart.highest)
            }
            try await send(.init(added: batch), visit)
            done.since.formUnion(batch.map(\.id))
            app.save("activityProgress", done)
        }
        let any = done.anchor != nil || !changes.added.isEmpty
        // With nothing yet, or not allowed, look at all of it again next time.
        if any { app.save("activityProgress", ActivityProgress(anchor: changes.anchor)) }
        return any
    }

    private func send(_ activities: Schemas.ActivitiesIn, _ visit: Int) async throws {
        try check(visit)
        switch try await app.authed().addActivitiesActivitiesPost(body: .json(activities)) {
        case .ok: break
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
        try check(visit)
    }

    /// A workout's heart rate by the minute, from this phone; empty for anyone else's, or without any.
    func heartLine(_ activity: Schemas.ActivityOut) async -> [ChartPoint] {
        guard let source, connected, !canReadMore else { return [] }
        return (try? await source.heartLine(from: activity.startedAt, to: activity.endedAt)) ?? []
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
    func loadDailyStats(days: Int?) async throws -> Schemas.DailyStats {
        let visit = visit
        switch try await authed().getDailyStatsHeartDailyGet(query: .init(days: days)) {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            return new
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// A page of workouts from every app and Forge Lab's own, newest first.
    func loadActivities(before: Date? = nil) async throws -> Schemas.ActivitiesOut {
        let visit = visit
        switch try await authed().listActivitiesActivitiesGet(query: .init(before: before, limit: 50)) {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            return new
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }
}
