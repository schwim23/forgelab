import Foundation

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
        return cards
    }
}
