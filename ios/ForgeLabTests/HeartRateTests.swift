import Foundation
import HealthKit
import Testing
@testable import ForgeLab

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)
private func at(_ seconds: Double) -> Date { t0.addingTimeInterval(seconds) }

@Suite struct HeartRate {
    @Test func zonesAreSharesOfMaxHeartRate() {
        let z = HeartZones(maxHR: 190)
        #expect(z.zone(90) == nil)     // under 50 %
        #expect(z.zone(95) == 1)       // 50 %
        #expect(z.zone(120) == 2)
        #expect(z.zone(140) == 3)
        #expect(z.zone(160) == 4)
        #expect(z.zone(175) == 5)
        #expect(HeartZones(maxHR: 0).zone(150) == nil)
    }

    @Test func eachReadingCountsUntilTheNext() {
        var log = HeartLog(zones: HeartZones(maxHR: 200))
        log.add(bpm: 110, kcal: 1, at: at(0))    // zone 1 (55 %)
        log.add(bpm: 150, kcal: 5, at: at(10))   // zone 3 (75 %)
        log.add(bpm: 150, kcal: 9, at: at(20))
        log.close(at: at(25))
        #expect(log.zoneSeconds == [10, 0, 15, 0, 0])
        #expect(log.average == 134.0)  // (110 × 10 s + 150 × 15 s) / 25 s
        #expect(log.max == 150)
        #expect(log.kcal == 9)
        #expect(log.current == 150 && log.currentZone == 3)
    }

    @Test func aGapInReadingsIsntTimeInAZone() {
        var log = HeartLog(zones: HeartZones(maxHR: 200))
        log.add(bpm: 150, kcal: nil, at: at(0))
        log.add(bpm: 150, kcal: nil, at: at(300))  // the Watch was out of reach for five minutes
        log.close(at: at(300))
        #expect(log.zoneSeconds[2] == HeartLog.longestGap)
    }

    @Test func theSummaryGoesToTheServerShape() throws {
        var log = HeartLog(zones: HeartZones(maxHR: 200))
        log.add(bpm: 150.4, kcal: 100, at: at(0))
        log.add(bpm: 150.4, kcal: 120.5, at: at(30))
        log.close(at: at(60))
        let s = try #require(log.summary)
        #expect(s.avg == 150 && s.max == 150 && s.kcal == 120.5)
        #expect(s.zoneSeconds == [0, 0, 60, 0, 0])
        // Without a max heart rate there are no zones to send.
        var plain = HeartLog(zones: nil)
        plain.add(bpm: 130, kcal: nil, at: at(0))
        #expect(plain.summary?.zoneSeconds == nil)
        #expect(HeartLog(zones: nil).summary == nil)
    }

    @Test func noReadingsNoHeartRate() {
        var log = HeartLog(zones: nil)
        log.add(bpm: nil, kcal: nil, at: at(0))
        log.add(bpm: 0, kcal: nil, at: at(1))
        #expect(log.current == nil && log.average == nil && log.max == nil)
    }

    @Test func aWorkoutWithNoHeartRateSaysWhereToLook() throws {
        #expect(NoHeartRate.note(waited: 10, bpm: nil) == nil)  // the sensor is still settling
        let note = try #require(NoHeartRate.note(waited: 30, bpm: nil))
        #expect(note.contains("Health app") && note.contains("Heart Rate") && note.contains("Active Energy"))
        #expect(NoHeartRate.note(waited: 300, bpm: 92) == nil)
    }

    @Test func aForgottenWatchWorkoutStopsItself() {
        #expect(WatchLife.stopReason(startedAt: t0, lostSince: nil, now: at(90 * 60)) == nil)
        #expect(WatchLife.stopReason(startedAt: t0, lostSince: at(600), now: at(600 + 29 * 60)) == nil)  // phone in another room
        #expect(WatchLife.stopReason(startedAt: t0, lostSince: at(600), now: at(600 + 30 * 60)) != nil)
        #expect(WatchLife.stopReason(startedAt: t0, lostSince: nil, now: at(3 * 3600)) != nil)
    }

    @Test func aWatchWorkoutLeftOverFromAFinishedOneIsEnded() {
        func leftOver(_ start: Double, finish: Double?, running: Bool = false) -> Bool {
            WatchLife.isLeftOver(sessionStart: at(start), lastFinish: finish.map(at), phoneRunning: running)
        }
        #expect(leftOver(0, finish: 1800))         // dropped out, came back after the end
        #expect(leftOver(1830, finish: 1800))      // opened so slowly the workout was already over
        #expect(!leftOver(0, finish: 1800, running: true))
        #expect(!leftOver(7200, finish: 1800))     // started on the wrist, later
        #expect(!leftOver(0, finish: nil))
    }

    @Test func theLogSurvivesSaving() throws {
        var log = HeartLog(zones: HeartZones(maxHR: 180))
        log.add(bpm: 140, kcal: 50, at: at(0))
        log.add(bpm: 150, kcal: 60, at: at(5))
        let again = try JSONDecoder().decode(HeartLog.self, from: JSONEncoder().encode(log))
        #expect(again == log)
    }

    @Test func messagesBetweenPhoneAndWatchRoundTrip() {
        let messages: [WatchMessage] = [.pulse(bpm: 141, kcal: 88.5, at: t0), .pulse(bpm: nil, kcal: 3, at: t0),
                                        .restEnds(at(90)), .restEnds(nil), .doneSet(nil), .doneSet(WristTap(screen: UUID())), .gotTap(UUID()),
                                        .end, .discard, .zones(maxHR: 188),
                                        .now(move: "Side plank", detail: "Left side", button: "Start", screen: UUID())]
        for m in messages { #expect(WatchMessage.from(m.data) == m) }
        #expect(WatchMessage.from(Data("stop".utf8)) == nil)  // the spike's old message is ignored
    }

    @Test func anOlderAppOnEitherSideIsStillUnderstood() {
        #expect(WatchMessage.from(Data(#"{"doneSet":{}}"#.utf8)) == .doneSet(nil))
        #expect(WatchMessage.from(Data(#"{"now":{"move":"Row","button":"Done set"}}"#.utf8))
                == .now(move: "Row", detail: nil, button: "Done set", screen: nil))
    }

    @Test func theFinishSendsTheHeartRateSummary() throws {
        let body = Schemas.FinishIn(endedAt: t0, effortRpe: 7, energy: 4, sore: [],
                                    hr: .init(avgHr: 142, maxHr: 171, kcalActive: 310, zoneSeconds: [60, 300, 900, 600, 120]))
        let json = try #require(try JSONSerialization.jsonObject(with: JSONEncoder.api.encode(body)) as? [String: Any])
        let hr = try #require(json["hr"] as? [String: Any])
        #expect(hr["avg_hr"] as? Int == 142)
        #expect(hr["zone_seconds"] as? [Int] == [60, 300, 900, 600, 120])
    }
}

/// The button on the wrist: a tap gets to the phone, once, for what the Watch was showing.
@MainActor @Suite struct WristTaps {
    @Test func aTapWaitsForItsAnswer() {
        var out = TapOutbox()
        let (bench, rest) = (UUID(), UUID())
        let tap = out.tap(on: bench)
        #expect(out.waiting == tap && out.tap(on: bench) == tap)  // tapped again: still the same one
        out.answered(UUID())
        out.showing(bench)
        #expect(out.waiting == tap)
        out.answered(tap.id)
        #expect(out.waiting == nil)
        _ = out.tap(on: bench)
        out.showing(rest)  // the phone moved on
        #expect(out.waiting == nil)
    }

    @Test func aTapCountsOnceAndOnlyForItsScreen() {
        var inbox = TapInbox()
        let (bench, rest) = (UUID(), UUID())
        let tap = WristTap(screen: bench)
        #expect(inbox.take(tap, showing: bench) == .act)
        #expect(inbox.take(tap, showing: rest) == .again)
        #expect(inbox.take(WristTap(screen: bench), showing: rest) == .stale)
        #expect(inbox.take(WristTap(screen: nil), showing: rest) == .act)  // the Watch hasn't heard of a move yet
        #expect(inbox.take(nil, showing: rest) == .act)  // an older Watch app
    }

    private func link() -> WatchLink {
        let link = WatchLink()
        link.phoneRunning = { true }
        return link
    }
    private func card(_ name: String) -> Card {
        Card(part: 0, partKind: "strength", step: 0, round: 1, rounds: 1, setNo: 1, sets: 3, kind: .lift, name: name, repsLow: 8)
    }

    @Test func thePhoneFinishesTheSetOnceHoweverOftenTheTapComes() throws {
        let link = link()
        var done = 0
        link.onDoneSet = { done += 1; link.now(card("Row"), running: false, paused: false) }
        link.now(card("Bench"), running: false, paused: false)
        let bench = try #require(link.screen)
        let tap = WristTap(screen: bench)
        link.received(.doneSet(tap))
        #expect(done == 1 && link.screen != bench)
        link.received(.doneSet(tap))
        link.received(.doneSet(WristTap(screen: bench)))
        #expect(done == 1)
        link.received(.doneSet(WristTap(screen: link.screen)))
        #expect(done == 2)
        link.phoneRunning = { false }
        link.received(.doneSet(nil))
        #expect(done == 2)
    }

    @Test func theSameScreenKeepsItsName() {
        let link = link()
        link.now(card("Bench"), running: false, paused: false)
        let first = link.screen
        link.now(card("Bench"), running: false, paused: false)
        #expect(link.screen == first)
        link.now(card("Bench"), running: false, paused: true)
        #expect(link.screen != first)
    }

    @Test func whenPausedTheButtonResumesThenStartsThenFinishes() throws {
        let app = try TestPhone().launch()
        defer { WorkoutController.clearSaved(app.person) }
        let plan = PlanShape(focus: "upper", minutes: 10, parts: [.init(kind: "strength", minutes: 10, rounds: 1, steps: [
            .init(type: .hold, exerciseId: "plank", name: "Plank", seconds: 30),
            .init(type: .lift, exerciseId: "pushup", name: "Push-up", sets: 1, repsLow: 8, repsHigh: 10),
        ])])
        let c = WorkoutController(app: app, workout: Workout(sessionId: UUID(), planId: "p", plan: plan, startedAt: Date()))
        func button() -> String? { c.workout.current?.watchButton(running: c.workout.isRunning, paused: c.workout.isPaused) }
        c.pause()
        #expect(button() == "Resume")
        c.wristDone()
        #expect(!c.workout.isPaused && !c.workout.isRunning && button() == "Start")
        c.wristDone()
        #expect(c.workout.isRunning && button() == "Done")
        c.wristDone()
        #expect(c.workout.current?.name == "Push-up" && button() == "Done set")
        c.pause()
        c.wristDone()
        #expect(c.workout.sets.isEmpty && c.workout.current?.name == "Push-up")
    }

    @Test func aLateGoodbyeFromTheOldSessionLeavesTheNewOne() throws {
        let store = HKHealthStore()
        let old = try HKWorkoutSession(healthStore: store, configuration: WatchLink.configuration)
        let new = try HKWorkoutSession(healthStore: store, configuration: WatchLink.configuration)
        let link = link()
        link.attach(old)
        link.attach(new)
        link.disconnected(ObjectIdentifier(old))
        link.ended(ObjectIdentifier(old))
        #expect(link.session === new && link.problem == nil)
        link.disconnected(ObjectIdentifier(new))
        #expect(!link.connected && link.problem != nil)
    }
}

/// End, or End and Discard, on the phone also ends the Watch's workout, whatever the link is doing.
@MainActor @Suite(.serialized) struct EndingOnTheWatch {
    @Test func theOtherWayThereCarriesTheEndBesideTheAccount() {
        let account = WatchAccount(token: "t", userId: 2, name: "Bo")
        let over = WorkoutOver(finishedAt: at(600), dropped: true)
        let context = WorkoutOver.add(over, to: WatchAccount.context(account))
        #expect(WatchAccount.read(context) == .signedIn(account) && WorkoutOver.read(context) == over)
        #expect(PropertyListSerialization.propertyList(context, isValidFor: .binary))
        #expect(WorkoutOver.read(WorkoutOver.add(nil, to: context)) == nil)

        let link = WatchAccountLink()
        link.send(token: nil, me: nil)
        link.send(over: over)
        link.send(token: nil, me: nil)  // the account again: the end isn't lost
        #expect(link.latest.flatMap(WorkoutOver.read) == over)
    }

    @Test func onlyTheWorkoutThatEndedIsEnded() {
        let over = WorkoutOver(finishedAt: at(600), dropped: false)
        #expect(over.ends(startedAt: at(0), fromPhone: true))
        #expect(!over.ends(startedAt: at(601), fromPhone: true))  // the next one
        #expect(!over.ends(startedAt: at(0), fromPhone: false))  // started on the wrist
    }

    @Test func thePhoneKeepsAtItUntilTheWatchHasEnded() async throws {
        var running = true
        var told: [WorkoutOver?] = []
        let link = WatchLink()
        link.phoneRunning = { running }
        link.onOver = { told.append($0) }
        let session = try HKWorkoutSession(healthStore: HKHealthStore(), configuration: WatchLink.configuration)
        link.attach(session)
        let end = Date()
        running = false
        _ = link.finish(start: end.addingTimeInterval(-120), end: end)
        #expect(link.isStopping && told.last == WorkoutOver(finishedAt: end, dropped: false))

        link.discard()
        while told.count < 2 { try await Task.sleep(for: .milliseconds(5)) }
        #expect(link.isStopping && told.last == WorkoutOver(finishedAt: end, dropped: true))

        link.ended(ObjectIdentifier(session))
        while link.isStopping { try await Task.sleep(for: .milliseconds(50)) }

        // It comes back, still going.
        let again = try HKWorkoutSession(healthStore: HKHealthStore(), configuration: WatchLink.configuration)
        running = true
        link.attach(again)
        running = false
        #expect(!link.isStopping)
        link.received(.pulse(bpm: 90, kcal: 1, at: Date()))
        while !link.isStopping { try await Task.sleep(for: .milliseconds(5)) }
        link.ended(ObjectIdentifier(again))
    }
}

@Suite struct Switches {
    @Test func aSwitchIsOnUnlessSetOffEvenFromALaunchArgument() throws {
        let d = try #require(UserDefaults(suiteName: "SwitchTests"))
        d.removePersistentDomain(forName: "SwitchTests")
        #expect(d.flag("watchEnabled"))
        d.set("NO", forKey: "watchEnabled")  // how "-watchEnabled NO" arrives
        #expect(!d.flag("watchEnabled"))
        d.set(true, forKey: "watchEnabled")
        #expect(d.flag("watchEnabled"))
    }
}
