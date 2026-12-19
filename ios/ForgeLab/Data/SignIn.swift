import CryptoKit
import Foundation
import Observation
import UIKit

/// What someone proved about who they are, ready for the server. Kept while they look for their invite code.
enum Proof: Equatable, Sendable {
    case apple(token: String, nonce: String, name: String?)
    #if DEBUG
    case dev(login: String)
    #endif
}

/// The server's side of signing in. The real one is `AppModel`; tests use a fake.
@MainActor
protocol SignInServer: AnyObject {
    func providers() async throws -> Schemas.Providers
    func nonce() async throws -> String
    func signIn(_ proof: Proof, invite: String?) async throws
}

/// One go at signing in with Apple.
@MainActor @Observable
final class SignInFlow {
    private let server: any SignInServer
    private(set) var providers: Schemas.Providers?
    private(set) var loading = false
    private(set) var busy = false
    private(set) var problem: String?
    /// Proved, but the server wants an invite code: typing one sends this again.
    private(set) var held: Proof?
    private(set) var nonce: String?
    private(set) var done = false
    var invite = ""

    /// The server's nonces last 10 minutes; a new one is fetched before that.
    static let nonceAge: Duration = .seconds(8 * 60)

    init(server: any SignInServer) { self.server = server }

    /// Whether the server can be reached and has Apple on, and a nonce for Apple's button, which needs it in hand when it's tapped.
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
                "This server is too old for this app. Update it, then try again."
            } else {
                describe(error)
            }
        }
    }

    func freshNonce() async {
        guard providers?.apple == true, let new = try? await server.nonce() else { return }
        nonce = new
    }

    func send(_ proof: Proof) async { await run { try await self.submit(proof) } }

    /// The invite code was typed: the same proof again, with it.
    func sendAgain() async {
        guard let held else { return }
        await send(held)
    }

    func failed(_ message: String?) { problem = message }

    private var typedInvite: String? { invite.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty }

    private func submit(_ proof: Proof) async throws {
        do {
            try await server.signIn(proof, invite: typedInvite)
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

    func signIn(_ proof: Proof, invite: String?) async throws {
        let client = try open()
        let device = UIDevice.current.name
        let visit = visit
        let answer: Schemas.SignInOut
        switch proof {
        case let .apple(token, nonce, name):
            switch try await client.appleAuthApplePost(body: .json(.init(inviteCode: invite, name: name, device: device,
                                                                          identityToken: token, nonce: nonce))) {
            case .ok(let ok): answer = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        #if DEBUG
        case let .dev(login):
            switch try await client.devAuthDevPost(body: .json(.init(inviteCode: invite, device: device, login: login))) {
            case .ok(let ok): answer = try ok.body.json
            case .undocumented(let code, let payload): throw await APIError.from(code, payload)
            }
        #endif
        }
        try still(visit)
        enter(token: answer.token, me: answer.me)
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
