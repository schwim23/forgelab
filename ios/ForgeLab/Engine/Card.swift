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
        "band_pallof_press", "cable_external_rotation", "slow_split_squat", "side_leg_swing", "all_fours_hip_circle",
        "all_fours_spine_rotation", "bar_lat_stretch", "side_lying_reach", "butterfly_side_reach", "childs_pose_side_reach",
        "couch_stretch", "bench_quad_stretch", "ninety_ninety_stretch", "pigeon_stretch", "bench_calf_stretch",
        "rail_calf_stretch",
        "trx_single_arm_row", "trx_single_leg_squat", "trx_single_leg_rdl", "trx_suspended_lunge", "trx_reverse_lunge",
        "trx_lateral_lunge", "trx_side_plank",
        // Short sessions' moves. Their plans name the side of each step; this list is for anywhere else.
        "ankle_circles", "crossover_lunge", "all_fours_leg_raise", "wall_lat_stretch",
        "all_fours_quad_stretch", "side_lying_quad_stretch", "lying_hamstring_stretch", "standing_hamstring_stretch",
        "seated_hamstring_stretch", "knee_to_chest", "knee_across_body", "wall_calf_stretch", "soleus_stretch",
        "seated_calf_stretch", "seated_twist", "standing_side_bend", "side_neck_stretch", "chair_side_reach",
        "chair_twist", "standing_hip_flexor", "chair_leg_extension"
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
    /// A card of an exact session: the clock runs it, whatever it is, and starts it.
    var paced: Bool? = nil
    /// The treadmill's grade, on an incline walk.
    var inclinePct: Int? = nil

    var isPaced: Bool { paced == true }
    /// A lift whose reps you log: not one done for time.
    var logsReps: Bool { kind == .lift && (repsLow != nil || repsHigh != nil || plannedSeconds == 0) }
    /// The seconds before a new move that the clock starts: "Next: Goblet squat", with its photos and its setup.
    var getsReady: Bool { kind == .rest && name.hasPrefix(Card.next) }
    static let next = "Next: "
    static let switchSides = "Switch sides"
    /// Getting into a move, or changing sides, rather than a rest.
    var isChange: Bool { getsReady || (kind == .rest && name == Card.switchSides) }
    /// The seconds for each, outside exact sessions, where the plan has its own. The planner counts the same ones in the
    /// session's length (server edges.py, STRETCH_TRANSITION_S and SIDE_SWITCH_S).
    static let changeSeconds = (move: 10, side: 5)

    /// The same move as this card, in the same part: what a skip, a swap or a new weight also changes.
    /// In an exact session every set is a step of its own, so it goes by the move. Its runs stand alone.
    func sameMove(_ other: Card) -> Bool {
        guard isPaced, kind != .run, let exerciseId else { return itemId == other.itemId }
        return part == other.part && exerciseId == other.exerciseId && other.kind != .run
    }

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
        if isPaced { return [self] }  // the plan has done it already
        var one = self
        one.side = nil
        guard kind != .run, kind != .rest, Sides.splits(exerciseId) else { return [one] }
        return [Sides.Side.left, .right].map { var c = one; c.side = $0; return c }
    }

    /// How the server names this step: "<part>.<step>".
    var itemId: String { "\(part).\(step)" }

    /// Whether the clock needs a tap to start: you have to get on the treadmill or into the plank first.
    var waitsForStart: Bool { !isPaced && kind != .rest && kind != .stretch }
    /// Whether a clock runs it. A lift counted in reps doesn't; one done for time (a carry) does.
    var isTimed: Bool {
        if !isPaced && kind == .lift && (repsLow != nil || repsHigh != nil) { return false }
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
    /// A treadmill step given in seconds (a warm-up walk, a finisher's burst), not a run of so many miles.
    var isByTime: Bool { onTreadmill && seconds != nil && !name.hasPrefix("Run") }
    /// A warm-up move or a stretch: worth saying how it should feel.
    var isEdge: Bool { partKind == "warmup" || partKind == "cooldown" }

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
        var side: Sides.Side? = nil
        var inclinePct: Int? = nil
    }
    var focus: String
    var minutes: Int
    var parts: [Part]
    /// Run every step by the clock: their seconds add up to `minutes` exactly (docs/DESIGN.md, "Short sessions").
    var exact = false
}

extension Card {
    /// Strength: the main lift, its paired move and a rest, done `sets` times; no rest after the part's last set.
    /// Everything else: the steps in order, `rounds` times; a trailing rest is between rounds only.
    static func cards(from plan: PlanShape) -> [Card] {
        if plan.exact { return paced(plan) }
        var cards: [Card] = []
        for (p, part) in plan.parts.enumerated() {
            func card(_ s: Int, _ step: PlanShape.Step, round: Int, rounds: Int, setNo: Int, sets: Int) -> Card {
                Card(part: p, partKind: part.kind, step: s, round: round, rounds: rounds, setNo: setNo, sets: sets,
                     kind: step.type, exerciseId: step.exerciseId, name: step.name, cue: step.cue,
                     repsLow: step.repsLow, repsHigh: step.repsHigh, weight: step.weight, seconds: step.seconds,
                     distanceMi: step.distanceMi, zone: step.zone, targetMph: step.targetMph, swapOptions: step.swapOptions,
                     mode: step.mode, inclinePct: step.inclinePct)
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
        return withChanges(cards.flatMap(\.bySide))
    }

    /// A stretch's clock starts by itself, so each gets time to change first: into the move, or to its other side.
    private static func withChanges(_ cards: [Card]) -> [Card] {
        cards.flatMap { card -> [Card] in
            guard card.kind == .stretch, card.isTimed else { return [card] }
            var change = card
            change.kind = .rest
            (change.name, change.seconds) = card.side == .right ? (switchSides, changeSeconds.side) : (next + card.name, changeSeconds.move)
            return [change, card]
        }
    }

    /// An exact plan: a card per step, as they come. A move's sets (or rounds, or holds) are counted across its part.
    private static func paced(_ plan: PlanShape) -> [Card] {
        var cards: [Card] = []
        for (p, part) in plan.parts.enumerated() {
            func key(_ s: PlanShape.Step) -> String? {
                s.type == .rest || s.type == .run ? nil : s.exerciseId.map { "\($0) \(s.side?.rawValue ?? "")" }
            }
            let totals = Dictionary(part.steps.compactMap(key).map { ($0, 1) }, uniquingKeysWith: +)
            var done: [String: Int] = [:]
            for (i, step) in part.steps.enumerated() {
                let key = key(step)
                if let key { done[key, default: 0] += 1 }
                cards.append(Card(part: p, partKind: part.kind, step: i, round: 1, rounds: 1,
                                  setNo: key.flatMap { done[$0] } ?? 1, sets: key.flatMap { totals[$0] } ?? 1,
                                  kind: step.type, exerciseId: step.exerciseId, name: step.name, cue: step.cue,
                                  repsLow: step.repsLow, repsHigh: step.repsHigh, weight: step.weight, seconds: step.seconds,
                                  distanceMi: step.distanceMi, zone: step.zone, targetMph: step.targetMph,
                                  swapOptions: step.swapOptions, mode: step.mode, side: step.side, paced: true, inclinePct: step.inclinePct))
            }
        }
        // Getting ready for a set shows its reps and weight, in time to pick it up, and it can be swapped already.
        for i in cards.indices.dropLast() where cards[i].getsReady {
            let next = cards[i + 1]
            (cards[i].repsLow, cards[i].repsHigh, cards[i].weight) = (next.repsLow, next.repsHigh, next.weight)
            (cards[i].setNo, cards[i].sets, cards[i].swapOptions) = (next.setNo, next.sets, next.swapOptions)
        }
        return cards
    }
}
