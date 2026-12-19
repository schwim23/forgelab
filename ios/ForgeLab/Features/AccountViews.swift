import SwiftUI

extension Schemas.IdentityOut {
    var title: String {
        switch provider {
        case .apple: "Apple"
        case .google: "Google"
        case .phone: label.map { "Phone, \($0)" } ?? "Phone"
        case .dev: "Test login"
        }
    }
}

/// Who you are, how you sign in, and signing out, at the top of Settings. Each alert or sheet hangs on its
/// own button: on the Section, every row would present it.
struct AccountSection: View {
    @Environment(AppModel.self) private var app
    @State private var name = ""
    @State private var renaming = false
    @State private var adding = false
    @State private var leaving = false
    @State private var removing: Schemas.IdentityOut?
    @State private var signingOut = false
    @State private var problem: String?

    var body: some View {
        Section {
            if let me = app.me {
                Button { name = me.name; renaming = true } label: {
                    LabeledContent("Name") { Text(me.name) }.foregroundStyle(.white)
                }
                .accessibilityIdentifier("accountName")
                .alert("Your name", isPresented: $renaming) {
                    TextField("Name", text: $name)
                    Button("Save") {
                        Task { do { try await app.rename(name); problem = nil } catch { problem = describe(error) } }
                    }
                    Button("Cancel", role: .cancel) {}
                }
                if me.identities.isEmpty { LabeledContent("Sign-in", value: "Device token") }
                ForEach(me.identities, id: \.id) { identity in
                    HStack {
                        VStack(alignment: .leading) {
                            Text(identity.title)
                            Text("Added \(identity.createdAt.formatted(date: .abbreviated, time: .omitted))").font(.footnote).foregroundStyle(Color.ash)
                        }
                        Spacer()
                        Button("Remove", role: .destructive) { removing = identity }
                            .buttonStyle(.bordered)
                            .alert("Remove \(identity.title)?", isPresented: Binding(get: { removing?.id == identity.id }, set: { if !$0 { removing = nil } })) {
                                Button("Remove", role: .destructive) {
                                    Task { do { try await app.removeIdentity(identity.id); problem = nil } catch { problem = describe(error) } }
                                }
                                Button("Cancel", role: .cancel) {}
                            } message: {
                                Text("You won't be able to sign in with it any more, and your other phones are signed out.")
                            }
                    }
                }
                Button("Add a way to sign in") { adding = true }
                    .sheet(isPresented: $adding) { AddSignInView(app: app) }
                NavigationLink("Phones signed in") { PhonesView() }
                if me.isOwner { NavigationLink("Household") { HouseholdView() } }
            } else {
                Text("Signed in with a device token.")
            }
            Button(signingOut ? "Signing out…" : "Sign out", role: .destructive) { leaving = true }
                .disabled(app.workout != nil || signingOut)
                .confirmationDialog("Sign out?", isPresented: $leaving, titleVisibility: .visible) {
                    Button("Sign out", role: .destructive) {
                        signingOut = true
                        Task { await app.signOut(); signingOut = false }
                    }
                } message: {
                    Text(message)
                }
            Problem(text: problem)
        } header: {
            Text("Account")
        } footer: {
            if app.workout != nil { Text("Finish the workout and save it to sign out.") }
        }
    }

    private var message: String {
        var parts: [String] = []
        if app.queue.waiting > 0 { parts.append("What hasn't reached Prometheus yet stays here until you sign in again.") }
        if app.me?.identities.isEmpty ?? true { parts.append("You'll need a device token to get back in, unless you add another way to sign in first.") }
        return parts.isEmpty ? "Your workouts stay on Prometheus." : parts.joined(separator: " ")
    }
}

struct PhonesView: View {
    @Environment(AppModel.self) private var app
    @State private var phones: [Schemas.PhoneSession]?
    @State private var problem: String?

    var body: some View {
        List {
            ForEach(phones ?? [], id: \.id) { phone in
                HStack {
                    VStack(alignment: .leading) {
                        Text(phone.device.isEmpty ? "A phone" : phone.device)
                        Text(phone.current ? "This phone" : "Last used \(phone.lastUsedAt.formatted(.relative(presentation: .named)))")
                            .font(.footnote).foregroundStyle(Color.ash)
                    }
                    Spacer()
                    if !phone.current { Button("Sign out", role: .destructive) { signOut(phone.id) }.buttonStyle(.bordered) }
                }
            }
            if phones?.isEmpty == true { Text("None: you're using a device token, which `make tokens` on Prometheus lists.").foregroundStyle(Color.ash) }
            Problem(text: problem)
        }
        .navigationTitle("Phones signed in")
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        do { (phones, problem) = (try await app.phones(), nil) } catch is CancellationError {} catch { problem = describe(error) }
    }

    private func signOut(_ id: Int) {
        Task {
            do { try await app.signOutPhone(id); await load() } catch { problem = describe(error) }
        }
    }
}

/// For the owner: who's in, and one-time codes for anyone new.
struct HouseholdView: View {
    @Environment(AppModel.self) private var app
    @State private var household: Schemas.HouseholdOut?
    @State private var name = ""
    @State private var made: Schemas.InviteMade?
    @FocusState private var typing: Bool
    @State private var removing: Schemas.Member?
    @State private var working = false
    @State private var problem: String?

    var body: some View {
        List {
            Section("Members") {
                ForEach(household?.members ?? [], id: \.id) { member in
                    HStack {
                        VStack(alignment: .leading) {
                            Text(member.name)
                            Text(member.isOwner ? "Owner" : "Joined \(member.joined.formatted(date: .abbreviated, time: .omitted))")
                                .font(.footnote).foregroundStyle(Color.ash)
                        }
                        Spacer()
                        if !member.isOwner { Button("Remove", role: .destructive) { removing = member }.buttonStyle(.bordered) }
                    }
                }
            }
            Section {
                TextField("Their name", text: $name).focused($typing).accessibilityIdentifier("inviteName")
                Button(working ? "Making…" : "Make an invite code") { invite() }
                    .disabled(working || name.trimmingCharacters(in: .whitespaces).isEmpty)
                if let made {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(made.code).font(.title.monospaced().bold()).foregroundStyle(Color.ember)
                            .textSelection(.enabled).accessibilityIdentifier("inviteCode")
                        Text("For \(made.name ?? "someone new"). It works once, until \(made.expiresAt.formatted(date: .abbreviated, time: .shortened)), and isn't shown again.")
                            .font(.footnote).foregroundStyle(Color.ash)
                        HStack {
                            ShareLink(item: "Your Forge Lab invite code is \(made.code). Type it when you sign in; it works once.")
                            Button("Copy", systemImage: "doc.on.doc") { UIPasteboard.general.string = made.code }
                        }
                        .buttonStyle(.bordered)
                    }
                }
            } header: {
                Text("Invite someone")
            } footer: {
                Text("They need Forge Lab on their iPhone, and Tailscale on with access to Prometheus.")
            }
            if let invites = household?.invites, !invites.isEmpty {
                Section("Not used yet") {
                    ForEach(invites, id: \.id) { invite in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(invite.name ?? "Someone new")
                                Text("Until \(invite.expiresAt.formatted(date: .abbreviated, time: .omitted))").font(.footnote).foregroundStyle(Color.ash)
                            }
                            Spacer()
                            Button("Cancel", role: .destructive) { act { try await app.cancelInvite(invite.id); if made?.id == invite.id { made = nil } } }
                                .buttonStyle(.bordered)
                        }
                    }
                }
            }
            Problem(text: problem)
        }
        .navigationTitle("Household")
        .task { await load() }
        .refreshable { await load() }
        .alert("Remove \(removing?.name ?? "")?", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
               presenting: removing) { member in
            Button("Remove", role: .destructive) { act { try await app.removeMember(member.id) } }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("They're signed out everywhere. Their workouts are kept, and a new invite brings them back.")
        }
    }

    private func load() async {
        do { (household, problem) = (try await app.household(), nil) } catch is CancellationError {} catch { problem = describe(error) }
    }

    private func invite() {
        (working, typing) = (true, false)  // the keyboard would cover the code
        act {
            defer { working = false }
            made = try await app.invite(name: name.trimmingCharacters(in: .whitespaces))
            name = ""
        }
    }

    private func act(_ work: @escaping () async throws -> Void) {
        Task {
            do { try await work(); await load() } catch { problem = describe(error) }
        }
    }
}
