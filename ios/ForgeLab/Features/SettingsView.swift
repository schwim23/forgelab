import SwiftUI

/// Your account, the server and a check that it answers, travel profiles and voice.
struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @AppStorage("speakerListen") private var listenMode: ListenMode = .wakeWord
    @State private var result: String?
    @State private var checking = false
    @State private var editing: Schemas.ProfileOut?
    @State private var adding = false
    @State private var profileProblem: String?

    var body: some View {
        NavigationStack {
            Form {
                AccountSection()
                TrainingSection()
                HeartSection()
                Section("Server") {
                    Text(Server.url?.absoluteString ?? "None in this build").textSelection(.enabled)
                    Text("Set in ios/Config/Server.local.xcconfig. The iPhone needs the Tailscale app on.")
                        .font(.footnote).foregroundStyle(Color.ash)
                }
                Section {
                    Button(checking ? "Checking…" : "Check the connection") { Task { await check() } }.disabled(checking)
                    if let result { Text(result) }
                }
                if let gear = app.profiles.first(where: { $0.id == ProfilePick.home })?.items?.gear, !gear.isEmpty {
                    Section("Home gym") { ForEach(gear, id: \.self) { Text($0) } }
                }
                Section {
                    ForEach(app.profiles.filter(\.isTravel), id: \.id) { profile in
                        Button { editing = profile } label: {
                            VStack(alignment: .leading) {
                                Text(profile.name).foregroundStyle(.white)
                                Text(profile.cardioName + (profile.gaps.isEmpty ? "" : ", nothing for \(profile.gaps.joined(separator: ", "))"))
                                    .font(.footnote).foregroundStyle(Color.ash)
                            }
                        }
                    }
                    .onDelete { offsets in
                        let doomed = offsets.map { app.profiles.filter(\.isTravel)[$0].id }
                        Task {
                            do {
                                for id in doomed { try await app.deleteProfile(id) }
                                profileProblem = nil
                            } catch {
                                profileProblem = describe(error)
                            }
                        }
                    }
                    Button("New profile") { adding = true }
                    if let profileProblem { Problem(text: profileProblem) }
                } header: {
                    Text("Travel profiles")
                } footer: {
                    Text("Tap a profile to edit its checklist; swipe to delete it.")
                }
                Section {
                    Picker("Without AirPods", selection: $listenMode) {
                        ForEach(ListenMode.allCases) { Text($0.title).tag($0) }
                    }
                } header: {
                    Text("Voice")
                } footer: {
                    Text("With the phone's own mic, the coach also hears the TV and the treadmill. “Coach, ten at fifty” keeps it to what you say to it; “Coach” on its own, then the command, works too.")
                }
                VersionSection(app: .current, server: app.serverVersion)
            }
            .navigationTitle("Settings")
            .toolbar { Button("Done") { dismiss() } }
            .task {
                await app.checkHealth()
                try? await app.loadProfiles()
                try? await app.loadSettings()
            }
            .sheet(isPresented: Binding(get: { editing != nil }, set: { if !$0 { editing = nil } })) {
                if let editing { ProfileEditor(editing: editing) }
            }
            .sheet(isPresented: $adding) { ProfileEditor(editing: nil) }
        }
    }

    private func check() async {
        checking = true
        defer { checking = false }
        await app.checkHealth()
        if let health = app.health { result = health; return }
        do {
            try await app.loadMe()
            try await app.loadRecommendation()
            result = app.me.map { "Connected. You're signed in as \($0.name)." } ?? "Connected."
        } catch {
            result = describe(error)
        }
    }
}

/// What this app and the server are, and whether they go together.
struct VersionSection: View {
    let app: AppVersion
    let server: AppVersion?

    var body: some View {
        Section("Version") {
            LabeledContent("This app", value: app.text).textSelection(.enabled)
            LabeledContent("Server", value: server?.text ?? "Not connected").textSelection(.enabled)
            if let server {
                if let mismatch = app.mismatch(with: server) {
                    Problem(text: mismatch)
                } else {
                    Text("The app and the server match.").font(.footnote).foregroundStyle(Color.ash)
                }
            }
        }
    }
}
