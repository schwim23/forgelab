import Foundation

/// Where the coach is listening from: a headset (AirPods, wired) close to your mouth, or the phone's
/// own mic on its stand, which also hears the TV, the treadmill and the coach itself.
enum VoiceRoute: Equatable, Sendable {
    case headset(String)
    case phone

    var isPhone: Bool { self == .phone }

    /// Anything that isn't the phone's own mic counts as a headset.
    static func from(inputPorts: [(type: String, name: String)]) -> VoiceRoute {
        guard let first = inputPorts.first else { return .phone }
        return first.type == "MicrophoneBuiltIn" ? .phone : .headset(first.name)
    }
}

/// How the coach listens through the phone's own mic. With a headset it always just listens.
enum ListenMode: String, CaseIterable, Identifiable, Sendable {
    /// "Coach, ten at fifty": a command needs the word "coach" first, so the TV can't give one.
    case wakeWord
    /// Hold the mic button on the Workout screen while you talk.
    case hold
    /// Everything it hears, as with AirPods.
    case always

    var id: String { rawValue }

    static var current: ListenMode {
        UserDefaults.standard.string(forKey: "speakerListen").flatMap(ListenMode.init(rawValue:)) ?? .wakeWord
    }

    var title: String {
        switch self {
        case .wakeWord: "Say “Coach” first"
        case .hold: "Hold the mic to talk"
        case .always: "Always listen"
        }
    }

    var hint: String {
        switch self {
        case .wakeWord: "say “Coach” first"
        case .hold: "hold the mic to talk"
        case .always: "listening"
        }
    }
}

/// Decides which heard lines are meant for the coach, and when the mic should be shut.
struct VoiceGate {
    /// After "Coach" on its own, the next line counts without it.
    var armedUntil: Date?
    /// When the coach last stopped talking; the phone's mic stays shut a moment after, so it doesn't
    /// catch its own voice off the walls.
    var spokeUntil: Date?
    var releasedAt: Date?

    static let armedFor: TimeInterval = 8
    static let echoTail = (phone: 0.8, headset: 0.15)
    static let holdTail: TimeInterval = 1.0

    enum Verdict: Equatable { case command(String), armed, ignored }

    mutating func judge(_ text: String, route: VoiceRoute, mode: ListenMode, at now: Date) -> Verdict {
        guard route.isPhone, mode == .wakeWord else { return Self.afterWakeWord(text) == "" ? .armed : .command(text) }
        if let rest = Self.afterWakeWord(text) {
            if rest.isEmpty {
                armedUntil = now.addingTimeInterval(Self.armedFor)
                return .armed
            }
            armedUntil = nil
            return .command(rest)
        }
        if let until = armedUntil, now <= until {
            armedUntil = nil
            return .command(text)
        }
        // The room talked first, in the same line: "… and that's the game, coach, pause".
        if let word = Self.control(atTheEndOf: Utterances.words(text)) { return .command(word) }
        return .ignored
    }

    /// Whether the mic stays open while the coach speaks, for "coach, pause" over it (`interruption`). Not when the phone
    /// takes every line as a command: it would take its own.
    static func hearsOverItself(route: VoiceRoute, mode: ListenMode) -> Bool { !route.isPhone || mode == .wakeWord }

    /// While the coach speaks and just after, what's heard is mostly the coach: only "coach" and a control word count.
    func overItself(speaking: Bool, at now: Date) -> Bool { speaking || spokeUntil.map { now < $0 } == true }

    /// Whether the mic should feed silence now.
    func muted(speaking: Bool, holding: Bool, route: VoiceRoute, mode: ListenMode, at now: Date) -> Bool {
        if overItself(speaking: speaking, at: now), !Self.hearsOverItself(route: route, mode: mode) { return true }
        if route.isPhone, mode == .hold, !holding {
            guard let released = releasedAt else { return true }
            return now.timeIntervalSince(released) > Self.holdTail
        }
        return false
    }

    mutating func finishedSpeaking(route: VoiceRoute, at now: Date) {
        spokeUntil = now.addingTimeInterval(route.isPhone ? Self.echoTail.phone : Self.echoTail.headset)
    }

    static let wakeWords: Set = ["coach", "couch", "coach's", "coaches"]
    /// Commands clear from one word, so they needn't wait for the end of the line.
    static let controls: Set = ["pause", "paws", "paused", "resume", "next", "skip"]
    private static let afterControl: Set = ["set", "one", "move", "exercise", "it", "this", "that", "please", "now"]

    /// "Coach" straight before a control word: where the control word is. Anywhere in the line, or only at its start.
    static func interruption(in words: [String], anywhere: Bool) -> Int? {
        let at = words.indices.dropFirst().last {
            controls.contains(plain(words[$0])) && wakeWords.contains(words[$0 - 1])
        }
        guard let at, anywhere || at == 1 || ["hey", "ok", "okay", "yo"].contains(words[0]) && at == 2 else { return nil }
        return at
    }

    /// The same, with nothing after it but "set" or "please": somebody talking about a coach goes on.
    static func control(atTheEndOf words: [String]) -> String? {
        guard let at = interruption(in: words, anywhere: true), words[(at + 1)...].allSatisfy(afterControl.contains) else { return nil }
        return words[at]
    }

    private static func plain(_ word: String) -> String { word.folding(options: .diacriticInsensitive, locale: nil) }  // "résumé"

    /// The words after "coach" ("hey coach", "okay coach", "couch", as it's sometimes heard), or nil
    /// when the line doesn't start with it.
    static func afterWakeWord(_ text: String) -> String? {
        let words = text.split(whereSeparator: { $0 == " " })
        var i = 0
        func bare(_ s: Substring) -> String { s.lowercased().trimmingCharacters(in: .punctuationCharacters) }
        while i < words.count, ["hey", "ok", "okay", "yo"].contains(bare(words[i])) { i += 1 }
        guard i < words.count, wakeWords.contains(bare(words[i])) else { return nil }
        return words[(i + 1)...].joined(separator: " ").trimmingCharacters(in: .whitespaces.union(.punctuationCharacters))
    }
}
