import SwiftData
import SwiftUI

@main
struct ForgeLabApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    let container: ModelContainer
    @State private var app: AppModel

    init() {
        do { container = try ModelContainer(for: Outbox.self, Cached.self) } catch { fatalError("SwiftData: \(error)") }
        _app = State(initialValue: AppModel(context: container.mainContext))
    }

    var body: some Scene {
        WindowGroup {
            Root(app: app)
                .tint(.ember)
                .preferredColorScheme(.dark)
        }
        .modelContainer(container)
    }
}

struct Root: View {
    @Bindable var app: AppModel
    @Environment(\.scenePhase) private var phase

    var body: some View {
        TabView(selection: $app.tab) {
            Tab("Today", systemImage: "sun.max", value: AppModel.Tab.today) { TodayView() }
            Tab("Build", systemImage: "square.stack.3d.up", value: AppModel.Tab.build) { BuildView() }
            Tab("Coach", systemImage: "sparkles", value: AppModel.Tab.coach) { CoachView() }
            Tab("History", systemImage: "clock.arrow.circlepath", value: AppModel.Tab.history) { HistoryView() }
        }
        .environment(app)
        .fullScreenCover(isPresented: $app.showWorkout) {
            if let workout = app.workout { WorkoutView(controller: workout).environment(app) }
        }
        .task {
            await app.checkHealth()
            await app.queue.flush()
        }
        .onChange(of: phase) { _, now in
            guard now == .active else { return }
            Task {
                await app.checkHealth()
                await app.queue.flush()
            }
        }
        // Anything still waiting goes out once the server is back.
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(20))
                if app.queue.waiting > 0 { await app.queue.flush() }
            }
        }
    }
}
