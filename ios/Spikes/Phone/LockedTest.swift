import AVFoundation
import SwiftUI

/// Test 3: with the phone locked for 60 minutes, say "Next is ready" every 5 minutes and listen for "Next".
@Observable
final class LockedTest: NSObject, AVSpeechSynthesizerDelegate {
    struct Cue { var number: Int; var spoken: Date?; var answered: Date? }

    let log = Log("3-locked")
    let minutes: Double = 60
    let every: Double = 5
    var cues: [Cue] = []
    var started: Date?
    var running = false
    var result = ""

    private let synth = AVSpeechSynthesizer()
    private var timer: Timer?
    private var listener: Listener?

    func start(_ listener: Listener) async {
        self.listener = listener
        synth.delegate = self
        log.write("TEST 3 START: a cue every \(Int(every)) min for \(Int(minutes)) min")
        await listener.stop()
        listener.onFinal = { [weak self] text, at in self?.heard(text, at: at) }
        await listener.start(log: log)
        guard listener.listening else { return }
        (cues, started, running, result) = ([], Date(), true, "")
        timer = Timer.scheduledTimer(withTimeInterval: every * 60, repeats: true) { [weak self] _ in self?.tick() }
    }

    func stop() async {
        timer?.invalidate()
        timer = nil
        running = false
        await listener?.stop()
        listener?.onFinal = nil
        let spoken = cues.filter { $0.spoken != nil }.count
        let answered = cues.filter { $0.answered != nil }.count
        let last = cues.last.map { $0.answered != nil ? "heard" : "NOT heard" } ?? "no cue"
        result = "Cues spoken \(spoken), answered \(answered). Last cue: \(last)."
        log.write("SUMMARY \(result) Ran \(Int(Date().timeIntervalSince(started ?? Date()) / 60)) min.")
    }

    private func tick() {
        let number = cues.count + 1
        cues.append(Cue(number: number))
        listener?.muted = true  // don't transcribe the coach
        let line = AVSpeechUtterance(string: "Next is ready")
        line.rate = AVSpeechUtteranceDefaultSpeechRate
        synth.speak(line)
        log.write("CUE \(number) speaking")
        if Double(number) * every >= minutes {
            // Last cue: give a minute and a half to answer, then finish.
            Timer.scheduledTimer(withTimeInterval: 90, repeats: false) { [weak self] _ in Task { await self?.stop() } }
            timer?.invalidate()
        }
    }

    private func heard(_ text: String, at: Date) {
        guard running, text.lowercased().contains("next"),
              let i = cues.lastIndex(where: { $0.spoken != nil }), cues[i].answered == nil,
              let spoken = cues[i].spoken, at.timeIntervalSince(spoken) < 90 else { return }
        cues[i].answered = at
        log.write(String(format: "CUE %d answered after %.1fs", cues[i].number, at.timeIntervalSince(spoken)), at: at)
    }

    func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
        DispatchQueue.main.async {
            if let i = self.cues.indices.last { self.cues[i].spoken = Date() }
            self.log.write("CUE \(self.cues.count) spoken")
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.listener?.muted = false }
        }
    }
}

struct LockedTestView: View {
    let listener: Listener
    @State private var test = LockedTest()

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("Start, put your AirPods in, then lock the phone. Every 5 minutes you'll hear \"Next is ready\": say \"Next\". Unlock after about 62 minutes.")
                    Button(test.running ? "Stop the test" : "Start the 60-minute test") {
                        Task { if test.running { await test.stop() } else { await test.start(listener) } }
                    }
                    .font(.title2.bold())
                    Text("Mic: \(listener.input)").font(.footnote)
                    Text(listener.status).font(.footnote).foregroundStyle(.secondary)
                    if !test.result.isEmpty { Text(test.result).bold() }
                }
                Section("Cues") {
                    ForEach(test.cues, id: \.number) { cue in
                        Text("\(cue.number). \(cue.spoken.map { Log.stamp.string(from: $0).suffix(12) } ?? "speaking")  \(cue.answered == nil ? "–" : "heard")")
                            .monospacedDigit()
                    }
                }
                Section { ShareLog(log: test.log) }
            }
            .navigationTitle("3. Locked")
        }
    }
}
