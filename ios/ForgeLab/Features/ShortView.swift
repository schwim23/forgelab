import SwiftUI

/// Quick 10 or Stretch 5: built as it opens, in the kind that suits your goals or the moment. Pick another, skip a
/// move, start.
struct ShortView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let kind: Schemas.ShortPlanRequest.KindPayload
    @State private var skip: Set<String> = []
    @State private var skipping: ShortLine?
    @State private var building = true
    @State private var problem: String?

    private var plan: Schemas.PlanOut? { app.short.flatMap { $0.plan.focus.rawValue == kind.rawValue ? $0 : nil } }
    private var styles: [Schemas.ShortStyle] { kind == .quick ? [.strength, .bursts, .circuit] : [.primer, .cooldown, .reset] }
    private var machine: Schemas.ProfileOut.CardioPayload { app.profile?.cardio ?? .treadmill }
    /// On the floor, rather than the treadmill or bike. Nil when it isn't bursts.
    private var floor: Bool? {
        plan?.plan.parts.first { $0.kind == .bursts }.map { $0.steps.contains { $0.mode == .bodyweight } }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Picker("Kind", selection: Binding(get: { plan?.plan.style }, set: { build($0) })) {
                    ForEach(styles, id: \.self) { Text($0.title).tag(Optional($0)) }
                }
                .pickerStyle(.segmented)
                if let floor, machine != .bodyweight {
                    Picker("Bursts on", selection: Binding(get: { floor }, set: { build(.bursts, on: $0 ? .floor : .cardio) })) {
                        Text(machine == .bike ? "Bike" : "Treadmill").tag(false)
                        Text("Floor").tag(true)
                    }
                    .pickerStyle(.segmented)
                }
                if let plan { preview(plan) } else if building { ProgressView().frame(maxWidth: .infinity).padding(40) }
                Problem(text: problem)
                if problem != nil { Button("Try again") { build(plan?.plan.style) }.buttonStyle(.bordered) }
            }
            .padding()
            .disabled(building)
        }
        .navigationTitle(kind.rawValue.focusName)
        .task { if plan == nil || problem != nil { build(nil) } }
        .onChange(of: app.workout == nil) { _, over in if over { dismiss() } }  // done: back to Today
        .confirmationDialog(skipping?.name ?? "", isPresented: Binding(get: { skipping != nil }, set: { if !$0 { skipping = nil } }), titleVisibility: .visible) {
            Button("Leave it out and build again") {
                if let move = skipping?.exerciseId { skip.insert(move) }
                build(plan?.plan.style)
            }
        }
    }

    @ViewBuilder private func preview(_ plan: Schemas.PlanOut) -> some View {
        let shape = plan.plan.shape
        if let travel = app.travelName(app.shortProfile) { TravelLabel(name: travel).font(.subheadline.bold()) }
        Text(plan.plan.why ?? plan.plan.style?.about ?? "").foregroundStyle(Color.ash)
        ForEach(plan.warnings ?? [], id: \.self) { Problem(text: $0) }
        Button("Start") { app.startShort() }.buttonStyle(Primary()).disabled(app.workout != nil)
        ForEach(Array(shape.parts.enumerated()), id: \.offset) { _, part in
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(part.kind.partName).font(.headline)
                    Spacer()
                    Text(clock(Double(part.steps.compactMap(\.seconds).reduce(0, +)))).monospacedDigit().foregroundStyle(Color.ash)
                }
                ForEach(ShortLine.lines(part)) { line in
                    let row = HStack(alignment: .firstTextBaseline) {
                        Text(line.name).multilineTextAlignment(.leading)
                        Spacer()
                        Text(line.detail).monospacedDigit().foregroundStyle(line.zone.map { Color.zone($0) } ?? Color.ash)
                    }
                    if line.exerciseId == nil {
                        row
                    } else {
                        Button { skipping = line } label: { row.contentShape(.rect) }
                            .buttonStyle(.plain)
                            .accessibilityHint("Leave this move out")
                    }
                }
            }
            .padding()
            .background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
        }
    }

    private func build(_ style: Schemas.ShortStyle?, on place: Schemas.ShortPlanRequest.BurstsOnPayload? = nil) {
        building = true
        // Skipping a move stays on the treadmill or the floor it was on.
        let place = place ?? (style == .bursts ? floor.map { $0 ? .floor : .cardio } : nil)
        Task {
            defer { building = false }
            do {
                try await app.buildShort(kind, style: style, burstsOn: place, skip: skip)
                problem = nil
            } catch is CancellationError {
            } catch {
                problem = describe(error)
            }
        }
    }
}

extension Schemas.ShortStyle {
    var title: String {
        switch self {
        case .strength: "Pairs"
        case .bursts: "Bursts"
        case .circuit: "Circuit"
        case .primer: "Before"
        case .cooldown: "After"
        case .reset: "Desk"
        }
    }

    /// For one you picked yourself; the planner says why it picked one.
    var about: String {
        switch self {
        case .strength: "Strength pairs: two sets of each lift, 8 to 12 reps, stopping with 2 left"
        case .bursts: "Three 20-second bursts, very hard, with easy time between"
        case .circuit: "Four moves, 40 seconds on and 20 off"
        case .primer: "Moving stretches, to get you ready for a workout"
        case .cooldown: "Held stretches, 30 seconds at a time, for what you trained today"
        case .reset: "Standing or in a chair, for a break from sitting"
        }
    }
}

/// A move in the preview, with its sets, holds or sides together: "Goblet squat  2 × 8–12 @ 40 lb".
struct ShortLine: Identifiable, Hashable {
    let id: Int
    let exerciseId: String?
    let name: String
    let detail: String
    let zone: String?

    static func lines(_ part: PlanShape.Part) -> [ShortLine] {
        let steps = part.steps.enumerated().filter { $0.element.type != .rest }
        var seen = Set<String>()
        return steps.compactMap { i, step in
            let time = clock(Double(step.seconds ?? 0))
            if step.type == .run {
                let how = step.mode == nil ? step.targetMph.map { "\(mph($0)) mph" } : (step.zone ?? "easy").zoneName.lowercased()
                return .init(id: i, exerciseId: step.exerciseId, name: step.name, detail: [time, how].compactMap { $0 }.joined(separator: " · "), zone: step.zone)
            }
            guard seen.insert(step.name).inserted else { return nil }
            let same = steps.filter { $0.element.name == step.name }.map(\.element)
            var words: [String] = []
            if step.side == nil, same.count > 1 { words.append("\(same.count) ×") }
            if let low = step.repsLow, let high = step.repsHigh { words.append("\(low)–\(high)") } else { words.append(time) }
            if step.side != nil { words.append("each side") }
            if let weight = step.weight { words.append("@ \(number(weight)) lb") }
            return .init(id: i, exerciseId: step.exerciseId, name: step.name, detail: words.joined(separator: " "), zone: nil)
        }
    }
}
