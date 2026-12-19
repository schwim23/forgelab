import Foundation
import SwiftData
import Testing
@testable import ForgeLab

private let history = #"{"days":90,"sessions":[],"outside":[],"moves":[]}"#

/// One at a time: they share the simulator's Keychain. User ids are high so as not to meet real files.
@MainActor @Suite(.serialized) struct SignInTests {
    private let ana = TestPhone.me(9001, "Ana", owner: true)
    private let bo = TestPhone.me(9002, "Bo")

    /// Runs with an empty Keychain, and puts back what was there.
    private func clean(_ body: (TestPhone) async throws -> Void) async throws {
        try await KeychainLock.shared.run {
            let before = Keychain.token
            Keychain.save("")
            defer { Keychain.save(before ?? "") }
            try await body(TestPhone())
        }
    }

    private func cached(_ phone: TestPhone) -> [String] {
        ((try? phone.container.mainContext.fetch(FetchDescriptor<Cached>())) ?? []).map(\.key).sorted()
    }

    private func waiting(_ phone: TestPhone) -> [Int] {
        ((try? phone.container.mainContext.fetch(FetchDescriptor<Outbox>(sortBy: [SortDescriptor(\.order)]))) ?? []).map(\.person)
    }

    private func note(_ queue: SyncQueue, _ session: String) {
        queue.event(session: session, WorkoutEvent.set(exerciseId: "bench", setNo: 1, reps: 8, weight: 50, at: Date()).payload)
    }

    // MARK: The queue

    @Test func theQueueSendsOnlyTheSignedInPersonsWork() async throws {
        try await clean { phone in
            let app = phone.launch()
            app.enter(token: "a", me: ana)
            note(app.queue, "ana-1")
            #expect(app.queue.waiting == 1)

            app.enter(token: "b", me: bo)
            #expect(app.queue.waiting == 0)  // not Bo's
            note(app.queue, "bo-1")
            await phone.server.answer("/sessions/bo-1/events", .json(200, #"{"accepted":1,"duplicates":0}"#))
            for _ in 0..<100 where app.queue.waiting > 0 { await app.queue.flush(); try await Task.sleep(for: .milliseconds(10)) }
            #expect(app.queue.waiting == 0)
            #expect(waiting(phone) == [9001])  // Ana's still here
            #expect(await phone.server.asked("/sessions/bo-1/events").allSatisfy { $0.token == "b" })
            #expect(await phone.server.asked("/sessions/ana-1/events").allSatisfy { $0.token == "a" })

            app.enter(token: "a2", me: ana)
            #expect(app.queue.waiting == 1)
            await phone.server.answer("/sessions/ana-1/events", .json(200, #"{"accepted":1,"duplicates":0}"#))
            for _ in 0..<100 where app.queue.waiting > 0 { await app.queue.flush(); try await Task.sleep(for: .milliseconds(10)) }
            #expect(waiting(phone).isEmpty)
            #expect(await phone.server.asked("/sessions/ana-1/events").last?.token == "a2")
        }
    }

    @Test func workFromBeforeUsersIsTheOwners() async throws {
        try await clean { phone in
            Keychain.save("a")
            phone.container.mainContext.insert(Outbox(order: 1, sessionId: "old", kind: "event", payload: Data("{}".utf8), person: 0))
            phone.container.mainContext.insert(Cached(key: "history", data: Data(history.utf8)))
            try phone.container.mainContext.save()
            let app = phone.launch()
            #expect(app.history != nil && app.person == 0 && app.queue.waiting == 1)

            await phone.server.answer("/me", .json(200, TestPhone.meJSON(9001, "Ana", owner: true)))
            try await app.loadMe()
            #expect(app.person == 9001 && app.history != nil && app.queue.waiting == 1)  // nothing lost, nothing flickers
            #expect(waiting(phone) == [9001])
            #expect(cached(phone) == ["9001/history"])
        }
    }

    @Test func workFromBeforeUsersIsntGivenToSomeoneElse() async throws {
        try await clean { phone in
            phone.container.mainContext.insert(Outbox(order: 1, sessionId: "old", kind: "event", payload: Data("{}".utf8), person: 0))
            phone.container.mainContext.insert(Cached(key: "history", data: Data(history.utf8)))
            try phone.container.mainContext.save()
            let app = phone.launch()
            app.enter(token: "b", me: bo)
            #expect(app.history == nil && app.queue.waiting == 0)
            app.enter(token: "a", me: ana)
            #expect(app.history != nil && app.queue.waiting == 1)
        }
    }

    // MARK: A change of person

    @Test func nothingOfTheLastPersonsIsLeftOnScreenOrKept() async throws {
        try await clean { phone in
            let app = phone.launch()
            app.enter(token: "a", me: ana)
            await phone.server.answer("/history", .json(200, history))
            try await app.loadHistory()
            app.request.minutes = ._60
            app.coachStatus = nil
            app.tab = .history
            #expect(app.history != nil)
            #expect(cached(phone) == ["9001/history"])

            app.enter(token: "b", me: bo)
            #expect(app.history == nil && app.recommendation == nil && app.plan == nil && app.settings == nil && app.reviews == nil)
            #expect(app.request.minutes == ._30 && app.tab == .today)
            #expect(cached(phone).isEmpty)
            #expect(phone.launch().history == nil)
        }
    }

    @Test func anAnswerToTheLastPersonsRequestIsDropped() async throws {
        try await clean { phone in
            let app = phone.launch()
            app.enter(token: "a", me: ana)
            await phone.server.answer("/history", .json(200, history))
            await phone.server.hold("/history")
            let asking = Task { try await app.loadHistory() }
            await phone.server.waitFor("/history")
            app.enter(token: "b", me: bo)
            await phone.server.release("/history")
            await #expect(throws: CancellationError.self) { try await asking.value }
            #expect(app.history == nil)
            #expect(cached(phone).isEmpty)
        }
    }

    @Test func aSavedWorkoutIsOnlyItsOwners() async throws {
        try await clean { phone in
            defer { [9001, 9002].forEach(WorkoutController.clearSaved) }
            try FileManager.default.createDirectory(at: WorkoutController.file(9001).deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data("x".utf8).write(to: WorkoutController.file(9001))
            #expect(WorkoutController.file(9001) != WorkoutController.file(9002))
            let app = phone.launch()
            app.enter(token: "b", me: bo)
            WorkoutController.clearSaved(app.person)
            #expect(FileManager.default.fileExists(atPath: WorkoutController.file(9001).path))
        }
    }

    @Test func theGymPickedIsPerPerson() {
        let defaults = UserDefaults(suiteName: "pick-\(UUID().uuidString)")!
        ProfilePick(id: "old", lastUsed: Date()).save(defaults)
        ProfilePick.adopt(1, defaults)
        ProfilePick(id: "hotel", lastUsed: Date()).save(defaults, person: 2)
        #expect(ProfilePick.load(defaults, person: 1)?.id == "old")
        #expect(ProfilePick.load(defaults, person: 2)?.id == "hotel")
        #expect(ProfilePick.load(defaults) == nil)
    }

    // MARK: 401, offline, signing out

    @Test func a401SignsOutAndKeepsUnsentWork() async throws {
        try await clean { phone in
            let app = phone.launch()
            app.enter(token: "a", me: ana)
            note(app.queue, "s")
            await phone.server.answer("/sessions/s/events", .json(401, #"{"detail":"Not signed in"}"#))
            await phone.server.answer("/history", .json(401, #"{"detail":"Not signed in"}"#))
            await #expect(throws: APIError.self) { try await app.loadHistory() }
            #expect(app.token == nil && Keychain.token == nil)
            #expect(app.signInNote != nil)
            #expect(waiting(phone) == [9001])
            let again = phone.launch()
            #expect(again.token == nil && again.person == 9001)  // still theirs when they're back
        }
    }

    @Test func noConnectionSignsNobodyOut() async throws {
        try await clean { phone in
            let app = phone.launch()
            app.enter(token: "a", me: ana)
            await #expect(throws: (any Error).self) { try await app.loadMe() }
            await phone.server.answer("/me", .json(503, "{}"))
            await #expect(throws: (any Error).self) { try await app.loadMe() }
            #expect(app.token == "a" && Keychain.token == "a")
            let again = phone.launch()
            #expect(again.token == "a" && again.me?.name == "Ana")  // known offline
        }
    }

    @Test func aLate401ForAnOldTokenIsIgnored() async throws {
        try await clean { phone in
            let app = phone.launch()
            app.enter(token: "b", me: bo)
            app.refused("a")
            #expect(app.token == "b" && Keychain.token == "b")
        }
    }

    @Test func signingOutClearsThePhoneAndTellsTheServer() async throws {
        try await clean { phone in
            let app = phone.launch()
            app.enter(token: "a", me: ana)
            await phone.server.answer("/history", .json(200, history))
            try await app.loadHistory()
            note(app.queue, "s")  // can't be sent: no answer for it
            await phone.server.answer("/auth/sign-out", .empty(204))
            while app.token != nil { await app.signOut() }
            #expect(Keychain.token == nil && app.me == nil && app.history == nil && app.queue.waiting == 0)
            #expect(app.signInNote?.contains("Ana") == true)
            #expect(cached(phone).isEmpty)
            #expect(waiting(phone) == [9001])
            #expect(await phone.server.asked("/auth/sign-out").map(\.token) == ["a"])
            #expect(phone.launch().person == 0)
        }
    }

    // MARK: Ways in

    @Test func aMissingInviteKeepsTheProof() async throws {
        try await clean { phone in
            let app = phone.launch()
            await phone.server.answer("/auth/providers", .json(200, #"{"apple":true,"dev":false}"#))
            await phone.server.answer("/auth/nonce", .json(201, #"{"nonce":"n1"}"#))
            await phone.server.answer("/auth/apple", .json(403, #"{"detail":"You need an invite code."}"#))
            let flow = SignInFlow(server: app)
            await flow.load()
            #expect(flow.nonce == "n1" && flow.problem == nil)
            let proof = Proof.apple(token: "jwt", nonce: "n1", name: "Bo")
            await flow.send(proof)
            #expect(flow.held == proof && flow.problem == "You need an invite code." && app.token == nil)

            await phone.server.answer("/auth/apple", .offline)
            await flow.sendAgain()
            #expect(flow.held == proof)  // a dropped connection doesn't lose it either

            await phone.server.answer("/auth/apple", .json(200, #"{"token":"new","me":\#(TestPhone.meJSON(9002, "Bo"))}"#))
            flow.invite = " K7QMB-X2RTN "
            await flow.sendAgain()
            #expect(flow.held == nil && flow.done && app.token == "new" && app.me?.name == "Bo")
            let sent = try #require(await phone.server.asked("/auth/apple").last)
            let body = try #require(JSONSerialization.jsonObject(with: sent.body) as? [String: Any])
            #expect(body["invite_code"] as? String == "K7QMB-X2RTN" && body["identity_token"] as? String == "jwt" && body["nonce"] as? String == "n1")
        }
    }

    @Test func aSessionFromTheLastVersionIsKeptAndAHandMadeTokenIsNot() async throws {
        try await clean { phone in
            #expect(Keychain.add("flabs_apple", Keychain.oldAccount))
            let app = phone.launch()
            #expect(app.token == "flabs_apple" && phone.launch().token == "flabs_apple")  // moved, then read again
            guard case .signedIn(let watch) = WatchAccount.read(app.watchAccount.latest ?? [:]) else { Issue.record("The Watch wasn't told"); return }
            #expect(watch.token == "flabs_apple")
            #expect(Keychain.add("flab_old", Keychain.oldAccount))  // the old place was emptied
            Keychain.save("")
            #expect(Keychain.token == nil)

            #expect(Keychain.add("flab_old", Keychain.oldAccount))
            #expect(phone.launch().token == nil)
            #expect(Keychain.add("flabs_x", Keychain.oldAccount))  // deleted, not just passed over
        }
    }

    @Test func aBadProofIsDroppedAndTheNonceRenewed() async throws {
        try await clean { phone in
            let app = phone.launch()
            await phone.server.answer("/auth/providers", .json(200, #"{"apple":true,"dev":false}"#))
            await phone.server.answer("/auth/nonce", .json(201, #"{"nonce":"n1"}"#))
            let flow = SignInFlow(server: app)
            await flow.load()
            await phone.server.answer("/auth/nonce", .json(201, #"{"nonce":"n2"}"#))
            await phone.server.answer("/auth/apple", .json(401, #"{"detail":"Apple's answer was too old."}"#))
            await flow.send(.apple(token: "jwt", nonce: "n1", name: nil))
            #expect(flow.held == nil && flow.nonce == "n2" && flow.problem == "Apple's answer was too old.")
        }
    }

    @Test func anUnreachableOrOlderServerIsSaidPlainly() async throws {
        try await clean { phone in
            let flow = SignInFlow(server: phone.launch())
            await flow.load()
            #expect(flow.providers == nil && flow.problem == "Can't reach Prometheus. Is Tailscale on?")
            await phone.server.answer("/auth/providers", .json(404, #"{"detail":"Not Found"}"#))
            await flow.load()
            #expect(flow.problem?.contains("too old") == true)
        }
    }

    // MARK: The nonce

    @Test func theNonceIsHashedForApple() {
        #expect("abc".sha256Hex == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    }

    // MARK: The Watch

    @Test func theWatchHearsWhoIsSignedIn() {
        let account = WatchAccount(token: "t", userId: 2, name: "Bo")
        #expect(WatchAccount.read(WatchAccount.context(account)) == .signedIn(account))
        #expect(WatchAccount.read(WatchAccount.context(nil)) == .signedOut)
        #expect(WatchAccount.read([:]) == .nothing)
        #expect(PropertyListSerialization.propertyList(WatchAccount.context(account), isValidFor: .binary))
    }
}
