import Foundation
import HTTPTypes
import OpenAPIRuntime

/// What this person calls the two kinds of class done elsewhere (stored as `alpha_fit` and `peloton`).
/// Theirs, from the settings; these generic names until those are known.
struct ClassNames: Equatable {
    var fullBody = "Group class"
    var cardio = "Cardio"

    init() {}
    init(_ settings: Schemas.SettingsOut?) {
        guard let settings else { return }
        (fullBody, cardio) = (settings.fullBodyClass, settings.cardioClass)
    }

    /// In the week at a glance: just the name.
    func name(_ kind: Schemas.OutsideKind) -> String { kind == .alphaFit ? fullBody : cardio }
    /// On its own in a list or a button: "Cardio class", without saying "class" twice.
    func title(_ kind: Schemas.OutsideKind) -> String { kind == .alphaFit ? fullBody : cardioClass }
    /// "Logged a 30-minute Cardio class for today."
    func logged(_ kind: Schemas.OutsideKind, minutes: Int?) -> String {
        "Logged \(minutes.map { "a \($0)-minute " } ?? "")\(title(kind)) for today."
    }

    private var cardioClass: String { cardio.lowercased().hasSuffix("class") ? cardio : "\(cardio) class" }
}

enum Goal: String, CaseIterable, Identifiable {
    case strength, endurance
    case calorieBurn = "calorie_burn"

    var id: Self { self }
    var title: String {
        switch self {
        case .strength: "Get stronger"
        case .endurance: "Build endurance"
        case .calorieBurn: "Burn calories"
        }
    }
    var detail: String {
        switch self {
        case .strength: "More time on the main lifts"
        case .endurance: "Longer, steadier runs"
        case .calorieBurn: "More rounds, shorter rests"
        }
    }
    var icon: String {
        switch self {
        case .strength: "dumbbell.fill"
        case .endurance: "figure.run"
        case .calorieBurn: "flame.fill"
        }
    }
}

extension Schemas.SettingsOut {
    var goalPicks: Set<Goal> { Set(goals.compactMap { Goal(rawValue: $0.rawValue) }) }
}

extension Set<Goal> {
    /// In a fixed order, for the server and the screen.
    var inOrder: [Goal] { Goal.allCases.filter(contains) }
    var words: String { isEmpty ? "None yet" : inOrder.map(\.title).joined(separator: ", ") }
    var payload: Schemas.SettingsUpdate.GoalsPayload { inOrder.compactMap { .init(rawValue: $0.rawValue) } }
}

/// The zones of GET /settings, slowest first.
enum PaceZone: String, CaseIterable, Identifiable {
    case walk, easy, moderate, hard, sprint
    var id: Self { self }
}

/// Which settings can be nothing at all. The generated client leaves a nil out, which changes nothing;
/// the server only clears what's sent as null.
enum Clearable: String { case program, max_hr, rest_weekday }

/// Puts those nulls in the body of PUT /settings.
struct Nulls: ClientMiddleware {
    let fields: [Clearable]

    func intercept(
        _ request: HTTPRequest, body: HTTPBody?, baseURL: URL, operationID: String,
        next: @Sendable (HTTPRequest, HTTPBody?, URL) async throws -> (HTTPResponse, HTTPBody?)
    ) async throws -> (HTTPResponse, HTTPBody?) {
        guard !fields.isEmpty, let body else { return try await next(request, body, baseURL) }
        let data = try await Self.merge(Data(collecting: body, upTo: 1 << 20), fields)
        var request = request
        request.headerFields[.contentLength] = "\(data.count)"
        return try await next(request, HTTPBody(data), baseURL)
    }

    static func merge(_ data: Data, _ fields: [Clearable]) throws -> Data {
        var object = try JSONSerialization.jsonObject(with: data) as? [String: Any] ?? [:]
        for field in fields { object[field.rawValue] = NSNull() }
        return try JSONSerialization.data(withJSONObject: object)
    }
}

extension AppModel {
    var classNames: ClassNames { ClassNames(settings) }

    /// Someone new hasn't said what they train for: asked before anything else.
    var needsGoals: Bool { token != nil && settings?.goalsSet == false }

    /// Changes only what's in `body`, and clears what's in `clearing`. The suggestion follows.
    func updateSettings(_ body: Schemas.SettingsUpdate, clearing: [Clearable] = []) async throws {
        _ = try authed()
        guard let client = client(token: token, nulls: clearing) else { throw APIError.noServer }
        let visit = visit
        switch try await client.putSettingsSettingsPut(body: .json(body)) {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            take(new)
            try? await loadRecommendation()
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// The equipment to start from in Build. On the server, so it goes with the person; but a gym picked
    /// in Build on this phone goes back to Home after a few days without it (you're back home).
    static func startProfile(_ settings: Schemas.SettingsOut?, _ pick: ProfilePick?, available: [String], now: Date = Date()) -> String {
        let here = ProfilePick.resolve(pick, available: available, now: now)
        guard let settings else { return here }
        if let pick, pick.sent != true { return here }  // not on the server yet
        if let pick, pick.id == settings.equipmentProfile { return here }
        let theirs = settings.equipmentProfile
        return available.isEmpty || available.contains(theirs) ? theirs : ProfilePick.home
    }
}
