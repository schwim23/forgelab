import SwiftUI

/// Asked once, right after someone new signs in: the plan and the coach work from it.
struct GoalsStep: View {
    @Environment(AppModel.self) private var app
    @State private var picks: Set<Goal> = []
    @State private var saving = false
    @State private var problem: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("What are you training for?").font(.largeTitle.bold()).padding(.top, 24)
                Text("Pick one or more. Your sessions and the coach work from this, and you can change it in Settings.")
                    .foregroundStyle(Color.ash)
                ForEach(Goal.allCases) { GoalRow(goal: $0, picks: $picks) }
                Problem(text: problem)
                Button(saving ? "Saving…" : "Carry on") { save() }
                    .buttonStyle(Primary()).disabled(picks.isEmpty || saving)
                Button("Sign out") { Task { await app.signOut() } }
                    .font(.footnote).foregroundStyle(Color.ash).frame(maxWidth: .infinity, minHeight: 44)
            }
            .padding(24)
        }
        .background(Color.coal.ignoresSafeArea())
    }

    private func save() {
        saving = true
        Task {
            defer { saving = false }
            do { try await app.updateSettings(.init(goals: picks.payload)) } catch { problem = describe(error) }
        }
    }
}

struct GoalRow: View {
    let goal: Goal
    @Binding var picks: Set<Goal>

    var body: some View {
        let chosen = picks.contains(goal)
        Button { if chosen { picks.remove(goal) } else { picks.insert(goal) } } label: {
            HStack(spacing: 14) {
                Image(systemName: goal.icon).font(.title2).foregroundStyle(Color.ember).frame(width: 32)
                VStack(alignment: .leading) {
                    Text(goal.title).font(.headline).foregroundStyle(.white)
                    Text(goal.detail).font(.footnote).foregroundStyle(Color.ash)
                }
                Spacer()
                Image(systemName: chosen ? "checkmark.circle.fill" : "circle").font(.title2).foregroundStyle(chosen ? Color.ember : Color.ash)
            }
            .padding().contentShape(.rect)
            .background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(chosen ? .isSelected : [])
        .accessibilityIdentifier("goal-\(goal.rawValue)")
    }
}

/// Everything about how this person trains, from GET /settings: one row each, with what it is now.
struct TrainingSection: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        Section {
            if let s = app.settings {
                row("Goals", s.goalPicks.words) { GoalsEditor(s) }
                row("Program", s.program?.name ?? "None") { ProgramEditor(s) }
                row("Schedule", "\(s.weekdayMinutes.rawValue) min, weekends \(s.weekendMinutes.rawValue) min") { ScheduleEditor(s) }
                row("Running speeds", "Easy from \(mph(s.paceZones.additionalProperties["easy"]?.first ?? 0)) mph") { SpeedsEditor(s) }
                row("Body", s.bodyWeightLb.map { "\(number($0)) lb" } ?? "Weight and heart rate") { BodyEditor(s) }
                row("Classes", "\(s.fullBodyClass), \(s.cardioClass)") { ClassesEditor(s) }
                row("Usual equipment", app.profiles.first { $0.id == s.equipmentProfile }?.name ?? "Home") { EquipmentEditor(s) }
                row("Moves", moves(s)) { MovesEditor(s) }
            } else {
                Text("These come from Prometheus.").foregroundStyle(Color.ash)
            }
        } header: {
            Text("Your training")
        }
    }

    private func row(_ title: String, _ now: String, @ViewBuilder _ editor: () -> some View) -> some View {
        NavigationLink(destination: editor()) {
            VStack(alignment: .leading) {
                Text(title)
                Text(now).font(.footnote).foregroundStyle(Color.ash)
            }
        }
        .accessibilityIdentifier("row-\(title)")
    }

    private func moves(_ s: Schemas.SettingsOut) -> String {
        s.favorites.isEmpty && s.banned.isEmpty ? "No favorites, none left out" : "\(s.favorites.count) favorite\(s.favorites.count == 1 ? "" : "s"), \(s.banned.count) left out"
    }
}

/// A page of settings with a Save button, which goes back once the server has them.
private struct Page<Content: View>: View {
    @Environment(\.dismiss) private var dismiss
    let title: String
    var ready = true
    let save: () async throws -> Void
    @ViewBuilder let content: Content
    @State private var saving = false
    @State private var problem: String?

    var body: some View {
        Form {
            content
            Problem(text: problem)
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            Button(saving ? "Saving…" : "Save") {
                saving = true
                Task {
                    defer { saving = false }
                    do { try await save(); dismiss() } catch { problem = describe(error) }
                }
            }
            .disabled(!ready || saving)
        }
    }
}

private struct GoalsEditor: View {
    @Environment(AppModel.self) private var app
    @State private var picks: Set<Goal>

    init(_ s: Schemas.SettingsOut) { _picks = State(initialValue: s.goalPicks) }

    var body: some View {
        Page(title: "Goals", ready: !picks.isEmpty) {
            try await app.updateSettings(.init(goals: picks.payload))
        } content: {
            Section {
                ForEach(Goal.allCases) { GoalRow(goal: $0, picks: $picks).listRowInsets(.init()).listRowBackground(Color.clear) }
            } footer: {
                Text("At least one. Sessions and the coach's reviews follow from the next one on.")
            }
        }
    }
}

private struct ProgramEditor: View {
    @Environment(AppModel.self) private var app
    @State private var on: Bool
    @State private var name: String
    @State private var starts: Date?
    @State private var ends: Date?
    @State private var notes: String

    init(_ s: Schemas.SettingsOut) {
        _on = State(initialValue: s.program != nil)
        _name = State(initialValue: s.program?.name ?? "")
        _starts = State(initialValue: s.program?.starts.flatMap(Date.init(day:)))
        _ends = State(initialValue: s.program?.ends.flatMap(Date.init(day:)))
        _notes = State(initialValue: s.program?.notes ?? "")
    }

    private var datesFine: Bool { starts.flatMap { s in ends.map { s <= $0 } } ?? true }

    var body: some View {
        Page(title: "Program", ready: !on || (!name.trimmingCharacters(in: .whitespaces).isEmpty && datesFine)) {
            if on {
                try await app.updateSettings(.init(program: .init(name: name.trimmingCharacters(in: .whitespaces), starts: starts?.day,
                                                                   ends: ends?.day, notes: notes.nilIfEmpty)))
            } else {
                try await app.updateSettings(.init(), clearing: [.program])
            }
        } content: {
            Section {
                Toggle("Follow a program", isOn: $on)
            } footer: {
                Text("Something you're working toward over some weeks. The coach keeps it in mind.")
            }
            if on {
                Section { TextField("Name", text: $name).accessibilityIdentifier("programName") }
                Section {
                    date("Start date", $starts)
                    date("End date", $ends)
                } footer: {
                    if !datesFine { Text("It ends before it starts.").foregroundStyle(Color.ember) }
                }
                Section("Notes for the coach") { TextField("What it's for, and how you want to get there", text: $notes, axis: .vertical).lineLimit(3...10) }
            }
        }
    }

    @ViewBuilder private func date(_ title: String, _ value: Binding<Date?>) -> some View {
        Toggle(title, isOn: Binding(get: { value.wrappedValue != nil }, set: { value.wrappedValue = $0 ? Date() : nil }))
        if let day = value.wrappedValue {
            DatePicker(title, selection: Binding(get: { day }, set: { value.wrappedValue = $0 }), displayedComponents: .date).labelsHidden()
        }
    }
}

private struct ScheduleEditor: View {
    @Environment(AppModel.self) private var app
    @State private var weekday: Int
    @State private var weekend: Int
    @State private var rest: Int?
    private let hadRest: Bool

    init(_ s: Schemas.SettingsOut) {
        _weekday = State(initialValue: s.weekdayMinutes.rawValue)
        _weekend = State(initialValue: s.weekendMinutes.rawValue)
        _rest = State(initialValue: s.restWeekday)
        hadRest = s.restWeekday != nil
    }

    var body: some View {
        Page(title: "Schedule") {
            try await app.updateSettings(.init(weekdayMinutes: .init(rawValue: weekday), weekendMinutes: .init(rawValue: weekend), restWeekday: rest),
                                         clearing: rest == nil && hadRest ? [.rest_weekday] : [])
        } content: {
            Section("How long to suggest") {
                minutes("Monday to Friday", $weekday)
                minutes("Weekends", $weekend)
            }
            Section {
                Picker("Rest day", selection: $rest) {
                    Text("None").tag(Int?.none)
                    ForEach(0..<7, id: \.self) { Text(Self.dayName($0)).tag(Int?.some($0)) }
                }
            } footer: {
                Text("A day Today suggests resting. You can still train on it.")
            }
        }
    }

    private func minutes(_ title: String, _ value: Binding<Int>) -> some View {
        Picker(title, selection: value) { ForEach([20, 30, 45, 60], id: \.self) { Text("\($0) min").tag($0) } }
    }

    /// The server's 0 is Monday; Foundation's is Sunday.
    static func dayName(_ day: Int) -> String { Calendar.current.standaloneWeekdaySymbols[(day + 1) % 7] }
}

/// A number typed on the phone: a comma works as a decimal point too.
private func typed(_ text: String) -> Double? { Double(text.trimmingCharacters(in: .whitespaces).replacing(",", with: ".")) }

private struct SpeedsEditor: View {
    @Environment(AppModel.self) private var app
    @State private var low: [PaceZone: String]
    @State private var high: [PaceZone: String]
    @State private var incline: Int

    init(_ s: Schemas.SettingsOut) {
        var (low, high) = ([PaceZone: String](), [PaceZone: String]())
        for zone in PaceZone.allCases {
            let pair = s.paceZones.additionalProperties[zone.rawValue] ?? []
            (low[zone], high[zone]) = (pair.first.map { "\($0)" } ?? "", pair.last.map { "\($0)" } ?? "")  // as they are, unrounded
        }
        (_low, _high, _incline) = (State(initialValue: low), State(initialValue: high), State(initialValue: s.inclinePct))
    }

    private func pair(_ zone: PaceZone) -> [Double]? {
        guard let l = typed(low[zone] ?? ""), let h = typed(high[zone] ?? ""), l > 0, l <= h, h <= 15 else { return nil }
        return [l, h]
    }

    var body: some View {
        Page(title: "Running speeds", ready: PaceZone.allCases.allSatisfy { pair($0) != nil }) {
            let zones = Dictionary(uniqueKeysWithValues: PaceZone.allCases.map { ($0.rawValue, pair($0)!) })
            try await app.updateSettings(.init(inclinePct: incline, paceZones: .init(additionalProperties: zones)))
        } content: {
            Section {
                ForEach(PaceZone.allCases) { zone in
                    HStack {
                        Text(zone.rawValue.zoneName).foregroundStyle(Color.zone(zone.rawValue))
                        Spacer()
                        field("Low", $low, zone)
                        Text("to")
                        field("High", $high, zone)
                    }
                }
            } header: {
                Text("Treadmill, mph")
            } footer: {
                if let bad = PaceZone.allCases.first(where: { pair($0) == nil }) {
                    Text("\(bad.rawValue.zoneName) needs a slower and a faster speed, up to 15 mph.").foregroundStyle(Color.ember)
                }
            }
            Section { Stepper("Walking incline: \(incline)%", value: $incline, in: 0...15) }
        }
    }

    private func field(_ title: String, _ values: Binding<[PaceZone: String]>, _ zone: PaceZone) -> some View {
        TextField(title, text: Binding(get: { values.wrappedValue[zone] ?? "" }, set: { values.wrappedValue[zone] = $0 }))
            .keyboardType(.decimalPad).multilineTextAlignment(.trailing).monospacedDigit().frame(width: 60)
            .textFieldStyle(.roundedBorder).accessibilityLabel("\(zone.rawValue.zoneName), \(title.lowercased())")
    }
}

private struct BodyEditor: View {
    @Environment(AppModel.self) private var app
    @State private var weight: String
    @State private var maxHr: String
    private let before: (weight: String, maxHr: Int?)

    init(_ s: Schemas.SettingsOut) {
        let w = s.bodyWeightLb.map { number($0) } ?? ""
        (_weight, _maxHr) = (State(initialValue: w), State(initialValue: s.maxHr.map(String.init) ?? ""))
        before = (w, s.maxHr)
    }

    private var weightFine: Bool { weight.isEmpty || typed(weight).map { (50...700).contains($0) } ?? false }
    private var hrFine: Bool { maxHr.isEmpty || Int(maxHr).map { (100...230).contains($0) } ?? false }

    var body: some View {
        Page(title: "Body", ready: weightFine && hrFine) {
            // Only a weight that was changed: each one is logged for today.
            try await app.updateSettings(.init(bodyWeightLb: weight == before.weight ? nil : typed(weight), maxHr: Int(maxHr)),
                                         clearing: maxHr.isEmpty && before.maxHr != nil ? [.max_hr] : [])
        } content: {
            Section {
                HStack { Text("Body weight"); Spacer(); TextField("lb", text: $weight).keyboardType(.decimalPad).multilineTextAlignment(.trailing) }
            } footer: {
                Text(weightFine ? "In pounds. A new one is logged for today." : "Between 50 and 700 lb.")
            }
            Section {
                HStack { Text("Max heart rate"); Spacer(); TextField("Not set", text: $maxHr).keyboardType(.numberPad).multilineTextAlignment(.trailing) }
            } footer: {
                Text(hrFine ? "Beats a minute. It sets the heart-rate zones; leave it empty for none." : "Between 100 and 230.")
            }
        }
    }
}

private struct ClassesEditor: View {
    @Environment(AppModel.self) private var app
    @State private var names: ClassNames

    init(_ s: Schemas.SettingsOut) { _names = State(initialValue: ClassNames(s)) }

    private func trimmed(_ s: String) -> String { s.trimmingCharacters(in: .whitespacesAndNewlines) }
    private func fine(_ s: String) -> Bool { (1...40).contains(trimmed(s).count) }

    var body: some View {
        Page(title: "Classes", ready: fine(names.fullBody) && fine(names.cardio)) {
            try await app.updateSettings(.init(fullBodyClass: trimmed(names.fullBody), cardioClass: trimmed(names.cardio)))
        } content: {
            Section {
                TextField("Full-body class", text: $names.fullBody)
            } header: { Text("Full-body class") } footer: { Text("Works the legs too, so the next day goes easy on them.") }
            Section {
                TextField("Cardio class", text: $names.cardio)
            } header: { Text("Cardio class") } footer: { Text("What you call the classes you do somewhere else, for logging them on Today.") }
        }
    }
}

private struct EquipmentEditor: View {
    @Environment(AppModel.self) private var app
    @State private var pick: String

    init(_ s: Schemas.SettingsOut) { _pick = State(initialValue: s.equipmentProfile) }

    var body: some View {
        Page(title: "Usual equipment") { try await app.setEquipment(pick) } content: {
            Section {
                Picker("Start from", selection: $pick) {
                    if app.profiles.isEmpty { Text("Home").tag(ProfilePick.home) }
                    ForEach(app.profiles, id: \.id) { Text($0.name).tag($0.id) }
                }
                .pickerStyle(.inline).labelsHidden()
            } footer: {
                Text("Where Build starts. Everyone in the household shares the profiles; this choice is yours.")
            }
        }
        .task { try? await app.loadProfiles() }
    }
}

/// Moves to favor or leave out. Any move that has come up in your history or the plan on screen can be picked.
private struct MovesEditor: View {
    @Environment(AppModel.self) private var app
    @State private var picks: [String: Pick]

    enum Pick: Hashable { case neither, favorite, banned }

    init(_ s: Schemas.SettingsOut) {
        _picks = State(initialValue: Dictionary(s.favorites.map { ($0, .favorite) } + s.banned.map { ($0, .banned) }, uniquingKeysWith: { $1 }))
    }

    var body: some View {
        let names = app.moveNames
        let ids = Set(names.keys).union(picks.keys).sorted { (names[$0] ?? $0) < (names[$1] ?? $1) }
        Page(title: "Moves") {
            let favorites = picks.filter { $0.value == .favorite }.keys.sorted()
            let banned = picks.filter { $0.value == .banned }.keys.sorted()
            try await app.updateSettings(.init(favorites: favorites, banned: banned))
        } content: {
            Section {
                if ids.isEmpty { Text("Build a session first; its moves show up here.").foregroundStyle(Color.ash) }
                ForEach(ids, id: \.self) { id in
                    Picker(names[id] ?? id.replacing("_", with: " ").capitalized, selection: Binding(get: { picks[id] ?? .neither }, set: { picks[id] = $0 })) {
                        Text("No preference").tag(Pick.neither)
                        Text("Favorite").tag(Pick.favorite)
                        Text("Leave out").tag(Pick.banned)
                    }
                }
            } footer: {
                Text("Moves from your history and your last plan. Favorites come up more; moves left out never do.")
            }
        }
    }
}

extension AppModel {
    var moveNames: [String: String] {
        var names = Dictionary((history?.moves ?? []).map { ($0.exerciseId, $0.name) }, uniquingKeysWith: { $1 })
        for step in plan?.plan.parts.flatMap(\.steps) ?? [] where step._type != .run && step._type != .rest {
            if let id = step.exerciseId { names[id] = step.name }
        }
        return names
    }
}
