import Foundation
import Testing
@testable import ForgeLab

@Suite("Voice without AirPods")
struct VoiceGateTests {
    let t0 = Date(timeIntervalSince1970: 1_000_000)
    let airpods = VoiceRoute.headset("AirPods Pro")

    @Test func routeFromPorts() {
        #expect(VoiceRoute.from(inputPorts: [(type: "MicrophoneBuiltIn", name: "iPhone Microphone")]) == .phone)
        #expect(VoiceRoute.from(inputPorts: [(type: "BluetoothHFP", name: "AirPods Pro")]) == .headset("AirPods Pro"))
        #expect(VoiceRoute.from(inputPorts: [(type: "MicrophoneWired", name: "Headset")]) == .headset("Headset"))
        #expect(VoiceRoute.from(inputPorts: []) == .phone)
    }

    @Test func wakeWord() {
        #expect(VoiceGate.afterWakeWord("Coach, ten at fifty.") == "ten at fifty")
        #expect(VoiceGate.afterWakeWord("hey coach what's next") == "what's next")
        #expect(VoiceGate.afterWakeWord("Okay coach. Done") == "Done")
        #expect(VoiceGate.afterWakeWord("Couch skip") == "skip")
        #expect(VoiceGate.afterWakeWord("Coach.") == "")
        #expect(VoiceGate.afterWakeWord("ten at fifty") == nil)
        #expect(VoiceGate.afterWakeWord("the coach said skip") == nil)
    }

    @Test func headsetHearsEverything() {
        var gate = VoiceGate()
        #expect(gate.judge("ten at fifty", route: airpods, mode: .wakeWord, at: t0) == .command("ten at fifty"))
    }

    @Test func phoneNeedsCoachFirst() {
        var gate = VoiceGate()
        #expect(gate.judge("we're done here, let's go", route: .phone, mode: .wakeWord, at: t0) == .ignored)
        #expect(gate.judge("Coach, ten at fifty", route: .phone, mode: .wakeWord, at: t0) == .command("ten at fifty"))
        #expect(VoiceGrammar.parse("ten at fifty") == .done(reps: 10, weight: 50, rir: nil))
    }

    @Test func coachAloneArmsTheNextLine() {
        var gate = VoiceGate()
        #expect(gate.judge("Coach.", route: .phone, mode: .wakeWord, at: t0) == .armed)
        #expect(gate.judge("skip", route: .phone, mode: .wakeWord, at: t0.addingTimeInterval(3)) == .command("skip"))
        // Used once: the line after that needs "coach" again.
        #expect(gate.judge("skip", route: .phone, mode: .wakeWord, at: t0.addingTimeInterval(4)) == .ignored)
        // And it runs out.
        #expect(gate.judge("coach", route: .phone, mode: .wakeWord, at: t0) == .armed)
        #expect(gate.judge("next", route: .phone, mode: .wakeWord, at: t0.addingTimeInterval(VoiceGate.armedFor + 1)) == .ignored)
    }

    @Test func otherModesTakeEverything() {
        var gate = VoiceGate()
        #expect(gate.judge("next", route: .phone, mode: .always, at: t0) == .command("next"))
        #expect(gate.judge("next", route: .phone, mode: .hold, at: t0) == .command("next"))
    }

    @Test func micShutWhileAndJustAfterSpeaking() {
        var gate = VoiceGate()
        #expect(gate.muted(speaking: true, holding: false, route: .phone, mode: .always, at: t0))
        gate.finishedSpeaking(route: .phone, at: t0)
        #expect(gate.muted(speaking: false, holding: false, route: .phone, mode: .always, at: t0.addingTimeInterval(0.5)))
        #expect(!gate.muted(speaking: false, holding: false, route: .phone, mode: .always, at: t0.addingTimeInterval(1)))
        // A headset hardly echoes: a much shorter pause.
        gate.finishedSpeaking(route: airpods, at: t0)
        #expect(!gate.muted(speaking: false, holding: false, route: airpods, mode: .always, at: t0.addingTimeInterval(0.3)))
    }

    @Test func holdToTalk() {
        var gate = VoiceGate()
        #expect(gate.muted(speaking: false, holding: false, route: .phone, mode: .hold, at: t0))
        #expect(!gate.muted(speaking: false, holding: true, route: .phone, mode: .hold, at: t0))
        // Let go: a moment more, so the end of the line is heard.
        gate.releasedAt = t0
        #expect(!gate.muted(speaking: false, holding: false, route: .phone, mode: .hold, at: t0.addingTimeInterval(0.5)))
        #expect(gate.muted(speaking: false, holding: false, route: .phone, mode: .hold, at: t0.addingTimeInterval(1.5)))
        // With AirPods in, hold mode doesn't apply.
        #expect(!gate.muted(speaking: false, holding: false, route: airpods, mode: .hold, at: t0))
    }

    @Test func modeSetting() {
        let d = UserDefaults.standard
        let old = d.object(forKey: "speakerListen")
        defer { d.set(old, forKey: "speakerListen") }
        d.removeObject(forKey: "speakerListen")
        #expect(ListenMode.current == .wakeWord)
        d.set("hold", forKey: "speakerListen")
        #expect(ListenMode.current == .hold)
    }
}

@Suite("Listener start and stop")
@MainActor
struct ListenerLifecycleTests {
    @Test func stopIsSafeAnyTimeAndRepeatedly() async {
        let listener = VoiceListener()
        await listener.stop()  // never started
        await listener.stop()
        #expect(!listener.running)
    }
}
