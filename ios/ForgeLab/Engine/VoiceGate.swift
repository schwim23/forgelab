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
        guard route.isPhone, mode == .wakeWord else { return .command(text) }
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
        return .ignored
    }

    /// Whether the mic should feed silence now.
    func muted(speaking: Bool, holding: Bool, route: VoiceRoute, mode: ListenMode, at now: Date) -> Bool {
        if speaking { return true }
        if let until = spokeUntil, now < until { return true }
        if route.isPhone, mode == .hold, !holding {
            guard let released = releasedAt else { return true }
            return now.timeIntervalSince(released) > Self.holdTail
        }
        return false
    }

    mutating func finishedSpeaking(route: VoiceRoute, at now: Date) {
        spokeUntil = now.addingTimeInterval(route.isPhone ? Self.echoTail.phone : Self.echoTail.headset)
    }

    /// The words after "coach" ("hey coach", "okay coach", "couch", as it's sometimes heard), or nil
    /// when the line doesn't start with it.
    static func afterWakeWord(_ text: String) -> String? {
        let words = text.split(whereSeparator: { $0 == " " })
        var i = 0
        func bare(_ s: Substring) -> String { s.lowercased().trimmingCharacters(in: .punctuationCharacters) }
        while i < words.count, ["hey", "ok", "okay", "yo"].contains(bare(words[i])) { i += 1 }
        guard i < words.count, ["coach", "couch", "coach's", "coaches"].contains(bare(words[i])) else { return nil }
        return words[(i + 1)...].joined(separator: " ").trimmingCharacters(in: .whitespaces.union(.punctuationCharacters))
    }
}
