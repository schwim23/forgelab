import Foundation
import Observation
import SwiftData

/// A server answer kept for when Prometheus can't be reached: the recommendation, history, the last plan.
@Model
final class Cached {
    @Attribute(.unique) var key: String
    var data: Data
    var updated: Date

    init(key: String, data: Data) { (self.key, self.data, self.updated) = (key, data, Date()) }
}

/// The app's state: the connection, the caches, the queue and the workout in progress.
@MainActor @Observable
final class AppModel {
    let context: ModelContext
    private(set) var queue: SyncQueue!
    private(set) var token: String?
    var health: String?  // nil while fine; otherwise what's wrong, in plain words
    var recommendation: Schemas.RecommendationOut?
    var history: Schemas.HistoryOut?
    var plan: Schemas.PlanOut?
    var workout: WorkoutController?
    /// The Workout screen is up. Hiding it leaves the workout running; only finishing it ends it.
    var showWorkout = false
    var tab = Tab.today
    /// Build's picker, which Today's Start fills in.
    var request = Schemas.PlanRequest(focus: .upper, minutes: ._30, run: true, runDistanceMi: 0.5, intensity: .standard, skip: [])

    enum Tab: Hashable { case today, build, history }

    init(context: ModelContext) {
        self.context = context
        token = Keychain.token
        recommendation = load("recommendation")
        history = load("history")
        plan = load("plan")
        queue = SyncQueue(context: context) { [weak self] in
            guard let self, let client = self.client else { return nil }
            return APIUploader(client: client)
        }
        if let saved = WorkoutController.restore(app: self) { (workout, showWorkout) = (saved, true) }
    }

    var client: Client? { token == nil ? nil : Server.client(token: token) }

    func setToken(_ value: String) {
        let value = value.trimmingCharacters(in: .whitespacesAndNewlines)
        Keychain.save(value)
        token = value.isEmpty ? nil : value
    }

    func authed() throws -> Client {
        guard Server.url != nil else { throw APIError.noServer }
        guard let client else { throw APIError.noToken }
        return client
    }

    // MARK: Calls

    /// On launch: say plainly when Prometheus can't be reached. A downloaded session still runs.
    func checkHealth() async {
        guard let client = Server.client(token: nil) else { health = APIError.noServer.errorDescription; return }
        do {
            switch try await client.healthHealthGet() {
            case .ok(let ok):
                let body = try ok.body.json
                health = body.status == .ok ? nil : "Prometheus is up, but its database isn't answering."
            case .undocumented(let code, _): health = APIError.status(code).errorDescription
            }
        } catch {
            health = describe(error)
        }
        if health == nil && token == nil { health = APIError.noToken.errorDescription }
    }

    func loadRecommendation() async throws {
        switch try await authed().recommendationRecommendationGet() {
        case .ok(let ok):
            recommendation = try ok.body.json
            save("recommendation", recommendation)
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    func loadHistory() async throws {
        switch try await authed().historyHistoryGet(query: .init(days: 90)) {
        case .ok(let ok):
            history = try ok.body.json
            save("history", history)
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    func buildPlan() async throws {
        var request = request
        request.date = Date().day
        if request.run == false { request.runDistanceMi = nil }
        switch try await authed().createPlanPlansPost(body: .json(request)) {
        case .created(let created):
            plan = try created.body.json
            save("plan", plan)
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    func logOutside(_ kind: Schemas.OutsideKind, minutes: Int?) async throws {
        let body = Schemas.OutsideIn(date: Date().day, kind: kind, minutes: minutes)
        switch try await authed().logOutsideOutsidePost(body: .json(body)) {
        case .created: return
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    // MARK: Workout

    /// Starts the previewed plan on this phone. The server hears about it whenever it answers.
    func startWorkout() {
        guard let plan, workout == nil else { return }
        let id = UUID()
        let now = Date()
        queue.start(.init(planId: plan.id, id: id.uuidString.lowercased(), startedAt: now))
        workout = WorkoutController(app: self, workout: Workout(sessionId: id, planId: plan.id, plan: plan.plan.shape, startedAt: now))
        workout?.save()
        showWorkout = true
        Task { await queue.flush() }
    }

    func closeWorkout() {
        WorkoutController.clearSaved()
        showWorkout = false
        workout = nil
        plan = nil
        save("plan", Optional<Schemas.PlanOut>.none)
        Task { try? await loadHistory(); try? await loadRecommendation() }
    }

    // MARK: Cache

    func save<T: Encodable>(_ key: String, _ value: T?) {
        let existing = try? context.fetch(FetchDescriptor<Cached>(predicate: #Predicate { $0.key == key })).first
        guard let value, let data = try? JSONEncoder.api.encode(value) else {
            if let existing { context.delete(existing) }
            try? context.save()
            return
        }
        if let existing { (existing.data, existing.updated) = (data, Date()) } else { context.insert(Cached(key: key, data: data)) }
        try? context.save()
    }

    func load<T: Decodable>(_ key: String) -> T? {
        guard let item = try? context.fetch(FetchDescriptor<Cached>(predicate: #Predicate { $0.key == key })).first else { return nil }
        return try? JSONDecoder.api.decode(T.self, from: item.data)
    }
}

extension Schemas.Plan {
    /// The engine's view of the plan.
    var shape: PlanShape {
        PlanShape(focus: focus.rawValue, minutes: minutes, parts: parts.map { part in
            PlanShape.Part(kind: part.kind.rawValue, minutes: part.minutes, rounds: part.rounds ?? 1, steps: part.steps.map { step in
                PlanShape.Step(
                    type: Card.Kind(rawValue: step._type.rawValue) ?? .lift, exerciseId: step.exerciseId, name: step.name,
                    cue: step.cue, sets: step.sets, repsLow: step.repsLow, repsHigh: step.repsHigh, weight: step.weightLb,
                    seconds: step.seconds, distanceMi: step.distanceMi, zone: step.zone?.rawValue, targetMph: step.targetMph,
                    swapOptions: (step.swapOptions ?? []).map { SwapChoice(exerciseId: $0.exerciseId, name: $0.name) })
            })
        })
    }
}

extension WorkoutEvent {
    /// The server's form of the event, with a new client id. Queued once, so a retry sends the same id.
    var payload: Schemas.EventsIn.EventsPayloadPayload {
        let id = UUID().uuidString.lowercased()
        switch self {
        case let .set(exercise, setNo, reps, weight, at):
            return .set(.init(clientId: id, at: at, _type: .set, exerciseId: exercise, setNo: setNo, reps: reps, weightLb: weight))
        case let .run(zone, distance, target, actual, seconds, at):
            return .run(.init(clientId: id, at: at, _type: .run, zone: Schemas.Zone(rawValue: zone) ?? .easy,
                              distanceMi: distance, targetMph: target, actualMph: actual, seconds: seconds))
        case let .skip(item, exercise, at):
            return .skip(.init(clientId: id, at: at, _type: .skip, itemId: item, exerciseId: exercise))
        case let .swap(item, from, to, at):
            return .swap(.init(clientId: id, at: at, _type: .swap, itemId: item, fromExerciseId: from, toExerciseId: to))
        case let .note(text, at):
            return .note(.init(clientId: id, at: at, _type: .note, text: text))
        }
    }
}
