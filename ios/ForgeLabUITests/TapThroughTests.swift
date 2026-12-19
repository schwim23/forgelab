import XCTest

/// M2's test, in the simulator: a whole session using only taps, against a real server.
/// Skipped unless you pass one (a local copy of the stack; see ios/README.md):
///   TEST_RUNNER_FORGE_TEST_SERVER=http://127.0.0.1:8081 TEST_RUNNER_FORGE_TEST_TOKEN=… xcodebuild test …
/// TEST_RUNNER_FORGE_SCREENSHOTS=<folder> also saves a screenshot of each screen there.
final class TapThroughTests: XCTestCase {
    private let env = ProcessInfo.processInfo.environment
    private var app: XCUIApplication!

    func testAWholeSessionUsingOnlyTaps() throws {
        guard let server = env["FORGE_TEST_SERVER"], env["FORGE_TEST_TOKEN"] != nil else {
            throw XCTSkip("Set FORGE_TEST_SERVER and FORGE_TEST_TOKEN to run this")
        }
        continueAfterFailure = false
        app = XCUIApplication()
        app.launchEnvironment["FORGE_SERVER"] = server
        app.launchArguments += ["-voiceEnabled", "NO", "-watchEnabled", "NO"]  // taps only: no microphone or Health prompt
        app.launchEnvironment["FORGE_FRESH"] = "1"  // nobody signed in, nothing kept
        app.launch()

        // Nothing but signing in until someone has: here the owner, with the test server's test login.
        let login = app.textFields["devLogin"]
        XCTAssertTrue(login.waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["Build"].exists)
        login.tap()
        login.typeText("owner")
        app.buttons["Test sign-in"].tap()

        // Settings: who you are, and a check of the connection.
        XCTAssertTrue(app.buttons["Settings"].waitForExistence(timeout: 10))
        app.buttons["Settings"].tap()
        let check = app.buttons["Check the connection"]
        XCTAssertTrue(app.staticTexts["Your training"].waitForExistence(timeout: 5))
        for _ in 0..<6 where !(check.exists && check.isHittable) { app.swipeUp() }  // rows off the screen don't exist yet
        check.tap()
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH %@", "Connected. You're signed in as")).firstMatch.waitForExistence(timeout: 10))
        shot("1-settings")
        app.buttons["Done"].tap()

        // Today, then Build with its suggestion.
        XCTAssertTrue(app.staticTexts["Recommended"].waitForExistence(timeout: 10) || app.staticTexts["Rest day"].exists)
        shot("2-today")
        app.buttons["Start"].tap()
        app.buttons["Build the session"].tap()
        let start = app.buttons["Start the workout"]
        XCTAssertTrue(start.waitForExistence(timeout: 10))
        shot("3-build")
        while !start.isHittable { app.swipeUp() }
        shot("4-preview")
        start.tap()

        // Hiding the workout leaves a way back on every tab.
        XCTAssertTrue(app.buttons["Hide"].waitForExistence(timeout: 10))
        app.buttons["Hide"].tap()
        app.buttons["History"].tap()
        let bar = app.buttons["workoutBar"]
        XCTAssertTrue(bar.waitForExistence(timeout: 5))
        shot("4b-bar")
        bar.tap()
        XCTAssertTrue(app.buttons["Hide"].waitForExistence(timeout: 5))

        // The workout: whatever the screen offers, tap the button that moves it on.
        var shots = 0, pictured = false, sided: Set<String> = []
        for _ in 0..<250 {
            if app.buttons["Save"].exists { break }
            if !pictured, app.descendants(matching: .any)["movePhotos"].exists { pictured = true; shot("5-photos") }
            for name in ["Done", "Left side done", "Right side done", "Start the run", "Start the interval", "Start", "Run done", "Interval done", "Next"] {
                let button = app.buttons[name]
                if button.exists && button.isHittable {
                    if name.contains("side done"), !sided.contains(name) { sided.insert(name); shot("5-\(name)") }
                    if shots < 3 && ["Done", "Run done", "Interval done"].contains(name) { shot("5-workout-\(shots)"); shots += 1 }
                    button.tap()
                    break
                }
            }
        }

        // The summary: effort, energy, save; then Prometheus's answer.
        XCTAssertTrue(app.buttons["Save"].waitForExistence(timeout: 5))
        app.buttons["7"].firstMatch.tap()
        app.buttons["Shoulders"].tap()
        shot("6-summary")
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Next time"].waitForExistence(timeout: 10))
        shot("7-saved")
        app.buttons["Done"].tap()

        // History shows it.
        app.buttons["History"].tap()
        XCTAssertTrue(app.staticTexts["Sessions"].waitForExistence(timeout: 10))
        shot("8-history")
    }

    private func shot(_ name: String) {
        guard let folder = env["FORGE_SCREENSHOTS"] else { return }
        let url = URL(fileURLWithPath: folder).appendingPathComponent("\(name).png")
        try? XCUIScreen.main.screenshot().pngRepresentation.write(to: url)
    }
}
