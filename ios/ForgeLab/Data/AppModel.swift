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
    /// The profile the plan above was built for ("home" or a travel profile's id).
    var planProfile = ProfilePick.home
    /// Home first, then travel profiles, from GET /profiles.
    var profiles: [Schemas.ProfileOut] = []
    /// Sessions done on a travel profile: session id to the profile's name. GET /history doesn't say,
    /// so the phone remembers the ones it started.
    var travelSessions: [String: String] = [:]
    var coachStatus: Schemas.CoachStatus?
    var reviews: [Schemas.ReviewOut]?
    var workout: WorkoutController?
    /// The Lock Screen and Dynamic Island while a workout runs.
    let liveActivity = LiveActivityController()
    /// Listening and speaking during a workout.
    let voice = VoiceCoach()
    /// The Watch workout: heart rate, calories, the wrist tap before rest ends, the save to Health.
    let watch = WatchLink()
    /// The TV: a Chromecast through Google Cast, or an Apple TV through AirPlay screen mirroring.
    let cast = CastLink()
    var airPlayConnected = false
    /// Live heart rate in beats a minute, from the Watch; nil without one.
    var heartRate: Double? { watch.log.current }
    /// Pace zones, max heart rate, equipment: GET /settings, kept for when Prometheus can't be reached.
    var settings: Schemas.SettingsOut?
    /// The Workout screen is up. Hiding it leaves the workout running; only finishing it ends it.
    var showWorkout = false
    /// The Workout screen really is on the phone's screen.
    var workoutOnScreen = false
    var tab = Tab.today
    /// Build's picker, which Today's Start fills in.
    var request = Schemas.PlanRequest(focus: .upper, minutes: ._30, profile: ProfilePick.home, run: true, runDistanceMi: 0.5,
                                      intensity: .standard, skip: [])

    enum Tab: Hashable { case today, build, coach, history }

    init(context: ModelContext) {
        defer {
            cast.setUp()
            TVSceneDelegate.app = self
        }
        self.context = context
        token = Keychain.token
        recommendation = load("recommendation")
        history = load("history")
        plan = load("plan")
        planProfile = load("planProfile") ?? ProfilePick.home
        profiles = load("profiles") ?? []
        travelSessions = load("travelSessions") ?? [:]
        reviews = load("reviews")
        settings = load("settings")
        request.profile = ProfilePick.resolve(.load(), available: profiles.map(\.id), now: Date())
        queue = SyncQueue(context: context) { [weak self] in
            guard let self, let client = self.client else { return nil }
            return APIUploader(client: client)
        }
        watch.listen()
        watch.phoneRunning = { [weak self] in self?.workout.map { !$0.workout.isFinished } ?? false }
        watch.onPulse = { [weak self] in self?.workout?.pulse() }
        watch.onDoneSet = { [weak self] in self?.workout?.wristDone() }
        if let saved = WorkoutController.restore(app: self) {
            (workout, showWorkout) = (saved, true)
            if !saved.workout.isFinished {
                saved.attach()
                startVoice()
            }
        }
    }

    var client: Client? { token == nil ? nil : Server.client(token: token) }

    /// For calls that wait on the coach: day shaping, gym descriptions, reviews.
    func coachClient() throws -> Client {
        _ = try authed()
        guard let client = Server.client(token: token, timeout: 45) else { throw APIError.noServer }
        return client
    }

    /// The profile Build has picked, if GET /profiles has been loaded.
    var profile: Schemas.ProfileOut? { profiles.first { $0.id == (request.profile ?? ProfilePick.home) } }

    /// The travel profile's name for a plan built on `id`; nil at home.
    func travelName(_ id: String) -> String? {
        guard id != ProfilePick.home else { return nil }
        return profiles.first { $0.id == id }?.name ?? id
    }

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
        request.profile = request.profile ?? ProfilePick.home
        // Distance per round is a treadmill thing; bike and bodyweight intervals are timed.
        if request.run == false || (profile.map { $0.cardio != .treadmill } ?? false) { request.runDistanceMi = nil }
        switch try await authed().createPlanPlansPost(body: .json(request)) {
        case .created(let created): setPlan(try created.body.json, profile: request.profile!)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    private func setPlan(_ new: Schemas.PlanOut, profile: String) {
        plan = new
        planProfile = profile
        save("plan", plan)
        save("planProfile", planProfile)
        ProfilePick(id: profile, lastUsed: Date()).save()
    }

    // MARK: Profiles

    func loadProfiles() async throws {
        switch try await authed().listProfilesProfilesGet() {
        case .ok(let ok):
            profiles = try ok.body.json
            save("profiles", profiles)
            if profile == nil { request.profile = ProfilePick.home }
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// A draft checklist from a sentence about the gym. Nothing is saved.
    func describeGym(_ text: String, name: String?) async throws -> Schemas.DescribeOut {
        switch try await coachClient().describeGymProfilesDescribePost(body: .json(.init(text: text, name: name))) {
        case .ok(let ok): return try ok.body.json
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    @discardableResult
    func saveProfile(id: String, name: String, items: Schemas.ProfileItems) async throws -> Schemas.ProfileOut {
        switch try await authed().putProfileProfilesProfileIdPut(path: .init(profileId: id), body: .json(.init(name: name, items: items))) {
        case .ok(let ok):
            let saved = try ok.body.json
            try? await loadProfiles()
            return saved
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func deleteProfile(_ id: String) async throws {
        switch try await authed().deleteProfileProfilesProfileIdDelete(path: .init(profileId: id)) {
        case .noContent:
            profiles.removeAll { $0.id == id }
            save("profiles", profiles)
            if request.profile == id { request.profile = ProfilePick.home }
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    // MARK: Coach

    func loadCoachStatus() async throws {
        switch try await authed().statusCoachStatusGet() {
        case .ok(let ok): coachStatus = try ok.body.json
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// "Shape my day": the coach picks, the rules check and build. The plan lands in Build's preview.
    func shapeDay(_ day: Schemas.DayRequest) async throws {
        var day = day
        day.date = Date().day
        day.profile = day.profile ?? request.profile ?? ProfilePick.home
        switch try await coachClient().coachDayCoachDayPost(body: .json(day)) {
        case .created(let created):
            let new = try created.body.json
            setPlan(new, profile: day.profile!)
            request.profile = day.profile
            request.focus = new.plan.focus
            request.minutes = .init(rawValue: day.minutes.rawValue) ?? request.minutes
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// The coach's review of a finished session (written when it was saved; this fetches it, or has
    /// it written now). Its headline is the two-line recap on the summary.
    func recap(session id: String) async throws -> Schemas.ReviewOut {
        switch try await coachClient().recapSessionsSessionIdRecapPost(path: .init(sessionId: id)) {
        case .ok(let ok):
            let review = try ok.body.json
            replace(review)
            return review
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// Waits for the review the server writes when a session is saved. Asking for it straight away would
    /// have it written twice, and the second copy refused; so look for it first, and only ask if it doesn't come.
    func waitForReview(session id: String) async -> Schemas.ReviewOut? {
        await Self.firstReview(every: .seconds(4), looks: 15,
                               look: { try? await self.loadReviews(); return self.reviews?.first { $0.sessionId == id } },
                               ask: { try? await self.recap(session: id) })
    }

    static func firstReview<R>(every gap: Duration, looks: Int, look: () async -> R?, ask: () async -> R?) async -> R? {
        for _ in 0..<looks {
            if let found = await look() { return found }
            try? await Task.sleep(for: gap)
            if Task.isCancelled { return nil }
        }
        if let asked = await ask() { return asked }
        return await look()  // written meanwhile
    }

    /// Every session and class as the workout log's CSV, saved to a file to share.
    func exportCSV() async throws -> URL {
        switch try await authed().exportCsvExportWorkoutsCsvGet(query: .init(days: 3650)) {
        case .ok(let ok):
            let data = try await Data(collecting: ok.body.csv, upTo: 20 * 1024 * 1024)
            let url = FileManager.default.temporaryDirectory.appendingPathComponent("Forge Lab workouts \(Date().day).csv")
            try data.write(to: url, options: .atomic)
            return url
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func loadReviews() async throws {
        switch try await authed().reviewsCoachReviewsGet(query: .init(limit: 20)) {
        case .ok(let ok):
            reviews = try ok.body.json
            save("reviews", reviews)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func writeWeeklyReview() async throws {
        switch try await coachClient().weeklyCoachReviewsWeeklyPost() {
        case .created(let created): replace(try created.body.json)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// Accept or dismiss a suggestion. Accepting is checked by the rules again; a 409 says why not.
    func answer(_ review: Schemas.ReviewOut, suggestion index: Int, accept: Bool) async throws {
        let output: Schemas.ReviewOut
        if accept {
            switch try await authed().acceptCoachReviewsReviewIdSuggestionsIndexAcceptPost(path: .init(reviewId: review.id, index: index)) {
            case .ok(let ok): output = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        } else {
            switch try await authed().dismissCoachReviewsReviewIdSuggestionsIndexDismissPost(path: .init(reviewId: review.id, index: index)) {
            case .ok(let ok): output = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        }
        replace(output)
    }

    private func replace(_ review: Schemas.ReviewOut) {
        var list = reviews ?? []
        list.removeAll { $0.id == review.id }
        list.insert(review, at: 0)
        reviews = list.sorted { ($0.periodEnd, $0.id) > ($1.periodEnd, $1.id) }
        save("reviews", reviews)
    }

    func loadSettings() async throws {
        switch try await authed().getSettingsSettingsGet() {
        case .ok(let ok):
            settings = try ok.body.json
            save("settings", settings)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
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
        let travel = travelName(planProfile)
        queue.start(.init(planId: plan.id, id: id.uuidString.lowercased(), startedAt: now))
        if let travel {
            travelSessions[id.uuidString.lowercased()] = travel
            save("travelSessions", travelSessions)
        }
        workout = WorkoutController(app: self, workout: Workout(sessionId: id, planId: plan.id, plan: plan.plan.shape, startedAt: now,
                                                                travel: travel))
        workout?.save()
        workout?.attach()
        showWorkout = true
        // One question at a time: the Health sheet first, then the microphone, then the Watch.
        // Both at once on the first workout could leave the microphone question unanswered.
        // The Watch is skipped with `-watchEnabled NO`, for the tap-through UI test.
        Task {
            let watchOn = UserDefaults.standard.flag("watchEnabled")
            if watchOn { await watch.authorize() }
            startVoice()
            if watchOn {
                try? await loadSettings()
                await watch.start(maxHR: settings?.maxHr.map(Double.init))
            }
        }
        Task { await queue.flush() }
    }

    /// Brings the running workout (or its unsaved summary) back on screen, from anywhere.
    func openWorkout() {
        guard workout != nil else { return }
        guard showWorkout else { showWorkout = true; return }
        // Already meant to be up. If a sheet kept it from showing, ask again.
        guard !workoutOnScreen else { return }
        showWorkout = false
        Task { showWorkout = workout != nil }
    }

    /// Voice comes on with the workout unless you turned it off last time.
    func startVoice() {
        guard VoiceCoach.enabledByDefault, let workout else { return }
        Task { await voice.start(workout) }
    }

    func closeWorkout() {
        WorkoutController.clearSaved()
        liveActivity.end(nil)
        Task { await voice.stop() }
        showWorkout = false
        workout?.detach()
        workout = nil
        plan = nil
        save("plan", Optional<Schemas.PlanOut>.none)
        Task { try? await loadHistory(); try? await loadRecommendation(); try? await loadReviews() }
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
                    swapOptions: (step.swapOptions ?? []).map { SwapChoice(exerciseId: $0.exerciseId, name: $0.name) },
                    mode: step.mode?.rawValue)
            })
        })
    }
}

extension WorkoutEvent {
    /// The server's form of the event, with a new client id. Queued once, so a retry sends the same id.
    var payload: Schemas.EventsIn.EventsPayloadPayload {
        let id = UUID().uuidString.lowercased()
        switch self {
        case let .set(exercise, setNo, reps, weight, rir, at):
            return .set(.init(clientId: id, at: at, _type: .set, exerciseId: exercise, setNo: setNo, reps: reps, weightLb: weight, rir: rir))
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
