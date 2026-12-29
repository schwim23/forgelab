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
    @State private var wasAway = false

    var body: some View {
        Group {
            // A workout that was running when the token stopped working carries on; signing in waits for its end.
            if app.token == nil && app.workout == nil {
                SignInView(app: app)
            } else if app.settingUp && app.workout == nil {
                ProgressView("Getting your settings…").frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if app.needsGoals && app.workout == nil {
                GoalsStep()
            } else {
                tabs
            }
        }
        .environment(app)
        .fullScreenCover(isPresented: $app.showWorkout) {
            if let workout = app.workout { WorkoutView(controller: workout).environment(app) }
        }
        .task {
            await app.checkHealth()
            try? await app.loadMe()
            try? await app.loadSettings()
            await app.queue.flush()
        }
        // A tap on the Live Activity, or coming back to the app, goes to the running workout.
        .onOpenURL { if $0 == WorkoutActivityAttributes.openURL { app.openWorkout() } }
        .onChange(of: phase) { _, now in
            if now == .background { wasAway = true }
            guard now == .active else { return }
            if wasAway { app.openWorkout() }
            wasAway = false
            app.cameOnScreen()
            Task {
                await app.checkHealth()
                try? await app.loadMe()
                try? await app.loadSettings()
                try? await app.loadSaved()  // one just saved from Claude, say
                await app.queue.flush()
                await app.heart.sync()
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

    private var tabs: some View {
        TabView(selection: $app.tab) {
            Tab("Today", systemImage: "sun.max", value: AppModel.Tab.today) { TodayView().safeAreaInset(edge: .bottom) { WorkoutBar() } }
            Tab("Build", systemImage: "square.stack.3d.up", value: AppModel.Tab.build) { BuildView().safeAreaInset(edge: .bottom) { WorkoutBar() } }
            Tab("Coach", systemImage: "sparkles", value: AppModel.Tab.coach) { CoachView().safeAreaInset(edge: .bottom) { WorkoutBar() } }
            Tab("Health", systemImage: "heart", value: AppModel.Tab.health) { HealthView().safeAreaInset(edge: .bottom) { WorkoutBar() } }
            Tab("History", systemImage: "clock.arrow.circlepath", value: AppModel.Tab.history) { HistoryView().safeAreaInset(edge: .bottom) { WorkoutBar() } }
        }
        .id(app.person)  // nothing typed or scrolled to by the last person
    }
}
