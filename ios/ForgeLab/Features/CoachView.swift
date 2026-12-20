import SwiftUI

/// The AI coach: shape today from how the day looks, and the progress reviews it writes after each
/// workout and on Sunday evenings. The rules check everything it picks (docs/DESIGN.md, "The AI coach").
struct CoachView: View {
    @Environment(AppModel.self) private var app
    @State private var problem: String?
    @State private var newProfile = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    status
                    ShapeDay(newProfile: $newProfile)
                    Reviews()
                    Problem(text: problem)
                }
                .padding()
            }
            .navigationTitle("Coach")
            .refreshable { await refresh() }
            .task(id: app.token) { await refresh() }
            .sheet(isPresented: $newProfile) {
                ProfileEditor(editing: nil) { saved in app.request.profile = saved.id }
            }
        }
    }

    @ViewBuilder private var status: some View {
        if let status = app.coachStatus, !status.enabled {
            Label("The coach is off\(status.reason.map { ": \($0)" } ?? ""). Plans and reviews come from the rules alone.",
                  systemImage: "moon.zzz")
                .font(.callout).foregroundStyle(Color.ash)
        }
    }

    private func refresh() async {
        do {
            try await app.loadCoachStatus()
            try await app.loadReviews()
            try? await app.loadProfiles()
            problem = nil
        } catch {
            problem = app.reviews == nil ? describe(error) : "Showing the last copy: \(describe(error))"
        }
    }
}

// MARK: Shape my day

/// The answers the coach shapes the day from, kept apart from the view so tests can build the request.
struct DayAnswers: Equatable {
    var minutes = Schemas.DayRequest.MinutesPayload._30
    var focus = Schemas.DayRequest.FocusPayload.any
    var energy: Int?
    var sore: Set<Schemas.DayRequest.SorenessPayloadPayload> = []
    var notes = ""
    var run = true

    func request(profile: String) -> Schemas.DayRequest {
        Schemas.DayRequest(minutes: minutes, profile: profile, focus: focus, energy: energy,
                           soreness: Schemas.DayRequest.SorenessPayloadPayload.allCases.filter(sore.contains),
                           notes: notes.trimmed, run: run)
    }
}

extension Schemas.DayRequest.SorenessPayloadPayload {
    var name: String {
        switch self {
        case .legs: "Legs"
        case .glutes: "Glutes"
        case .lowerBack: "Lower back"
        case .upperBack: "Upper back"
        case .chest: "Chest"
        case .shoulders: "Shoulders"
        case .arms: "Arms"
        case .core: "Core"
        }
    }
}

struct ShapeDay: View {
    @Environment(AppModel.self) private var app
    @Binding var newProfile: Bool
    @State private var answers = DayAnswers()
    @State private var working = false
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Shape my day").font(.title2.bold())
            Text("Say how today looks; the coach picks the focus and moves, the rules check them and build the session.")
                .font(.callout).foregroundStyle(Color.ash)
            ProfilePicker(newProfile: $newProfile)
            label("Time")
            Picker("Time", selection: $answers.minutes) {
                ForEach(Schemas.DayRequest.MinutesPayload.allCases, id: \.self) { Text("\($0.rawValue) min").tag($0) }
            }
            .pickerStyle(.segmented)
            label("Focus")
            Picker("Focus", selection: $answers.focus) {
                ForEach(Schemas.DayRequest.FocusPayload.allCases, id: \.self) { focus in
                    Text(focus == .any ? "Any" : focus.rawValue == "full" ? "Full" : focus.rawValue.focusName).tag(focus)
                }
            }
            .pickerStyle(.segmented)
            label("Energy")
            Chips(values: Array(1...5), chosen: $answers.energy)
            label("Anything sore?")
            FlowRow(spacing: 8) {
                ForEach(Schemas.DayRequest.SorenessPayloadPayload.allCases, id: \.self) { spot in
                    let on = answers.sore.contains(spot)
                    Button(spot.name) { if on { answers.sore.remove(spot) } else { answers.sore.insert(spot) } }
                        .buttonStyle(.bordered)
                        .tint(on ? .ember : .gray)
                        .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
            TextField("Anything else? Short on sleep, a long walk later…", text: $answers.notes, axis: .vertical)
                .lineLimit(1...3)
                .textFieldStyle(.roundedBorder)
            Toggle(app.profile?.cardioName ?? "Treadmill runs", isOn: $answers.run)
            ReadinessSwitch()
            Button(working ? "Shaping…" : "Shape my day") { Task { await shape() } }
                .buttonStyle(Primary())
                .disabled(working)
            Problem(text: problem)
        }
        .padding()
        .background(.white.opacity(0.06), in: .rect(cornerRadius: 20))
    }

    private func label(_ text: String) -> some View { Text(text).font(.headline).padding(.top, 4) }

    private func shape() async {
        working = true
        defer { working = false }
        do {
            try await app.shapeDay(answers.request(profile: app.request.profile ?? ProfilePick.home))
            problem = nil
            app.tab = .build  // the preview, with Start, is on Build
        } catch {
            problem = describe(error)
        }
    }
}

// MARK: Reviews

struct Reviews: View {
    @Environment(AppModel.self) private var app
    @State private var writing = false
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Progress reviews").font(.title2.bold())
                Spacer()
                Button(writing ? "Writing…" : "This week") { Task { await weekly() } }
                    .buttonStyle(.bordered)
                    .disabled(writing)
                    .accessibilityHint("Writes a weekly review now")
            }
            Problem(text: problem)
            if let reviews = app.reviews {
                if reviews.isEmpty {
                    Text("None yet. One comes after each workout, and every Sunday evening.").foregroundStyle(Color.ash)
                }
                ForEach(reviews, id: \.id) { ReviewCard(review: $0) }
            } else {
                Text("Reviews come from Prometheus.").foregroundStyle(Color.ash)
            }
        }
    }

    private func weekly() async {
        writing = true
        defer { writing = false }
        do {
            try await app.writeWeeklyReview()
            problem = nil
        } catch {
            problem = describe(error)
        }
    }
}

struct ReviewCard: View {
    @Environment(AppModel.self) private var app
    let review: Schemas.ReviewOut
    @State private var problem: String?
    @State private var busy: Int?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(review.period).font(.subheadline.bold()).foregroundStyle(Color.ember)
            if let id = review.sessionId, let travel = app.travelSessions[id] { TravelLabel(name: travel).font(.subheadline) }
            Text(review.headline).font(.headline)
            list("Improving", review.improving)
            list("Stalled", review.stalled)
            list("Change", review.change)
            list("Heart and fitness", review.heart ?? [])
            ForEach(Array(review.suggestions.enumerated()), id: \.offset) { index, suggestion in
                suggestionRow(index, suggestion)
            }
            Problem(text: problem)
            if review.builtBy == .rules {
                Text("Written by the rules\(review.fallbackReason.map { ": \($0)" } ?? "").").font(.caption).foregroundStyle(Color.ash)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding()
        .background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
    }

    @ViewBuilder private func list(_ title: String, _ items: [String]) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.subheadline.bold())
                ForEach(items, id: \.self) { Text("• \($0)").font(.callout) }
            }
        }
    }

    private func suggestionRow(_ index: Int, _ s: Schemas.SuggestionOut) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(s.title).font(.callout.bold())
            if let why = s.why?.nilIfEmpty { Text(why).font(.callout).foregroundStyle(Color.ash) }
            switch s.status {
            case .valid:
                HStack {
                    Button(busy == index ? "…" : "Accept") { Task { await answer(index, accept: true) } }
                        .buttonStyle(.borderedProminent)
                    Button("Dismiss") { Task { await answer(index, accept: false) } }
                        .buttonStyle(.bordered)
                }
                .disabled(busy != nil)
            case .accepted: Text("Accepted").font(.caption.bold()).foregroundStyle(.green)
            case .dismissed: Text("Dismissed").font(.caption).foregroundStyle(Color.ash)
            case .rejected: Text("The rules said no: \(s.rule)").font(.caption).foregroundStyle(Color.ash)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.white.opacity(0.05), in: .rect(cornerRadius: 12))
    }

    private func answer(_ index: Int, accept: Bool) async {
        busy = index
        defer { busy = nil }
        do {
            try await app.answer(review, suggestion: index, accept: accept)
            problem = nil
        } catch {
            problem = describe(error)
        }
    }
}

extension Schemas.ReviewOut {
    /// "After Wed, Dec 16" for a session review, "Week of Dec 10 to Dec 16" for a weekly one.
    var period: String {
        switch kind {
        case .session: "After the workout, \(periodEnd.shortDay)"
        case .weekly: "Week, \(periodStart.shortDay) to \(periodEnd.shortDay)"
        }
    }
}

extension Schemas.SuggestionOut {
    /// The suggestion in a line: "Add weight: Smith squat to 95 lb".
    var title: String {
        let move = exerciseId?.nilIfEmpty?.replacingOccurrences(of: "_", with: " ")
        switch kind {
        case .addWeight:
            return "Add weight" + (move.map { ": \($0)" } ?? "") + (weightLb.map { " to \(number($0)) lb" } ?? "")
        case .swapMove:
            let replacement = replacementId?.nilIfEmpty?.replacingOccurrences(of: "_", with: " ")
            return "Swap" + (move.map { " \($0)" } ?? " a move") + (replacement.map { " for \($0)" } ?? "")
        case .easierWeek:
            return "An easier week"
        }
    }
}
