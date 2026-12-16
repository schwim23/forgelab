import SwiftUI

/// Pick time, focus and tweaks; Prometheus builds the session; preview it, skip moves, start.
struct BuildView: View {
    @Environment(AppModel.self) private var app
    @State private var building = false
    @State private var problem: String?

    var body: some View {
        @Bindable var app = app
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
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
                        Toggle("Treadmill runs", isOn: Binding(get: { app.request.run ?? true }, set: { app.request.run = $0 }))
                        if app.request.run ?? true {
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
                    if let plan = app.plan { Preview(plan: plan, rebuild: build) }
                }
                .padding()
            }
            .navigationTitle("Build")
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
    }
}

/// The five parts, each move with its weight and reps, run speeds, then Start.
struct Preview: View {
    @Environment(AppModel.self) private var app
    let plan: Schemas.PlanOut
    let rebuild: () -> Void
    @State private var skipping: Schemas.Step?

    var body: some View {
        let shape = plan.plan.shape
        let runs = Card.cards(from: shape).filter { $0.kind == .run }.compactMap(\.distanceMi).reduce(0, +)
        VStack(alignment: .leading, spacing: 16) {
            Text("\(plan.plan.focus.rawValue.focusName), \(plan.plan.minutes) minutes").font(.title.bold())
            if runs > 0 { Text("\(miles(runs)) mi of running").foregroundStyle(Color.ash) }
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
                        } else if step.exerciseId != nil && step._type != .run {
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
            Button("Start the workout") { app.startWorkout() }
                .buttonStyle(Primary())
        }
        .confirmationDialog(skipping?.name ?? "", isPresented: Binding(get: { skipping != nil }, set: { if !$0 { skipping = nil } }), titleVisibility: .visible) {
            Button("Skip it today and build again") {
                if let id = skipping?.exerciseId { app.request.skip = (app.request.skip ?? []) + [id] }
                rebuild()
            }
        }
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
        if step._type == .run, let d = step.distanceMi, let mph = step.targetMph {
            return "\(miles(d)) mi at \(ForgeLab.mph(mph)) mph"
        }
        var parts: [String] = []
        if let sets = step.sets, sets > 1 { parts.append("\(sets) ×") }
        switch (step.repsLow, step.repsHigh) {
        case let (l?, h?) where l != h: parts.append("\(l)–\(h)")
        case let (l?, _): parts.append("\(l)")
        case let (nil, h?): parts.append("\(h)")
        default: if let s = step.seconds { parts.append(clock(Double(s))) }
        }
        if let w = step.weightLb { parts.append("@ \(number(w)) lb") }
        return parts.joined(separator: " ")
    }
}
