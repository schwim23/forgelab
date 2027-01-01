import Foundation
import Testing
@testable import ForgeLab

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)
private func at(_ seconds: Double) -> Date { t0.addingTimeInterval(seconds) }
private let day: TimeInterval = 24 * 3600

/// A plan as POST /plans sends it for a profile without a treadmill: runs carry a mode, a zone and
/// seconds, and no speed or distance (docs/api.md, "Profiles").
private func travelPlan(mode: String) throws -> Schemas.Plan {
    let json = """
    {"focus": "upper", "minutes": 20, "parts": [
      {"kind": "circuit", "minutes": 12, "rounds": 2, "steps": [
        {"type": "lift", "exercise_id": "push_up", "name": "Push-up", "sets": 2, "reps_low": 10, "reps_high": 15, "swap_options": []},
        {"type": "run", "name": "Bike, steady", "zone": "moderate", "seconds": 240, "mode": "\(mode)", "swap_options": []},
        {"type": "rest", "name": "Rest", "seconds": 60, "swap_options": []}
      ]}
    ]}
    """
    return try JSONDecoder().decode(Schemas.Plan.self, from: Data(json.utf8))
}

@Suite struct Intervals {
    @Test func aBikeIntervalIsATimerAndAnEffortNotASpeed() throws {
        let cards = Card.cards(from: try travelPlan(mode: "bike").shape)
        let bike = try #require(cards.first { $0.kind == .run })
        #expect(bike.mode == "bike")
        #expect(!bike.onTreadmill)
        #expect(bike.isTimed)
        #expect(bike.plannedSeconds == 240)
        #expect(bike.effort == "Bike, moderate effort")
        #expect(cards.filter { $0.kind == .run }.count == 2)  // one per round
    }

    @Test func aBodyweightIntervalSaysOnlyTheEffort() throws {
        let card = try #require(Card.cards(from: try travelPlan(mode: "bodyweight").shape).first { $0.kind == .run })
        #expect(card.effort == "Moderate effort")
    }

    @Test func aTreadmillRunHasNoEffortLine() {
        let card = Card(part: 0, partKind: "circuit", step: 0, round: 1, rounds: 1, setNo: 1, sets: 1, kind: .run,
                        name: "Run", distanceMi: 0.5, zone: "easy", targetMph: 6)
        #expect(card.onTreadmill)
        #expect(card.effort == nil)
    }

    @Test func anIntervalLogsARunWithNoDistanceOrSpeed() throws {
        var w = Workout(sessionId: UUID(), planId: "p", plan: try travelPlan(mode: "bike").shape, startedAt: t0, travel: "Marriott")
        _ = w.done(reps: 12, weight: nil, at: at(30))
        #expect(w.current?.kind == .run)
        #expect(w.remaining(at: at(31)) == nil)  // waits for Start
        w.startClock(at: at(40))
        w.setSpeed(8, at: at(50))  // no speed on a bike: ignored
        #expect(w.mph == nil)
        #expect(w.remaining(at: at(100)) == 180)
        let events = w.tick(at: at(280))
        guard case let .run(zone, distance, target, actual, seconds, _) = try #require(events.first) else {
            Issue.record("expected a run event"); return
        }
        #expect(zone == "moderate")
        #expect(distance == 0)
        #expect(target == nil && actual == nil)
        #expect(seconds == 240)
        #expect(w.runMiles == 0)
        #expect(w.intervalSeconds == 240)
        #expect(w.current?.kind == .rest)
    }

    @Test func anIntervalEndedEarlyLogsTheTimeDone() throws {
        var w = Workout(sessionId: UUID(), planId: "p", plan: try travelPlan(mode: "bodyweight").shape, startedAt: t0)
        _ = w.done(reps: 12, weight: nil, at: at(30))
        w.startClock(at: at(30))
        let events = w.next(at: at(130))
        guard case let .run(_, distance, _, _, seconds, _) = try #require(events.first) else { Issue.record("no run"); return }
        #expect(distance == 0)
        #expect(seconds == 100)
        #expect(w.intervalSeconds == 100)
        // As the server takes it: distance 0, no speeds.
        guard case let .run(body) = events[0].payload else { Issue.record("not a run payload"); return }
        #expect(body.distanceMi == 0 && body.targetMph == nil && body.actualMph == nil)
    }

    @Test func aWorkoutSavedBeforeTravelModeStillOpens() throws {
        let w = Workout(sessionId: UUID(), planId: "p", plan: try travelPlan(mode: "bike").shape, startedAt: t0)
        var object = try #require(try JSONSerialization.jsonObject(with: JSONEncoder.api.encode(w)) as? [String: Any])
        object["travel"] = nil
        object["intervalSeconds"] = nil
        var cards = try #require(object["cards"] as? [[String: Any]])
        for i in cards.indices { cards[i]["mode"] = nil }
        object["cards"] = cards
        let old = try JSONDecoder.api.decode(Workout.self, from: JSONSerialization.data(withJSONObject: object))
        #expect(old.travel == nil)
        #expect(old.intervalSeconds == nil)
        #expect(old.cards.allSatisfy { $0.mode == nil })
    }

    @Test func theTravelNameIsKeptWithTheWorkout() throws {
        let w = Workout(sessionId: UUID(), planId: "p", plan: try travelPlan(mode: "bike").shape, startedAt: t0, travel: "Marriott")
        let again = try JSONDecoder.api.decode(Workout.self, from: JSONEncoder.api.encode(w))
        #expect(again.travel == "Marriott")
    }
}

@Suite struct Profiles {
    @Test func theLastPickStaysForAFewDaysThenItsHomeAgain() {
        let pick = ProfilePick(id: "marriott", lastUsed: t0)
        #expect(ProfilePick.resolve(pick, available: ["home", "marriott"], now: t0.addingTimeInterval(2 * day)) == "marriott")
        #expect(ProfilePick.resolve(pick, available: ["home", "marriott"], now: t0.addingTimeInterval(4 * day)) == "home")
    }

    @Test func aDeletedProfileFallsBackToHome() {
        let pick = ProfilePick(id: "marriott", lastUsed: t0)
        #expect(ProfilePick.resolve(pick, available: ["home"], now: t0) == "home")
        #expect(ProfilePick.resolve(pick, available: [], now: t0) == "marriott")  // not loaded yet: trust it
        #expect(ProfilePick.resolve(nil, available: [], now: t0) == "home")
    }

    @Test func thePickIsRemembered() throws {
        let defaults = try #require(UserDefaults(suiteName: "TravelCoachTests"))
        defaults.removePersistentDomain(forName: "TravelCoachTests")
        ProfilePick(id: "hotel", lastUsed: t0).save(defaults)
        #expect(ProfilePick.load(defaults) == ProfilePick(id: "hotel", lastUsed: t0))
    }

    @Test func slugsFollowTheServersRule() {
        #expect(ProfileSlug.make("Marriott Gym, Austin") == "marriott-gym-austin")
        #expect(ProfileSlug.make("  Café Résidence  ") == "cafe-residence")
        #expect(ProfileSlug.make("!!!") == "gym")
        #expect(ProfileSlug.make("Home") == "home-away")
        #expect(ProfileSlug.make("Hilton", taken: ["hilton", "hilton-2"]) == "hilton-3")
        let long = ProfileSlug.make(String(repeating: "Hotel ", count: 20), taken: [])
        #expect(long.count <= 40 && !long.hasSuffix("-"))
        for name in ["Marriott Gym, Austin", "!!!", "Home", String(repeating: "x", count: 80), "Hilton"] {
            #expect(ProfileSlug.isValid(ProfileSlug.make(name, taken: ["hilton"])))
        }
        #expect(!ProfileSlug.isValid("home"))
        #expect(!ProfileSlug.isValid("-hotel"))
        #expect(!ProfileSlug.isValid("Hotel"))
    }

    @Test func gapsAreTheSlotsWithNoMoves() {
        let coverage = ["horizontal_push": 3, "vertical_pull": 0, "squat": 4, "carry": 0, "mystery_slot": 0, "core": 6]
        #expect(Slot.gaps(coverage) == ["Pull-downs", "Carries", "Mystery Slot"])
        #expect(Slot.gaps(["row": 2]).isEmpty)
    }

    @Test func aProfileSaysWhatReplacesRuns() throws {
        let json = """
        [{"id": "home", "name": "Home", "kind": "home", "items": null, "cardio": "treadmill", "coverage": {"row": 3}},
         {"id": "room", "name": "Room", "kind": "travel", "cardio": "bodyweight", "coverage": {"row": 0, "core": 5},
          "items": {"gear": [], "dumbbells": null, "cable": false, "smith": false, "treadmill": false, "bike": false, "bench": "none", "bands": false, "trx": false}}]
        """
        let profiles = try JSONDecoder().decode([Schemas.ProfileOut].self, from: Data(json.utf8))
        #expect(!profiles[0].isTravel && profiles[0].cardioName == "Treadmill runs")
        #expect(profiles[1].isTravel && profiles[1].cardioName == "Bodyweight intervals")
        #expect(profiles[1].gaps == ["Rows"])
        #expect(profiles[1].items == .empty)
    }

    @Test func theDumbbellRangeIsCheckedLikeTheServerDoes() {
        var items = Schemas.ProfileItems.empty
        #expect(items.dumbbellProblem == nil)
        items.dumbbells = .init(minLb: 5, maxLb: 50, stepLb: 5)
        #expect(items.dumbbellProblem == nil)
        items.dumbbells = .init(minLb: 40, maxLb: 30, stepLb: 5)
        #expect(items.dumbbellProblem != nil)
        items.dumbbells = .init(minLb: 5, maxLb: 200, stepLb: 5)
        #expect(items.dumbbellProblem != nil)
        items.dumbbells = .init(minLb: 0, maxLb: 50, stepLb: 5)
        #expect(items.dumbbellProblem != nil)
        items.dumbbells = .init(minLb: 5, maxLb: 50, stepLb: 3)
        #expect(items.dumbbellProblem != nil)
    }

    @Test func theChecklistGoesOutAsTheServerReadsIt() throws {
        let items = Schemas.ProfileItems(dumbbells: .init(minLb: 5, maxLb: 50, stepLb: 2.5), cable: true, smith: false,
                                         treadmill: false, bike: true, bench: .adjustable, bands: false, trx: true)
        let body = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(Schemas.ProfileIn(name: "Hilton", items: items))) as? [String: Any])
        let sent = try #require(body["items"] as? [String: Any])
        #expect(sent["bench"] as? String == "adjustable")
        #expect((sent["dumbbells"] as? [String: Any])?["step_lb"] as? Double == 2.5)
        #expect(sent["bike"] as? Bool == true)
        #expect(sent["trx"] as? Bool == true)
    }

    @Test func aPlanRequestCarriesTheProfileAndTwentyMinutes() throws {
        let request = Schemas.PlanRequest(focus: .lower, minutes: ._20, profile: "marriott", run: true, intensity: .standard, skip: [])
        let body = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any])
        #expect(body["profile"] as? String == "marriott")
        #expect(body["minutes"] as? Int == 20)
        #expect(Schemas.PlanRequest.MinutesPayload.allCases.map(\.rawValue) == [20, 30, 45, 60])
    }
}

@Suite struct Coach {
    @Test func theDayAnswersBecomeTheRequest() throws {
        var answers = DayAnswers()
        answers.minutes = ._45
        answers.energy = 2
        answers.sore = [.shoulders, .legs]
        answers.notes = "  slept badly  "
        let body = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(answers.request(profile: "home"))) as? [String: Any])
        #expect(body["minutes"] as? Int == 45)
        #expect(body["focus"] as? String == "any")
        #expect(body["energy"] as? Int == 2)
        #expect(body["soreness"] as? [String] == ["legs", "shoulders"])  // the server's order
        #expect(body["notes"] as? String == "slept badly")
        #expect(body["profile"] as? String == "home")
        #expect(body["run"] as? Bool == true)
    }

    @Test func aNamedFocusGoesOutAsItsName() throws {
        var answers = DayAnswers()
        answers.focus = .lower
        let body = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(answers.request(profile: "room"))) as? [String: Any])
        #expect(body["focus"] as? String == "lower")
        #expect(body["energy"] == nil)
    }

    @Test func aCoachShapedPlanSaysWhyAndWhatTheRulesDropped() throws {
        let json = """
        {"id": "p", "plan_date": "2026-12-16", "seed": 1, "created_at": "2026-12-16T10:00:00Z", "built_by": "ai",
         "coach": {"reason": "Legs are fresh; lower today.", "model": "m", "picks": ["smith_squat", "goblet_squat"],
                   "used": ["smith_squat"], "rule_notes": ["energy 2 or less: easier"],
                   "dropped": [{"exercise_id": "goblet_squat", "why": "used in the last 7 days"}]},
         "plan": {"focus": "lower", "minutes": 30, "parts": []}}
        """
        let plan = try JSONDecoder.api.decode(Schemas.PlanOut.self, from: Data(json.utf8))
        #expect(plan.builtBy == .ai)
        let note = try #require(plan.coachNote)
        #expect(note.reason == "Legs are fresh; lower today.")
        #expect(note.ruleNotes == ["energy 2 or less: easier"])
        #expect(note.dropped == ["goblet squat: used in the last 7 days"])
        #expect(note.fallback == nil)
    }

    @Test func aFallbackSaysWhyTheCoachWasntUsed() {
        let note = CoachNote(json: Data(#"{"reason": "", "fallback_reason": "coach is off"}"#.utf8))
        #expect(note == CoachNote(fallback: "coach is off"))
        #expect(CoachNote(json: Data("{}".utf8)) == nil)
        #expect(CoachNote(json: Data("[1]".utf8)) == nil)
    }

    @Test func suggestionsReadAsALine() throws {
        let json = """
        [{"kind": "add_weight", "exercise_id": "smith_squat", "status": "valid", "rule": "ok", "weight_lb": 95},
         {"kind": "swap_move", "exercise_id": "smith_row", "replacement_id": "cable_row", "status": "rejected", "rule": "not stalled"},
         {"kind": "easier_week", "status": "accepted", "rule": "ok"}]
        """
        let s = try JSONDecoder().decode([Schemas.SuggestionOut].self, from: Data(json.utf8))
        #expect(s.map(\.title) == ["Add weight: smith squat to 95 lb", "Swap smith row for cable row", "An easier week"])
    }

    @Test func theServersReasonIsShownWhenItSaysNo() {
        let detail = APIError.detail(Data(#"{"detail": "The rules said no: added weight within 7 days"}"#.utf8))
        #expect(detail == "The rules said no: added weight within 7 days")
        let error = APIError.refused(409, detail!)
        #expect(error.errorDescription == "The rules said no: added weight within 7 days")
        #expect(error.isPermanent)
        #expect(APIError.refused(401, "Not signed in").errorDescription == APIError.status(401).errorDescription)
        #expect(APIError.refused(401, "That code isn't right.").errorDescription == "That code isn't right.")
        #expect(APIError.detail(Data(#"{"detail": [{"loc": ["body"]}]}"#.utf8)) == nil)  // a 422's list: no one line
    }
}
