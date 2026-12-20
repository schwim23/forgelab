import Charts
import SwiftUI

/// Past sessions, and each move's last weights.
struct HistoryView: View {
    @Environment(AppModel.self) private var app
    @State private var problem: String?
    @State private var exported: URL?
    @State private var exporting = false
    @State private var deleting: Schemas.HistorySession?

    var body: some View {
        NavigationStack {
            List {
                if let problem { Problem(text: problem) }
                if app.queue.waiting > 0 || app.queue.lastError != nil { SyncLine() }
                Section {
                    NavigationLink { HeartTrendsView() } label: { Label("Heart and fitness", systemImage: "heart.text.square") }
                }
                if let history = app.history {
                    Section("Sessions") {
                        if history.sessions.isEmpty && history.outside.isEmpty { Text("Nothing yet.").foregroundStyle(Color.ash).accessibilityIdentifier("historyEmpty") }
                        ForEach(history.sessions, id: \.id) { session in
                            SessionRow(session: session, travel: app.travelSessions[session.id])
                                .swipeActions(allowsFullSwipe: false) {
                                    if session.id != app.workout?.sessionId {  // end the running one first
                                        Button("Delete", systemImage: "trash") { deleting = session }.tint(.red)
                                    }
                                }
                        }
                        ForEach(history.outside, id: \.id) { outside in
                            HStack {
                                Text(app.classNames.title(outside.kind))
                                Spacer()
                                Text([outside.minutes.map { "\($0) min" }, outside.date.shortDay].compactMap { $0 }.joined(separator: ", "))
                                    .foregroundStyle(Color.ash)
                            }
                        }
                    }
                    Section("Moves") {
                        ForEach(history.moves, id: \.exerciseId) { move in
                            NavigationLink { MoveDetail(move: move) } label: { MoveRow(move: move) }
                        }
                    }
                } else {
                    Text("History comes from Prometheus.").foregroundStyle(Color.ash)
                }
            }
            .navigationTitle("History")
            .toolbar {
                Button(exporting ? "Exporting…" : "Export CSV", systemImage: "square.and.arrow.up") { Task { await export() } }
                    .disabled(exporting)
            }
            .sheet(item: Binding(get: { exported.map(SharedFile.init) }, set: { if $0 == nil { exported = nil } })) { file in
                ShareSheet(items: [file.url])
            }
            .alert(deleting?.deleteTitle ?? "", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                   presenting: deleting) { session in
                Button("Delete", role: .destructive) { Task { await app.deleteSession(session.id) } }
                Button("Cancel", role: .cancel) {}
            } message: { _ in
                Text("Its sets, runs, heart rate and coach review go for good, and nothing counts it any more. A copy in Apple Health stays.")
            }
            .refreshable { await load() }
            .task { await load() }
        }
    }

    /// Every session and class, in the workout log's columns, to save or send.
    private func export() async {
        exporting = true
        defer { exporting = false }
        do {
            exported = try await app.exportCSV()
            problem = nil
        } catch {
            problem = "Export: \(describe(error))"
        }
    }

    private func load() async {
        do {
            try await app.loadHistory()
            problem = nil
        } catch {
            problem = app.history == nil ? describe(error) : "Showing the last copy: \(describe(error))"
        }
    }
}

extension Schemas.HistorySession {
    /// "Delete Upper, Wed, Dec 16, 45 min?"
    var deleteTitle: String { "Delete \(focus.focusName), \(date.shortDay), \(minutes ?? planMinutes) min?" }
}

struct SessionRow: View {
    let session: Schemas.HistorySession
    var travel: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("\(session.focus.focusName), \(session.minutes ?? session.planMinutes) min").font(.headline)
                Spacer()
                Text(session.date.shortDay).foregroundStyle(Color.ash)
            }
            if let travel { TravelLabel(name: travel).font(.subheadline.bold()) }
            Text(details).font(.subheadline).foregroundStyle(Color.ash)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("historySession")
    }

    private var details: String {
        var parts = ["\(session.sets) sets"]
        if session.totalWeightLb > 0 { parts.append("\(number(session.totalWeightLb)) lb moved") }
        if session.runMi > 0 { parts.append("\(miles(session.runMi)) mi run") }
        if let rpe = session.effortRpe { parts.append("effort \(rpe)") }
        if session.status != "finished" { parts.append(session.status) }
        return parts.joined(separator: ", ")
    }
}

struct MoveRow: View {
    let move: Schemas.MoveHistory

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(move.name)
                Spacer()
                if let best = move.bestWeightLb { Text("best \(number(best)) lb").foregroundStyle(Color.ash) }
            }
            if let last = move.days.first {
                Text("\(last.date.shortDay): " + last.sets.map { set in
                    set.weightLb.map { "\(set.reps) @ \(number($0))" } ?? "\(set.reps)"
                }.joined(separator: ", "))
                .font(.subheadline).foregroundStyle(Color.ash)
            }
        }
    }
}

extension String {
    /// "2026-12-16" as "Wed, Dec 16".
    var shortDay: String {
        guard let date = Date(day: self) else { return self }
        return date.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day())
    }
}

/// One move over time: the heaviest weight each day, and every set.
struct MoveDetail: View {
    let move: Schemas.MoveHistory

    var body: some View {
        List {
            let points = Self.points(move)
            if points.count > 1 {
                Section {
                    Chart(points, id: \.date) { point in
                        LineMark(x: .value("Day", point.date), y: .value("lb", point.weight)).foregroundStyle(Color.ember)
                        PointMark(x: .value("Day", point.date), y: .value("lb", point.weight)).foregroundStyle(Color.ember)
                    }
                    .chartYAxisLabel("lb")
                    .frame(height: 180)
                    .accessibilityLabel("Heaviest weight each day, from \(number(points.first!.weight)) to \(number(points.last!.weight)) lb")
                }
            }
            ForEach(move.days, id: \.date) { day in
                Section(day.date.shortDay) {
                    ForEach(Array(day.sets.enumerated()), id: \.offset) { i, set in
                        HStack {
                            Text("Set \(i + 1)")
                            Spacer()
                            Text(Self.line(set)).monospacedDigit().foregroundStyle(Color.ash)
                        }
                    }
                }
            }
        }
        .navigationTitle(move.name)
    }

    /// The heaviest weight each day, oldest first; days without a weight are left out.
    nonisolated static func points(_ move: Schemas.MoveHistory) -> [(date: Date, weight: Double)] {
        move.days.compactMap { day in
            guard let date = Date(day: day.date), let top = day.sets.compactMap(\.weightLb).max() else { return nil }
            return (date, top)
        }
        .sorted { $0.date < $1.date }
    }

    nonisolated static func line(_ set: Schemas.SetOut) -> String {
        var text = set.weightLb.map { "\(set.reps) @ \(number($0)) lb" } ?? "\(set.reps) reps"
        if let rir = set.rir { text += ", \(rir) left" }
        return text
    }
}

struct SharedFile: Identifiable {
    let url: URL
    var id: URL { url }
}

/// The system share sheet: save to Files, AirDrop, Mail.
struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: items, applicationActivities: nil) }
    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}
