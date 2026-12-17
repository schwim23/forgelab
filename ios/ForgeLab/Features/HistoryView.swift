import SwiftUI

/// Past sessions, and each move's last weights.
struct HistoryView: View {
    @Environment(AppModel.self) private var app
    @State private var problem: String?

    var body: some View {
        NavigationStack {
            List {
                if let problem { Problem(text: problem) }
                if let history = app.history {
                    Section("Sessions") {
                        if history.sessions.isEmpty && history.outside.isEmpty { Text("Nothing yet.").foregroundStyle(Color.ash) }
                        ForEach(history.sessions, id: \.id) { SessionRow(session: $0, travel: app.travelSessions[$0.id]) }
                        ForEach(history.outside, id: \.id) { outside in
                            HStack {
                                Text(outside.kind == .alphaFit ? "Alpha Fit" : "Peloton class")
                                Spacer()
                                Text([outside.minutes.map { "\($0) min" }, outside.date.shortDay].compactMap { $0 }.joined(separator: ", "))
                                    .foregroundStyle(Color.ash)
                            }
                        }
                    }
                    Section("Moves") {
                        ForEach(history.moves, id: \.exerciseId) { MoveRow(move: $0) }
                    }
                } else {
                    Text("History comes from Prometheus.").foregroundStyle(Color.ash)
                }
            }
            .navigationTitle("History")
            .refreshable { await load() }
            .task { await load() }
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
