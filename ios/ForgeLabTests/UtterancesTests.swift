import Foundation
import Testing
@testable import ForgeLab

@Suite("Acting before the transcriber finalizes")
struct UtterancesTests {
    let t0 = Date(timeIntervalSince1970: 3_000_000)

    @Test func aSettledPartialIsActedOnOnce() {
        var u = Utterances()
        u.partial("Coach", at: t0)
        u.partial("Coach, ten at", at: t0.addingTimeInterval(0.4))
        u.partial("Coach, ten at fifty", at: t0.addingTimeInterval(0.8))
        #expect(u.due(at: t0.addingTimeInterval(1.5)) == nil)  // still changing a moment ago
        #expect(u.due(at: t0.addingTimeInterval(2.0)) == "coach ten at fifty")
        #expect(u.due(at: t0.addingTimeInterval(5)) == nil)
        // The final for the same words, whenever it comes, changes nothing.
        #expect(u.final("Coach, ten at fifty.") == nil)
    }

    @Test func wordsAddedLaterAreTheirOwnLine() {
        var u = Utterances()
        u.partial("coach next", at: t0)
        #expect(u.due(at: t0.addingTimeInterval(1.2)) == "coach next")
        u.partial("coach next coach skip", at: t0.addingTimeInterval(3))
        #expect(u.due(at: t0.addingTimeInterval(4.2)) == "coach skip")
        #expect(u.final("Coach next. Coach skip.") == nil)
    }

    @Test func aFinalBeforeSettlingIsActedOnWhole() {
        var u = Utterances()
        u.partial("coach what's", at: t0)
        #expect(u.final("Coach, what's next?") == "Coach, what's next?")  // the original text, for notes
        #expect(u.due(at: t0.addingTimeInterval(5)) == nil)
    }

    @Test func theRestOfALineAfterAnEarlyAction() {
        var u = Utterances()
        u.partial("coach", at: t0)
        #expect(u.due(at: t0.addingTimeInterval(1.2)) == "coach")  // arms the wake word
        #expect(u.final("Coach, done.") == "done")
    }

    @Test func rewrittenWordsAreNotActedOnAgain() {
        var u = Utterances()
        u.partial("coach ten", at: t0)
        #expect(u.due(at: t0.addingTimeInterval(1.2)) == "coach ten")
        u.partial("couch then", at: t0.addingTimeInterval(1.5))  // the transcriber changed its mind
        #expect(u.due(at: t0.addingTimeInterval(3)) == nil)
    }

    @Test func settledLinesStillGoThroughTheWakeWordAndGrammar() {
        var u = Utterances()
        var gate = VoiceGate()
        u.partial("Coach, twelve at fifty five", at: t0)
        let line = u.due(at: t0.addingTimeInterval(1.2))!
        guard case .command(let rest) = gate.judge(line, route: .phone, mode: .wakeWord, at: t0) else {
            Issue.record("not taken as a command"); return
        }
        #expect(VoiceGrammar.parse(rest) == .done(reps: 12, weight: 55, rir: nil))
    }
}
