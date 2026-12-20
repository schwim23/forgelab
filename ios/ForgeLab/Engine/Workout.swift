import Foundation

/// What the workout tells the server about. The app gives each a client id and queues it.
enum WorkoutEvent: Codable, Hashable, Sendable {
    /// `rir`: reps in reserve, from "felt easy" (3) to "to failure" (0); nil when not said.
    case set(exerciseId: String, setNo: Int, reps: Int, weight: Double?, rir: Int? = nil, at: Date)
    case run(zone: String, distanceMi: Double, targetMph: Double?, actualMph: Double?, seconds: Int, at: Date)
    case skip(itemId: String, exerciseId: String?, at: Date)
    case swap(itemId: String, from: String, to: String, at: Date)
    case note(String, at: Date)
}

/// The session engine: the downloaded plan as a state machine. Pure: every call takes the time,
/// and returns the events to queue. Pausing stops every clock, so all timing is in "active" seconds.
struct Workout: Codable, Sendable {
    struct LoggedSet: Codable, Hashable, Sendable {
        var exerciseId: String
        var name: String
        var reps: Int
        var weight: Double?
    }

    let sessionId: UUID
    let planId: String
    let focus: String
    let plannedMinutes: Int
    /// The travel profile's name when the session was built away from home; nil at home.
    let travel: String?
    /// What a workout saved from Claude is called.
    var name: String?
    private(set) var cards: [Card]
    private(set) var index = 0
    let startedAt: Date
    private(set) var pausedAt: Date?
    private(set) var pausedSeconds: Double = 0
    private(set) var finishedAt: Date?
    private(set) var sets: [LoggedSet] = []
    private(set) var runMiles: Double = 0
    /// Bike and bodyweight intervals done, in seconds (optional so a workout saved before travel mode still loads).
    private(set) var intervalSeconds: Double?

    /// What the left side did, until the right side is done and the set is logged (optional for older saved workouts).
    struct HalfSet: Codable, Hashable, Sendable {
        var card: Card
        var reps: Int
        var weight: Double?
        var rir: Int?
    }
    private(set) var leftHalf: HalfSet?
    /// An exact session (optional for older saved workouts): every card runs by the clock.
    let exact: Bool?
    /// A set whose time ran out before its reps were said. They can be until the next lift starts.
    private(set) var unlogged: Card?
    var isExact: Bool { exact == true }

    // The current card's clock, in active seconds; nil until it starts.
    private(set) var clockStart: Double?
    private(set) var extraSeconds: Double = 0  // "thirty more seconds"
    // A run: the speed now, and the miles covered before the last speed change.
    private(set) var mph: Double?
    private(set) var coveredBefore: Double = 0
    private(set) var speedSince: Double = 0

    init(sessionId: UUID, planId: String, plan: PlanShape, startedAt: Date, travel: String? = nil,
         name: String? = nil) {
        self.sessionId = sessionId
        self.planId = planId
        self.travel = travel
        self.name = name
        self.focus = plan.focus
        self.plannedMinutes = plan.minutes
        self.cards = Card.cards(from: plan)
        self.exact = plan.exact ? true : nil
        self.startedAt = startedAt
        enter(at: 0, now: startedAt)
    }

    var current: Card? { cards.indices.contains(index) ? cards[index] : nil }
    var isFinished: Bool { finishedAt != nil || current == nil }
    /// Ended by hand within five minutes: more likely a mistake than a workout, so the summary offers to discard it.
    var isBarelyStarted: Bool { current != nil && finishedAt.map { active(at: $0) < 5 * 60 } ?? false }
    var isPaused: Bool { pausedAt != nil }
    var isRunning: Bool { clockStart != nil }
    /// The next move after this one, leaving out rests.
    var upNext: Card? { cards.dropFirst(index + 1).first { $0.kind != .rest } }
    var cardsLeft: Int { max(0, cards.count - index) }

    func active(at now: Date) -> Double {
        let end = finishedAt ?? now
        return end.timeIntervalSince(startedAt) - pausedSeconds - (pausedAt.map { end.timeIntervalSince($0) } ?? 0)
    }

    func timeLeft(at now: Date) -> Double {
        guard isExact else { return max(0, Double(plannedMinutes * 60) - active(at: now)) }
        return (remaining(at: now) ?? 0) + cards.dropFirst(index + 1).reduce(0) { $0 + $1.plannedSeconds }
    }

    /// Seconds left on the current card's clock, or nil if it has none or hasn't started.
    func remaining(at now: Date) -> Double? {
        guard let card = current, card.isTimed, let start = clockStart else { return nil }
        let elapsed = active(at: now) - start
        if card.kind == .run, !card.isPaced, let distance = card.distanceMi, let mph, mph > 0 {
            let left = distance - covered(at: now)
            return max(0, left / mph * 3600)
        }
        return max(0, card.plannedSeconds + extraSeconds - elapsed)
    }

    func covered(at now: Date) -> Double {
        guard let mph else { return coveredBefore }
        return coveredBefore + (active(at: now) - speedSince) / 3600 * mph
    }

    var totalWeight: Double { sets.reduce(0) { $0 + Double($1.reps) * ($1.weight ?? 0) } }

    // MARK: Commands

    /// Moves the clocks on: a finished rest, hold, stretch or run ends by itself.
    mutating func tick(at now: Date) -> [WorkoutEvent] {
        guard isExact else {
            guard !isPaused, !isFinished, let left = remaining(at: now), left <= 0 else { return [] }
            return complete(at: now, early: false)
        }
        // Each card ends when it was due, not when the phone noticed, so the session stays exact. After a while
        // asleep that can be several cards.
        var events: [WorkoutEvent] = []
        while !isPaused, !isFinished, let card = current, let start = clockStart {
            let over = active(at: now) - start - card.plannedSeconds - extraSeconds
            guard over >= 0 else { break }
            let due = now.addingTimeInterval(-over)
            // Closed until after the end: nobody was following, so it waits where it was.
            if over > cards.dropFirst(index + 1).reduce(60, { $0 + $1.plannedSeconds }) { pause(at: due); break }
            events += complete(at: due, early: false)
            if card.logsReps { unlogged = card }
        }
        return events
    }

    /// Logs a set of the current lift and moves on.
    mutating func done(reps: Int, weight: Double?, rir: Int? = nil, at now: Date) -> [WorkoutEvent] {
        guard let card = current, !isFinished else { return [] }
        if card.isPaced, !card.logsReps {
            guard let late = unlogged, let exercise = late.exerciseId else { return next(at: now) }
            unlogged = nil
            for i in cards.indices where i > index && late.sameMove(cards[i]) { cards[i].weight = weight }
            return [log(exercise, late, reps: reps, weight: weight, rir: rir, at: now)]
        }
        guard card.kind == .lift, let exercise = card.exerciseId else { return next(at: now) }
        // Later sets of this move start from what you just did.
        for i in cards.indices where i > index && card.sameMove(cards[i]) { cards[i].weight = weight }
        if card.side == .left {
            leftHalf = HalfSet(card: card, reps: reps, weight: weight, rir: rir)
            advance(at: now)
            return []
        }
        // Both sides are one set, at the weaker side's reps and weight: what the next weights are worked out from.
        var (reps, weight, rir) = (reps, weight, rir)
        if card.side == .right, let left = leftHalf {
            reps = min(reps, left.reps)
            if let a = weight, let b = left.weight { weight = min(a, b) } else { weight = weight ?? left.weight }
            if let a = rir, let b = left.rir { rir = min(a, b) } else { rir = rir ?? left.rir }
        }
        leftHalf = nil
        // Done before the clock: what's left goes to the rest after it.
        let early = card.isPaced ? remaining(at: now) ?? 0 : 0
        advance(at: now)
        if current != nil { extraSeconds += early }
        return [log(exercise, card, reps: reps, weight: weight, rir: rir, at: now)]
    }

    private mutating func log(_ exercise: String, _ card: Card, reps: Int, weight: Double?, rir: Int?, at now: Date) -> WorkoutEvent {
        sets.append(LoggedSet(exerciseId: exercise, name: card.name, reps: reps, weight: weight))
        return .set(exerciseId: exercise, setNo: card.setNo, reps: reps, weight: weight, rir: rir, at: now)
    }

    /// The left side is done and the right won't be (skipped, swapped, ended): it still counts as the set.
    private mutating func logLeftHalf(at now: Date) -> [WorkoutEvent] {
        guard let left = leftHalf, let exercise = left.card.exerciseId else { return [] }
        leftHalf = nil
        return [log(exercise, left.card, reps: left.reps, weight: left.weight, rir: left.rir, at: now)]
    }

    /// Ends the current card: a run logs what was covered, a lift moves on without a set.
    mutating func next(at now: Date) -> [WorkoutEvent] {
        guard current != nil, !isFinished else { return [] }
        return complete(at: now, early: true)
    }

    mutating func startClock(at now: Date) {
        guard let card = current, card.isTimed, clockStart == nil, !isPaused else { return }
        clockStart = active(at: now)
        if card.kind == .run {
            (mph, coveredBefore, speedSince) = (card.targetMph, 0, active(at: now))
        }
    }

    /// "I'm at seven eight": the run carries on from what's covered at the new speed.
    mutating func setSpeed(_ newMph: Double, at now: Date) {
        guard let card = current, card.onTreadmill, clockStart != nil, newMph > 0 else { return }
        coveredBefore = covered(at: now)
        speedSince = active(at: now)
        mph = (newMph * 10).rounded() / 10
    }

    mutating func moreRest(_ seconds: Double, at now: Date) {
        guard let card = current, card.isTimed, card.kind != .run else { return }
        if clockStart == nil { startClock(at: now) }
        extraSeconds += seconds
    }

    /// Skips the current move for the rest of its part.
    mutating func skip(at now: Date) -> [WorkoutEvent] {
        guard let card = current, !isFinished else { return [] }
        let half = logLeftHalf(at: now)
        cards = cards.enumerated().filter { $0.offset < index || !card.sameMove($0.element) }.map(\.element)
        enter(at: index, now: now)
        return half + [.skip(itemId: card.itemId, exerciseId: card.exerciseId, at: now)]
    }

    /// Changes the current move, and its later sets, to another from the same slot.
    mutating func swap(to choice: SwapChoice, at now: Date) -> [WorkoutEvent] {
        guard let card = current, let from = card.exerciseId, !isFinished else { return [] }
        let name = card.getsReady ? String(card.name.dropFirst(Card.next.count)) : card.name
        let others = card.swapOptions.filter { $0 != choice } + [SwapChoice(exerciseId: from, name: name)]
        let half = logLeftHalf(at: now)
        // One card per set again, then split (or not) as the new move needs.
        var seen = Set<[Int]>()
        cards = Array(cards[..<index]) + cards[index...].flatMap { old -> [Card] in
            guard card.sameMove(old) else { return [old] }
            if old.isPaced {
                var new = old
                (new.exerciseId, new.cue, new.weight, new.swapOptions) = (choice.exerciseId, nil, nil, others)
                new.name = old.getsReady ? Card.next + choice.name : choice.name
                return [new]
            }
            guard seen.insert([old.round, old.setNo]).inserted else { return [] }
            var new = old
            new.exerciseId = choice.exerciseId
            new.name = choice.name
            new.cue = nil
            new.weight = nil  // no suggestion for a move the planner didn't pick
            new.swapOptions = others
            return new.bySide
        }
        return half + [.swap(itemId: card.itemId, from: from, to: choice.exerciseId, at: now)]
    }

    /// "Make today shorter": one cut in the planner's order (docs/PLAN.md): the finisher, then the
    /// circuit's last round, then the last set of each strength lift. Never the card you're on or before.
    /// Returns what went, for the coach to say; nil when there's nothing left to cut.
    mutating func shorten(at now: Date) -> String? {
        let ahead = Set(cards.indices.filter { $0 > index })
        guard !ahead.isEmpty else { return nil }
        func drop(_ doomed: Set<Int>) {
            cards = cards.enumerated().filter { !doomed.contains($0.offset) }.map(\.element)
        }

        let finisher = ahead.filter { cards[$0].partKind == "finisher" }
        if !finisher.isEmpty {
            drop(finisher)
            return "the finisher"
        }

        // The last circuit with a round still to start.
        for part in Set(ahead.map { cards[$0].part }).sorted().reversed() {
            let inPart = cards.indices.filter { cards[$0].part == part }
            guard cards[inPart[0]].partKind == "circuit", let last = inPart.map({ cards[$0].round }).max(), last > 1 else { continue }
            let roundNow = current?.part == part ? current!.round : 0
            guard last > roundNow else { continue }
            var doomed = Set(inPart.filter { cards[$0].round == last })
            // The rest between rounds goes with the round it led into.
            if let rest = inPart.last(where: { cards[$0].round == last - 1 }), cards[rest].kind == .rest, ahead.contains(rest) {
                doomed.insert(rest)
            }
            drop(doomed)
            for i in cards.indices where cards[i].part == part {
                cards[i].rounds = last - 1
                if cards[i].sets == last { cards[i].sets = last - 1 }
            }
            return "a round of the circuit"
        }

        // Strength: each group (main lift, its pair, its rest) loses its last set, if that set hasn't started.
        var doomed = Set<Int>()
        var changed = Set<String>()
        let groups = Set(cards.indices.compactMap { i in cards[i].group.map { "\(cards[i].part).\($0)" } })
        for key in groups {
            let inGroup = cards.indices.filter { cards[$0].group.map { "\(cards[$0].part).\($0)" } == key }
            guard let last = inGroup.map({ cards[$0].setNo }).max(), last > 1 else { continue }
            let lastSet = inGroup.filter { cards[$0].setNo == last }
            guard lastSet.allSatisfy(ahead.contains) else { continue }
            doomed.formUnion(lastSet)
            // A group's final set has no rest after it when it ends the part, so the set before loses its rest.
            if !lastSet.contains(where: { cards[$0].kind == .rest }),
               let rest = inGroup.last(where: { cards[$0].setNo == last - 1 && cards[$0].kind == .rest }), ahead.contains(rest) {
                doomed.insert(rest)
            }
            changed.insert(key)
        }
        guard !doomed.isEmpty else { return nil }
        drop(doomed)
        for i in cards.indices {
            if let g = cards[i].group, changed.contains("\(cards[i].part).\(g)") { cards[i].sets -= 1 }
        }
        return "a set of each lift"
    }

    mutating func pause(at now: Date) {
        guard pausedAt == nil, !isFinished else { return }
        pausedAt = now
    }

    mutating func resume(at now: Date) {
        guard let pausedAt else { return }
        pausedSeconds += now.timeIntervalSince(pausedAt)
        self.pausedAt = nil
    }

    func note(_ text: String, at now: Date) -> [WorkoutEvent] {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? [] : [.note(text, at: now)]
    }

    /// Ends the workout. A run in progress is logged as far as it got.
    mutating func end(at now: Date) -> [WorkoutEvent] {
        guard finishedAt == nil else { return [] }
        resume(at: now)
        var events: [WorkoutEvent] = []
        if current?.kind == .run, clockStart != nil { events = runEvent(at: now, early: true) }
        events += logLeftHalf(at: now)
        finishedAt = now
        return events
    }

    // MARK: Moving between cards

    private mutating func complete(at now: Date, early: Bool) -> [WorkoutEvent] {
        var events: [WorkoutEvent] = []
        if current?.kind == .run, clockStart != nil { events = runEvent(at: now, early: early) }
        events += logLeftHalf(at: now)
        advance(at: now)
        return events
    }

    private mutating func runEvent(at now: Date, early: Bool) -> [WorkoutEvent] {
        guard let card = current, let start = clockStart else { return [] }
        let planned = card.distanceMi ?? 0
        let miles = card.isPaced ? (card.onTreadmill ? covered(at: now) : 0) : early ? min(planned, covered(at: now)) : planned
        let rounded = (miles * 100).rounded() / 100
        let seconds = (active(at: now) - start).rounded()
        runMiles += rounded
        if !card.onTreadmill { intervalSeconds = (intervalSeconds ?? 0) + seconds }
        // Bike and bodyweight intervals log as runs with distance 0 and no speed (docs/DESIGN.md, "Travel mode").
        return [.run(zone: card.zone ?? "easy", distanceMi: rounded, targetMph: card.onTreadmill ? card.targetMph : nil,
                     actualMph: card.onTreadmill ? mph : nil, seconds: Int(seconds), at: now)]
    }

    private mutating func advance(at now: Date) {
        enter(at: index + 1, now: now)
    }

    /// Rests and stretches start by themselves; runs and holds wait for a tap, except a run straight
    /// after a run (a walk, then an easy jog), since you're already on the treadmill or the bike.
    private mutating func enter(at newIndex: Int, now: Date) {
        let previous = cards.indices.contains(newIndex - 1) && newIndex == index + 1 ? cards[newIndex - 1] : nil
        index = newIndex
        (clockStart, extraSeconds, mph, coveredBefore, speedSince) = (nil, 0, nil, 0, 0)
        guard let card = current else {
            if isExact { finishedAt = now }
            return
        }
        if card.kind == .lift { unlogged = nil }
        guard card.isTimed else { return }
        let alreadyGoing = card.kind == .run && previous?.kind == .run
        guard !card.waitsForStart || alreadyGoing else { return }
        clockStart = active(at: now)
        if card.kind == .run { (mph, speedSince) = (card.targetMph, active(at: now)) }
    }
}
