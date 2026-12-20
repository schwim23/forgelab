import Charts
import SwiftUI

extension Schemas.ReadinessOut.BandPayload {
    var title: String {
        switch self {
        case .good: "Readiness is good"
        case .fair: "Readiness is fair"
        case .low: "Readiness is low"
        }
    }
    var icon: String {
        switch self {
        case .good: "checkmark.circle.fill"
        case .fair: "minus.circle.fill"
        case .low: "arrow.down.circle.fill"
        }
    }
    var color: Color {
        switch self {
        case .good: .green
        case .fair: .yellow
        case .low: .orange
        }
    }
}

/// On Today, above Start: how recovered you are and why, or that Apple Health can tell.
struct ReadinessLine: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if let readiness = app.recommendation?.readiness {
            if let band = readiness.band {
                VStack(alignment: .leading, spacing: 4) {
                    Label { Text(band.title).font(.headline) } icon: { Image(systemName: band.icon).foregroundStyle(band.color) }
                    Text(readiness.reason).font(.callout).foregroundStyle(Color.ash)
                    if band == .low {
                        Text(app.useReadiness ? "So a standard session gets fewer sets and no intervals. You can change that in Build."
                                              : "You chose to train as normal today.")
                            .font(.callout).foregroundStyle(Color.ash)
                    }
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("readiness")
            } else if app.heart.connected, app.heart.state == .idle {
                Text("Readiness: \(readiness.reason)").font(.callout).foregroundStyle(Color.ash).accessibilityIdentifier("readiness")
            }
        }
    }
}

/// What Apple Health is for, before iOS asks. Gone once it's connected, or not wanted.
struct HeartCard: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.heart.offered {
            VStack(alignment: .leading, spacing: 10) {
                Label("Use your Apple Health data?", systemImage: "heart.text.square").font(.headline)
                Text(HeartWords.what)
                Text(HeartWords.whose).foregroundStyle(Color.ash)
                HStack {
                    Button("Connect Apple Health") { Task { await app.heart.connect() } }.buttonStyle(.borderedProminent)
                    Button("Not now") { app.heart.hideCard() }.buttonStyle(.bordered)
                }
                .padding(.top, 4)
                if case .failed(let why) = app.heart.state { Problem(text: why) }
            }
            .font(.callout)
            .padding()
            .background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
        } else if app.heart.connected, let note = HeartWords.note(app.heart.state) {
            Text(note).font(.footnote).foregroundStyle(Color.ash)
        }
    }
}

enum HeartWords {
    static let what = "Forge Lab reads your resting heart rate, heart rate variability and VO2 max. A tired week makes the day's session easier, and you can see your fitness change over time."
    static let whose = "Connect it only if this iPhone's Health data is yours. It goes to your account on Prometheus. The AI coach sends Claude weekly averages and whether readiness is good, fair or low. An AI app you connected can read it all."

    static func note(_ state: HeartSync.State) -> String? {
        switch state {
        case .idle: nil
        case .reading(let year): "Reading your Apple Health history: \(year)…"
        case .nothing: "No heart data found in Apple Health. If you have some, allow it in Settings > Health > Data Access & Devices > Forge Lab."
        case .failed(let why): "Apple Health isn't synced: \(why) It carries on by itself next time."
        }
    }
}

/// On a low day, in Build and Shape my day: train as normal anyway.
struct ReadinessSwitch: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if let readiness = app.recommendation?.readiness, readiness.band == .low {
            VStack(alignment: .leading, spacing: 4) {
                Toggle("Easier, as readiness is low", isOn: Binding(get: { app.useReadiness }, set: { app.useReadiness = $0 }))
                    .accessibilityIdentifier("useReadiness")
                Text(readiness.reason).font(.footnote).foregroundStyle(Color.ash)
            }
        }
    }
}

/// In Settings: what's read, and whose it is.
struct HeartSection: View {
    @Environment(AppModel.self) private var app
    @State private var taking = false

    var body: some View {
        if app.heart.available {
            Section {
                if app.heart.connected {
                    LabeledContent("Heart data", value: "Connected")
                    if let note = HeartWords.note(app.heart.state) { Text(note).font(.footnote).foregroundStyle(Color.ash) }
                    Button("Sync now") { Task { await app.heart.sync() } }
                    Button("Stop reading Apple Health", role: .destructive) { app.heart.stop() }
                } else if app.heart.someoneElses {
                    Text("Someone else who signs in on this iPhone has connected it.").foregroundStyle(Color.ash)
                    Button("This is my iPhone, use it for me") { taking = true }
                } else {
                    Button("Connect Apple Health") { Task { await app.heart.connect() } }
                }
            } header: {
                Text("Apple Health")
            } footer: {
                Text(app.heart.connected ? "\(HeartWords.what) Stopping keeps what was already sent." : "\(HeartWords.what) \(HeartWords.whose)")
            }
            .alert("Is this iPhone's Health data yours?", isPresented: $taking) {
                Button("Yes, connect it") { Task { await app.heart.connect() } }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("It will be read for you from now on, and no longer for the other person.")
            }
        }
    }
}

/// VO2 max, resting heart rate and HRV over time: a chart each, as their scales differ.
struct HeartTrendsView: View {
    @Environment(AppModel.self) private var app
    @State private var range = Range.year
    @State private var trends: Schemas.HeartTrends?
    @State private var problem: String?

    enum Range: String, CaseIterable, Identifiable {
        case quarter = "3 months", year = "1 year", all = "All"
        var id: Self { self }
        var days: Int? { switch self { case .quarter: 92; case .year: 365; case .all: nil } }
    }

    var body: some View {
        List {
            Picker("How far back", selection: $range) { ForEach(Range.allCases) { Text($0.rawValue).tag($0) } }
                .pickerStyle(.segmented)
                .listRowBackground(Color.clear)
            if let problem { Problem(text: problem) }
            if let trends {
                ForEach(HeartChart.Kind.allCases, id: \.self) { kind in
                    Section { HeartChart(kind: kind, points: kind.points(in: trends), weekly: trends.step == .week) }
                }
            }
            Text("From Apple Health. VO2 max is Apple's estimate from outdoor walks, runs and hikes, so it changes slowly and not every week.")
                .font(.footnote).foregroundStyle(Color.ash).listRowBackground(Color.clear)
        }
        .navigationTitle("Heart and fitness")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: range) { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        let key = "heartTrends-\(range.rawValue)"
        trends = app.load(key)
        do {
            trends = try await app.loadHeartTrends(days: range.days)
            app.save(key, trends)
            problem = nil
        } catch is CancellationError {
        } catch {
            if !Task.isCancelled { problem = trends == nil ? describe(error) : "Showing the last copy: \(describe(error))" }
        }
    }
}

struct HeartChart: View {
    struct Point: Equatable { var date: Date; var value: Double }

    enum Kind: CaseIterable {
        case vo2Max, restingHr, hrv
        var title: String { switch self { case .vo2Max: "VO2 max"; case .restingHr: "Resting heart rate"; case .hrv: "Heart rate variability" } }
        var unit: String { switch self { case .vo2Max: "ml/kg/min"; case .restingHr: "bpm"; case .hrv: "ms" } }
        var better: String { self == .restingHr ? "Lower is better" : "Higher is better" }
        func text(_ value: Double) -> String { String(format: self == .vo2Max ? "%.1f" : "%.0f", value) }

        func points(in trends: Schemas.HeartTrends) -> [Point] {
            let metric: Schemas.HeartTrend.MetricPayload = switch self { case .vo2Max: .vo2Max; case .restingHr: .restingHr; case .hrv: .hrv }
            return (trends.metrics.first { $0.metric == metric }?.points ?? [])
                .compactMap { p in Date(day: p.date).map { Point(date: $0, value: p.value) } }
        }
    }

    let kind: Kind
    let points: [Point]
    let weekly: Bool
    @State private var touched: Date?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(kind.title).font(.headline)
                Spacer()
                if let shown { Text("\(kind.text(shown.value)) \(kind.unit)").font(.headline).monospacedDigit() }
            }
            Text(caption).font(.footnote).foregroundStyle(Color.ash)
            if points.count > 1 {
                Chart {
                    ForEach(points, id: \.date) { point in
                        LineMark(x: .value("Day", point.date), y: .value(kind.unit, point.value))
                            .lineStyle(.init(lineWidth: 2, lineCap: .round, lineJoin: .round))
                            .foregroundStyle(Color.ember)
                        if points.count <= 15 { PointMark(x: .value("Day", point.date), y: .value(kind.unit, point.value)).foregroundStyle(Color.ember) }
                    }
                    if touched != nil, let shown {
                        RuleMark(x: .value("Day", shown.date)).foregroundStyle(Color.ash.opacity(0.5)).lineStyle(.init(lineWidth: 1))
                        PointMark(x: .value("Day", shown.date), y: .value(kind.unit, shown.value)).foregroundStyle(.white).symbolSize(70)
                    }
                }
                .chartXScale(range: .plotDimension(endPadding: 28))  // room for the last date
                .chartYScale(domain: .automatic(includesZero: false))
                .chartYAxis { AxisMarks(values: .automatic(desiredCount: 4)) }
                .chartXSelection(value: $touched)
                .frame(height: 150)
                .accessibilityLabel(Self.spoken(kind, points))
            }
        }
        .padding(.vertical, 4)
        .accessibilityIdentifier("chart-\(kind.title)")
    }

    /// The one under the finger, or the latest.
    private var shown: Point? {
        guard let touched else { return points.last }
        return points.min { abs($0.date.timeIntervalSince(touched)) < abs($1.date.timeIntervalSince(touched)) }
    }

    private var caption: String {
        guard let shown else { return "No readings in this time." }
        let day = shown.date.formatted(.dateTime.month(.abbreviated).day().year())
        return "\(weekly ? "Average, week of \(day)" : day). \(kind.better)."
    }

    nonisolated static func spoken(_ kind: Kind, _ points: [Point]) -> String {
        guard let first = points.first, let last = points.last else { return "\(kind.title): no readings" }
        return "\(kind.title), from \(kind.text(first.value)) to \(kind.text(last.value)) \(kind.unit)"
    }
}
