import Foundation

/// What the coach says. Templates, not model output: fast, the same every time, and free (docs/DESIGN.md,
/// "The coach's voice").
enum Cue {
    /// Said when a card comes up: "Smith bench press, set two of three. Eight to ten at ninety-five."
    static func intro(_ card: Card) -> String {
        if card.isPaced { return paced(card) }
        if card.side == .right {  // straight after the left: the move and the set were just said
            return (["Now the right side"] + [amount(card)].compactMap { $0 }).joined(separator: ". ") + "."
        }
        switch card.kind {
        case .lift:
            var line = card.name
            if card.sets > 1 { line += ", \(card.partKind == "strength" ? "set" : "round") \(word(card.setNo)) of \(word(card.sets))" }
            return ([line, sides(card), amount(card)].compactMap { $0 }).joined(separator: ". ") + "."
        case .run:
            if card.isByTime, let mph = card.targetMph {  // "Incline walk, eighty seconds at three point five, eight percent incline."
                let incline = card.inclinePct.map { ", \(word($0)) percent incline" } ?? ""
                return "\(card.name), \(duration(card.plannedSeconds)) at \(VoiceNumbers.speed(mph))\(incline)."
            }
            if card.onTreadmill, let d = card.distanceMi, let mph = card.targetMph {
                return "Run: \(distance(d)) at \(VoiceNumbers.speed(mph))."
            }
            let effort = (card.zone ?? "easy").zoneName.lowercased()
            let what = card.mode == "bike" ? "Bike, \(effort) effort" : "\(card.name), \(effort) effort"
            return "\(what), \(duration(card.plannedSeconds))."
        case .stretch where card.isEdge:
            let cue = card.cue?.nilIfEmpty
            if let cue, cue.hasPrefix("Once more") { return cue + "." }  // the same stretch again
            return [card.name, sides(card), amount(card), cue].compactMap { $0 }.joined(separator: ". ") + "."
        case .hold, .stretch:
            if let sides = sides(card) { return [card.name, sides, amount(card)].compactMap { $0 }.joined(separator: ". ") + "." }
            return card.plannedSeconds > 0 ? "\(card.name), \(duration(card.plannedSeconds))." : "\(card.name)."
        case .rest:
            return "Rest, \(duration(card.plannedSeconds))."
        }
    }

    /// Said when a workout gets to a card. A move with a change before it is introduced there, in time to get into it.
    static func line(_ w: Workout) -> String? {
        guard let card = w.current else { return nil }
        guard !card.isPaced else { return intro(card) }
        if card.isChange {
            guard card.getsReady, let move = w.upNext else { return card.name + "." }
            return Card.next + intro(move)
        }
        if card.kind == .stretch, w.index > 0, w.cards[w.index - 1].isChange, w.cards[w.index - 1].itemId == card.itemId {
            return card.side == .right ? "Right side." : "Go."
        }
        return intro(card)
    }

    /// An exact session: the move and how to set it up while getting ready, then how it should feel and how to breathe.
    private static func paced(_ card: Card) -> String {
        var say: [String?]
        switch card.kind {
        case .rest:
            say = [card.name]
            if card.getsReady {
                if card.setNo == 1 { say.append(card.cue) }  // said once
                say.append(card.repsLow == nil && card.repsHigh == nil ? nil : reps(card, as: .lift))
            } else {
                say.append(card.cue)
            }
        case .run:
            let speed = card.onTreadmill ? card.targetMph.map { ", \(VoiceNumbers.speed($0))" } ?? "" : ""
            // The speed to set comes ten seconds before it's needed (`countdown`), not now.
            say = [card.name + speed, card.cue.flatMap { $0.hasPrefix("Ten seconds before") ? nil : $0 }]
        default:
            let go = card.side.map { $0 == .left ? "Left side first" : "Right side" } ?? (card.setNo > 1 ? "Again" : "Go")
            say = [go, card.side == .right || card.setNo > 1 ? nil : card.cue]
        }
        return say.compactMap { $0 }.joined(separator: ". ") + "."
    }

    private static func reps(_ card: Card, as kind: Card.Kind) -> String? {
        var card = card
        card.kind = kind
        return amount(card)
    }

    private static func sides(_ card: Card) -> String? { card.side == .left ? "Left side first" : card.sideLine }

    /// "Eight to ten at fifty", or "Thirty seconds" for a hold.
    private static func amount(_ card: Card) -> String? {
        var target: [String] = []
        if card.kind == .lift {
            switch (card.repsLow, card.repsHigh) {
            case let (l?, h?) where l != h: target.append("\(word(l)) to \(word(h))")
            case let (l?, _): target.append(word(l))
            case let (nil, h?): target.append(word(h))
            default: if let s = card.seconds { target.append(duration(Double(s))) }
            }
            if let w = card.weight { target.append("at \(VoiceNumbers.spoken(w))") }
        } else if card.kind == .stretch, !card.isPaced, let n = card.repsHigh ?? card.repsLow {  // a warm-up move
            target.append("\(word(n)) reps")
            if let w = card.weight { target.append("at \(VoiceNumbers.spoken(w))") }
        } else if card.plannedSeconds > 0 {
            target.append(duration(card.plannedSeconds))
        }
        return target.isEmpty ? nil : target.joined(separator: " ").capitalizedFirst
    }

    /// Said as a clock passes a mark: the last 30 and 10 seconds of a run, the last 10 of a rest or hold.
    static func countdown(_ card: Card, from before: Double, to now: Double, next: Card? = nil) -> String? {
        let marks: [Double] = card.kind == .run ? [30, 10] : card.kind == .rest || card.kind == .hold || (card.isPaced && card.kind == .lift) ? [10] : []
        guard let mark = marks.first(where: { before > $0 && now <= $0 }),
              card.plannedSeconds > mark + 5 else { return nil }  // a 12-second hold doesn't need "ten seconds"
        if mark == 10, card.isPaced, card.kind == .run, let next, next.kind == .run {
            // In time for the belt to get there.
            if next.onTreadmill, let speed = next.targetMph, speed != card.targetMph {
                return speed > card.targetMph ?? 0 ? "Ten seconds. Set \(VoiceNumbers.speed(speed))."
                    : "Ten seconds. Then \(VoiceNumbers.speed(speed))."
            }
            if next.zone == "sprint" { return "Ten seconds. Then \(next.name)." }
        }
        return mark == 30 ? "Thirty seconds." : "Ten seconds."
    }

    static func logged(reps: Int, weight: Double?) -> String {
        weight.map { "\(word(reps).capitalizedFirst) at \(VoiceNumbers.spoken($0)), logged." } ?? "\(word(reps).capitalizedFirst), logged."
    }

    /// "How am I doing?"
    static func status(_ w: Workout, at now: Date, heartRate: Int?) -> String {
        // Sets done, plus the counted lifts still ahead (this one included).
        let planned = w.sets.count + w.cards.suffix(w.cardsLeft).filter { $0.logsReps && $0.exerciseId != nil && $0.side != .left }.count
        var parts = ["\(minutes(w.timeLeft(at: now))) left", "\(word(w.sets.count)) of \(word(max(planned, w.sets.count))) sets done"]
        if let hr = heartRate { parts.insert("Heart rate \(word(hr))", at: 0) }
        if w.runMiles > 0 { parts.append("\(VoiceNumbers.spoken((w.runMiles * 100).rounded() / 100)) miles run") }
        return parts.map(\.capitalizedFirst).joined(separator: ". ") + "."
    }

    /// "What's next?"
    static func whatsNext(_ w: Workout) -> String {
        guard let next = w.upNext else { return "That's the last one." }
        if next.isPaced { return "Next: \(next.fullName)." }
        return next.side == .right ? "Next: the right side." : "Next: " + intro(next)
    }

    /// "How many left?"
    static func left(_ w: Workout, at now: Date) -> String {
        guard let card = w.current else { return "All done." }
        var parts: [String] = []
        let later = w.cards.dropFirst(w.cards.count - w.cardsLeft)
        if card.partKind == "strength", card.kind == .lift {
            let sets = later.filter { card.sameMove($0) && $0.kind == .lift && $0.side != .left }.count
            parts.append(sets == 1 ? "This is the last set" : "\(word(sets)) sets of this one left, this one included")
        } else if card.rounds > 1 {
            let rounds = card.rounds - card.round + 1
            parts.append(rounds == 1 ? "Last round" : "\(word(rounds)) rounds left, this one included")
        }
        parts.append("\(minutes(w.timeLeft(at: now))) left in the session")
        return parts.map(\.capitalizedFirst).joined(separator: ". ") + "."
    }

    // MARK: Words

    static func word(_ n: Int) -> String { VoiceNumbers.spoken(Double(n)) }

    /// 90 → "ninety seconds", 60 → "one minute", 240 → "four minutes", 150 → "two and a half minutes".
    static func duration(_ seconds: Double) -> String {
        let s = Int(seconds.rounded())
        if s < 60 || (s < 120 && s % 60 != 0 && s % 30 != 0) { return "\(word(s)) seconds" }
        if s % 60 == 0 { return s == 60 ? "one minute" : "\(word(s / 60)) minutes" }
        if s % 30 == 0 { return s / 60 == 1 ? "ninety seconds" : "\(word(s / 60)) and a half minutes" }
        return "\(word(s / 60)) minutes \(word(s % 60))"
    }

    static func minutes(_ seconds: Double) -> String {
        let m = Int((seconds / 60).rounded())
        return m <= 1 ? (seconds < 60 ? "under a minute" : "one minute") : "\(word(m)) minutes"
    }

    /// 0.5 → "half a mile", 0.25 → "a quarter mile".
    static func distance(_ miles: Double) -> String {
        switch miles {
        case 0.25: "a quarter mile"
        case 0.5: "half a mile"
        case 0.75: "three quarters of a mile"
        case 1: "a mile"
        default: "\(VoiceNumbers.speed(miles)) miles"
        }
    }
}

/// Watches the running workout and says each card as it comes up, and the countdown marks.
struct CueTracker {
    private var lastKey: String?
    private var lastLeft: Double?

    /// What to say now, if anything. Call it on every tick.
    mutating func cues(_ w: Workout, at now: Date) -> [String] {
        guard let card = w.current, !w.isFinished else {
            lastKey = nil
            return []
        }
        // A new card, or the same card changed by a swap: say it.
        let key = "\(w.cardsLeft)|\(card.itemId)|\(card.setNo)|\(card.name)|\(card.side?.rawValue ?? "")"
        if key != lastKey {
            (lastKey, lastLeft) = (key, w.remaining(at: now))
            return [Cue.line(w)].compactMap { $0 }
        }
        let left = w.remaining(at: now)
        defer { lastLeft = left ?? lastLeft }
        guard let before = lastLeft, let left, !w.isPaused, let line = Cue.countdown(card, from: before, to: left, next: w.cards.dropFirst(w.index + 1).first) else { return [] }
        return [line]
    }
}

/// What a voice command does to the workout, and what the coach says back.
@MainActor
protocol VoiceTarget: WorkoutCommands {
    var workout: Workout { get }
    var heartRate: Int? { get }
    /// The reps and weight the steppers show, for "done" with nothing said.
    var reps: Int { get }
    var weight: Double? { get }
    func shorten() -> String?
}

@MainActor
final class CommandRunner {
    /// The two swaps offered after "swap this", until you pick one.
    private(set) var offered: [SwapChoice] = []

    /// "Next": on to the next set. The set you're on counts as done, at the reps and weight on the screen ("skip" is for
    /// one you didn't do), and a rest in between is over too. Time to get into a move stays, and so does an exact session's clock.
    private func next(_ card: Card, on t: VoiceTarget) -> String? {
        if t.workout.isPaused { t.resume() }
        var reply: String?
        if card.logsReps {
            t.done(reps: t.reps, weight: t.weight, rir: nil)
            reply = card.side == .left ? "Left side done." : Cue.logged(reps: t.reps, weight: t.weight)
        } else {
            t.next()
        }
        while !t.workout.isExact, let now = t.workout.current, now.kind == .rest, !now.isChange, !t.workout.isFinished { t.next() }
        return reply
    }

    /// Runs the command; returns what to say (nil: nothing, the next card's cue says it all).
    func run(_ command: VoiceCommand, on t: VoiceTarget, at now: Date = Date()) -> String? {
        let w = t.workout
        guard let card = w.current, !w.isFinished else {
            return command == .unknown ? "Didn't catch that." : "The workout's over."
        }
        if case .pick = command {} else if command != .unknown { offered = [] }
        switch command {
        case let .done(reps, weight, rir):
            guard card.logsReps || w.unlogged != nil else {
                t.next()
                return nil
            }
            let r = reps ?? t.reps
            let wt = weight ?? t.weight
            t.done(reps: r, weight: wt, rir: rir)
            if card.side == .left { return "Left side done." }
            return Cue.logged(reps: r, weight: wt)
        case .next:
            return next(card, on: t)
        case .skip:
            guard card.kind != .rest else { t.next(); return nil }
            t.skip()
            return "Skipped."
        case .swap:
            guard card.exerciseId != nil, !card.swapOptions.isEmpty else { return "No swap for this one." }
            offered = Array(card.swapOptions.prefix(2))
            return offered.count == 1 ? "\(offered[0].name)? Say first one." : "\(offered[0].name) or \(offered[1].name)?"
        case .pick(let n):
            guard offered.indices.contains(n - 1) else { return offered.isEmpty ? "Say swap first." : "There's only one: say first one." }
            let choice = offered[n - 1]
            offered = []
            t.swap(to: choice)
            return "\(choice.name)."
        case .rest:
            if card.logsReps {
                t.done(reps: t.reps, weight: t.weight, rir: nil)
                if card.side == .left { return "Left side done." }
                return Cue.logged(reps: t.reps, weight: t.weight)
            }
            return card.kind == .rest ? "Resting." : "Not a rest yet."
        case .moreRest(let seconds):
            guard card.kind == .rest || card.kind == .hold || card.kind == .stretch else { return "Not resting now." }
            t.moreRest(seconds: seconds)
            return "\(Cue.duration(Double(seconds)).capitalizedFirst) more."
        case .pause:
            guard !w.isPaused else { return "Already paused." }
            t.pause()
            return "Paused."
        case .resume:
            guard w.isPaused else { return "We're going." }
            t.resume()
            return "Resuming."
        case .start:
            if w.isPaused { t.resume(); return "Resuming." }
            guard card.isTimed, !w.isRunning else { return card.kind == .lift ? "Say done when the set's done." : nil }
            t.startClock()
            return "Go."
        case .speed(let mph):
            guard card.kind == .run, card.onTreadmill else { return "Not on the treadmill." }
            if !w.isRunning { t.startClock() }
            t.setSpeed(mph: mph)
            return VoiceNumbers.speed(mph).capitalizedFirst + "."
        case .status:
            return Cue.status(w, at: now, heartRate: t.heartRate)
        case .whatsNext:
            return Cue.whatsNext(w)
        case .howManyLeft:
            return Cue.left(w, at: now)
        case .shorter:
            guard let cut = t.shorten() else { return "Nothing left to cut." }
            return "Cut \(cut). \(Cue.minutes(t.workout.timeLeft(at: now)).capitalizedFirst) left on the clock."
        case .note(let text):
            t.note(text)
            return card.kind == .lift && !card.swapOptions.isEmpty ? "Noted. Say swap if you want another move." : "Noted."
        case .end:
            t.end()
            return "Workout over. Nice work."
        case .unknown:
            return "Didn't catch that."
        }
    }
}

extension String {
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}
