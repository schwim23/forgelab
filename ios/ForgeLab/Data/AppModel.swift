import Foundation
import Observation
import OpenAPIRuntime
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
    /// Apple Health, for readiness and the Health tab.
    private(set) var heart: HeartSync!
    /// The day low readiness was told not to count.
    var plannedAsNormal: String?
    private(set) var token: String?
    /// Who's signed in. Kept on the phone, so it's known with no connection. Nil with a token is an app
    /// updated from before sign-in that hasn't reached the server since: it's the owner's.
    private(set) var me: Schemas.MeOut?
    /// Whose data is on the phone's screens, for everything kept here: their user id, or 0 before that's known.
    var person: Int { me?.id ?? 0 }
    /// Goes up whenever someone signs in or out, so an answer to an older question can be dropped.
    private(set) var visit = 0
    /// Just signed in, and their settings are on the way.
    private(set) var settingUp = false
    /// Said once on the sign-in screen: why you're there, or what's still waiting to be sent.
    var signInNote: String?
    private let defaults: UserDefaults
    /// Tells the Watch who's signed in.
    let watchAccount = WatchAccountLink()
    /// For tests: answers in place of the server.
    private let transport: (any ClientTransport)?
    /// What the server runs, from the last time it answered.
    var serverVersion: AppVersion?
    var health: String?  // nil while fine; otherwise what's wrong, in plain words
    var recommendation: Schemas.RecommendationOut?
    var history: Schemas.HistoryOut?
    var plan: Schemas.PlanOut?
    /// The profile the plan above was built for ("home" or a travel profile's id).
    var planProfile = ProfilePick.home
    /// The last Quick 10 or Stretch 5 built, and where. Apart from `plan`, so a stretch before the workout
    /// doesn't lose the workout.
    private(set) var short: Schemas.PlanOut?
    private(set) var shortProfile = ProfilePick.home
    /// Workouts an AI app saved and not started yet, newest first.
    private(set) var saved: [Schemas.PlanOut] = []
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
    /// The two photos of each move, on the phone.
    let photos: ExercisePhotos
    var airPlayConnected = false
    /// Live heart rate in beats a minute, from the Watch; nil without one.
    var heartRate: Double? { watch.log.current }
    /// Pace zones, max heart rate, equipment: GET /settings, kept for when Prometheus can't be reached.
    var settings: Schemas.SettingsOut?
    /// The Workout screen is up. Hiding it leaves the workout running; only finishing it ends it.
    var showWorkout = false
    /// The Workout screen really is on the phone's screen.
    var workoutOnScreen = false
    private(set) var voiceWaits = false
    var tab = Tab.today
    /// Build's picker, which Today's Start fills in.
    var request = AppModel.newRequest
    static var newRequest: Schemas.PlanRequest {
        .init(focus: .upper, minutes: ._30, profile: ProfilePick.home, run: true, runDistanceMi: 0.5, intensity: .standard, skip: [])
    }

    enum Tab: Hashable { case today, build, coach, health, history }

    init(context: ModelContext, defaults: UserDefaults = .standard, transport: (any ClientTransport)? = nil,
         photos: ExercisePhotos = ExercisePhotos(), health: (any HeartSource)? = HeartSync.phoneSource) {
        defer {
            cast.setUp()
            TVSceneDelegate.app = self
        }
        (self.context, self.defaults, self.transport, self.photos) = (context, defaults, transport, photos)
        #if DEBUG
        if ProcessInfo.processInfo.environment["FORGE_FRESH"] != nil { Self.wipe(context, defaults); photos.clear() }  // a UI test's clean start
        #endif
        token = Keychain.token
        me = defaults.data(forKey: "me").flatMap { try? JSONDecoder.api.decode(Schemas.MeOut.self, from: $0) }
        queue = SyncQueue(context: context, person: person) { [weak self] in
            guard let self, let client = self.client else { return nil }
            return APIUploader(client: client)
        }
        heart = HeartSync(app: self, defaults: defaults, source: health)
        if token != nil || me != nil { readCache() }
        watchAccount.send(token: token, me: me)
        watch.listen()
        watch.phoneRunning = { [weak self] in self?.workout.map { !$0.workout.isFinished } ?? false }
        watch.onPulse = { [weak self] in self?.workout?.pulse() }
        watch.onDoneSet = { [weak self] in self?.workout?.wristDone() }
        watch.onOver = { [weak self] in self?.watchAccount.send(over: $0) }
        if token != nil || me != nil { restoreWorkout(launching: true) }
        if !watch.phoneRunning() { watchAccount.send(over: watch.over) }  // closed before the Watch was told
        getPhotos()
    }

    /// At launch the voice waits until the app is on screen: iOS also starts it in the background, for Apple Health.
    private func restoreWorkout(launching: Bool = false) {
        guard workout == nil, let saved = WorkoutController.restore(app: self) else { return }
        (workout, showWorkout) = (saved, true)
        if !saved.workout.isFinished {
            saved.attach()
            if launching { voiceWaits = true } else { startVoice() }
        }
    }

    /// The app is on screen: a workout it was closed in the middle of speaks again.
    func cameOnScreen() {
        guard voiceWaits else { return }
        voiceWaits = false
        if workout?.workout.isFinished == false { startVoice() }
    }

    var client: Client? { token == nil ? nil : client(token: token) }

    func client(token: String?, timeout: TimeInterval = 15, nulls: [Clearable] = []) -> Client? {
        Server.client(token: token, timeout: timeout, transport: transport, nulls: nulls) { [weak self] refused in await self?.refused(refused) }
    }

    /// For calls that wait on the coach: day shaping, gym descriptions, reviews.
    func coachClient() throws -> Client {
        _ = try authed()
        guard let client = client(token: token, timeout: 45) else { throw APIError.noServer }
        return client
    }

    /// The profile Build has picked, if GET /profiles has been loaded.
    var profile: Schemas.ProfileOut? { profiles.first { $0.id == (request.profile ?? ProfilePick.home) } }

    /// The travel profile's name for a plan built on `id`; nil at home.
    func travelName(_ id: String) -> String? {
        guard id != ProfilePick.home else { return nil }
        return profiles.first { $0.id == id }?.name ?? id
    }

    // MARK: Who's signed in

    /// Signed in, with the server's word for who it is. The same person again (signing back in
    /// after a 401) keeps what's on screen; anyone else starts from their own.
    func enter(token: String, me: Schemas.MeOut?) {
        visit += 1
        Keychain.save(token)
        self.token = token
        signInNote = nil
        become(me)
        settingUp = settings == nil
        Task {
            try? await loadSettings()  // the goals question comes before the first screen
            settingUp = false
            getPhotos()
            await queue.flush()
        }
    }

    private func become(_ new: Schemas.MeOut?) {
        let (old, id) = (person, new?.id ?? 0)
        let wasSignedOut = old == 0 && recommendation == nil && history == nil && workout == nil
        // What was kept before the app had users was the owner's.
        if let new, new.isOwner { adopt(new.id) }
        me = new
        defaults.set(new.flatMap { try? JSONEncoder.api.encode($0) }, forKey: "me")
        queue.switchTo(id)
        let updated = old == 0 && new?.isOwner == true && !wasSignedOut  // the same person, now with a name
        if old != 0 && old != id { forget(old) }
        if old != id && !updated || wasSignedOut {
            readCache()
            restoreWorkout()
        }
        watchAccount.send(token: token, me: me)
    }

    /// The same person, with something about them changed.
    func update(_ new: Schemas.MeOut) { if new.id == person { become(new) } }

    private func adopt(_ owner: Int) {
        queue.adopt(owner)
        WorkoutController.adopt(owner)
        ProfilePick.adopt(owner, defaults)
        for row in (try? context.fetch(FetchDescriptor<Cached>())) ?? [] where !row.key.contains("/") {
            let key = "\(owner)/\(row.key)"
            if (try? context.fetchCount(FetchDescriptor<Cached>(predicate: #Predicate { $0.key == key }))) ?? 0 > 0 {
                context.delete(row)
            } else {
                row.key = key
            }
        }
        try? context.save()
    }

    /// Asks the server who this is. No connection changes nothing; a 401 signs out (`refused`).
    func loadMe() async throws {
        let visit = visit
        switch try await authed().meMeGet() {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            if new != me { become(new) }
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// The server no longer takes this token: revoked, run out, or removed from the household. What isn't
    /// sent yet stays, for when they're back. A running workout carries on; signing in waits for its end.
    func refused(_ refused: String) {
        guard token == refused else { return }  // an answer to an earlier sign-in
        visit += 1
        Keychain.save("")
        token = nil
        signInNote = "You've been signed out. Sign in again to carry on."
        photos.clear()
        watchAccount.send(token: nil, me: nil)
    }

    /// Sends what's waiting, then signs out here and on the server. Not during a workout.
    func signOut() async {
        guard workout == nil, let client else { return }
        let start = visit
        await queue.flush()
        guard start == visit else { return }  // a 401 got there first
        guard workout == nil else { return }
        let (left, name) = (queue.waiting, me?.name)
        // Leave first: whatever the server answers, this phone is signed out.
        leave()
        if left > 0 {
            signInNote = "\(left) update\(left == 1 ? " hasn't" : "s haven't") reached Prometheus. They'll be sent when \(name ?? "the same person") signs in here again."
        }
        _ = try? await client.signOutAuthSignOutPost()
    }

    private func leave() {
        visit += 1
        let id = person
        Keychain.save("")
        photos.clear()
        forget(id)
        (token, me) = (nil, nil)
        defaults.removeObject(forKey: "me")
        queue.switchTo(0)
        readCache()
        watchAccount.send(token: nil, me: nil)
    }

    /// Deletes the kept copies of someone's data. Which sessions were on a travel profile stays, as only
    /// the phone knows; so does what's unsent. Both are tagged, and only ever shown to or sent as them.
    private func forget(_ person: Int) {
        for row in (try? context.fetch(FetchDescriptor<Cached>())) ?? []
        where Self.owner(row.key) == person && !row.key.hasSuffix("travelSessions") { context.delete(row) }
        try? context.save()
        ProfilePick.clear(defaults, person: person)
    }

    /// "2/history" is user 2's; "history" is from before the app had users.
    private static func owner(_ key: String) -> Int { key.split(separator: "/").count == 2 ? Int(key.prefix { $0 != "/" }) ?? 0 : 0 }

    /// Fills the screens with what's kept for this person, and nothing of anyone else's.
    private func readCache() {
        let signedIn = token != nil || me != nil
        recommendation = signedIn ? load("recommendation") : nil
        history = signedIn ? load("history") : nil
        plan = signedIn ? load("plan") : nil
        short = nil
        saved = (signedIn ? load("saved") : nil) ?? []
        planProfile = (signedIn ? load("planProfile") : nil) ?? ProfilePick.home
        profiles = (signedIn ? load("profiles") : nil) ?? []
        travelSessions = (signedIn ? load("travelSessions") : nil) ?? [:]
        reviews = signedIn ? load("reviews") : nil
        settings = signedIn ? load("settings") : nil
        coachStatus = nil
        plannedAsNormal = nil
        tab = .today
        request = Self.newRequest
        request.profile = startProfile
    }

    private var startProfile: String {
        Self.startProfile(settings, .load(defaults, person: person), available: profiles.map(\.id))
    }

    /// Throws if someone signed in or out since `visit`: the answer belongs to whoever asked.
    func still(_ visit: Int) throws {
        if visit != self.visit { throw CancellationError() }
    }

    #if DEBUG
    private static func wipe(_ context: ModelContext, _ defaults: UserDefaults) {
        Keychain.save("")
        defaults.removeObject(forKey: "me")
        HeartSync.wipe(defaults)
        try? context.delete(model: Cached.self)
        try? context.delete(model: Outbox.self)
        try? context.save()
        for id in 0..<50 {
            WorkoutController.clearSaved(id)
            ProfilePick.clear(defaults, person: id)
        }
    }
    #endif

    func authed() throws -> Client {
        guard Server.url != nil else { throw APIError.noServer }
        guard let client else { throw APIError.noToken }
        return client
    }

    // MARK: Calls

    /// On launch: say plainly when Prometheus can't be reached. A downloaded session still runs.
    func checkHealth() async {
        guard let client = client(token: nil) else { health = APIError.noServer.errorDescription; return }
        do {
            switch try await client.healthHealthGet() {
            case .ok(let ok):
                let body = try ok.body.json
                // Older servers put the commit, if they had one, in the version: "0.1.0+abc1234".
                serverVersion = AppVersion(version: String(body.version.prefix { $0 != "+" }), build: body.build, commit: body.commit)
                health = body.status == .ok ? nil : "Prometheus is up, but its database isn't answering."
            case .undocumented(let code, _): health = APIError.status(code).errorDescription
            }
        } catch {
            health = describe(error)
        }
    }

    func loadRecommendation() async throws {
        let visit = visit
        switch try await authed().recommendationRecommendationGet() {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            recommendation = new
            save("recommendation", recommendation)
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    func loadHistory() async throws {
        let visit = visit
        switch try await authed().historyHistoryGet(query: .init(days: 90)) {
        case .ok(let ok):
            var new = try ok.body.json
            try still(visit)
            let deleting = queue.deleting
            new.sessions.removeAll { deleting.contains($0.id) }
            history = new
            save("history", history)
        case .undocumented(let code, _): throw APIError.status(code)
        }
    }

    /// The workouts an AI app saved, with what they need to run with no connection.
    func loadSaved() async throws {
        let visit = visit
        switch try await authed().listSavedPlansPlansSavedGet() {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            keepSaved(new)
            getPhotos()
            let known = Set(profiles.map(\.id))
            if new.contains(where: { !known.contains($0.profile ?? ProfilePick.home) }) { try? await loadProfiles() }
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// Without the ones started here that the server hasn't heard about yet.
    private func keepSaved(_ plans: [Schemas.PlanOut]) {
        let started = queue.starting.union([workout?.workout.planId].compactMap { $0 })
        saved = plans.filter { !started.contains($0.id) }
        save("saved", saved)
    }

    /// Deletes a workout for good, here now and on the server when it answers.
    func deleteSession(_ id: String) async {
        queue.delete(session: id)
        history?.sessions.removeAll { $0.id == id }
        save("history", history)
        reviews?.removeAll { $0.sessionId == id }
        save("reviews", reviews)
        travelSessions[id] = nil
        save("travelSessions", travelSessions)
        await queue.flush()
        await reload()
    }

    /// Everything that counts workouts, again.
    private func reload() async {
        try? await loadHistory()
        try? await loadRecommendation()
        try? await loadReviews()
        try? await loadSaved()
    }

    func buildPlan() async throws {
        var request = request
        request.date = Date().day
        request.profile = request.profile ?? ProfilePick.home
        request.useReadiness = useReadiness
        // Distance per round is a treadmill thing; bike and bodyweight intervals are timed.
        if request.run == false || (profile.map { $0.cardio != .treadmill } ?? false) { request.runDistanceMi = nil }
        let visit = visit
        switch try await authed().createPlanPlansPost(body: .json(request)) {
        case .created(let created):
            let new = try created.body.json
            try still(visit)
            setPlan(new, profile: request.profile!)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// Ten minutes or a stretch, on the equipment Build has picked. No style: the one for your goals, or for the moment.
    func buildShort(_ kind: Schemas.ShortPlanRequest.KindPayload, style: Schemas.ShortStyle? = nil,
                    burstsOn: Schemas.ShortPlanRequest.BurstsOnPayload? = nil, skip: Set<String> = []) async throws {
        let profile = request.profile ?? ProfilePick.home
        let visit = visit
        let body = Schemas.ShortPlanRequest(kind: kind, style: style, burstsOn: burstsOn, profile: profile,
                                            skip: skip.sorted(), date: Date().day)
        switch try await authed().createShortPlanPlansShortPost(body: .json(body)) {
        case .created(let created):
            let new = try created.body.json
            try still(visit)
            (short, shortProfile) = (new, profile)
            getPhotos()
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    private func setPlan(_ new: Schemas.PlanOut, profile: String) {
        plan = new
        planProfile = profile
        save("plan", plan)
        save("planProfile", planProfile)
        ProfilePick(id: profile, lastUsed: Date(), sent: settings?.equipmentProfile == profile).save(defaults, person: person)
        Task { await keepProfile(profile) }
        getPhotos()
    }

    /// Photos for every move in the plan and the workout, and for what they can be swapped to, ahead of time.
    private func getPhotos() {
        guard let client else { return }
        var moves: Set<String> = []
        for step in ([plan, short] + saved).flatMap({ $0?.plan.parts ?? [] }).flatMap(\.steps) {
            if let exercise = step.exerciseId { moves.insert(exercise) }
            moves.formUnion((step.swapOptions ?? []).map(\.exerciseId))
        }
        for card in workout?.workout.cards ?? [] {
            if let exercise = card.exerciseId { moves.insert(exercise) }
            moves.formUnion(card.swapOptions.map(\.exerciseId))
        }
        Task { await photos.get(moves, from: client) }
    }

    // MARK: Profiles

    func loadProfiles() async throws {
        let visit = visit
        switch try await authed().listProfilesProfilesGet() {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            profiles = new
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
        let visit = visit
        switch try await authed().deleteProfileProfilesProfileIdDelete(path: .init(profileId: id)) {
        case .noContent:
            try still(visit)
            profiles.removeAll { $0.id == id }
            save("profiles", profiles)
            if request.profile == id { request.profile = ProfilePick.home }
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    // MARK: Coach

    func loadCoachStatus() async throws {
        let visit = visit
        switch try await authed().statusCoachStatusGet() {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            coachStatus = new
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// "Shape my day": the coach picks, the rules check and build. The plan lands in Build's preview.
    func shapeDay(_ day: Schemas.DayRequest) async throws {
        var day = day
        day.date = Date().day
        day.useReadiness = useReadiness
        day.profile = day.profile ?? request.profile ?? ProfilePick.home
        let visit = visit
        switch try await coachClient().coachDayCoachDayPost(body: .json(day)) {
        case .created(let created):
            let new = try created.body.json
            try still(visit)
            setPlan(new, profile: day.profile!)
            request.profile = day.profile
            request.focus = .init(rawValue: new.plan.focus.rawValue) ?? request.focus
            request.minutes = .init(rawValue: day.minutes.rawValue) ?? request.minutes
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// The coach's review of a finished session (written when it was saved; this fetches it, or has
    /// it written now). Its headline is the two-line recap on the summary.
    func recap(session id: String) async throws -> Schemas.ReviewOut {
        let visit = visit
        switch try await coachClient().recapSessionsSessionIdRecapPost(path: .init(sessionId: id)) {
        case .ok(let ok):
            let review = try ok.body.json
            try still(visit)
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
        let visit = visit
        switch try await authed().reviewsCoachReviewsGet(query: .init(limit: 20)) {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            reviews = new
            save("reviews", reviews)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func writeWeeklyReview() async throws {
        let visit = visit
        switch try await coachClient().weeklyCoachReviewsWeeklyPost() {
        case .created(let created):
            let new = try created.body.json
            try still(visit)
            replace(new)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// Accept or dismiss a suggestion. Accepting is checked by the rules again; a 409 says why not.
    func answer(_ review: Schemas.ReviewOut, suggestion index: Int, accept: Bool) async throws {
        let visit = visit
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
        try still(visit)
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
        let visit = visit
        switch try await authed().getSettingsSettingsGet() {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            take(new)
            await sendPick()
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// New settings from the server. Build moves to their equipment, unless something else is picked there.
    func take(_ new: Schemas.SettingsOut) {
        let before = startProfile
        settings = new
        save("settings", settings)
        if request.profile == before { request.profile = startProfile }
    }

    /// A gym picked before the server kept them goes there once, unless it already has another.
    private func sendPick() async {
        guard let pick = ProfilePick.load(defaults, person: person), pick.sent != true else { return }
        // Picked with no connection: it's the newest word, Home included.
        if pick.sent == false { return await keepProfile(pick.id, lastUsed: pick.lastUsed) }
        let id = ProfilePick.resolve(pick, available: profiles.map(\.id), now: Date())
        if id == ProfilePick.home || settings?.equipmentProfile != ProfilePick.home {
            ProfilePick(id: pick.id, lastUsed: pick.lastUsed, sent: true).save(defaults, person: person)
            request.profile = startProfile
            return
        }
        await keepProfile(id, lastUsed: pick.lastUsed)
    }

    /// Keeps the gym used in Build, here and on the server. With no connection it goes next time.
    private func keepProfile(_ id: String, lastUsed: Date = Date()) async {
        let start = visit
        ProfilePick(id: id, lastUsed: lastUsed, sent: settings?.equipmentProfile == id).save(defaults, person: person)
        guard settings != nil, settings?.equipmentProfile != id else { return }
        do {
            try await updateSettings(.init(equipmentProfile: id))
            guard start == visit else { return }
            ProfilePick(id: id, lastUsed: lastUsed, sent: true).save(defaults, person: person)
        } catch let error as APIError where error.isPermanent && start == visit {
            ProfilePick.clear(defaults, person: person)  // deleted since, say
        } catch {}
    }

    /// The equipment chosen in Settings stays until it's changed, however long it goes unused.
    func setEquipment(_ id: String) async throws {
        let start = visit
        try await updateSettings(.init(equipmentProfile: id))
        guard start == visit else { return }
        ProfilePick.clear(defaults, person: person)
        request.profile = startProfile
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
        if let plan { start(plan, profile: planProfile) }
    }

    func startShort() {
        if let short { start(short, profile: shortProfile) }
    }

    func startSaved(_ plan: Schemas.PlanOut) { start(plan, profile: plan.profile ?? ProfilePick.home) }

    private func start(_ plan: Schemas.PlanOut, profile: String) {
        guard workout == nil else { return }
        let id = UUID()
        let now = Date()
        let travel = travelName(profile)
        queue.start(.init(planId: plan.id, id: id.uuidString.lowercased(), startedAt: now))
        if let travel {
            travelSessions[id.uuidString.lowercased()] = travel
            save("travelSessions", travelSessions)
        }
        workout = WorkoutController(app: self, workout: Workout(sessionId: id, planId: plan.id, plan: plan.plan.shape, startedAt: now,
                                                                travel: travel, name: plan.name))
        keepSaved(saved)
        workout?.save()
        workout?.attach()
        showWorkout = true
        getPhotos()
        // One question at a time: the Health sheet first, then the microphone, then the Watch.
        // Both at once on the first workout could leave the microphone question unanswered.
        // The Watch is skipped with `-watchEnabled NO`, for the tap-through UI test.
        Task {
            let watchOn = UserDefaults.standard.flag("watchEnabled")
            if watchOn { await watch.authorize() }
            startVoice()
            if watchOn {
                try? await loadSettings()
                guard workout?.workout.sessionId == id, watch.phoneRunning() else { return }  // ended already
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

    /// Throws away a session ended almost as soon as it began. It may be on the server already, so it's deleted there.
    func discardWorkout() {
        guard let id = workout?.sessionId, workout?.summarySaved == false else { return }
        queue.delete(session: id)
        travelSessions[id] = nil
        save("travelSessions", travelSessions)
        closeWorkout()
        watch.discard()
    }

    func closeWorkout() {
        WorkoutController.clearSaved(person)
        liveActivity.end(nil)
        Task { await voice.stop() }
        showWorkout = false
        workout?.detach()
        let done = workout?.workout.planId
        workout = nil
        short = nil
        if plan?.id == done {  // the workout you built is still there after its stretch, or one from Claude
            plan = nil
            save("plan", Optional<Schemas.PlanOut>.none)
        }
        Task { await queue.flush(); await reload() }
    }

    // MARK: Cache

    /// Each person's copies have their user id in front: "2/history".
    private func cacheKey(_ key: String) -> String { person == 0 ? key : "\(person)/\(key)" }

    func save<T: Encodable>(_ key: String, _ value: T?) {
        let key = cacheKey(key)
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
        let key = cacheKey(key)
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
                    mode: step.mode?.rawValue, side: step.side.flatMap { Sides.Side(rawValue: $0.rawValue) },
                    inclinePct: step.inclinePct)
            })
        }, exact: exact ?? false)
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
