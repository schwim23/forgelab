import SwiftUI

/// Test 2: say these 20 while running at 7.5 mph; the log gets each final phrase with its time.
let commands = [
    "Done", "Ten at fifty", "Eight, felt easy", "Next", "Skip",
    "Swap this", "First one", "Rest", "Thirty more seconds", "Pause",
    "Resume", "Start the run", "I'm at seven eight", "How am I doing?", "What's next?",
    "How many left?", "Make today shorter", "Note: shoulder feels tight", "Twelve at fifty five", "End workout",
]

struct SpeechTest: View {
    let listener: Listener
    private let log = Log("2-speech")

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(listener.partial.isEmpty ? " " : listener.partial)
                        .font(.system(size: 34, weight: .semibold)).foregroundStyle(.secondary)
                    Text(listener.finals.first?.text ?? "Say a command")
                        .font(.system(size: 40, weight: .bold))
                    Text("Mic: \(listener.input)").font(.footnote)
                    Text(listener.status).font(.footnote).foregroundStyle(.secondary)
                    Button(listener.listening ? "Stop listening" : "Start listening") {
                        Task {
                            if listener.listening { await listener.stop() } else {
                                listener.onFinal = nil
                                log.write("TEST 2 START")
                                await listener.start(log: log)
                            }
                        }
                    }
                    .font(.title2.bold())
                }
                Section("Heard (\(listener.finals.count))") {
                    ForEach(Array(listener.finals.enumerated()), id: \.offset) { _, f in
                        Text("\(Log.stamp.string(from: f.at).suffix(12))  \(f.text)").monospacedDigit()
                    }
                }
                Section("Say these, in order") {
                    ForEach(Array(commands.enumerated()), id: \.offset) { i, c in Text("\(i + 1). \(c)") }
                }
                Section { ShareLog(log: log) }
            }
            .navigationTitle("2. Speech")
        }
    }
}
