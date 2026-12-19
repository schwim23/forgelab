import AuthenticationServices
import CryptoKit
import Foundation
import Observation
import UIKit

/// What someone proved about who they are, ready for the server. Kept while they look for their invite code.
enum Proof: Equatable, Sendable {
    case apple(token: String, nonce: String, name: String?)
    case google(token: String, nonce: String)
    case phone(request: String, number: String, code: String)
    #if DEBUG
    case dev(login: String)
    #endif
}

/// The server's side of signing in. The real one is `AppModel`; tests use a fake.
@MainActor
protocol SignInServer: AnyObject {
    func providers() async throws -> Schemas.Providers
    func nonce() async throws -> String
    /// Asks for a code; the answer says which request it's for, and goes back with it.
    func sendCode(to phone: String, invite: String?) async throws -> String
    /// Signs in, or with `link` adds this way of signing in to the account you're in.
    func signIn(_ proof: Proof, invite: String?, link: Bool) async throws
    func useDeviceToken(_ token: String) async throws
}

/// One go at signing in, for the sign-in screen and for adding another way in Settings.
@MainActor @Observable
final class SignInFlow {
    private let server: any SignInServer
    let link: Bool
    private(set) var providers: Schemas.Providers?
    private(set) var loading = false
    private(set) var busy = false
    private(set) var problem: String?
    /// Proved, but the server wants an invite code: typing one sends this again.
    private(set) var held: Proof?
    private(set) var nonce: String?
    private(set) var codeSent: (number: String, request: String)?
    private(set) var done = false
    var invite = ""

    /// The server's nonces last 10 minutes; a new one is fetched before that.
    static let nonceAge: Duration = .seconds(8 * 60)

    init(server: any SignInServer, link: Bool = false) { (self.server, self.link) = (server, link) }

    /// What this server offers, and a nonce for Apple's button, which needs it in hand when it's tapped.
    func load() async {
        loading = true
        defer { loading = false }
        do {
            let found = try await server.providers()
            providers = found
            if found.apple { nonce = try await server.nonce() }
            problem = nil
        } catch is CancellationError {
        } catch {
            problem = if case APIError.status(404) = error {
                "This server doesn't have sign-in yet. Use a device token below."
            } else {
                describe(error)
            }
        }
    }

    func freshNonce() async {
        guard providers?.apple == true, let new = try? await server.nonce() else { return }
        nonce = new
    }

    func sendCode(to phone: String) async {
        await run {
            let request = try await self.server.sendCode(to: phone, invite: self.typedInvite)
            self.codeSent = (phone, request)
        }
    }

    func otherNumber() { (codeSent, problem) = (nil, nil) }

    func google(clientID: String, anchor: ASPresentationAnchor?) async {
        await run {
            let nonce = try await self.server.nonce()
            guard let token = try await GoogleSignIn(clientID: clientID).idToken(nonce: nonce, anchor: anchor) else { return }
            try await self.submit(.google(token: token, nonce: nonce))
        }
    }

    func send(_ proof: Proof) async { await run { try await self.submit(proof) } }

    /// The invite code was typed: the same proof again, with it.
    func sendAgain() async {
        guard let held else { return }
        await send(held)
    }

    func useDeviceToken(_ token: String) async {
        await run {
            try await self.server.useDeviceToken(token)
            self.done = true
        }
    }

    func failed(_ message: String?) { problem = message }

    private var typedInvite: String? { link ? nil : invite.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty }

    private func submit(_ proof: Proof) async throws {
        do {
            try await server.signIn(proof, invite: typedInvite, link: link)
            (held, done) = (nil, true)
        } catch let error as APIError where error.code == 403 {
            held = proof  // known to be them; only the invite is missing or wrong
            throw error
        } catch let error as APIError {
            held = nil
            await freshNonce()
            throw error
        }  // no connection: whatever was held still is
    }

    private func run(_ work: @escaping () async throws -> Void) async {
        guard !busy else { return }
        (busy, problem) = (true, nil)
        defer { busy = false }
        do { try await work() } catch is CancellationError {} catch { problem = describe(error) }
    }
}

extension AppModel: SignInServer {
    private func open() throws -> Client {
        guard let client = client(token: nil) else { throw APIError.noServer }
        return client
    }

    func providers() async throws -> Schemas.Providers {
        switch try await open().providersAuthProvidersGet() {
        case .ok(let ok): return try ok.body.json
        case .undocumented(404, _): throw APIError.status(404)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func nonce() async throws -> String {
        switch try await open().nonceAuthNoncePost() {
        case .created(let made): return try made.body.json.nonce
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// Signed in, it goes with the token: the code is for adding the number, and needs no invite.
    func sendCode(to phone: String, invite: String?) async throws -> String {
        switch try await (client ?? open()).phoneStartAuthPhoneStartPost(body: .json(.init(phone: phone, inviteCode: invite))) {
        case .accepted(let sent): return try sent.body.json.requestId
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func signIn(_ proof: Proof, invite: String?, link: Bool) async throws {
        let client = link ? try authed() : try open()
        let device = UIDevice.current.name
        let visit = visit
        let answer: Schemas.SignInOut
        switch proof {
        case let .apple(token, nonce, name):
            switch try await client.appleAuthApplePost(body: .json(.init(inviteCode: invite, name: name, device: device, link: link,
                                                                          identityToken: token, nonce: nonce))) {
            case .ok(let ok): answer = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        case let .google(token, nonce):
            switch try await client.googleAuthGooglePost(body: .json(.init(inviteCode: invite, device: device, link: link,
                                                                            idToken: token, nonce: nonce))) {
            case .ok(let ok): answer = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        case let .phone(request, number, code):
            switch try await client.phoneVerifyAuthPhoneVerifyPost(body: .json(.init(inviteCode: invite, device: device, link: link,
                                                                                      phone: number, requestId: request, code: code))) {
            case .ok(let ok): answer = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        #if DEBUG
        case let .dev(login):
            switch try await client.devAuthDevPost(body: .json(.init(inviteCode: invite, device: device, link: link, login: login))) {
            case .ok(let ok): answer = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        #endif
        }
        try still(visit)
        enter(token: answer.token, me: answer.me)
    }

    /// A token from `make token` on Prometheus: the owner's. Checked before it's kept.
    func useDeviceToken(_ token: String) async throws {
        let token = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client = client(token: token) else { throw APIError.noServer }
        let visit = visit
        let me: Schemas.MeOut?
        switch try await client.meMeGet() {
        case .ok(let ok): me = try ok.body.json
        case .undocumented(401, _): throw APIError.refused(403, "Prometheus doesn't know that token.")
        case .undocumented(404, _): me = nil  // a server from before sign-in
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
        try still(visit)
        enter(token: token, me: me)
    }

    // MARK: Account and household

    func rename(_ name: String) async throws {
        let visit = visit
        switch try await authed().renameMePatch(body: .json(.init(name: name))) {
        case .ok(let ok):
            let new = try ok.body.json
            try still(visit)
            update(new)
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    /// Removes a way to sign in, which also signs out your other phones.
    func removeIdentity(_ id: Int) async throws {
        switch try await authed().removeIdentityMeIdentitiesIdentityIdDelete(path: .init(identityId: id)) {
        case .noContent: try? await loadMe()
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func phones() async throws -> [Schemas.PhoneSession] {
        switch try await authed().phonesMeSessionsGet() {
        case .ok(let ok): return try ok.body.json
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func signOutPhone(_ id: Int) async throws {
        switch try await authed().signOutPhoneMeSessionsSessionIdDelete(path: .init(sessionId: id)) {
        case .noContent: return
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func household() async throws -> Schemas.HouseholdOut {
        switch try await authed().householdHouseholdGet() {
        case .ok(let ok): return try ok.body.json
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func invite(name: String?) async throws -> Schemas.InviteMade {
        switch try await authed().inviteHouseholdInvitesPost(body: .json(.init(name: name))) {
        case .created(let made): return try made.body.json
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func cancelInvite(_ id: Int) async throws {
        switch try await authed().cancelInviteHouseholdInvitesInviteIdDelete(path: .init(inviteId: id)) {
        case .noContent: return
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }

    func removeMember(_ id: Int) async throws {
        switch try await authed().removeMemberHouseholdMembersUserIdDelete(path: .init(userId: id)) {
        case .noContent: return
        case .undocumented(let code, let payload): throw await APIError.from(code, payload)
        }
    }
}

extension String {
    /// Apple is given the nonce's SHA-256, in hex, and puts that in its token.
    var sha256Hex: String { SHA256.hash(data: Data(utf8)).map { String(format: "%02x", $0) }.joined() }
}

/// Sign in with Google through the system's web sheet: the OAuth code flow with PKCE, for an iOS client
/// id, which has no secret. No Google SDK.
struct GoogleSignIn {
    let clientID: String

    /// "123-abc.apps.googleusercontent.com" turned round, which is the scheme Google sends the answer to.
    var scheme: String { clientID.split(separator: ".").reversed().joined(separator: ".") }
    var redirect: String { "\(scheme):/oauth2redirect" }

    static func random() -> String { base64URL(Data((0..<32).map { _ in UInt8.random(in: .min ... .max) })) }
    static func base64URL(_ data: Data) -> String {
        data.base64EncodedString().replacing("+", with: "-").replacing("/", with: "_").replacing("=", with: "")
    }
    static func challenge(_ verifier: String) -> String { base64URL(Data(SHA256.hash(data: Data(verifier.utf8)))) }

    func page(nonce: String, state: String, verifier: String) -> URL {
        var parts = URLComponents(string: "https://accounts.google.com/o/oauth2/v2/auth")!
        parts.queryItems = [
            .init(name: "client_id", value: clientID), .init(name: "redirect_uri", value: redirect),
            .init(name: "response_type", value: "code"), .init(name: "scope", value: "openid"),
            .init(name: "nonce", value: nonce), .init(name: "state", value: state),
            .init(name: "code_challenge", value: Self.challenge(verifier)), .init(name: "code_challenge_method", value: "S256"),
            .init(name: "prompt", value: "select_account"),
        ]
        return parts.url!
    }

    struct Failed: LocalizedError, Equatable {
        var errorDescription: String? { "Google sign-in didn't finish. Try again." }
    }

    /// The code Google sent back, if it's the answer to this very question.
    static func code(from callback: URL, state: String) throws -> String {
        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        guard items.first(where: { $0.name == "state" })?.value == state,
              let code = items.first(where: { $0.name == "code" })?.value?.nilIfEmpty else { throw Failed() }
        return code
    }

    func exchange(code: String, verifier: String) -> URLRequest {
        var form = URLComponents()
        form.queryItems = [
            .init(name: "client_id", value: clientID), .init(name: "code", value: code),
            .init(name: "code_verifier", value: verifier), .init(name: "grant_type", value: "authorization_code"),
            .init(name: "redirect_uri", value: redirect),
        ]
        var request = URLRequest(url: URL(string: "https://oauth2.googleapis.com/token")!)
        request.httpMethod = "POST"
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data((form.percentEncodedQuery ?? "").replacing("+", with: "%2B").utf8)
        return request
    }

    /// Nil if you closed the sheet.
    @MainActor
    func idToken(nonce: String, anchor: ASPresentationAnchor?) async throws -> String? {
        guard let anchor else { throw Failed() }
        let (state, verifier) = (Self.random(), Self.random())
        guard let callback = try await WebSheet(anchor: anchor).open(page(nonce: nonce, state: state, verifier: verifier), scheme: scheme)
        else { return nil }
        let code = try Self.code(from: callback, state: state)
        let (data, response) = try await URLSession.shared.data(for: exchange(code: code, verifier: verifier))
        struct Answer: Decodable { var id_token: String }
        guard (response as? HTTPURLResponse)?.statusCode == 200, let answer = try? JSONDecoder().decode(Answer.self, from: data)
        else { throw Failed() }
        return answer.id_token
    }
}

@MainActor
private final class WebSheet: NSObject, ASWebAuthenticationPresentationContextProviding {
    private let anchor: ASPresentationAnchor
    private var session: ASWebAuthenticationSession?

    init(anchor: ASPresentationAnchor) { self.anchor = anchor }

    func open(_ url: URL, scheme: String) async throws -> URL? {
        defer { session = nil }
        return try await withCheckedThrowingContinuation { done in
            let session = ASWebAuthenticationSession(url: url, callback: .customScheme(scheme)) { @Sendable callback, error in
                if let callback {
                    done.resume(returning: callback)
                } else if (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin {
                    done.resume(returning: nil)
                } else {
                    done.resume(throwing: error ?? GoogleSignIn.Failed())
                }
            }
            session.presentationContextProvider = self
            self.session = session
            _ = session.start()  // if it can't, the handler above is told why
        }
    }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor { anchor }
}
