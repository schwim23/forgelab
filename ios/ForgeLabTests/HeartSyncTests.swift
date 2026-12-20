import Foundation
import HealthKit
import SwiftData
import Testing
@testable import ForgeLab

/// Apple Health with readings the test sets, and a way to break halfway.
actor FakeHealth: HeartSource {
    struct Broken: LocalizedError { var errorDescription: String? { "Health broke." } }
    var days: [HeartMetric: [String: Double]]
    var askedFor = 0
    var reads = 0
    var breakAt: Int?
    var neverAsked = false

    init(_ days: [HeartMetric: [String: Double]] = [:]) { self.days = days }
    func set(_ metric: HeartMetric, _ back: Int, _ value: Double?) { days[metric, default: [:]][FakeHealth.day(back)] = value }
    func clear() { days = [:] }
    func forgetAsking() { neverAsked = true }
    func breaks(at read: Int?) { (breakAt, reads) = (read, 0) }

    func ask() async throws { askedFor += 1 }
    func first(_ metric: HeartMetric) async throws -> Date? {
        if neverAsked { throw HKError(.errorAuthorizationNotDetermined) }
        return days[metric]?.keys.min().flatMap { Date(day: $0) }
    }
    func averages(_ metric: HeartMetric, from: Date, to: Date) async throws -> [String: Double] {
        reads += 1
        if reads == breakAt { throw Broken() }
        return (days[metric] ?? [:]).filter { $0.key >= from.day && $0.key <= to.day }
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

    @Test func theChartsSpeakAndReadTheirOwnNumber() {
        let trends = Schemas.HeartTrends(since: nil, step: .week, metrics: [
            .init(metric: .vo2Max, unit: "ml/kg/min", points: [.init(date: "2026-11-02", value: 41.2), .init(date: "2026-11-09", value: 42)]),
            .init(metric: .hrv, unit: "ms", points: [])])
        let points = HeartChart.Kind.vo2Max.points(in: trends)
        #expect(points.map(\.value) == [41.2, 42])
        #expect(HeartChart.spoken(.vo2Max, points) == "VO2 max, from 41.2 to 42.0 ml/kg/min")
        #expect(HeartChart.Kind.hrv.points(in: trends).isEmpty && HeartChart.Kind.restingHr.points(in: trends).isEmpty)
    }

    /// Real HealthKit units: a wrong one throws an exception when it's read.
    @Test func eachTypeIsReadInAUnitItHas() {
        for metric in HeartMetric.allCases { #expect(metric.type.is(compatibleWith: metric.unit)) }
    }
}
