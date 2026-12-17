import SwiftUI

/// The device token, typed once and kept in the Keychain, and a check that Prometheus takes it.
struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @AppStorage("speakerListen") private var listenMode: ListenMode = .wakeWord
    @State private var token = ""
    @State private var result: String?
    @State private var checking = false
    @State private var editing: Schemas.ProfileOut?
    @State private var adding = false
    @State private var profileProblem: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("Server") {
                    Text(Server.url?.absoluteString ?? "None in this build").textSelection(.enabled)
                    Text("Set in ios/Config/Server.xcconfig. The iPhone needs the Tailscale app on.")
                        .font(.footnote).foregroundStyle(Color.ash)
                }
                Section {
                    SecureField(app.token == nil ? "Paste the device token" : "Saved. Paste a new one to replace it", text: $token)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button("Save the token") {
                        app.setToken(token)
                        token = ""
                        Task { await check() }
                    }
                    .disabled(token.trimmingCharacters(in: .whitespaces).isEmpty)
                    if app.token != nil {
                        Button("Remove the token", role: .destructive) { app.setToken(""); result = nil }
                    }
                } header: {
                    Text("Device token")
                } footer: {
                    Text("From `make token NAME=iphone` on Prometheus. It stays in this phone's Keychain.")
                }
                Section {
                    Button(checking ? "Checking…" : "Check the connection") { Task { await check() } }.disabled(checking)
                    if let result { Text(result) }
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
                    Text("Home is built in. Tap a profile to edit its checklist; swipe to delete it.")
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
                Section {
                    Text("Forge Lab \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "") (\(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? ""))")
                        .foregroundStyle(Color.ash)
                }
            }
            .navigationTitle("Settings")
            .toolbar { Button("Done") { dismiss() } }
            .task { try? await app.loadProfiles() }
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
            try await app.loadRecommendation()
            result = "Connected. Prometheus accepts this phone's token."
        } catch {
            result = describe(error)
        }
    }
}
