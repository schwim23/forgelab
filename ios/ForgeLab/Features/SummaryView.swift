import SwiftUI

/// After the workout: what you did, three quick taps, then new bests and next weights from Prometheus.
struct SummaryView: View {
    @Environment(AppModel.self) private var app
    let controller: WorkoutController
    @State private var effort: Int?
    @State private var energy: Int?
    @State private var sore: Set<String> = []
    @State private var saving = false
    @State private var discarding = false
    static let spots = ["Shoulders", "Elbows", "Wrists", "Lower back", "Hips", "Knees", "Ankles"]

    var body: some View {
        let w = controller.workout
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                if let travel = w.travel { TravelLabel(name: travel).font(.headline) }
                Text("\(w.name ?? w.focus.focusName), done").font(.largeTitle.bold())
                Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 12) {
                    if stretch {
                        stat("Time", clock(w.active(at: w.finishedAt ?? Date())))
                    } else {
                    GridRow { stat("Time", clock(w.active(at: w.finishedAt ?? Date()))); stat("Sets", "\(w.sets.count)") }
                    GridRow {
                        stat("Weight moved", "\(number(w.totalWeight)) lb")
                        if (w.intervalSeconds ?? 0) > 0 && w.runMiles == 0 {
                            stat("Intervals", clock(w.intervalSeconds ?? 0))
                        } else {
                            stat("Run", "\(miles(w.runMiles)) mi")
                        }
                    }
                    }
                }
                if let hr = controller.hr {
                    HeartSummary(hr: hr)
                } else {
                    Text("No heart rate: start the workout with the Watch on to see it here.").font(.footnote).foregroundStyle(Color.ash)
                }
                if let line = app.watch.healthLine {
                    Label(line, systemImage: "heart.text.square").font(.footnote).foregroundStyle(Color.ash)
                }

                if controller.summarySaved {
                    saved
                } else {
                    taps
                    Button(saving ? "Saving…" : "Save") {
                        saving = true
                        Task {
                            await controller.finish(effort: effort, energy: energy, sore: sore.sorted())
                            saving = false
                        }
                    }
                    .buttonStyle(Primary())
                    .disabled(saving)
                    if w.isBarelyStarted {
                        Button("Discard", role: .destructive) { discarding = true }
                            .frame(maxWidth: .infinity)
                            .disabled(saving)
                            .confirmationDialog("Discard these \(clock(w.active(at: w.finishedAt ?? Date())))?", isPresented: $discarding, titleVisibility: .visible) {
                                Button("Discard this workout", role: .destructive) { app.discardWorkout() }
                            } message: {
                                Text("It won't be saved or counted."
                                    + (app.watch.keptByWatch ? " The copy your Watch put in Apple Health stays until you delete it in the Health app." : ""))
                            }
                    }
                }
            }
            .padding()
        }
    }

    private var stretch: Bool { controller.workout.focus == "stretch" }

    private func stat(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading) {
            Text(label).font(.subheadline).foregroundStyle(Color.ash)
            Text(value).font(.title.bold()).monospacedDigit()
        }
    }

    @ViewBuilder private var taps: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Effort").font(.headline)
            Chips(values: Array(1...10), chosen: $effort)
            Text("Energy").font(.headline).padding(.top, 6)
            Chips(values: Array(1...5), chosen: $energy)
            Text("Anything sore?").font(.headline).padding(.top, 6)
            FlowRow(spacing: 8) {
                ForEach(Self.spots, id: \.self) { spot in
                    let on = sore.contains(spot)
                    Button(spot) { if on { sore.remove(spot) } else { sore.insert(spot) } }
                        .buttonStyle(.bordered)
                        .tint(on ? .ember : .gray)
                        .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
        }
    }

    @ViewBuilder private var saved: some View {
        if let result = controller.result {
            if !result.newBests.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("New bests").font(.headline).foregroundStyle(Color.ember)
                    ForEach(result.newBests, id: \.exerciseId) { best in
                        Text("\(best.name): \(best.reps) @ \(number(best.weightLb)) lb (was \(number(best.previousBestLb)))")
                    }
                }
            }
            if !result.nextWeights.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Next time").font(.headline)
                    ForEach(result.nextWeights, id: \.exerciseId) { next in
                        Text("\(next.name): \(next.weightLb.map { "\(number($0)) lb" } ?? "no weight yet"), \(next.repsLow)–\(next.repsHigh)\(next.progressed ? " ↑" : "")")
                    }
                }
            }
            if !stretch { SessionRecap(sessionId: controller.sessionId) }  // a stretch isn't reviewed
        } else if app.queue.waiting == 0 {
            if !stretch { SessionRecap(sessionId: controller.sessionId) }  // sent before the app was last closed
        } else {
            Text("Saved on this phone. It reaches Prometheus by itself when it answers.").foregroundStyle(Color.ash)
            SyncLine()
        }
        Button("Done") { app.closeWorkout() }.buttonStyle(Primary())
    }
}

struct Chips: View {
    let values: [Int]
    @Binding var chosen: Int?

    var body: some View {
        HStack(spacing: 6) {
            ForEach(values, id: \.self) { v in
                Button("\(v)") { chosen = chosen == v ? nil : v }
                    .font(.headline.monospacedDigit())
                    .frame(maxWidth: .infinity, minHeight: 40)
                    .foregroundStyle(chosen == v ? .black : .white)
                    .background(chosen == v ? Color.ember : .white.opacity(0.08), in: .rect(cornerRadius: 10))
                    .accessibilityAddTraits(chosen == v ? .isSelected : [])
            }
        }
    }
}

/// Wraps its children onto as many lines as they need.
struct FlowRow: Layout {
    var spacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = arrange(proposal.width ?? .infinity, subviews)
        return CGSize(width: proposal.width ?? rows.map(\.width).max() ?? 0, height: rows.last.map { $0.y + $0.height } ?? 0)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for row in arrange(bounds.width, subviews) {
            var x = bounds.minX
            for i in row.items {
                let size = subviews[i].sizeThatFits(.unspecified)
                subviews[i].place(at: CGPoint(x: x, y: bounds.minY + row.y), proposal: .init(size))
                x += size.width + spacing
            }
        }
    }

    private func arrange(_ width: CGFloat, _ subviews: Subviews) -> [(items: [Int], y: CGFloat, width: CGFloat, height: CGFloat)] {
        var rows: [(items: [Int], y: CGFloat, width: CGFloat, height: CGFloat)] = []
        var items: [Int] = [], x: CGFloat = 0, y: CGFloat = 0, height: CGFloat = 0
        for (i, view) in subviews.enumerated() {
            let size = view.sizeThatFits(.unspecified)
            if x > 0 && x + size.width > width {
                rows.append((items, y, x - spacing, height))
                (items, x, y, height) = ([], 0, y + height + spacing, 0)
            }
            items.append(i)
            x += size.width + spacing
            height = max(height, size.height)
        }
        if !items.isEmpty { rows.append((items, y, x - spacing, height)) }
        return rows
    }
}

/// "Travel: Marriott Austin", on the summary and in History.
struct TravelLabel: View {
    let name: String
    var body: some View {
        Label("Travel: \(name)", systemImage: "suitcase.fill").foregroundStyle(Color.ember)
    }
}

/// Average and max heart rate, calories, and minutes in each zone, from the Watch.
struct HeartSummary: View {
    let hr: Schemas.HrIn

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 24) {
                if let avg = hr.avgHr { item("Avg heart rate", "\(avg)") }
                if let max = hr.maxHr { item("Max", "\(max)") }
                if let kcal = hr.kcalActive { item("Active kcal", "\(Int(kcal.rounded()))") }
            }
            if let zones = hr.zoneSeconds, zones.count == 5, zones.contains(where: { $0 > 0 }) {
                HStack(alignment: .bottom, spacing: 8) {
                    ForEach(0..<5, id: \.self) { i in
                        VStack(spacing: 4) {
                            Text("\(Int((Double(zones[i]) / 60).rounded()))m").font(.caption.monospacedDigit())
                            RoundedRectangle(cornerRadius: 4).fill(Color.heartZone(i + 1))
                                .frame(height: max(4, 60 * CGFloat(zones[i]) / CGFloat(max(1, zones.max() ?? 1))))
                            Text("Z\(i + 1)").font(.caption2).foregroundStyle(Color.ash)
                        }
                        .frame(maxWidth: .infinity)
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel("Zone \(i + 1): \(Int((Double(zones[i]) / 60).rounded())) minutes")
                    }
                }
            }
        }
    }

    private func item(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading) {
            Text(label).font(.subheadline).foregroundStyle(Color.ash)
            Text(value).font(.title.bold()).monospacedDigit()
        }
    }
}

/// The coach's review of this session, once Prometheus has the finish: the two-line recap as its
/// headline, then what's improving, stalled and worth changing. The server starts writing it when the
/// session is saved, which takes up to a minute, so this waits for it and says so if it doesn't come.
struct SessionRecap: View {
    @Environment(AppModel.self) private var app
    let sessionId: String
    @State private var review: Schemas.ReviewOut?
    @State private var loading = true
    @State private var attempt = 0

    var body: some View {
        Group {
            if let review {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Coach").font(.headline).foregroundStyle(Color.ember)
                    ReviewCard(review: review)
                }
            } else if loading {
                Label("The coach is looking at this session. It can take a minute…", systemImage: "sparkles").font(.footnote).foregroundStyle(Color.ash)
            } else {
                VStack(alignment: .leading, spacing: 6) {
                    Text("The coach's review isn't here yet. It'll be in the Coach tab.").font(.footnote).foregroundStyle(Color.ash)
                    Button("Try again") { attempt += 1 }.buttonStyle(.bordered)
                }
            }
        }
        .task(id: "\(sessionId) \(attempt)") {
            loading = true
            review = await app.waitForReview(session: sessionId)
            loading = false
        }
    }
}
