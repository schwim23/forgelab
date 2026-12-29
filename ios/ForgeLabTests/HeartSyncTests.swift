import Foundation
import HealthKit
import SwiftData
import Synchronization
import Testing
@testable import ForgeLab

final class Ears: Sendable {
    struct On: Sendable { var metrics: [HeartMetric]; var workouts: Bool; var changed: @Sendable (Bool) async -> Void }
    let on = Mutex<On?>(nil)
}

/// Apple Health with readings the test sets, and a way to break halfway.
actor FakeHealth: HeartSource {
    struct Broken: LocalizedError { var errorDescription: String? { "Health broke." } }
    var days: [HeartMetric: [String: Double]]
    var askedFor = 0
    var reads = 0
    var breakAt: Int?
    var neverAsked = false
    var locked = false

    init(_ days: [HeartMetric: [String: Double]] = [:]) { self.days = days }
    func set(_ metric: HeartMetric, _ back: Int, _ value: Double?) { days[metric, default: [:]][FakeHealth.day(back)] = value }
    func clear() { days = [:] }
    func lock(_ on: Bool) { locked = on }
    func forgetAsking() { neverAsked = true }
    func breaks(at read: Int?) { (breakAt, reads) = (read, 0) }

    func ask() async throws { askedFor += 1 }
    func first(_ metric: HeartMetric) async throws -> Date? {
        if neverAsked { throw HKError(.errorAuthorizationNotDetermined) }
        if locked { throw HKError(.errorDatabaseInaccessible) }
        return days[metric]?.keys.min().flatMap { Date(day: $0) }
    }
    func daily(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double] {
        reads += 1
        if reads == breakAt { throw Broken() }
        return (days[metric] ?? [:]).filter { $0.key >= from.day && $0.key <= to.day }
    }

    // Workouts: the anchor is how many changes have been read.
    private var changes: [(added: Schemas.ActivityIn?, deleted: String?)] = []
    private(set) var askedAfter: [Data?] = []
    var rate: (average: Double, highest: Double)?

    func save(_ activities: [Schemas.ActivityIn]) { changes += activities.map { ($0, nil) } }
    func delete(_ id: String) { changes.append((nil, id)) }
    func set(rate: (average: Double, highest: Double)?) { self.rate = rate }

    func activities(after anchor: Data?) async throws -> ActivityChanges {
        askedAfter.append(anchor)
        let new = changes.dropFirst(anchor.map { Int(String(decoding: $0, as: UTF8.self))! } ?? 0)
        let gone = new.compactMap(\.deleted)
        return .init(added: new.compactMap(\.added).filter { !gone.contains($0.id) }, deleted: gone, anchor: Data("\(changes.count)".utf8))
    }
    func heartRate(from: Date, to: Date) async throws -> (average: Double, highest: Double)? { rate }
    func heartLine(from: Date, to: Date) async throws -> [ChartPoint] { [.init(date: from, value: 120), .init(date: to, value: 140)] }

    // What's listened for, and a change.
    nonisolated let ears = Ears()
    nonisolated func watch(_ metrics: [HeartMetric], workouts: Bool, _ changed: @escaping @Sendable (Bool) async -> Void) -> @Sendable () -> Void {
        ears.on.withLock { $0 = .init(metrics: metrics, workouts: workouts, changed: changed) }
        return { [ears] in ears.on.withLock { $0 = nil } }
    }
    func wake(workouts: Bool = false) async { await ears.on.withLock { $0 }?.changed(workouts) }

    static func activity(_ back: Int, _ id: String = UUID().uuidString, hr: Double? = 140) -> Schemas.ActivityIn {
        let start = Date(timeIntervalSince1970: 1_790_000_000 - 86400 * Double(back))
        return .init(id: id, _type: "running", source: "Strava", own: false, startedAt: start, endedAt: start.addingTimeInterval(1800),
                     seconds: 1800, distanceMi: 3, kcal: 300, avgHr: hr, maxHr: hr)
    }

    static func day(_ back: Int) -> String { Calendar.current.date(byAdding: .day, value: -back, to: Date())!.day }
    static func series(_ back: ClosedRange<Int>, _ value: Double) -> [String: Double] {
        Dictionary(uniqueKeysWithValues: back.map { (day($0), value + Double($0 % 3)) })
    }
}

@MainActor @Suite(.serialized) struct HeartSyncTests {
    private func signedIn(_ health: FakeHealth, _ body: (TestPhone, AppModel) async throws -> Void) async throws {
        try await KeychainLock.shared.run {
            let before = Keychain.token
            Keychain.save("")
            defer { Keychain.save(before ?? "") }
            let phone = try TestPhone()
            await phone.server.answer("/heart/days", .json(200, #"{"saved":1,"removed":0,"skipped":0}"#))
            await phone.server.answer("/activities", .json(200, #"{"saved":1,"removed":0,"skipped":0}"#))
            let app = phone.launch(health: health)
            app.enter(token: "t", me: TestPhone.me(9201, "Ana"))
            try await body(phone, app)
        }
    }

    private func batches(_ phone: TestPhone) async -> [[Schemas.HeartDayIn]] {
        await phone.server.asked("/heart/days").map { try! JSONDecoder.api.decode(Schemas.HeartDaysIn.self, from: $0.body).days }
    }

    @Test func nothingIsReadUntilItsConnected() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...10, 50)])
        try await signedIn(health) { phone, app in
            #expect(app.heart.offered && !app.heart.connected)
            await app.heart.sync()
            #expect(await health.reads == 0)
            #expect(await batches(phone).isEmpty)
            app.heart.hideCard()
            #expect(!app.heart.offered)
            #expect(await health.askedFor == 0)
        }
    }

    @Test func theFirstTimeSendsTheWholeHistoryNewestFirst() async throws {
        let health = FakeHealth([.restingHr: FakeHealth.series(0...1200, 55), .hrv: FakeHealth.series(0...1200, 50), .vo2Max: [FakeHealth.day(900): 41]])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            let sent = await batches(phone)
            #expect(sent.allSatisfy { !$0.isEmpty && $0.count <= HeartSync.batch })
            #expect(Set(sent.prefix(2).map { $0[0].metric }) == [.restingHr, .hrv])  // what readiness needs goes first
            #expect(sent[0].last?.date == FakeHealth.day(0) && sent[1].last?.date == FakeHealth.day(0))
            let all = sent.flatMap { $0 }
            #expect(all.count == 1201 * 2 + 1)
            #expect(Set(all.map { "\($0.metric) \($0.date)" }).count == all.count)  // each day once
            #expect(app.heart.state == .idle)

            // Nothing new: nothing sent.
            await app.heart.sync()
            #expect(await batches(phone).count == sent.count)
        }
    }

    @Test func itCarriesOnWhereItStopped() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...1500, 50)])
        try await signedIn(health) { phone, app in
            await health.breaks(at: 3)
            await app.heart.connect()
            #expect(app.heart.state == .failed("Health broke."))
            #expect(await batches(phone).count == 2)
            await health.breaks(at: nil)

            let again = phone.launch(health: health)  // the app was closed
            #expect(again.heart.connected)
            await again.heart.sync()
            let all = await batches(phone).flatMap { $0 }
            #expect(all.count == 1501 && Set(all.map(\.date)).count == 1501)
        }
    }

    @Test func aServerThatsAwayLosesNothing() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...20, 50)])
        try await signedIn(health) { phone, app in
            await phone.server.answer("/heart/days", .offline)
            await app.heart.connect()
            #expect(app.heart.state == .failed("Can't reach Prometheus. Is Tailscale on?"))
            await phone.server.answer("/heart/days", .json(200, #"{"saved":1,"removed":0,"skipped":0}"#))
            await app.heart.sync()
            #expect(await batches(phone).last?.count == 21)
        }
    }

    @Test func laterOnlyWhatChangedIsSent() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(1...400, 50)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            let before = await batches(phone).count
            await health.set(.hrv, 0, 61)    // today
            await health.set(.hrv, 5, 44)    // reached Health late
            await health.set(.hrv, 9, nil)   // deleted
            await app.heart.sync()
            let sent = Array(await batches(phone).dropFirst(before))
            #expect(sent == [[.init(metric: .hrv, date: FakeHealth.day(9), value: nil), .init(metric: .hrv, date: FakeHealth.day(5), value: 44),
                              .init(metric: .hrv, date: FakeHealth.day(0), value: 61)]])
        }
    }

    /// iOS doesn't say when reading was turned off: it looks like there's nothing. That mustn't empty the server.
    @Test func turningReadingOffDeletesNothing() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...40, 50)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            let before = await batches(phone).count
            await health.clear()
            await app.heart.sync()
            #expect(await batches(phone).count == before)
            #expect(app.heart.state == .nothing)
        }
    }

    @Test func historyThatTurnsUpLaterIsSentToo() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...40, 50)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            await health.set(.vo2Max, 300, 40)  // allowed later
            await health.set(.hrv, 800, 52)     // an old phone's, from iCloud
            await app.heart.sync()
            let sent = await batches(phone).flatMap { $0 }
            #expect(sent.contains { $0.metric == .vo2Max } && sent.contains { $0.date == FakeHealth.day(800) })
        }
    }

    @Test func someoneElseSigningInHereNeverGetsIt() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...40, 50)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            let before = await batches(phone).count
            app.enter(token: "t2", me: TestPhone.me(9202, "Ben"))
            #expect(!app.heart.connected && !app.heart.offered && app.heart.someoneElses)
            await app.heart.sync()
            #expect(await batches(phone).count == before)

            // Ana again: still connected, and sent as her.
            app.enter(token: "t3", me: TestPhone.me(9201, "Ana"))
            #expect(app.heart.connected)
            await health.set(.hrv, 0, 70)
            await app.heart.sync()
            #expect(await phone.server.asked("/heart/days").last?.token == "t3")
        }
    }

    @Test func signingOutHalfwayStopsTheUpload() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...1500, 50)])
        try await signedIn(health) { phone, app in
            await phone.server.hold("/heart/days")
            let connecting = Task { await app.heart.connect() }
            await phone.server.waitFor("/heart/days")
            app.enter(token: "t2", me: TestPhone.me(9202, "Ben"))
            await phone.server.release("/heart/days")
            await connecting.value
            #expect(await phone.server.asked("/heart/days").map(\.token) == ["t"])
        }
    }

    @Test func aNewPhoneFromABackupAsksAgain() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...10, 50)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            await health.forgetAsking()
            await app.heart.sync()
            #expect(!app.heart.connected && app.heart.offered && app.heart.state == .idle)
        }
    }

    @Test func stoppingReadsNothingMore() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...10, 50)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            app.heart.stop()
            await health.set(.hrv, 0, 70)
            let before = await batches(phone).count
            await app.heart.sync()
            #expect(await batches(phone).count == before)
            #expect(!app.heart.connected)
        }
    }

    @Test func aChangeInHealthIsSentWithoutOpeningTheApp() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(1...10, 50)])
        try await signedIn(health) { phone, first in
            #expect(health.ears.on.withLock { $0 == nil })  // not connected: nothing listens
            await first.heart.connect()
            #expect(health.ears.on.withLock { $0?.workouts == true && $0?.metrics.count == HeartMetric.allCases.count })

            let app = phone.launch(health: health)  // iOS starts the app for it
            app.heart.gather = .milliseconds(20)
            let before = await batches(phone).count
            await health.set(.hrv, 0, 61)
            // One for each type, all at once: read once, and none of them returns before it's sent.
            await withTaskGroup { group in for _ in 0..<5 { group.addTask { await health.wake() } } }
            #expect(await batches(phone).dropFirst(before) == [[.init(metric: .hrv, date: FakeHealth.day(0), value: 61)]])

            // Numbers again right after: wait. A workout: right away.
            await health.set(.hrv, 0, 62)
            await health.wake()
            #expect(await batches(phone).count == before + 1)
            await health.save([FakeHealth.activity(0)])
            await health.wake(workouts: true)
            #expect(await sentActivities(phone).count == 1)
            #expect(await batches(phone).last == [.init(metric: .hrv, date: FakeHealth.day(0), value: 62)])

            app.heart.stop()
            #expect(health.ears.on.withLock { $0 == nil })
        }
    }

    @Test func aWakeUpWithThePhoneLockedIsNoProblemAndLosesNothing() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(1...10, 50)])
        try await signedIn(health) { phone, first in
            await first.heart.connect()
            let app = phone.launch(health: health)
            app.heart.gather = .zero
            let before = await batches(phone).count
            await health.set(.hrv, 0, 61)
            await health.lock(true)
            await health.wake()
            #expect(app.heart.state == .idle && app.heart.connected)
            #expect(await batches(phone).count == before)
            await health.lock(false)
            await health.wake()  // it didn't count as synced, so this one isn't too soon
            #expect(await batches(phone).count == before + 1)
        }
    }

    @Test func aWakeUpLeavesTheYearsBeforeForWhenTheAppIsOpen() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...1200, 50)])
        try await signedIn(health) { phone, first in
            await health.breaks(at: 2)
            await first.heart.connect()
            await health.breaks(at: nil)
            let app = phone.launch(health: health)
            app.heart.gather = .zero
            let before = await batches(phone).count
            await health.wake()
            #expect(await batches(phone).count == before)
            await app.heart.sync()
            #expect(await batches(phone).flatMap { $0 }.count == 1201)
        }
    }

    @Test func aWakeUpSendsNothingForSomeoneElseOrSignedOut() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...10, 50)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            app.heart.gather = .zero
            let before = await batches(phone).count
            await health.set(.hrv, 0, 61)
            app.enter(token: "t2", me: TestPhone.me(9202, "Ben"))
            await health.wake(workouts: true)
            app.refused("t2")
            await health.wake(workouts: true)
            #expect(await batches(phone).count == before)
        }
    }

    @Test func trainingAsNormalIsForTodayOnly() async throws {
        try await signedIn(FakeHealth()) { phone, app in
            #expect(app.useReadiness)
            app.useReadiness = false
            #expect(!app.useReadiness)
            try? await app.buildPlan()
            let body = try #require(await phone.server.asked("/plans").last?.body)
            let request = try JSONDecoder.api.decode(Schemas.PlanRequest.self, from: body)
            #expect(request.useReadiness == false)
            app.plannedAsNormal = "2026-01-01"
            #expect(app.useReadiness)
        }
    }

    private func sentActivities(_ phone: TestPhone) async -> [Schemas.ActivitiesIn] {
        await phone.server.asked("/activities").map { try! JSONDecoder.api.decode(Schemas.ActivitiesIn.self, from: $0.body) }
    }

    @Test func everyWorkoutIsSentNewestFirstThenOnlyWhatChanged() async throws {
        let health = FakeHealth()
        let all = (0..<250).map { FakeHealth.activity($0) }
        await health.save(all.shuffled())
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            let sent = await sentActivities(phone)
            #expect(sent.map { $0.added?.count } == [100, 100, 50])
            #expect(sent.flatMap { $0.added ?? [] }.map(\.id) == all.map(\.id))
            #expect(app.heart.state == .idle)

            await app.heart.sync()  // nothing new: nothing sent
            #expect(await sentActivities(phone).count == 3)

            let new = FakeHealth.activity(-1)
            await health.save([new])
            await health.delete(all[7].id)
            await app.heart.sync()
            let later = Array(await sentActivities(phone).dropFirst(3))
            #expect(later.flatMap { $0.deleted ?? [] } == [all[7].id] && later.flatMap { $0.added ?? [] }.map(\.id) == [new.id])
        }
    }

    @Test func workoutsCarryOnWhereTheyStopped() async throws {
        let health = FakeHealth()
        await health.save((0..<150).map { FakeHealth.activity($0) })
        try await signedIn(health) { phone, app in
            await phone.server.hold("/activities")
            let connecting = Task { await app.heart.connect() }
            await phone.server.waitFor("/activities")
            await phone.server.answer("/activities", .offline)
            await phone.server.release("/activities")  // the first answer was already on its way
            await connecting.value
            #expect(app.heart.state == .failed("Can't reach Prometheus. Is Tailscale on?"))
            await phone.server.answer("/activities", .json(200, #"{"saved":1,"removed":0,"skipped":0}"#))
            let before = await sentActivities(phone)
            let again = phone.launch(health: health)  // the app was closed
            await again.heart.sync()
            let after = Array(await sentActivities(phone).dropFirst(before.count)).flatMap { $0.added ?? [] }
            let first = Set((before.first?.added ?? []).map(\.id))
            #expect(before.count == 2 && first.count == 100)
            #expect(after.count == 50 && first.isDisjoint(with: after.map(\.id)))  // not the hundred it had
        }
    }

    @Test func aWorkoutWithoutHeartRateGetsWhatTheWatchMeasuredThen() async throws {
        let health = FakeHealth()
        await health.save([FakeHealth.activity(0, hr: nil), FakeHealth.activity(1, hr: 150)])
        await health.set(rate: (131, 162))
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            let sent = await sentActivities(phone).flatMap { $0.added ?? [] }
            #expect(sent.map(\.avgHr) == [131, 150] && sent.map(\.maxHr) == [162, 150])
        }
    }

    /// Someone who connected before the app read activities: iOS hasn't asked about those, and reading one then would fail.
    @Test func anEarlierConnectionKeepsWorkingAndIsAskedForMore() async throws {
        let health = FakeHealth([.hrv: FakeHealth.series(0...10, 50), .steps: FakeHealth.series(0...10, 8000)])
        await health.save([FakeHealth.activity(0)])
        try await signedIn(health) { phone, _ in
            phone.defaults.set(9201, forKey: "heartPerson")
            let app = phone.launch(health: health)
            app.enter(token: "t", me: TestPhone.me(9201, "Ana"))
            #expect(app.heart.connected && app.heart.canReadMore)
            #expect(health.ears.on.withLock { $0?.metrics == HeartMetric.core && $0?.workouts == false })
            await app.heart.sync()
            #expect(Set(await batches(phone).flatMap { $0 }.map(\.metric)) == [.hrv])
            #expect(await health.askedAfter.isEmpty)
            #expect(app.heart.connected && app.heart.state == .idle)

            await app.heart.connect()
            #expect(await health.askedFor == 1)
            #expect(!app.heart.canReadMore)
            #expect(Set(await batches(phone).flatMap { $0 }.map(\.metric)) == [.hrv, .steps])
            #expect(await sentActivities(phone).count == 1)
            let again = phone.launch(health: health)
            #expect(!again.heart.canReadMore)  // kept
        }
    }

    @Test func workoutsNeverGoToSomeoneElse() async throws {
        let health = FakeHealth()
        await health.save([FakeHealth.activity(0)])
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            app.enter(token: "t2", me: TestPhone.me(9202, "Ben"))
            await health.save([FakeHealth.activity(1)])
            await app.heart.sync()
            #expect(await phone.server.asked("/activities").map(\.token) == ["t"])
            let his = Schemas.ActivityOut(id: "x", _type: "running", source: "Strava", date: "2026-12-01", startedAt: Date(), endedAt: Date(), minutes: 30)
            #expect(await app.heart.heartLine(his).isEmpty)  // the chart is read from this phone
        }
    }

    /// With reading turned off there seems to be nothing: look at all of it again, and take nothing off the server.
    @Test func noWorkoutsIsNotTheEndOfIt() async throws {
        let health = FakeHealth()
        try await signedIn(health) { phone, app in
            await app.heart.connect()
            #expect(app.heart.state == .nothing)
            await health.save([FakeHealth.activity(0)])
            await app.heart.sync()
            #expect(await health.askedAfter == [nil, nil])
            #expect(await sentActivities(phone).count == 1 && app.heart.state == .idle)
        }
    }

    @Test func activitiesSayWhatTheyAre() {
        var run = Schemas.ActivityOut(id: "a", _type: "running", source: "Strava", date: "2026-12-01", startedAt: Date(), endedAt: Date(),
                                      minutes: 31, distanceMi: 3.2, avgHr: 148)
        #expect(run.title == "Running" && run.details == "31 min, 3.2 mi, 148 bpm, Strava")
        run._type = "high_intensity_interval_training"
        #expect(run.title == "High intensity interval training")
        run._type = "other"
        #expect(run.title == "Workout")
        #expect(HKWorkoutActivityType.running.word == "running" && HKWorkoutActivityType.curling.word == "other")
    }

    @Test func theChartsSpeakAndSayWhatAPointIs() throws {
        func trend(_ metric: DailyMetric, _ how: Schemas.DailyTrend.HowPayload, _ values: [Double]) -> Schemas.DailyTrend {
            .init(metric: metric, unit: "", how: how, points: values.enumerated().map { .init(date: "2026-11-0\($0 + 2)", value: $1) })
        }
        let vo2 = trend(.vo2Max, .average, [41.2, 42])
        #expect(HealthChart.points(vo2).map(\.value) == [41.2, 42])
        #expect(HealthChart.spoken(vo2) == "VO2 max, from 41.2 to 42.0 ml/kg/min")
        #expect(HealthChart.spoken(trend(.hrv, .average, [])) == "Heart rate variability: no readings")
        let day = try #require(Date(day: "2026-11-02"))
        #expect(HealthChart.caption(vo2, day, weekly: true).hasPrefix("Average, week of ") && HealthChart.caption(vo2, day, weekly: false).hasSuffix("Higher is better."))
        #expect(HealthChart.caption(trend(.steps, .total, []), day, weekly: true).hasPrefix("Average day, week of "))
        #expect(Set(DailyMetric.shown) == Set(DailyMetric.allCases) && DailyMetric.shown.count == DailyMetric.allCases.count)
    }

    /// The real HealthKit takes every type for watching, and stops: a type or entitlement it doesn't like must not crash the app.
    @Test func everyTypeCanBeWatched() async throws {
        let stop = AppleHealth().watch(HeartMetric.allCases, workouts: true) { _ in }
        try await Task.sleep(for: .seconds(1))
        stop()
    }

    /// Real HealthKit units: a wrong one throws an exception when it's read.
    @Test func eachTypeIsReadInAUnitItHas() {
        for metric in HeartMetric.allCases {
            #expect(metric.type.is(compatibleWith: metric.unit))
            #expect((metric.type.aggregationStyle == .cumulative) == (metric.how == .cumulativeSum))  // the wrong one crashes too
            #expect(AppleHealth.types.contains(metric.type))
        }
    }
}
