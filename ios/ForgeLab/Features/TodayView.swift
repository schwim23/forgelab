import SwiftUI

/// What to do today and why, this week at a glance, and logging a class done elsewhere.
struct TodayView: View {
    @Environment(AppModel.self) private var app
    @State private var problem: String?
    @State private var logged: String?
    @State private var settings = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    if let health = app.health { Problem(text: health) }
                    recommendation
                    HeartCard()
                    savedWorkouts
                    shorter
                    Week(history: app.history, names: app.classNames)
                    outside
                    SyncLine()
                }
                .padding()
            }
            .navigationTitle("Today")
            .toolbar {
                Button("Settings", systemImage: "gearshape") { settings = true }
            }
            .sheet(isPresented: $settings) { SettingsView() }
            .refreshable { await refresh() }
            .task(id: app.token) { await refresh() }  // again once a token is saved
        }
    }

    @ViewBuilder private var recommendation: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let rec = app.recommendation {
                Text(rec.restDay ? "Rest day" : "Recommended").font(.subheadline.bold()).foregroundStyle(Color.ember)
                Text("\(rec.focus.rawValue.focusName), \(rec.minutes) minutes").font(.largeTitle.bold())
                Text(rec.reason).foregroundStyle(Color.ash)
                ReadinessLine()
                if !rec.legsReady { Text("Legs need more rest: no leg-heavy work today.").font(.callout).foregroundStyle(Color.ash) }
                Button("Start") {
                    app.request.focus = rec.focus
                    app.request.minutes = .init(rawValue: rec.minutes) ?? ._30
                    app.request.intensity = rec.intensity
                    app.tab = .build
                }
                .buttonStyle(Primary())
                .padding(.top, 6)
            } else {
                Text("No recommendation yet").font(.title2.bold())
                Text("It comes from Prometheus. Pull down to try again.").foregroundStyle(Color.ash)
            }
            Problem(text: problem)
        }
        .padding()
        .background(.white.opacity(0.06), in: .rect(cornerRadius: 20))
    }

    /// Workouts saved from Claude or another AI app, until they're started (or two weeks old).
    @ViewBuilder private var savedWorkouts: some View {
        if !app.saved.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Text("Saved workouts").font(.headline)
                ForEach(app.saved, id: \.id) { plan in
                    NavigationLink { SavedWorkoutView(plan: plan) } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(plan.savedLabel).font(.subheadline).foregroundStyle(Color.ember)
                                Text(plan.name ?? plan.plan.focus.rawValue.focusName).font(.title3.bold())
                                Text([plan.plan.focus.rawValue.focusName, "\(plan.plan.minutes) min", app.travelName(plan.profile ?? ProfilePick.home)]
                                    .compactMap { $0 }.joined(separator: " · ")).font(.subheadline).foregroundStyle(Color.ash)
                            }
                            Spacer()
                            Image(systemName: "chevron.right").foregroundStyle(Color.ash)
                        }
                        .multilineTextAlignment(.leading)
                        .padding()
                        .background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
                        .contentShape(.rect)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("savedWorkout")
                }
            }
        }
    }

    private var shorter: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Short on time?").font(.headline)
            HStack {
                NavigationLink { ShortView(kind: .quick) } label: { Label("Quick 10", systemImage: "bolt.fill").frame(maxWidth: .infinity) }
                NavigationLink { ShortView(kind: .stretch) } label: { Label("Stretch 5", systemImage: "figure.flexibility").frame(maxWidth: .infinity) }
            }
            .font(.title3.bold()).buttonStyle(.bordered).controlSize(.large)
            Text("A 10-minute workout, or a 5-minute stretch for before, after or a break from your desk.")
                .font(.footnote).foregroundStyle(Color.ash)
        }
    }

    private var outside: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Done somewhere else").font(.headline)
            HStack {
                Button("Log \(app.classNames.title(.alphaFit))") { log(.alphaFit, minutes: nil) }
                    .buttonStyle(.bordered)
                Menu("Log \(app.classNames.title(.peloton))") {
                    ForEach([20, 30, 45, 60], id: \.self) { m in
                        Button("\(m) minutes") { log(.peloton, minutes: m) }
                    }
                }
                .buttonStyle(.bordered)
            }
            if let logged { Text(logged).font(.callout).foregroundStyle(Color.ash) }
        }
    }

    private func log(_ kind: Schemas.OutsideKind, minutes: Int?) {
        Task {
            do {
                try await app.logOutside(kind, minutes: minutes)
                logged = app.classNames.logged(kind, minutes: minutes)
                await refresh()
            } catch {
                logged = describe(error)
            }
        }
    }

    private func refresh() async {
        do {
            try await app.loadRecommendation()
            try await app.loadHistory()
            problem = nil
        } catch {
            problem = app.recommendation == nil ? describe(error) : "Showing the last answer: \(describe(error))"
        }
        try? await app.loadSaved()
        await app.queue.flush()
        Task { await app.heart.sync() }  // not part of the refresh: the first one can take a while
    }
}

/// Monday to Sunday: a dot for each day with a session here, a ring for a class elsewhere.
struct Week: View {
    let history: Schemas.HistoryOut?
    let names: ClassNames

    var body: some View {
        let days = Self.thisWeek()
        HStack {
            ForEach(days, id: \.self) { day in
                let key = day.day
                let session = history?.sessions.contains { $0.date == key } ?? false
                let outside = history?.outside.first { $0.date == key }
                VStack(spacing: 6) {
                    ZStack {
                        Circle().stroke(Color.ash.opacity(0.4), lineWidth: 2)
                        if session { Circle().fill(Color.ember) }
                        if let outside { Circle().stroke(outside.kind == .alphaFit ? Color.cyan : Color.pink, lineWidth: 4) }
                    }
                    .frame(width: 26, height: 26)
                    Text(day.formatted(.dateTime.weekday(.narrow)))
                        .font(.caption.bold())
                        .foregroundStyle(Calendar.current.isDateInToday(day) ? Color.ember : Color.ash)
                }
                .frame(maxWidth: .infinity)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("\(day.formatted(.dateTime.weekday(.wide))): \(session ? "workout" : outside.map { names.name($0.kind) } ?? "nothing")")
            }
        }
        .padding(.vertical, 4)
    }

    static func thisWeek(_ now: Date = Date()) -> [Date] {
        var calendar = Calendar(identifier: .iso8601)
        calendar.timeZone = .current
        let monday = calendar.dateInterval(of: .weekOfYear, for: now)?.start ?? now
        return (0..<7).compactMap { calendar.date(byAdding: .day, value: $0, to: monday) }
    }
}

/// How many updates are waiting for Prometheus, when any are.
struct SyncLine: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.queue.waiting > 0 {
            Label("\(app.queue.waiting) update\(app.queue.waiting == 1 ? "" : "s") waiting for Prometheus. They send by themselves.", systemImage: "arrow.triangle.2.circlepath")
                .font(.footnote).foregroundStyle(Color.ash)
        }
        if let error = app.queue.lastError {
            Text(error).font(.footnote).foregroundStyle(Color.ash)
        }
    }
}
