import XCTest

/// Two people on one phone, one after the other, each with a short workout: neither sees the other's.
/// Needs a test server with AUTH_DEV_LOGIN=true and its owner's device token, as TapThroughTests does.
final class TwoUsersTests: XCTestCase {
    private let env = ProcessInfo.processInfo.environment
    private var app: XCUIApplication!
    private var server: URL!
    private let run = String(UUID().uuidString.lowercased().prefix(6))

    @MainActor func testTwoPeopleEachSeeOnlyTheirOwn() async throws {
        guard let server = env["FORGE_TEST_SERVER"].flatMap(URL.init(string:)), let token = env["FORGE_TEST_TOKEN"] else {
            throw XCTSkip("Set FORGE_TEST_SERVER and FORGE_TEST_TOKEN to run this")
        }
        self.server = server
        let providers = try await call("GET", "/auth/providers")
        guard providers["dev"] as? Bool == true else { throw XCTSkip("This server doesn't have AUTH_DEV_LOGIN=true") }
        continueAfterFailure = false

        // The owner's two invites, and the owner's own history before any of this.
        let ana = try await call("POST", "/household/invites", token: token, ["name": "Ana"])["code"] as! String
        let bo = try await call("POST", "/household/invites", token: token, ["name": "Bo"])["code"] as! String
        let ownersBefore = try await sessions(token)

        launch(fresh: true)
        shot("mu-1-signin")
        // Without an invite: who they are is kept, and only the code is asked for.
        signIn("ana-\(run)", invite: nil)
        XCTAssertTrue(app.buttons["Carry on"].waitForExistence(timeout: 10))
        shot("mu-2-invite")
        type(ana, into: app.textFields["invite"])
        app.buttons["Carry on"].tap()
        workout(focus: "Upper", noneBefore: true)
        settings(name: "Ana")
        signOut()

        signIn("bo-\(run)", invite: bo)
        workout(focus: "Lower", noneBefore: true)
        XCTAssertEqual(app.descendants(matching: .any).matching(identifier: "historySession").count, 1)
        signOut()

        // Back without an invite: still only theirs, also after a relaunch.
        signIn("ana-\(run)", invite: nil)
        only("Upper", not: "Lower")
        launch(fresh: false)
        only("Upper", not: "Lower")
        signOut()

        // The same through the API.
        let a = try await call("POST", "/auth/dev", ["login": "ana-\(run)"])["token"] as! String
        let b = try await call("POST", "/auth/dev", ["login": "bo-\(run)"])["token"] as! String
        let (as_, bs) = (try await sessions(a), try await sessions(b))
        XCTAssertEqual([as_.count, bs.count], [1, 1])
        XCTAssertTrue(as_.isDisjoint(with: bs))
        let ownersAfter = try await sessions(token)
        XCTAssertEqual(ownersBefore, ownersAfter)
        for id in bs {
            let (_, code) = try await ask("POST", "/sessions/\(id)/finish", token: a, ["ended_at": "2026-01-01T00:00:00Z", "effort_rpe": 5])
            XCTAssertEqual(code, 404)
        }
    }

    /// The owner's screens: the household with an invite, made and cancelled.
    @MainActor func testTheHouseholdScreen() async throws {
        guard let server = env["FORGE_TEST_SERVER"].flatMap(URL.init(string:)), let token = env["FORGE_TEST_TOKEN"] else {
            throw XCTSkip("Set FORGE_TEST_SERVER and FORGE_TEST_TOKEN to run this")
        }
        self.server = server
        continueAfterFailure = false
        launch(fresh: true)
        app.buttons["Use a device token"].tap()
        type(token, into: app.secureTextFields.firstMatch)
        app.buttons["Sign in with the token"].tap()
        XCTAssertTrue(app.buttons["Settings"].waitForExistence(timeout: 10))
        app.buttons["Settings"].tap()
        XCTAssertTrue(app.buttons["Household"].waitForExistence(timeout: 10))
        shot("mu-6-owner-settings")
        app.buttons["Household"].tap()
        XCTAssertTrue(app.staticTexts["Owner"].waitForExistence(timeout: 10))
        let field = app.textFields["inviteName"]
        while !field.isHittable { app.swipeUp() }
        type("Cy \(run)", into: field)
        app.buttons["Make an invite code"].tap()
        let code = app.staticTexts["inviteCode"]
        XCTAssertTrue(code.waitForExistence(timeout: 10))
        XCTAssertNotNil(code.label.range(of: #"^[A-Z0-9]{5}-[A-Z0-9]{5}$"#, options: .regularExpression))
        app.swipeDown()
        shot("mu-7-household")
    }

    // MARK: Through the screens

    @MainActor private func launch(fresh: Bool) {
        app = XCUIApplication()
        app.launchEnvironment["FORGE_SERVER"] = server.absoluteString
        if fresh { app.launchEnvironment["FORGE_FRESH"] = "1" }
        app.launchArguments += ["-voiceEnabled", "NO", "-watchEnabled", "NO"]
        app.launch()
        XCTAssertTrue((fresh ? app.buttons["Use a device token"] : app.buttons["Today"]).waitForExistence(timeout: 10))
    }

    @MainActor private func type(_ text: String, into field: XCUIElement) {
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        field.tap()
        field.typeText(text)
    }

    @MainActor private func signIn(_ login: String, invite: String?) {
        if let invite { type(invite, into: app.textFields["invite"]) }
        let field = app.textFields["devLogin"]
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        if !field.isHittable { app.swipeUp() }
        type(login, into: field)
        app.buttons["Test sign-in"].tap()
    }

    /// Opens History: empty for someone new. Then a short workout, ended early, saved, and in History.
    @MainActor private func workout(focus: String, noneBefore: Bool) {
        XCTAssertTrue(app.buttons["History"].waitForExistence(timeout: 10))
        app.buttons["History"].tap()
        if noneBefore {
            XCTAssertTrue(app.staticTexts["historyEmpty"].waitForExistence(timeout: 10))
            XCTAssertEqual(app.descendants(matching: .any).matching(identifier: "historySession").count, 0)
        }
        app.buttons["Build"].tap()
        let card = app.buttons["focus-\(focus.lowercased())"]
        XCTAssertTrue(card.waitForExistence(timeout: 10))
        while !card.isHittable { app.swipeUp() }
        card.tap()
        app.buttons["Build the session"].tap()
        let start = app.buttons["Start the workout"]
        XCTAssertTrue(start.waitForExistence(timeout: 10))
        while !start.isHittable { app.swipeUp() }
        start.tap()
        XCTAssertTrue(app.buttons["Hide"].waitForExistence(timeout: 10))

        // A couple of sets, then end it.
        var sets = 0
        for _ in 0..<60 where sets < 2 {
            for name in ["Done", "Left side done", "Right side done", "Start the run", "Start the interval", "Run done", "Interval done", "Start", "Next"] {
                let button = app.buttons[name]
                guard button.exists && button.isHittable else { continue }
                if ["Done", "Left side done", "Right side done"].contains(name) { sets += 1 }
                button.tap()
                break
            }
        }
        XCTAssertEqual(sets, 2)
        app.buttons["More"].tap()
        app.buttons["End the workout"].tap()
        app.buttons["End it and go to the summary"].firstMatch.tap()
        XCTAssertTrue(app.buttons["Save"].waitForExistence(timeout: 10))
        app.buttons["5"].firstMatch.tap()
        app.buttons["Save"].tap()
        XCTAssertTrue(app.buttons["Done"].waitForExistence(timeout: 10))
        app.buttons["Done"].tap()
        only(focus, not: focus == "Upper" ? "Lower" : "Upper")
    }

    /// History has one session, with this focus, and none with the other.
    @MainActor private func only(_ focus: String, not other: String) {
        XCTAssertTrue(app.buttons["History"].waitForExistence(timeout: 10))
        app.buttons["History"].tap()
        let rows = app.descendants(matching: .any).matching(identifier: "historySession")
        XCTAssertTrue(rows.firstMatch.waitForExistence(timeout: 10))
        XCTAssertEqual(rows.count, 1)
        shot("mu-history-\(focus)")
        XCTAssertTrue(rows.firstMatch.label.contains(focus), rows.firstMatch.label)
        XCTAssertFalse(rows.firstMatch.label.contains(other))
    }

    @MainActor private func settings(name: String) {
        app.buttons["Today"].tap()
        app.buttons["Settings"].tap()
        XCTAssertTrue(app.buttons["accountName"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["accountName"].label.contains(name))
        XCTAssertFalse(app.buttons["Household"].exists)  // the owner's only
        shot("mu-4-settings")
        app.buttons["Add a way to sign in"].tap()
        XCTAssertTrue(app.buttons["Text me a code"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.textFields["invite"].exists)  // already in
        shot("mu-4b-add")
        app.buttons["Cancel"].tap()
        app.buttons["Phones signed in"].tap()
        XCTAssertTrue(app.staticTexts["This phone"].waitForExistence(timeout: 10))
        shot("mu-5-phones")
        app.navigationBars.buttons.firstMatch.tap()
        app.buttons["Done"].tap()
    }

    @MainActor private func signOut() {
        app.buttons["Today"].tap()
        XCTAssertTrue(app.buttons["Settings"].waitForExistence(timeout: 5))
        app.buttons["Settings"].tap()
        let out = app.buttons["Sign out"].firstMatch
        XCTAssertTrue(out.waitForExistence(timeout: 10))
        while !out.isHittable { app.swipeUp() }
        out.tap()
        let sure = app.buttons.matching(identifier: "Sign out")
        XCTAssertTrue(app.staticTexts["Your workouts stay on Prometheus."].waitForExistence(timeout: 5))
        shot("mu-5b-signout")
        sure.allElementsBoundByIndex.first { $0.isHittable }?.tap()  // the dialog's; the one behind it can't be tapped
        XCTAssertTrue(app.buttons["Use a device token"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["History"].exists)
    }

    @MainActor private func shot(_ name: String) {
        guard let folder = env["FORGE_SCREENSHOTS"] else { return }
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: folder).appendingPathComponent("\(name).png"))
    }

    // MARK: Through the API

    @MainActor private func ask(_ method: String, _ path: String, token: String? = nil, _ body: [String: Any]? = nil) async throws -> ([String: Any], Int) {
        var request = URLRequest(url: URL(string: path, relativeTo: server)!)
        request.httpMethod = method
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        return (object, (response as! HTTPURLResponse).statusCode)
    }

    @MainActor private func call(_ method: String, _ path: String, token: String? = nil, _ body: [String: Any]? = nil) async throws -> [String: Any] {
        let (answer, code) = try await ask(method, path, token: token, body)
        XCTAssertTrue((200..<300).contains(code), "\(method) \(path): \(code)")
        return answer
    }

    @MainActor private func sessions(_ token: String) async throws -> Set<String> {
        let history = try await call("GET", "/history?days=90", token: token)
        return Set((history["sessions"] as? [[String: Any]] ?? []).compactMap { $0["id"] as? String })
    }
}
