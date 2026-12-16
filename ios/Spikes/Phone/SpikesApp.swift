import SwiftUI

@main
struct SpikesApp: App {
    @State private var mirror = WorkoutMirror()
    @State private var listener = Listener()

    init() {}

    var body: some Scene {
        WindowGroup {
            TabView {
                Tab("1 Heart rate", systemImage: "heart") { HeartRateTest(mirror: mirror) }
                Tab("2 Speech", systemImage: "waveform") { SpeechTest(listener: listener) }
                Tab("3 Locked", systemImage: "lock") { LockedTestView(listener: listener) }
            }
            .task { mirror.listen() }  // the Watch can mirror to us as soon as the app runs
        }
    }
}

struct ShareLog: View {
    let log: Log
    var body: some View {
        HStack {
            ShareLink("Send the log", item: log.url).disabled(!log.exists)
            Spacer()
            Button("Clear the log", role: .destructive) { log.clear() }
        }
    }
}
