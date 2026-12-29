import Charts
import SwiftUI

typealias DailyMetric = Schemas.DailyTrend.MetricPayload

extension DailyMetric {
    /// The order they're shown in.
    static let shown: [DailyMetric] = [.restingHr, .hrv, .vo2Max, .avgHr, .maxHr, .steps, .activeKcal, .exerciseMin, .walkRunMi, .respiratoryRate, .weightLb]

    var title: String {
        switch self {
        case .restingHr: "Resting heart rate"
        case .hrv: "Heart rate variability"
        case .vo2Max: "VO2 max"
        case .avgHr: "Average heart rate"
        case .maxHr: "Highest heart rate"
        case .steps: "Steps"
        case .activeKcal: "Active calories"
        case .exerciseMin: "Exercise"
        case .walkRunMi: "Walking and running"
        case .respiratoryRate: "Breathing rate"
        case .weightLb: "Weight"
        }
    }

    var unit: String {
        switch self {
        case .restingHr, .avgHr, .maxHr: "bpm"
        case .hrv: "ms"
        case .vo2Max: "ml/kg/min"
        case .steps: "steps"
        case .activeKcal: "kcal"
        case .exerciseMin: "min"
        case .walkRunMi: "mi"
        case .respiratoryRate: "breaths/min"
        case .weightLb: "lb"
        }
    }

    var better: String? {
        switch self {
        case .restingHr: "Lower is better"
        case .hrv, .vo2Max: "Higher is better"
        default: nil
        }
    }

    func text(_ value: Double) -> String {
        let places = switch self { case .vo2Max, .walkRunMi, .respiratoryRate, .weightLb: 1; default: 0 }
        return value.formatted(.number.precision(.fractionLength(places)))
    }
}

/// The latest of each number, activities from every app, and a chart for each number.
struct HealthView: View {
    @Environment(AppModel.self) private var app
    @State private var range = Range.quarter
    @State private var latest: Schemas.DailyStats?
    @State private var stats: Schemas.DailyStats?
    @State private var activities: Schemas.ActivitiesOut?
    @State private var problem: String?

    enum Range: String, CaseIterable, Identifiable {
        case month = "Month", quarter = "3 months", year = "1 year", all = "All"
        var id: Self { self }
        var days: Int? { switch self { case .month: 31; case .quarter: 92; case .year: 365; case .all: nil } }
    }

    private struct Shown: Equatable { var range: Range; var sent: Int }

    var body: some View {
        NavigationStack {
            List {
                if let problem { Problem(text: problem) }
                AskForHealth()
                if let latest { LatestNumbers(stats: latest) }
                Section("Activities") {
                    if let activities {
                        if activities.activities.isEmpty { Text("None yet.").foregroundStyle(Color.ash) }
                        ForEach(activities.activities.prefix(5), id: \.id) { ActivityLink(activity: $0) }
                        if activities.activities.count > 5 {
                            NavigationLink("All activities") { ActivitiesView(first: activities) }.accessibilityIdentifier("allActivities")
                        }
                    } else if problem == nil {
                        ProgressView()
                    }
                }
                if let stats {
                    Section("Over time") {
                        Picker("How far back", selection: $range) { ForEach(Range.allCases) { Text($0.rawValue).tag($0) } }
                            .pickerStyle(.segmented)
                        let some = DailyMetric.shown.compactMap { metric in stats.metrics.first { $0.metric == metric && !$0.points.isEmpty } }
                        if some.isEmpty { Text("No readings in this time.").foregroundStyle(Color.ash) }
                        ForEach(some, id: \.metric) { HealthChart(trend: $0, weekly: stats.step == .week) }
                    }
                }
                Text("From Apple Health. VO2 max is Apple's estimate from outdoor walks, runs and hikes, and breathing rate is measured asleep, so either may be missing.")
                    .font(.footnote).foregroundStyle(Color.ash).listRowBackground(Color.clear)
            }
            .navigationTitle("Health")
            .task(id: Shown(range: range, sent: app.heart.sent)) { await load() }
            .refreshable {
                await app.heart.sync()
                await load()
            }
        }
    }

    private func load() async {
        let key = "daily-\(range.rawValue)"
        latest = latest ?? app.load("daily-latest")
        activities = activities ?? app.load("activities")
        stats = app.load(key) ?? stats
        do {
            async let recent = app.loadDailyStats(days: 14)
            async let page = app.loadActivities()
            async let all = app.loadDailyStats(days: range.days)
            let (new, found, over) = try await (recent, page, all)
            (latest, activities, stats) = (new, found, over)
            app.save("daily-latest", new)
            app.save("activities", found)
            app.save(key, over)
            problem = nil
        } catch is CancellationError {
        } catch {
            if !Task.isCancelled { problem = latest == nil ? describe(error) : "Showing the last copy: \(describe(error))" }
        }
    }
}

/// What's still to allow, or how reading is going.
private struct AskForHealth: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.heart.canReadMore {
            Section {
                Text("Forge Lab can now also show your workouts from every app, and more daily numbers. iOS asks you first.")
                Button("Allow activities and more") { Task { await app.heart.connect() } }
            }
        } else if app.heart.someoneElses {
            Text("This iPhone's Apple Health is connected for someone else. You can change that in Settings.").foregroundStyle(Color.ash)
        } else if app.heart.available, !app.heart.connected {
            Section {
                Text(HeartWords.what)
                Text(HeartWords.whose).foregroundStyle(Color.ash)
                Button("Connect Apple Health") { Task { await app.heart.connect() } }
            }
        }
        if let note = HeartWords.note(app.heart.state) { Text(note).font(.footnote).foregroundStyle(Color.ash) }
    }
}

/// The last reading of each number in the last two weeks, and its day.
private struct LatestNumbers: View {
    let stats: Schemas.DailyStats

    var body: some View {
        let some = DailyMetric.shown.compactMap { metric in
            stats.metrics.first { $0.metric == metric }.flatMap { trend in trend.points.last.map { (metric, $0) } }
        }
        if !some.isEmpty {
            Section("Latest") {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 140), alignment: .topLeading)], alignment: .leading, spacing: 16) {
                    ForEach(some, id: \.0) { metric, point in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(metric.title).font(.footnote).foregroundStyle(Color.ash)
                            Text("\(Text(metric.text(point.value)).font(.title2.bold())) \(Text(metric.unit).font(.footnote))").monospacedDigit()
                            Text(point.date.nearDay).font(.caption).foregroundStyle(Color.ash)
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("latest-\(metric.rawValue)")
                    }
                }
                .padding(.vertical, 6)
            }
        }
    }
}

extension String {
    /// "2026-12-16" as "Today", "Yesterday" or "Wed, Dec 16".
    var nearDay: String {
        guard let date = Date(day: self) else { return self }
        return Calendar.current.isDateInToday(date) ? "Today" : Calendar.current.isDateInYesterday(date) ? "Yesterday" : shortDay
    }
}

// MARK: Activities

extension Schemas.ActivityOut {
    var title: String {
        if let focus { return "\(focus.focusName) workout" }
        let words = _type.replacingOccurrences(of: "_", with: " ")
        return _type == "other" ? "Workout" : words.prefix(1).uppercased() + words.dropFirst()
    }

    /// "31 min, 3.2 mi, 148 bpm, Strava"
    var details: String {
        ["\(minutes) min", distanceMi.map { "\(miles($0)) mi" }, avgHr.map { "\($0) bpm" }, source].compactMap { $0 }.joined(separator: ", ")
    }

    var icon: String {
        switch _type {
        case "running", "track_and_field": "figure.run"
        case "walking": "figure.walk"
        case "cycling": "figure.outdoor.cycle"
        case "hiking": "figure.hiking"
        case "swimming": "figure.pool.swim"
        case "rowing": "figure.rower"
        case "elliptical": "figure.elliptical"
        case "stair_climbing", "stairs", "step_training": "figure.stairs"
        case "functional_strength_training", "traditional_strength_training": "dumbbell"
        case "high_intensity_interval_training", "cross_training", "mixed_cardio": "figure.highintensity.intervaltraining"
        case "core_training": "figure.core.training"
        case "yoga", "pilates", "barre", "flexibility", "mind_and_body", "tai_chi", "cooldown": "figure.yoga"
        case "golf": "figure.golf"
        case "tennis", "pickleball", "badminton", "squash", "racquetball": "figure.tennis"
        default: "figure.mixed.cardio"
        }
    }
}

struct ActivityLink: View {
    let activity: Schemas.ActivityOut

    var body: some View {
        NavigationLink { ActivityView(activity: activity) } label: {
            HStack(spacing: 12) {
                Image(systemName: activity.icon).foregroundStyle(Color.ember).frame(width: 28).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(activity.title).font(.headline)
                        Spacer()
                        Text(activity.date.nearDay).foregroundStyle(Color.ash)
                    }
                    Text(activity.details).font(.subheadline).foregroundStyle(Color.ash)
                }
            }
            .accessibilityElement(children: .combine)
        }
        .accessibilityIdentifier("activity")
    }
}

/// All of them, a page at a time as you scroll.
struct ActivitiesView: View {
    @Environment(AppModel.self) private var app
    @State private var found: [Schemas.ActivityOut]
    @State private var more: Bool
    @State private var problem: String?

    init(first: Schemas.ActivitiesOut) {
        found = first.activities
        more = first.more
    }

    var body: some View {
        List {
            ForEach(found, id: \.id) { ActivityLink(activity: $0) }
            if let problem {
                Problem(text: problem)
                Button("Try again") { self.problem = nil }
            } else if more {
                ProgressView().task(id: found.count) { await next() }
            }
        }
        .navigationTitle("Activities")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func next() async {
        do {
            let page = try await app.loadActivities(before: found.last?.startedAt)
            let known = Set(found.map(\.id))
            let new = page.activities.filter { !known.contains($0.id) }
            found += new
            more = page.more && !new.isEmpty
        } catch is CancellationError {
        } catch {
            if !Task.isCancelled { problem = describe(error) }
        }
    }
}

struct ActivityView: View {
    @Environment(AppModel.self) private var app
    let activity: Schemas.ActivityOut
    @State private var line: [ChartPoint] = []

    var body: some View {
        List {
            Section {
                LabeledContent("When", value: activity.startedAt.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day().year().hour().minute()))
                LabeledContent("Time", value: "\(activity.minutes) min")
                if let distance = activity.distanceMi { LabeledContent("Distance", value: "\(miles(distance)) mi") }
                if let kcal = activity.kcal { LabeledContent("Active calories", value: "\(number(kcal)) kcal") }
                if let hr = activity.avgHr { LabeledContent("Average heart rate", value: "\(hr) bpm") }
                if let hr = activity.maxHr { LabeledContent("Highest heart rate", value: "\(hr) bpm") }
                LabeledContent("From", value: activity.source)
            } footer: {
                if activity.sessionId != nil { Text("Its sets and weights are in History.") }
            }
            if line.count > 1 {
                Section("Heart rate") {
                    Chart(line, id: \.date) { point in
                        LineMark(x: .value("Time", point.date), y: .value("bpm", point.value)).foregroundStyle(Color.ember)
                    }
                    .chartYScale(domain: .automatic(includesZero: false))
                    .frame(height: 170)
                    .accessibilityLabel("Heart rate, from \(Int(line.map(\.value).min() ?? 0)) to \(Int(line.map(\.value).max() ?? 0)) bpm")
                }
            }
        }
        .navigationTitle(activity.title)
        .navigationBarTitleDisplayMode(.inline)
        .task { line = await app.heart.heartLine(activity) }
    }
}

// MARK: Charts

/// One number over time. Each has its own chart, as their scales differ.
struct HealthChart: View {
    let trend: Schemas.DailyTrend
    let weekly: Bool
    @State private var touched: Date?

    private var metric: DailyMetric { trend.metric }
    private var points: [ChartPoint] { Self.points(trend) }

    var body: some View {
        let points = points
        let shown = shown(points)
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(metric.title).font(.headline)
                Spacer()
                if let shown { Text("\(metric.text(shown.value)) \(metric.unit)").font(.headline).monospacedDigit() }
            }
            if let shown { Text(Self.caption(trend, shown.date, weekly: weekly)).font(.footnote).foregroundStyle(Color.ash) }
            if points.count > 1 {
                Chart {
                    ForEach(points, id: \.date) { point in
                        LineMark(x: .value("Day", point.date), y: .value(metric.unit, point.value))
                            .lineStyle(.init(lineWidth: 2, lineCap: .round, lineJoin: .round))
                            .foregroundStyle(Color.ember)
                        if points.count <= 15 { PointMark(x: .value("Day", point.date), y: .value(metric.unit, point.value)).foregroundStyle(Color.ember) }
                    }
                    if touched != nil, let shown {
                        RuleMark(x: .value("Day", shown.date)).foregroundStyle(Color.ash.opacity(0.5)).lineStyle(.init(lineWidth: 1))
                        PointMark(x: .value("Day", shown.date), y: .value(metric.unit, shown.value)).foregroundStyle(.white).symbolSize(70)
                    }
                }
                .chartXScale(range: .plotDimension(endPadding: 28))  // room for the last date
                .chartYScale(domain: .automatic(includesZero: trend.how == .total))
                .chartYAxis { AxisMarks(values: .automatic(desiredCount: 4)) }
                .chartXSelection(value: $touched)
                .frame(height: 150)
                .accessibilityLabel(Self.spoken(trend))
            }
        }
        .padding(.vertical, 4)
        .accessibilityIdentifier("chart-\(metric.rawValue)")
    }

    /// The one under the finger, or the latest.
    private func shown(_ points: [ChartPoint]) -> ChartPoint? {
        guard let touched else { return points.last }
        return points.min { abs($0.date.timeIntervalSince(touched)) < abs($1.date.timeIntervalSince(touched)) }
    }

    nonisolated static func points(_ trend: Schemas.DailyTrend) -> [ChartPoint] {
        trend.points.compactMap { p in Date(day: p.date).map { ChartPoint(date: $0, value: p.value) } }
    }

    nonisolated static func caption(_ trend: Schemas.DailyTrend, _ date: Date, weekly: Bool) -> String {
        let day = date.formatted(.dateTime.month(.abbreviated).day().year())
        let what = switch trend.how { case .average: "Average"; case .total: "Average day"; case .highest: "Highest" }
        return ["\(weekly ? "\(what), week of \(day)" : day)", trend.metric.better].compactMap { $0 }.joined(separator: ". ") + "."
    }

    nonisolated static func spoken(_ trend: Schemas.DailyTrend) -> String {
        guard let first = trend.points.first, let last = trend.points.last else { return "\(trend.metric.title): no readings" }
        return "\(trend.metric.title), from \(trend.metric.text(first.value)) to \(trend.metric.text(last.value)) \(trend.metric.unit)"
    }
}
