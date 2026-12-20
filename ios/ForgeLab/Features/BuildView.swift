import SwiftUI

/// Pick time, focus and tweaks; Prometheus builds the session; preview it, skip moves, start.
struct BuildView: View {
    @Environment(AppModel.self) private var app
    @State private var building = false
    @State private var problem: String?
    @State private var newProfile = false

    var body: some View {
        @Bindable var app = app
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    section("Where") { ProfilePicker(newProfile: $newProfile) }
                    section("Time") {
                        Picker("Time", selection: $app.request.minutes) {
                            ForEach(Schemas.PlanRequest.MinutesPayload.allCases, id: \.self) { Text("\($0.rawValue) min").tag($0) }
                        }
                        .pickerStyle(.segmented)
                    }
                    section("Focus") {
                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                            ForEach(Schemas.Focus.allCases, id: \.self) { focus in FocusCard(focus: focus) }
                        }
                    }
                    section("Runs") {
                        Toggle(app.profile?.cardioName ?? "Treadmill runs",
                               isOn: Binding(get: { app.request.run ?? true }, set: { app.request.run = $0 }))
                        if app.request.run ?? true, (app.profile?.cardio ?? .treadmill) == .treadmill {
                            Picker("Run distance per round", selection: Binding(get: { app.request.runDistanceMi ?? 0.5 }, set: { app.request.runDistanceMi = $0 })) {
                                Text("0.25 mi").tag(0.25)
                                Text("0.5 mi").tag(0.5)
                            }
                            .pickerStyle(.segmented)
                        }
                    }
                    section("Intensity") {
                        Picker("Intensity", selection: Binding(get: { app.request.intensity ?? .standard }, set: { app.request.intensity = $0 })) {
                            Text("Easier").tag(Schemas.Intensity.easier)
                            Text("Standard").tag(Schemas.Intensity.standard)
                            Text("Harder").tag(Schemas.Intensity.harder)
                        }
                        .pickerStyle(.segmented)
                        if app.request.intensity ?? .standard == .standard { ReadinessSwitch() }
                    }
                    if let skip = app.request.skip, !skip.isEmpty {
                        section("Skipping today") {
                            Text("\(skip.count) move\(skip.count == 1 ? "" : "s"). Tap a move in the preview to skip it.")
                                .foregroundStyle(Color.ash)
                            Button("Skip nothing") { app.request.skip = [] }
                        }
                    }
                    Button(building ? "Building…" : app.plan == nil ? "Build the session" : "Build it again") { build() }
                        .buttonStyle(Primary())
                        .disabled(building)
                    Problem(text: problem)
                    if let plan = app.plan { Preview(plan: plan, profile: app.planProfile, rebuild: build) { app.startWorkout() } }
                }
                .padding()
            }
            .navigationTitle("Build")
            .task { try? await app.loadProfiles() }
            .sheet(isPresented: $newProfile) {
                ProfileEditor(editing: nil) { saved in app.request.profile = saved.id }
            }
        }
    }

    private func section(_ title: String, @ViewBuilder _ content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.headline)
            content()
        }
    }

    private func build() {
        building = true
        Task {
            defer { building = false }
            do {
                try await app.buildPlan()
                problem = nil
            } catch {
                problem = describe(error)
            }
        }
    }
}

struct FocusCard: View {
    @Environment(AppModel.self) private var app
    let focus: Schemas.Focus

    var body: some View {
        let chosen = app.request.focus == focus
        let recommended = app.recommendation?.focus == focus
        Button {
            app.request.focus = focus
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                if recommended {
                    Text("Recommended").font(.caption.bold()).foregroundStyle(chosen ? .black : Color.ember)
                }
                Text(focus.rawValue.focusName).font(.title3.bold()).multilineTextAlignment(.leading)
                if recommended, let reason = app.recommendation?.reason {
                    Text(reason).font(.caption).lineLimit(2).multilineTextAlignment(.leading)
                }
            }
            .frame(maxWidth: .infinity, minHeight: 92, alignment: .topLeading)
            .padding(12)
            .foregroundStyle(chosen ? .black : .white)
            .background(chosen ? Color.ember : .white.opacity(0.06), in: .rect(cornerRadius: 16))
        }
        .accessibilityAddTraits(chosen ? .isSelected : [])
        .accessibilityIdentifier("focus-\(focus.rawValue)")
    }
}

/// Home or a travel profile, and a warning when the profile has no move for a slot.
struct ProfilePicker: View {
    @Environment(AppModel.self) private var app
    @Binding var newProfile: Bool

    var body: some View {
        @Bindable var app = app
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Picker("Profile", selection: Binding(get: { app.request.profile ?? ProfilePick.home }, set: { app.request.profile = $0 })) {
                    if app.profiles.isEmpty { Text("Home").tag(ProfilePick.home) }
                    ForEach(app.profiles, id: \.id) { profile in
                        Text(profile.isTravel ? "\(profile.name) (travel)" : profile.name).tag(profile.id)
                    }
                }
                .pickerStyle(.menu)
                .labelsHidden()
                Spacer()
                Button("New profile", systemImage: "plus") { newProfile = true }
                    .buttonStyle(.bordered)
            }
            if let profile = app.profile, profile.isTravel {
                Text(profile.cardio == .treadmill ? "Runs on the treadmill." : "\(profile.cardioName) instead of treadmill runs.")
                    .font(.callout).foregroundStyle(Color.ash)
                if !profile.gaps.isEmpty {
                    Problem(text: "No moves here for: \(profile.gaps.joined(separator: ", ")). The session leaves those out.")
                }
            }
        }
    }
}

/// The five parts, each move with its weight and reps, run speeds, then Start.
struct Preview: View {
    @Environment(AppModel.self) private var app
    let plan: Schemas.PlanOut
    let profile: String
    /// Builds it again without a move; nil when it isn't this screen's to rebuild.
    let rebuild: (() -> Void)?
    let start: () -> Void
    @State private var skipping: Schemas.Step?

    var body: some View {
        let shape = plan.plan.shape
        let runCards = Card.cards(from: shape).filter { $0.kind == .run }
        let runs = runCards.filter(\.onTreadmill).compactMap(\.distanceMi).reduce(0, +)
        let intervals = runCards.filter { !$0.onTreadmill }.map(\.plannedSeconds).reduce(0, +)
        VStack(alignment: .leading, spacing: 16) {
            if let travel = app.travelName(profile) {
                Label("Travel: \(travel)", systemImage: "suitcase.fill").font(.subheadline.bold()).foregroundStyle(Color.ember)
            }
            Text(plan.title).font(.title.bold())
            if runs > 0 { Text("\(miles(runs)) mi of running").foregroundStyle(Color.ash) }
            if intervals > 0 {
                Text("\(clock(intervals)) of \(runCards.contains { $0.mode == "bike" } ? "bike" : "bodyweight") intervals")
                    .foregroundStyle(Color.ash)
            }
            if plan.builtBy == .ai || plan.coachNote != nil { CoachNoteView(builtBy: plan.builtBy ?? .rules, note: plan.coachNote) }
            ForEach(plan.warnings ?? [], id: \.self) { Problem(text: $0) }
            ForEach(Array(plan.plan.parts.enumerated()), id: \.offset) { _, part in
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text(part.kind.rawValue.partName).font(.headline)
                        Spacer()
                        Text("\(part.minutes) min\((part.rounds ?? 1) > 1 ? ", \(part.rounds ?? 1) rounds" : "")").foregroundStyle(Color.ash)
                    }
                    ForEach(Array(part.steps.enumerated()), id: \.offset) { _, step in
                        if step._type == .rest {
                            EmptyView()
                        } else if rebuild != nil && step.exerciseId != nil && step._type != .run {
                            Button { skipping = step } label: { StepLine(step: step) }
                                .buttonStyle(.plain)
                                .accessibilityHint("Skip this move today")
                        } else {
                            StepLine(step: step)
                        }
                    }
                }
                .padding()
                .background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
            }
            Button("Start the workout", action: start)
                .buttonStyle(Primary())
        }
        .confirmationDialog(skipping?.name ?? "", isPresented: Binding(get: { skipping != nil }, set: { if !$0 { skipping = nil } }), titleVisibility: .visible) {
            Button("Skip it today and build again") {
                if let id = skipping?.exerciseId { app.request.skip = (app.request.skip ?? []) + [id] }
                rebuild?()
            }
        }
    }
}

extension Schemas.PlanOut {
    /// "Push day, 45 minutes", or the focus when it has no name.
    var title: String { "\(name ?? plan.focus.rawValue.focusName), \(plan.minutes) minutes" }

    /// The AI app that saved it: "From Claude".
    var savedLabel: String { "From \(savedBy?.nilIfEmpty ?? "your AI assistant")" }
}

/// A workout an AI app saved: look it over, then start it. Runs like any other.
struct SavedWorkoutView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let plan: Schemas.PlanOut

    var body: some View {
        ScrollView {
            Preview(plan: plan, profile: plan.profile ?? ProfilePick.home, rebuild: nil) { app.startSaved(plan) }.padding()
        }
        .navigationTitle(plan.savedLabel)
        .navigationBarTitleDisplayMode(.inline)
        // Back to Today after the workout: it's done, or it's waiting in the list again.
        .onChange(of: app.showWorkout) { if !app.showWorkout { dismiss() } }
    }
}

struct StepLine: View {
    let step: Schemas.Step

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(step.name)
            Spacer()
            Text(detail).foregroundStyle(step._type == .run ? Color.zone(step.zone?.rawValue) : Color.ash).monospacedDigit()
        }
        .contentShape(.rect)
    }

    private var detail: String {
        if step._type == .run, let mph = step.targetMph, let s = step.seconds, !step.name.hasPrefix("Run") {
            return [clock(Double(s)), "\(ForgeLab.mph(mph)) mph", step.inclinePct.map { "\($0)%" }].compactMap { $0 }.joined(separator: " · ")
        }
        if step._type == .run, let d = step.distanceMi, let mph = step.targetMph {
            return "\(miles(d)) mi at \(ForgeLab.mph(mph)) mph"
        }
        if step._type == .run, let mode = step.mode {
            let effort = "\((step.zone?.rawValue ?? "easy").zoneName.lowercased()) effort"
            return [step.seconds.map { clock(Double($0)) }, mode == .bike ? "bike, \(effort)" : effort]
                .compactMap { $0 }.joined(separator: " · ")
        }
        var parts: [String] = []
        if let sets = step.sets, sets > 1 { parts.append("\(sets) ×") }
        switch (step.repsLow, step.repsHigh) {
        case let (l?, h?) where l != h: parts.append("\(l)–\(h)")
        case let (l?, _): parts.append("\(l)")
        case let (nil, h?): parts.append("\(h)")
        default: if let s = step.seconds { parts.append(clock(Double(s))) }
        }
        if let id = step.exerciseId, Sides.split.contains(id) || Sides.alternating.contains(id) { parts.append("each side") }
        if let w = step.weightLb { parts.append("@ \(number(w)) lb") }
        return parts.joined(separator: " ")
    }
}

/// Why the coach shaped the plan this way, or why the rules built it alone.
struct CoachNoteView: View {
    let builtBy: Schemas.PlanOut.BuiltByPayload
    let note: CoachNote?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Label(builtBy == .ai ? "Shaped by the coach" : "Built by the rules", systemImage: builtBy == .ai ? "sparkles" : "list.bullet")
                .font(.subheadline.bold()).foregroundStyle(Color.ember)
            if let reason = note?.reason { Text(reason) }
            if let fallback = note?.fallback { Text("The coach wasn't used: \(fallback).").font(.callout).foregroundStyle(Color.ash) }
            ForEach(note?.ruleNotes ?? [], id: \.self) { Text("Rules: \($0)").font(.callout).foregroundStyle(Color.ash) }
            if let dropped = note?.dropped, !dropped.isEmpty {
                DisclosureGroup("\(dropped.count) pick\(dropped.count == 1 ? "" : "s") the rules left out") {
                    ForEach(dropped, id: \.self) { Text($0).font(.callout).frame(maxWidth: .infinity, alignment: .leading) }
                }
                .font(.callout).foregroundStyle(Color.ash)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding()
        .background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
    }
}
