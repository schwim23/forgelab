import SwiftUI

/// A travel profile: describe the gym in a sentence and the server drafts the checklist, or fill it
/// in by hand; check it, then save. Editing an existing profile goes straight to the checklist.
struct ProfileEditor: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let editing: Schemas.ProfileOut?
    var onSaved: (Schemas.ProfileOut) -> Void = { _ in }

    @State private var text = ""
    @State private var name = ""
    @State private var items = Schemas.ProfileItems.empty
    @State private var draft: Schemas.DescribeOut?
    @State private var checklist = false
    @State private var working = false
    @State private var problem: String?

    var body: some View {
        NavigationStack {
            Form {
                if checklist { checklistSections } else { describeSection }
                if let problem { Section { Problem(text: problem) } }
            }
            .navigationTitle(editing == nil ? "New profile" : "Edit profile")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                if checklist {
                    ToolbarItem(placement: .confirmationAction) {
                        Button(working ? "Saving…" : "Save") { Task { await save() } }
                            .disabled(working || !canSave)
                    }
                }
            }
            .interactiveDismissDisabled(working)
        }
        .onAppear {
            guard let editing, !checklist else { return }
            (name, items, checklist) = (editing.name, editing.items ?? .empty, true)
        }
    }

    // MARK: Describe

    @ViewBuilder private var describeSection: some View {
        Section {
            TextField("Profile name, e.g. Hotel gym", text: $name)
            TextField("Dumbbells 5 to 50, two treadmills, a spin bike, a cable crossover", text: $text, axis: .vertical)
                .lineLimit(3...6)
            Button(working ? "Reading it…" : "Fill the checklist") { Task { await describe() } }
                .disabled(working || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        } header: {
            Text("Describe the gym")
        } footer: {
            Text("The coach maps it to the checklist (keywords if the coach is off). You check it before anything is saved.")
        }
        Section {
            Button("Fill it in by hand") { checklist = true }
        }
    }

    private func describe() async {
        working = true
        defer { working = false }
        do {
            let out = try await app.describeGym(text, name: name.trimmed.nilIfEmpty)
            draft = out
            (items, checklist) = (out.items, true)
            if name.trimmed.isEmpty { name = out.name }
            problem = nil
        } catch {
            problem = describe(error)
        }
    }

    // MARK: Checklist

    @ViewBuilder private var checklistSections: some View {
        Section("Name") {
            TextField("Hotel gym", text: $name)
        }
        if let draft {
            Section {
                Text(draft.builtBy == .ai ? "Read by the coach. Check it, then save."
                     : "Read by keywords\(draft.fallbackReason.map { " (\($0))" } ?? ""). Check it, then save.")
                    .font(.callout).foregroundStyle(Color.ash)
                if let unclear = draft.unclear, !unclear.isEmpty {
                    Text("Couldn't place: \(unclear.joined(separator: ", ")). Add them by hand if they fit.")
                        .font(.callout)
                }
                if items == draft.items, !Slot.gaps(draft.coverage.additionalProperties).isEmpty {
                    Problem(text: "No moves here for: \(Slot.gaps(draft.coverage.additionalProperties).joined(separator: ", ")).")
                }
            }
        }
        Section {
            Toggle("Dumbbells", isOn: Binding(
                get: { items.dumbbells != nil },
                set: { items.dumbbells = $0 ? .init(minLb: 5, maxLb: 50, stepLb: 5) : nil }))
            if let bells = items.dumbbells {
                Stepper("From \(number(bells.minLb ?? 5)) lb", value: dumbbell(\.minLb, default: 5), in: 1...50, step: bells.stepLb ?? 5)
                Stepper("To \(number(bells.maxLb)) lb", value: dumbbell(\.maxLb), in: 5...150, step: bells.stepLb ?? 5)
                Picker("In steps of", selection: dumbbell(\.stepLb, default: 5)) {
                    ForEach(Schemas.ProfileItems.dumbbellSteps, id: \.self) { Text("\(number($0)) lb").tag($0) }
                }
                if let issue = items.dumbbellProblem { Problem(text: issue) }
            }
            toggle("Cable machine or functional trainer", \.cable)
            toggle("Smith machine", \.smith)
            Picker("Bench", selection: Binding(get: { items.bench ?? Schemas.ProfileItems.BenchPayload.none }, set: { items.bench = $0 })) {
                Text("None").tag(Schemas.ProfileItems.BenchPayload.none)
                Text("Flat").tag(Schemas.ProfileItems.BenchPayload.flat)
                Text("Adjustable").tag(Schemas.ProfileItems.BenchPayload.adjustable)
            }
            toggle("Bands", \.bands)
            toggle("TRX or suspension straps", \.trx)
        } header: {
            Text("Strength")
        } footer: {
            Text("Bodyweight moves are always there.")
        }
        Section {
            toggle("Treadmill", \.treadmill)
            toggle("Stationary bike", \.bike)
        } header: {
            Text("Cardio")
        } footer: {
            Text("No treadmill: runs become bike intervals, or bodyweight intervals with no bike.")
        }
    }

    private func toggle(_ label: String, _ key: WritableKeyPath<Schemas.ProfileItems, Bool?>) -> some View {
        Toggle(label, isOn: Binding(get: { items[keyPath: key] ?? false }, set: { items[keyPath: key] = $0 }))
    }

    private func dumbbell(_ key: WritableKeyPath<Schemas.DumbbellRange, Double>) -> Binding<Double> {
        Binding(get: { items.dumbbells?[keyPath: key] ?? 0 }, set: { items.dumbbells?[keyPath: key] = $0; items.dumbbells?.stepsLb = nil })
    }

    private func dumbbell(_ key: WritableKeyPath<Schemas.DumbbellRange, Double?>, default value: Double) -> Binding<Double> {
        Binding(get: { items.dumbbells?[keyPath: key] ?? value }, set: { items.dumbbells?[keyPath: key] = $0; items.dumbbells?.stepsLb = nil })
    }

    private var canSave: Bool { !name.trimmed.isEmpty && items.dumbbellProblem == nil }

    private func save() async {
        working = true
        defer { working = false }
        let id = editing?.id ?? ProfileSlug.make(name, taken: Set(app.profiles.map(\.id)))
        do {
            let saved = try await app.saveProfile(id: id, name: name.trimmed, items: items)
            onSaved(saved)
            dismiss()
        } catch {
            problem = describe(error)
        }
    }

    private func describe(_ error: Error) -> String { ForgeLab.describe(error) }
}

extension String {
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}
