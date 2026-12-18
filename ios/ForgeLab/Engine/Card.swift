import Foundation

/// Moves done one side at a time. The library marks them `unilateral` (shared/exercises.yaml) and gives
/// their reps or seconds per side; the plan doesn't carry that, so the app keeps the list (a test checks
/// it against the library).
enum Sides {
    enum Side: String, Codable, Sendable {
        case left, right
        var label: String { self == .left ? "Left side" : "Right side" }
    }

    /// All of one side, then all of the other: two cards, left then right.
    static let split: Set<String> = [
        "single_arm_cable_press", "single_arm_cable_pulldown", "single_arm_powerblock_row", "single_arm_cable_row",
        "half_kneeling_single_arm_press", "single_arm_cable_overhead_press", "cable_lateral_raise", "smith_split_squat",
        "single_leg_powerblock_rdl", "powerblock_staggered_rdl", "reverse_lunge", "bulgarian_split_squat", "step_up",
        "lateral_lunge", "powerblock_split_squat", "smith_lunge", "cable_kickback", "cable_hip_abduction", "pallof_press",
        "side_plank", "cable_woodchop", "half_kneeling_cable_lift", "powerblock_side_bend", "leg_swing",
        "worlds_greatest_stretch", "chest_stretch", "lat_stretch", "cross_body_shoulder", "hip_flexor_stretch",
        "hamstring_stretch", "figure_four_glute", "quad_stretch", "thread_the_needle", "overhead_triceps_stretch",
        "single_leg_rdl_bodyweight", "bodyweight_reverse_lunge", "bodyweight_split_squat", "single_leg_glute_bridge",
        "band_pallof_press"
    ]
    /// The sides take turns, rep by rep: one card.
    static let alternating: Set<String> = ["dead_bug", "renegade_row", "walking_lunge"]
    /// One walk, changing hands halfway: one card.
    static let carries: Set<String> = ["suitcase_carry", "overhead_carry"]

    static func splits(_ exercise: String?) -> Bool { exercise.map(split.contains) ?? false }
}

/// One thing to do in the workout: a set of a lift, a run, a hold, a rest or a stretch.
/// The engine flattens the plan into cards, in the order you do them (docs/api.md, "Conventions").
struct Card: Codable, Hashable, Sendable {
    enum Kind: String, Codable, Sendable { case lift, run, hold, rest, stretch }

    var part: Int  // index of the part in the plan
    var partKind: String  // warmup, strength, circuit, finisher, cooldown
    var step: Int  // index of the step in its part
    var round: Int  // 1-based
    var rounds: Int
    var setNo: Int  // 1-based: the set of a strength lift, or the round of a circuit move
    var sets: Int
    var kind: Kind
    var exerciseId: String?
    var name: String
    var cue: String?
    var repsLow: Int?
    var repsHigh: Int?
    var weight: Double?
    var seconds: Int?
    var distanceMi: Double?
    var zone: String?
    var targetMph: Double?
    var swapOptions: [SwapChoice] = []
    /// Which group of its strength part this card is in (main lift, pair, rest); nil outside strength.
    var group: Int? = nil
    /// A run away from a treadmill: "bike" or "bodyweight" intervals, timed, with an effort but no speed.
    var mode: String? = nil
    /// Which side this card is for, when the move is done one side at a time; its other side is the next card.
    var side: Sides.Side? = nil

    /// "Left side", "Each side, taking turns", or nil for a move with no sides.
    var sideLine: String? {
        if let side { return side.label }
        guard let exerciseId else { return nil }
        if Sides.alternating.contains(exerciseId) { return "Each side, taking turns" }
        return Sides.carries.contains(exerciseId) ? "Switch hands halfway" : nil
    }

    /// The name with its side, for "Next:".
    var fullName: String { side.map { "\(name), \($0.label.lowercased())" } ?? name }

    /// The card, or its left and right halves.
    var bySide: [Card] {
        var one = self
        one.side = nil
        guard kind != .run, kind != .rest, Sides.splits(exerciseId) else { return [one] }
        return [Sides.Side.left, .right].map { var c = one; c.side = $0; return c }
    }

    /// How the server names this step: "<part>.<step>".
    var itemId: String { "\(part).\(step)" }

    /// Whether the clock needs a tap to start: you have to get on the treadmill or into the plank first.
    var waitsForStart: Bool { kind != .rest && kind != .stretch }
    /// Whether a clock runs it. A lift counted in reps doesn't; one done for time (a carry) does.
    var isTimed: Bool {
        if kind == .lift && (repsLow != nil || repsHigh != nil) { return false }
        return plannedSeconds > 0
    }

    /// Seconds a timed card takes. A run is its distance at its speed.
    var plannedSeconds: Double {
        if let seconds { return Double(seconds) }
        if kind == .run, let d = distanceMi, let mph = targetMph, mph > 0 { return d / mph * 3600 }
        return 0
    }

    /// A run on the treadmill: a distance at a speed. Bike and bodyweight intervals are a timer and an effort.
    var onTreadmill: Bool { kind == .run && mode == nil }

    /// "Bike, moderate effort" for a run that isn't on a treadmill.
    var effort: String? {
        guard kind == .run, !onTreadmill else { return nil }
        let level = "\((zone ?? "easy").zoneName) effort"
        return mode == "bike" ? "Bike, \(level.lowercased())" : level
    }

    var reps: String? {
        switch (repsLow, repsHigh) {
        case let (low?, high?) where low != high: "\(low)–\(high) reps"
        case let (low?, _): "\(low) reps"
        case let (nil, high?): "\(high) reps"
        default: nil
        }
    }
}

extension String {
    /// A pace zone as an effort, for intervals with no speed.
    var zoneName: String {
        switch self {
        case "walk": "Very easy"
        case "easy": "Easy"
        case "moderate": "Moderate"
        case "hard": "Hard"
        case "sprint": "All-out"
        default: capitalized
        }
    }
}

struct SwapChoice: Codable, Hashable, Sendable {
    var exerciseId: String
    var name: String
}

/// The parts of a plan the engine needs, so it doesn't depend on the generated API types.
struct PlanShape: Sendable {
    struct Part: Sendable {
        var kind: String
        var minutes: Int
        var rounds: Int
        var steps: [Step]
    }
    struct Step: Sendable {
        var type: Card.Kind
        var exerciseId: String?
        var name: String
        var cue: String?
        var sets: Int?
        var repsLow: Int?
        var repsHigh: Int?
        var weight: Double?
        var seconds: Int?
        var distanceMi: Double?
        var zone: String?
        var targetMph: Double?
        var swapOptions: [SwapChoice] = []
        var mode: String? = nil
    }
    var focus: String
    var minutes: Int
    var parts: [Part]
}

extension Card {
    /// Strength: the main lift, its paired move and a rest, done `sets` times; no rest after the part's last set.
    /// Everything else: the steps in order, `rounds` times; a trailing rest is between rounds only.
    static func cards(from plan: PlanShape) -> [Card] {
        var cards: [Card] = []
        for (p, part) in plan.parts.enumerated() {
            func card(_ s: Int, _ step: PlanShape.Step, round: Int, rounds: Int, setNo: Int, sets: Int) -> Card {
                Card(part: p, partKind: part.kind, step: s, round: round, rounds: rounds, setNo: setNo, sets: sets,
                     kind: step.type, exerciseId: step.exerciseId, name: step.name, cue: step.cue,
                     repsLow: step.repsLow, repsHigh: step.repsHigh, weight: step.weight, seconds: step.seconds,
                     distanceMi: step.distanceMi, zone: step.zone, targetMph: step.targetMph, swapOptions: step.swapOptions,
                     mode: step.mode)
            }
            let steps = Array(part.steps.enumerated())
            if part.kind == "strength" {
                var groups: [[(Int, PlanShape.Step)]] = [[]]
                for (i, step) in steps {
                    groups[groups.count - 1].append((i, step))
                    if step.type == .rest { groups.append([]) }
                }
                groups.removeAll { $0.isEmpty }
                for (g, group) in groups.enumerated() {
                    let sets = max(1, group.first { $0.1.type == .lift }?.1.sets ?? 1)
                    for set in 1...sets {
                        for (i, step) in group {
                            if step.type == .rest && set == sets && g == groups.count - 1 { continue }
                            var c = card(i, step, round: 1, rounds: 1, setNo: set, sets: sets)
                            c.group = g
                            cards.append(c)
                        }
                    }
                }
            } else {
                let rounds = max(1, part.rounds)
                for round in 1...rounds {
                    for (i, step) in steps {
                        let trailingRest = step.type == .rest && i == steps.count - 1
                        if trailingRest && round == rounds { continue }
                        // A lift with several sets in a one-round part (a warm-up move, say) gets a card per set.
                        let sets = rounds == 1 && step.type == .lift ? max(1, step.sets ?? 1) : 1
                        for set in 1...sets {
                            cards.append(card(i, step, round: round, rounds: rounds,
                                              setNo: rounds > 1 ? round : set, sets: rounds > 1 ? rounds : sets))
                        }
                    }
                }
            }
        }
        return cards.flatMap(\.bySide)
    }
}
