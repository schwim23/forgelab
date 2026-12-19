import AuthenticationServices
import SwiftUI

/// The way in: Sign in with Apple, and an invite code the first time.
struct SignInView: View {
    let app: AppModel
    @State private var flow: SignInFlow

    init(app: AppModel) {
        self.app = app
        _flow = State(initialValue: SignInFlow(server: app))
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                VStack(alignment: .leading, spacing: 6) {
                    Image(systemName: "dumbbell.fill").font(.largeTitle).foregroundStyle(Color.ember)
                    Text("Forge Lab").font(.largeTitle.bold())
                    Text(app.signInNote ?? "Sign in to see your own workouts.").foregroundStyle(Color.ash)
                        .accessibilityIdentifier("signInNote")
                }
                .padding(.top, 24)
                SignInOptions(flow: flow)
            }
            .padding(24)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(Color.coal.ignoresSafeArea())
    }
}

struct SignInOptions: View {
    @Environment(\.scenePhase) private var phase
    @Bindable var flow: SignInFlow
    @State private var login = ""
    /// The nonce Apple was given: a newer one may be fetched while its sheet is up.
    @State private var appleNonce: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if flow.held != nil { inviteNeeded }
            Problem(text: flow.problem)
            if let providers = flow.providers {
                options(providers)
            } else if flow.loading {
                ProgressView("Asking Prometheus…").frame(maxWidth: .infinity)
            } else {
                Text("The iPhone needs the Tailscale app on to reach Prometheus.").font(.footnote).foregroundStyle(Color.ash)
                Button("Try again") { Task { await flow.load() } }.buttonStyle(Primary())
            }
        }
        .task {
            await flow.load()
            while !Task.isCancelled {
                try? await Task.sleep(for: SignInFlow.nonceAge)
                if !Task.isCancelled { await flow.freshNonce() }
            }
        }
        .onChange(of: phase) { _, now in  // the timer stops while the app is away
            if now == .active { Task { if flow.providers == nil { await flow.load() } else { await flow.freshNonce() } } }
        }
    }

    @ViewBuilder private func options(_ providers: Schemas.Providers) -> some View {
        if providers.apple { apple } else { Text("Sign in with Apple is off on this server.").foregroundStyle(Color.ash) }
        if flow.held == nil {
            VStack(alignment: .leading, spacing: 6) {
                Text("First time here?").font(.headline)
                inviteField
                Text("The owner makes it in Settings > Household.").font(.footnote).foregroundStyle(Color.ash)
            }
        }
        #if DEBUG
        if providers.dev { dev }
        #endif
    }

    private var inviteField: some View {
        TextField("Invite code, like K7QMB-X2RTN", text: $flow.invite)
            .textInputAutocapitalization(.characters).autocorrectionDisabled()
            .textFieldStyle(.roundedBorder).accessibilityIdentifier("invite")
    }

    /// You're you; the server only wants an invite. No need to do Apple again.
    private var inviteNeeded: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("One more thing: your invite code").font(.headline)
            inviteField
            Button("Carry on") { Task { await flow.sendAgain() } }
                .buttonStyle(Primary())
                .disabled(flow.busy || flow.invite.trimmingCharacters(in: .whitespaces).isEmpty)
        }
        .padding().background(.white.opacity(0.06), in: .rect(cornerRadius: 16))
    }

    private var apple: some View {
        SignInWithAppleButton(.signIn) { request in
            request.requestedScopes = [.fullName]
            appleNonce = flow.nonce
            request.nonce = appleNonce?.sha256Hex
        } onCompletion: { result in
            switch result {
            case .success(let answer):
                guard let id = answer.credential as? ASAuthorizationAppleIDCredential, let nonce = appleNonce,
                      let token = id.identityToken.flatMap({ String(data: $0, encoding: .utf8) }) else {
                    flow.failed("Apple sign-in didn't finish. Try again.")
                    return
                }
                let name = id.fullName.map { PersonNameComponentsFormatter.localizedString(from: $0, style: .default) }?.nilIfEmpty
                Task { await flow.send(.apple(token: token, nonce: nonce, name: name)) }
            case .failure(let error):
                if (error as? ASAuthorizationError)?.code == .canceled { return }
                flow.failed("Apple sign-in didn't finish. Is this iPhone signed in to iCloud?")
            }
        }
        .signInWithAppleButtonStyle(.white)
        .frame(height: 50)
        .disabled(flow.nonce == nil || flow.busy)
    }

    #if DEBUG
    private var dev: some View {
        HStack {
            TextField("Test login", text: $login)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .textFieldStyle(.roundedBorder).accessibilityIdentifier("devLogin")
            Button("Test sign-in") { Task { await flow.send(.dev(login: login)) } }
                .buttonStyle(.bordered).disabled(login.isEmpty || flow.busy)
        }
    }
    #endif
}
