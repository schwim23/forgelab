import Foundation

/// Which equipment profile Build starts on: the last one picked, but Home again once it hasn't
/// been used for a few days (you're back home). docs/DESIGN.md, "Travel mode".
struct ProfilePick: Codable, Equatable, Sendable {
    static let home = "home"
    static let backHomeAfter: TimeInterval = 3 * 24 * 3600

    var id: String
    var lastUsed: Date
    /// The server has it too. Nil on a pick from before it was kept there.
    var sent: Bool?

    /// The profile to start on. `available` is what GET /profiles last said; empty means not loaded yet.
    static func resolve(_ saved: ProfilePick?, available: [String], now: Date) -> String {
        guard let saved, saved.id != home, now.timeIntervalSince(saved.lastUsed) < backHomeAfter,
              available.isEmpty || available.contains(saved.id) else { return home }
        return saved.id
    }

    /// One each; 0 is from before the app had users.
    private static func key(_ person: Int) -> String { person == 0 ? "profilePick" : "profilePick.\(person)" }

    static func load(_ defaults: UserDefaults = .standard, person: Int = 0) -> ProfilePick? {
        defaults.data(forKey: key(person)).flatMap { try? JSONDecoder().decode(ProfilePick.self, from: $0) }
    }

    func save(_ defaults: UserDefaults = .standard, person: Int = 0) {
        defaults.set(try? JSONEncoder().encode(self), forKey: Self.key(person))
    }

    static func adopt(_ owner: Int, _ defaults: UserDefaults = .standard) {
        guard let old = defaults.data(forKey: key(0)) else { return }
        if defaults.data(forKey: key(owner)) == nil { defaults.set(old, forKey: key(owner)) }
        defaults.removeObject(forKey: key(0))
    }

    static func clear(_ defaults: UserDefaults = .standard, person: Int) { defaults.removeObject(forKey: key(person)) }
}

enum ProfileSlug {
    /// The server's rule for a profile id: lowercase letters, digits and dashes, up to 40, not "home".
    static func isValid(_ id: String) -> Bool {
        id != ProfilePick.home && id.wholeMatch(of: /[a-z0-9][a-z0-9-]{0,39}/) != nil
    }

    /// "Marriott Gym, Austin" as "marriott-gym-austin"; a number on the end if that id is taken.
    static func make(_ name: String, taken: Set<String> = []) -> String {
        let folded = name.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: .init(identifier: "en_US_POSIX"))
            .lowercased()
        var slug = ""
        for scalar in folded.unicodeScalars {
            if ("a"..."z").contains(Character(scalar)) || ("0"..."9").contains(Character(scalar)) {
                slug.unicodeScalars.append(scalar)
            } else if !slug.isEmpty && !slug.hasSuffix("-") {
                slug += "-"
            }
        }
        slug = String(slug.prefix(36))
        while slug.hasSuffix("-") { slug.removeLast() }
        if slug.isEmpty || slug == ProfilePick.home { slug = slug.isEmpty ? "gym" : "home-away" }
        var candidate = slug
        var n = 2
        while taken.contains(candidate) || candidate == ProfilePick.home {
            candidate = "\(slug)-\(n)"
            n += 1
        }
        return candidate
    }
}

/// The training slots GET /profiles counts moves for, as the app says them.
enum Slot {
    static let names: [(id: String, name: String)] = [
        ("horizontal_push", "Chest press"), ("vertical_push", "Overhead press"), ("row", "Rows"),
        ("vertical_pull", "Pull-downs"), ("accessory", "Arm and shoulder work"), ("squat", "Squats"),
        ("hinge", "Hip hinges"), ("single_leg", "Single-leg work"), ("glute", "Glutes"), ("core", "Core"),
        ("carry", "Carries"),
    ]

    /// Slots with no move on this equipment, in the usual order; unknown slots last, by name.
    static func gaps(_ coverage: [String: Int]) -> [String] {
        let known = names.filter { coverage[$0.id] == 0 }.map(\.name)
        let others = coverage.filter { $0.value == 0 && !names.map(\.id).contains($0.key) }.keys.sorted()
            .map { $0.replacingOccurrences(of: "_", with: " ").capitalized }
        return known + others
    }
}

extension Schemas.ProfileItems {
    /// A room with nothing in it: bodyweight only.
    static let empty = Schemas.ProfileItems(gear: [], dumbbells: nil, cable: false, smith: false, treadmill: false, bike: false,
                                            bench: Schemas.ProfileItems.BenchPayload.none, bands: false, trx: false)
    static let dumbbellSteps: [Double] = [2.5, 5, 10]

    /// What the server would turn down about the dumbbell range, in plain words; nil when it's fine.
    var dumbbellProblem: String? {
        guard let bells = dumbbells else { return nil }
        // The server's limits (schemas.DumbbellRange): lightest 1 to 50 lb, heaviest 5 to 150 lb.
        let low = bells.minLb ?? 5
        if !(1...50).contains(low) { return "The lightest pair has to be 1 to 50 lb." }
        if !(5...150).contains(bells.maxLb) { return "The heaviest pair has to be 5 to 150 lb." }
        if low > bells.maxLb { return "The lightest pair is heavier than the heaviest." }
        if let step = bells.stepLb, !Self.dumbbellSteps.contains(step) { return "Steps are 2.5, 5 or 10 lb." }
        return nil
    }
}

extension Schemas.ProfileOut {
    var isTravel: Bool { kind == .travel }
    var gaps: [String] { Slot.gaps(coverage.additionalProperties) }

    /// What replaces treadmill runs on this profile.
    var cardioName: String {
        switch cardio {
        case .treadmill: "Treadmill runs"
        case .bike: "Bike intervals"
        case .bodyweight: "Bodyweight intervals"
        }
    }
}

/// What the coach said about a plan it shaped, from PlanOut's free-form `coach` field.
struct CoachNote: Equatable {
    var reason: String?
    var fallback: String?
    var ruleNotes: [String] = []
    var dropped: [String] = []  // "exercise id: why"

    init(reason: String? = nil, fallback: String? = nil, ruleNotes: [String] = [], dropped: [String] = []) {
        (self.reason, self.fallback, self.ruleNotes, self.dropped) = (reason, fallback, ruleNotes, dropped)
    }

    init?(json: Data) {
        guard let object = try? JSONSerialization.jsonObject(with: json) as? [String: Any] else { return nil }
        reason = (object["reason"] as? String)?.nilIfEmpty
        fallback = (object["fallback_reason"] as? String)?.nilIfEmpty
        ruleNotes = object["rule_notes"] as? [String] ?? []
        dropped = (object["dropped"] as? [[String: Any]] ?? []).compactMap { d in
            guard let id = d["exercise_id"] as? String else { return nil }
            return (d["why"] as? String).map { "\(id.replacingOccurrences(of: "_", with: " ")): \($0)" } ?? id
        }
        if reason == nil && fallback == nil && ruleNotes.isEmpty && dropped.isEmpty { return nil }
    }
}

extension Schemas.PlanOut {
    var coachNote: CoachNote? {
        guard let coach, let data = try? JSONEncoder().encode(coach) else { return nil }
        return CoachNote(json: data)
    }
}
