import Foundation

/// Turns the transcriber's running text into lines to act on, without waiting for it to finalize.
///
/// SpeechTranscriber marks a line final only after a long pause, which a treadmill or a TV can keep
/// from ever coming. So a partial that has stopped changing for `settle` seconds counts as said.
/// What has been acted on is remembered, so the same words aren't acted on twice: neither when the
/// partial grows ("coach ten at fifty thanks") nor when the final for them arrives.
struct Utterances {
    static let settle: TimeInterval = 1.1

    /// Words of the current, unfinalized line already acted on.
    private(set) var consumed: [String] = []
    /// What's new in the current line, and since when it hasn't changed.
    private(set) var pending: (words: [String], since: Date)?

    mutating func partial(_ text: String, at now: Date) {
        let rest = remainder(Self.words(text))
        guard !rest.isEmpty else { pending = nil; return }
        if pending?.words != rest { pending = (rest, now) }
    }

    /// A settled partial to act on now, if there is one.
    mutating func due(at now: Date) -> String? {
        guard let p = pending, now.timeIntervalSince(p.since) >= Self.settle else { return nil }
        consumed += p.words
        pending = nil
        return p.words.joined(separator: " ")
    }

    /// "Coach, pause", taken as soon as it's there: the control word, with everything up to it acted on.
    mutating func interruption(anywhere: Bool) -> String? {
        guard let p = pending, let i = VoiceGate.interruption(in: p.words, anywhere: anywhere) else { return nil }
        consumed += p.words[...i]
        let rest = Array(p.words[(i + 1)...])
        pending = rest.isEmpty ? nil : (rest, p.since)
        return p.words[i]
    }

    /// The coach has stopped speaking: what's there is its own voice, up to a "coach" someone may have just said.
    mutating func dropEcho() {
        guard let p = pending else { return }
        let keep = p.words.lastIndex(where: VoiceGate.wakeWords.contains) ?? p.words.endIndex
        consumed += p.words[..<keep]
        pending = keep < p.words.endIndex ? (Array(p.words[keep...]), p.since) : nil
    }

    /// The final text for the line: whatever of it hasn't been acted on yet (nil: all of it was).
    mutating func final(_ text: String) -> String? {
        let all = Self.words(text)
        let rest = remainder(all)
        let unchanged = consumed.isEmpty
        consumed = []
        pending = nil
        guard !rest.isEmpty else { return nil }
        return unchanged ? text : rest.joined(separator: " ")
    }

    private func remainder(_ words: [String]) -> [String] {
        // The transcriber sometimes rewrites words it already showed ("ten" → "then"): the first
        // `consumed.count` words are still the ones acted on.
        guard !consumed.isEmpty else { return words }
        return Array(words.dropFirst(consumed.count))
    }

    /// Lowercase words with the punctuation around them gone: "Coach, ten." → ["coach", "ten"].
    static func words(_ text: String) -> [String] {
        text.lowercased().split(whereSeparator: \.isWhitespace)
            .map { $0.trimmingCharacters(in: .punctuationCharacters) }
            .filter { !$0.isEmpty }
    }
}
