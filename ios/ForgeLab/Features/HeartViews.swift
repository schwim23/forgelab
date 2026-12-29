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
    static let what = "Forge Lab reads your workouts from every app, and daily numbers: heart rate, heart rate variability, VO2 max, breathing rate, steps, distance, calories, exercise minutes and weight. A tired week makes the day's session easier, and the Health tab shows it all over time."
    static let whose = "Connect it only if this iPhone's Health data is yours. It goes to your account on Prometheus. The AI coach sends Claude only weekly averages of resting heart rate, HRV and VO2 max, and whether readiness is good, fair or low. An AI app you connected can read it all."

    static func note(_ state: HeartSync.State) -> String? {
        switch state {
        case .idle: nil
        case .reading(let year): "Reading your Apple Health history: \(year)…"
        case .nothing: "Nothing found in Apple Health. If you have some, allow it in Settings > Health > Data Access & Devices > Forge Lab."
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
                    LabeledContent("Health data", value: "Connected")
                    if let note = HeartWords.note(app.heart.state) { Text(note).font(.footnote).foregroundStyle(Color.ash) }
                    if app.heart.canReadMore { Button("Allow activities and more") { Task { await app.heart.connect() } } }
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
