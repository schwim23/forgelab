import Foundation

/// What you said, as a command (docs/PLAN.md, "Voice through AirPods"). The grammar is a plain parser,
/// so it answers in a millisecond and never guesses: anything it can't place is `.unknown`.
enum VoiceCommand: Equatable, Sendable {
    /// Log the set. Nil reps or weight mean "as suggested"; `rir` is reps in reserve from "felt easy" (3) to "failure" (0).
    case done(reps: Int?, weight: Double?, rir: Int?)
    case next, skip, swap
    /// "First one" (1) or "second one" (2), after a swap was offered.
    case pick(Int)
    case rest
    case moreRest(seconds: Int)
    case pause, resume, start
    case speed(mph: Double)
    case status, whatsNext, howManyLeft
    case shorter
    case note(String)
    case end
    case unknown

    /// A short fixed form, for the phrase table: "done reps=10 weight=50", "speed 7.8".
    var key: String {
        switch self {
        case let .done(reps, weight, rir):
            return (["done"] + [reps.map { "reps=\($0)" }, weight.map { "weight=\(VoiceNumbers.text($0))" }, rir.map { "rir=\($0)" }]
                .compactMap { $0 }).joined(separator: " ")
        case .next: return "next"
        case .skip: return "skip"
        case .swap: return "swap"
        case .pick(let n): return "pick \(n)"
        case .rest: return "rest"
        case .moreRest(let s): return "more \(s)"
        case .pause: return "pause"
        case .resume: return "resume"
        case .start: return "start"
        case .speed(let mph): return "speed \(VoiceNumbers.text(mph))"
        case .status: return "status"
        case .whatsNext: return "whats-next"
        case .howManyLeft: return "left"
        case .shorter: return "shorter"
        case .note(let text): return "note \(text)"
        case .end: return "end"
        case .unknown: return "unknown"
        }
    }
}

enum VoiceGrammar {
    static func parse(_ said: String) -> VoiceCommand {
        let original = said.trimmingCharacters(in: .whitespacesAndNewlines)
        var words = tokens(original)
        // "Coach, …", "okay …", "um …" in front change nothing.
        while let first = words.first, ["coach", "okay", "ok", "um", "uh", "hey", "so", "alright", "please"].contains(first) {
            words.removeFirst()
        }
        while let last = words.last, ["please", "thanks", "thank", "you", "coach"].contains(last) { words.removeLast() }
        guard !words.isEmpty else { return .unknown }
        let text = words.joined(separator: " ")
        func has(_ phrases: String...) -> Bool { phrases.contains { text == $0 || text.hasPrefix($0 + " ") || text.contains(" " + $0 + " ") || text.hasSuffix(" " + $0) } }
        func starts(_ phrases: String...) -> Bool { phrases.contains { text == $0 || text.hasPrefix($0 + " ") } }

        // Notes first, so "note: knee hurts on the next one" isn't read as "next".
        if words[0] == "note" || starts("make a note", "add a note", "write down") {
            let body = words.drop { ["note", "make", "a", "add", "write", "down", "that"].contains($0) }
            let note = noteText(original, dropping: words.count - body.count)
            return note.isEmpty ? .unknown : .note(note)
        }
        if bodyComplaint(words) { return .note(cleanNote(original)) }

        if has("end workout", "end the workout", "end session", "end the session", "finish workout", "finish the workout",
               "stop workout", "stop the workout", "done for today", "done for the day", "that's it for today", "thats it for today",
               "workout over", "call it a day") { return .end }
        if has("shorter", "cut it short", "short on time", "cut something", "shorten", "less time", "running out of time") { return .shorter }
        if has("how am i doing", "how'm i doing", "how im doing", "how's it going", "hows it going", "how is it going", "status",
               "how am i", "what's my heart rate", "whats my heart rate", "heart rate") { return .status }
        if has("what's next", "whats next", "what is next", "what's up next", "whats up next", "what comes next", "what's after this",
               "whats after this", "what is after this") { return .whatsNext }
        if has("how many left", "how many more", "how many rounds", "how many sets", "how much left", "how much time",
               "how long left", "time left", "how much longer", "how many to go") { return .howManyLeft }

        // More rest: "thirty more seconds", "another minute", "more rest", "add twenty seconds".
        if has("more seconds", "more rest", "more time", "another minute", "one more minute", "extra rest", "more minute", "minute more",
               "seconds more", "extend rest", "extend the rest") || (words.contains("more") || words.contains("add") || words.contains("another")) && (words.contains("seconds") || words.contains("second") || words.contains("minute") || words.contains("minutes")) {
            if words.contains("minute") || words.contains("minutes") {
                let n = firstNumber(words, mode: .count).map { Int($0) } ?? 1
                return .moreRest(seconds: max(1, n) * 60)
            }
            let n = firstNumber(words, mode: .count).map { Int($0) } ?? 30
            return .moreRest(seconds: n > 0 && n <= 300 ? n : 30)
        }

        if starts("first one", "the first one", "the first", "first", "option one", "option 1", "number one", "number 1", "one please")
            || text == "the first option" { return .pick(1) }
        if starts("second one", "the second one", "the second", "second", "option two", "option 2", "number two", "number 2", "the other one",
                  "other one") || text == "the second option" { return .pick(2) }

        if has("swap", "swap this", "swap it", "switch", "switch it", "something else", "different move", "different exercise",
               "change this", "change it", "replace this", "replace it") { return .swap }
        if has("skip", "skip this", "skip it", "skip that") { return .skip }

        // Speed: "I'm at seven eight", "speed seven point five", "at 7.8 mph", "going eight".
        if let mph = speed(words) { return .speed(mph: mph) }

        if has("pause", "hold on", "hold up", "wait", "give me a second", "give me a minute", "one second", "stop the clock", "stop the timer")
            || ["stop", "paused", "paws", "pose"].contains(text) { return .pause }  // the last two: how "pause" can be heard
        if has("resume", "unpause", "continue", "keep going", "i'm back", "im back", "back to it", "carry on") { return .resume }
        if text == "rest" || has("rest now", "take a rest", "resting", "start rest", "start the rest", "rest time") { return .rest }
        if has("start the run", "start run", "start running", "start the interval", "start the timer", "start the clock", "start the hold",
               "start", "begin", "go", "let's go", "lets go", "ready", "i'm ready", "im ready", "starting", "i'm on", "im on")
            && !has("start over") { return .start }
        if has("next", "next one", "move on", "moving on", "next move", "next exercise", "next set", "carry on to the next") || ["necks", "nex"].contains(text) { return .next }
        if text == "rest" || has("rest now", "take a rest", "resting", "start rest", "start the rest", "rest time") { return .rest }

        return doneCommand(words) ?? .unknown
    }

    // MARK: Logging a set

    private static let doneWords: Set = ["done", "got", "finished", "finish", "complete", "completed", "logged", "log", "that's", "thats", "set", "it", "that"]

    /// "Done", "ten at fifty", "eight reps at fifty five pounds", "twelve, felt easy", "done, eight with forty".
    private static func doneCommand(_ words: [String]) -> VoiceCommand? {
        let rir = feel(words)
        let isDone = words.contains { ["done", "finished", "complete", "completed", "logged"].contains($0) }
            || words.starts(with: ["got", "it"]) || words.starts(with: ["thats", "it"]) || words.starts(with: ["that's", "it"])
        var w = words
        // "done that one", "this one": not a rep count.
        if let i = w.firstIndex(where: { $0 == "one" }), i > 0, ["that", "this"].contains(w[i - 1]) { w.removeSubrange((i - 1)...i) }
        // "eight to failure"
        if let i = w.firstIndex(of: "failure"), i > 0, w[i - 1] == "to" { w.remove(at: i - 1) }
        // "left side done", "ten on the right": the card knows which side it is.
        w.removeAll { ["left", "right", "side", "sides"].contains($0) }
        if w.last == "the" { w.removeLast() }
        if w.last == "on" { w.removeLast() }
        w = w.filter { !fillers.contains($0) }
        w.removeAll { doneWords.contains($0) || feelWords.contains($0) || $0 == "felt" || $0 == "feels" || $0 == "was" || $0 == "too" || $0 == "pretty" || $0 == "very" || $0 == "really" }
        // reps [reps] [at|with weight [pounds]]
        var reps: Int?
        var weight: Double?
        var i = 0
        if let (n, used) = number(Array(w[i...]), mode: .count), n == n.rounded(), n > 0, n <= 100 {
            reps = Int(n)
            i += used
            if i < w.count, ["reps", "rep", "times", "repetitions"].contains(w[i]) { i += 1 }
        }
        if i < w.count, ["at", "with", "@", "for"].contains(w[i]) {
            i += 1
            guard let (n, used) = number(Array(w[i...]), mode: .weight), n > 0, n <= 500 else { return nil }
            weight = n
            i += used
            if i < w.count, ["pounds", "pound", "lbs", "lb", "lb.", "kilos", "each"].contains(w[i]) { i += 1 }
        } else if reps != nil, i < w.count, let (n, used) = number(Array(w[i...]), mode: .weight), n > 0, n <= 500 {
            // "ten fifty" isn't said for a set; but "ten reps fifty pounds" is.
            if i + used < w.count, ["pounds", "pound", "lbs", "lb"].contains(w[i + used]) {
                weight = n
                i += used + 1
            }
        }
        guard i == w.count else { return nil }  // words left over: not a set we understand
        guard isDone || reps != nil || weight != nil || rir != nil else { return nil }
        return .done(reps: reps, weight: weight, rir: rir)
    }

    // Not "a" or "and": they're part of numbers ("a hundred", "fifty two and a half").
    private static let fillers: Set = ["i", "did", "just", "got", "the", "so", "yeah", "yep", "okay", "ok", "um", "uh", "like"]
    private static let feelWords: Set = ["easy", "light", "good", "fine", "solid", "medium", "hard", "tough", "heavy", "failure", "max", "maxed",
                                         "brutal", "moderate", "okay"]

    /// "Felt easy" means three or more in reserve; "hard", one; "failure", none.
    private static func feel(_ words: [String]) -> Int? {
        let text = " " + words.joined(separator: " ") + " "
        if [" failure ", " max ", " maxed ", " couldn't do another ", " couldnt do another ", " nothing left ", " brutal "].contains(where: text.contains) { return 0 }
        if [" hard ", " tough ", " heavy "].contains(where: text.contains) { return 1 }
        if [" easy ", " light "].contains(where: text.contains) { return 3 }
        if [" felt good ", " felt fine ", " felt okay ", " felt ok ", " solid ", " medium ", " moderate "].contains(where: text.contains) { return 2 }
        return nil
    }

    // MARK: Speed

    private static func speed(_ words: [String]) -> Double? {
        let cues: [[String]] = [["i'm", "at"], ["im", "at"], ["i", "am", "at"], ["i'm", "going"], ["im", "going"], ["speed"], ["set", "to"],
                                ["going"], ["running", "at"], ["i'm", "running"], ["im", "running"], ["i'm", "doing"], ["im", "doing"], ["at"],
                                ["speeds"], ["set", "speed", "to"], ["speed", "is"], ["change", "speed", "to"]]
        for cue in cues where words.starts(with: cue) {
            let rest = Array(words.dropFirst(cue.count))
            guard let (mph, used) = number(rest, mode: .speed) else { continue }
            let tail = rest.dropFirst(used).filter { !["mph", "miles", "an", "per", "hour", "now"].contains($0) }
            guard tail.isEmpty, (1.0...15.0).contains(mph) else { continue }
            return mph
        }
        // "seven point eight mph", "7.8 mph"
        if words.last == "mph" || words.suffix(3) == ["miles", "an", "hour"] || words.suffix(3) == ["miles", "per", "hour"] {
            let body = Array(words.prefix { !["mph", "miles"].contains($0) })
            if let (mph, used) = number(body, mode: .speed), used == body.count, (1.0...15.0).contains(mph) { return mph }
        }
        return nil
    }

    // MARK: Notes

    private static let bodyParts: Set = ["shoulder", "shoulders", "knee", "knees", "back", "elbow", "elbows", "wrist", "wrists", "hip", "hips",
                                         "ankle", "ankles", "neck", "hamstring", "hamstrings", "calf", "calves", "groin", "quad", "quads", "foot",
                                         "chest", "pec", "glute", "glutes", "forearm", "forearms", "achilles"]
    private static let complaints: Set = ["tight", "sore", "hurts", "hurt", "hurting", "pain", "painful", "tweaked", "aches", "aching", "achy",
                                          "pinching", "pinches", "twinge", "stiff", "cramping", "cramp", "pulled", "off"]

    private static func bodyComplaint(_ words: [String]) -> Bool {
        words.contains(where: bodyParts.contains) && words.contains(where: complaints.contains)
    }

    private static func noteText(_ original: String, dropping count: Int) -> String {
        var parts = original.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        // Drop the same leading words the token list dropped ("note:", "make a note").
        var dropped = 0
        while dropped < count, !parts.isEmpty {
            let t = tokens(parts[0])
            parts.removeFirst()
            dropped += max(1, t.count)
        }
        return cleanNote(parts.joined(separator: " "))
    }

    private static func cleanNote(_ text: String) -> String {
        var t = text.trimmingCharacters(in: CharacterSet(charactersIn: " .,:;-").union(.whitespaces))
        for prefix in ["coach, ", "coach ", "Coach, ", "Coach "] where t.hasPrefix(prefix) { t.removeFirst(prefix.count) }
        guard let first = t.first else { return "" }
        return first.uppercased() + t.dropFirst()
    }

    // MARK: Words

    /// Lowercased words, punctuation gone except a decimal point inside a number and apostrophes.
    static func tokens(_ text: String) -> [String] {
        var out: [String] = []
        for raw in text.lowercased().folding(options: .diacriticInsensitive, locale: nil).replacingOccurrences(of: "’", with: "'").split(whereSeparator: { $0 == " " || $0 == "-" || $0 == "/" }) {
            var word = String(raw)
            word = word.trimmingCharacters(in: CharacterSet(charactersIn: ".,!?;:\"()"))
            if word.hasSuffix("lbs") && word.count > 3, Double(word.dropLast(3)) != nil { out += [String(word.dropLast(3)), "lbs"]; continue }
            if word.hasSuffix("mph") && word.count > 3, Double(word.dropLast(3)) != nil { out += [String(word.dropLast(3)), "mph"]; continue }
            if word == "@" { out.append("at"); continue }
            if !word.isEmpty { out.append(word) }
        }
        return out
    }

    enum NumberMode { case count, weight, speed }

    static func firstNumber(_ words: [String], mode: NumberMode) -> Double? {
        for i in words.indices { if let (n, _) = number(Array(words[i...]), mode: mode) { return n } }
        return nil
    }

    /// The number at the start of `words`, and how many words it took. Speech engines write numbers
    /// as digits ("55", "7.8", "5 0") or words ("fifty five", "seven point eight", "seven eight",
    /// "one twenty five", "fifty two and a half"); all of them land here.
    static func number(_ words: [String], mode: NumberMode) -> (Double, Int)? {
        guard let first = words.first else { return nil }
        // Digits, possibly a second single digit after ("5 0" is 50; "7 8" at speed is 7.8).
        if let d = Double(first) {
            if words.count > 1, first.count == 1, words[1].count == 1, let second = Double(words[1]) {
                return mode == .speed ? (d + second / 10, 2) : (d * 10 + second, 2)
            }
            var used = 1
            var value = d
            if words.count >= 4, Array(words[1...3]) == ["and", "a", "half"] { value += 0.5; used = 4 }
            else if words.count >= 2, words[1] == "point", words.count >= 3, let tenth = digitValue(words[2]) { value += Double(tenth) / 10; used = 3 }
            return (value, used)
        }
        // Words.
        var i = 0
        guard let (whole, used) = wordNumber(words, mode: mode) else { return nil }
        i = used
        var value = Double(whole)
        if i < words.count, words[i] == "point" || words[i] == "dot" {
            var digits = ""
            var j = i + 1
            while j < words.count, let d = digitValue(words[j]) { digits += String(d); j += 1 }
            if !digits.isEmpty, let frac = Double("0." + digits) { value += frac; i = j }
        } else if words.count >= i + 3, Array(words[i..<(i + 3)]) == ["and", "a", "half"] {
            value += 0.5
            i += 3
        } else if mode == .speed, whole < 20, i < words.count, let tenth = digitValue(words[i]), i + 1 >= words.count || !isTensWord(words[i]) {
            // "seven eight" is 7.8 at the treadmill.
            value += Double(tenth) / 10
            i += 1
        }
        return (value, i)
    }

    private static let units = ["zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
                                "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "a": 1, "won": 1, "to": 2, "too": 2,
                                "for": 4, "ate": 8]
    private static let tens = ["twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90]

    private static func isTensWord(_ w: String) -> Bool { tens[w] != nil }

    private static func digitValue(_ w: String) -> Int? {
        if let n = Int(w), (0...9).contains(n), w.count == 1 { return n }
        if let n = units[w], n <= 9, !["a", "to", "too", "for", "won", "ate"].contains(w) { return n }
        return nil
    }

    /// "fifty five" → 55, "a hundred" → 100, "one twenty five" → 125, "one hundred and five" → 105, "one oh five" → 105.
    private static func wordNumber(_ words: [String], mode: NumberMode) -> (Int, Int)? {
        func small(_ at: Int) -> (Int, Int)? {  // 0 to 99
            guard at < words.count else { return nil }
            if let t = tens[words[at]] {
                if at + 1 < words.count, let u = units[words[at + 1]], (1...9).contains(u), !["a", "to", "too", "for", "won", "ate"].contains(words[at + 1]) {
                    return (t + u, 2)
                }
                if at + 1 < words.count, let u = Int(words[at + 1]), (1...9).contains(u) { return (t + u, 2) }
                return (t, 1)
            }
            if let u = units[words[at]] {
                // Homophones only stand for numbers where nothing else fits: "a hundred", not "a" alone.
                if ["a", "to", "too", "for", "won", "ate"].contains(words[at]) { return nil }
                return (u, 1)
            }
            return nil
        }
        // "a hundred", "one hundred (and) twenty five"
        if words.count >= 2, words[1] == "hundred", ["a", "one", "two", "1", "2"].contains(words[0]) {
            let h = ["two", "2"].contains(words[0]) ? 200 : 100
            var i = 2
            if i < words.count, words[i] == "and" { i += 1 }
            if let (rest, used) = small(i) { return (h + rest, i + used) }
            return (h, 2)
        }
        guard let (first, used) = small(0) else { return nil }
        // "one twenty five" → 125, "one oh five" → 105 (weights only).
        if mode == .weight, (1...2).contains(first), used == 1, words.count > 1 {
            if words[1] == "oh" || words[1] == "o", words.count > 2, let d = digitValue(words[2]) { return (first * 100 + d, 3) }
            if let (rest, more) = small(1), rest >= 10 { return (first * 100 + rest, 1 + more) }
        }
        return (first, used)
    }
}

/// Numbers in the form the coach says and the phrase table writes them.
enum VoiceNumbers {
    /// 50 → "50", 52.5 → "52.5", 7.80 → "7.8".
    static func text(_ value: Double) -> String {
        value.rounded() == value ? String(Int(value)) : String(format: "%g", (value * 100).rounded() / 100)
    }

    private static let speller: NumberFormatter = {
        let f = NumberFormatter()
        f.numberStyle = .spellOut
        f.locale = Locale(identifier: "en_US")
        return f
    }()

    /// 55 → "fifty-five", 52.5 → "fifty-two and a half".
    static func spoken(_ value: Double) -> String {
        let whole = value.rounded(.down)
        let base = speller.string(from: NSNumber(value: Int(whole))) ?? text(whole)
        let frac = value - whole
        if abs(frac - 0.5) < 0.01 { return base + " and a half" }
        if frac > 0.01 { return speed(value) }
        return base
    }

    /// 7.5 → "seven point five", 8 → "eight".
    static func speed(_ value: Double) -> String {
        let tenths = Int((value * 10).rounded())
        let whole = speller.string(from: NSNumber(value: tenths / 10)) ?? "\(tenths / 10)"
        return tenths % 10 == 0 ? whole : "\(whole) point \(speller.string(from: NSNumber(value: tenths % 10)) ?? "\(tenths % 10)")"
    }
}
