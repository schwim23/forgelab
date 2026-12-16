import SwiftUI

/// The device token, typed once and kept in the Keychain, and a check that Prometheus takes it.
struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var token = ""
    @State private var result: String?
    @State private var checking = false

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
                    Text("Forge Lab \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "") (\(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? ""))")
                        .foregroundStyle(Color.ash)
                }
            }
            .navigationTitle("Settings")
            .toolbar { Button("Done") { dismiss() } }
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
