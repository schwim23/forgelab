import AuthenticationServices
import SwiftUI

/// The way in: Apple, phone, Google if the server has it, and an invite code the first time.
struct SignInView: View {
    let app: AppModel
    @State private var flow: SignInFlow
    @State private var token = ""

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
                DisclosureGroup("Use a device token") {
                    VStack(alignment: .leading, spacing: 10) {
                        SecureField("Paste the device token", text: $token)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                            .textFieldStyle(.roundedBorder)
                        Button("Sign in with the token") { Task { await flow.useDeviceToken(token) } }
                            .buttonStyle(.bordered)
                            .disabled(token.trimmingCharacters(in: .whitespaces).isEmpty || flow.busy)
                        Text("The owner's, from `make token NAME=iphone` on Prometheus.").font(.footnote).foregroundStyle(Color.ash)
                    }
                    .padding(.top, 8)
                }
                .tint(Color.ash).foregroundStyle(Color.ash)
            }
            .padding(24)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(Color.coal.ignoresSafeArea())
    }
}

/// Adding another way to sign in to the account you're in.
struct AddSignInView: View {
    @Environment(\.dismiss) private var dismiss
    @State private var flow: SignInFlow

    init(app: AppModel) { _flow = State(initialValue: SignInFlow(server: app, link: true)) }

    var body: some View {
        NavigationStack {
            ScrollView { SignInOptions(flow: flow).padding(24) }
                .navigationTitle("Add a way to sign in")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Cancel") { dismiss() } }
        }
        .onChange(of: flow.done) { if flow.done { dismiss() } }
    }
}

struct SignInOptions: View {
    @Environment(\.scenePhase) private var phase
    @Bindable var flow: SignInFlow
    @State private var number = ""
    @State private var code = ""
    @State private var login = ""
    /// The nonce Apple was given: a newer one may be fetched while its sheet is up.
    @State private var appleNonce: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if let held = flow.held, !flow.link { inviteNeeded(held) }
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
        if providers.apple { apple }
        if providers.phone { phone(inLog: providers.phoneCodesInLog) }
        if let id = providers.googleClientId {
            Button { Task { await flow.google(clientID: id, anchor: Self.window) } } label: {
                Label("Sign in with Google", systemImage: "globe").font(.title3.weight(.medium)).frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.bordered).disabled(flow.busy)
        }
        if flow.held == nil && !flow.link {
            VStack(alignment: .leading, spacing: 6) {
                Text("First time here?").font(.headline)
                inviteField
                Text("The owner makes it in Settings > Household.\(providers.phone ? " Type it before you ask for a phone code." : "")").font(.footnote).foregroundStyle(Color.ash)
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

    /// You're you; the server only wants an invite. No need to do Apple, Google or the phone again.
    private func inviteNeeded(_ held: Proof) -> some View {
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

    private func phone(inLog: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("With your phone number").font(.headline)
            if let sent = flow.codeSent {
                Text(inLog ? "No text service is set up, so the code is in the server's log: ask the owner."
                           : "If \(sent.number) is in the household, or your invite code is good, a code is on its way.")
                    .font(.footnote).foregroundStyle(Color.ash)
                HStack {
                    TextField("6-digit code", text: $code)
                        .keyboardType(.numberPad).textContentType(.oneTimeCode).textFieldStyle(.roundedBorder)
                    Button("Sign in") { Task { await flow.send(.phone(request: sent.request, number: sent.number, code: code)) } }
                        .buttonStyle(.borderedProminent).foregroundStyle(.black)
                        .disabled(code.wholeMatch(of: /\d{6}/) == nil || flow.busy)
                }
                Button("Another number, or a new code") { code = ""; flow.otherNumber() }.font(.footnote)
            } else {
                HStack {
                    TextField("Phone number", text: $number)
                        .keyboardType(.phonePad).textContentType(.telephoneNumber).textFieldStyle(.roundedBorder)
                    Button("Text me a code") { Task { await flow.sendCode(to: number) } }
                        .buttonStyle(.bordered).disabled(number.filter(\.isNumber).count < 8 || flow.busy)
                }
            }
        }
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

    private static var window: UIWindow? {
        UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow }.first
    }
}
