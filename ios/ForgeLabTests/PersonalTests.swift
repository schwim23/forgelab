import Foundation
import SwiftData
import Testing
@testable import ForgeLab

/// What's personal comes from the settings, and nobody's own numbers or names are in the app.
@MainActor @Suite(.serialized) struct PersonalTests {
    private static func settings(goals: String = "[]", goalsSet: Bool = false, program: String = "null", maxHr: String = "null",
                                 rest: String = "null", full: String = "Group class", cardio: String = "Cardio", profile: String = "home") -> String {
        """
        {"goals":\(goals),"goals_set":\(goalsSet),"program":\(program),"weekday_minutes":45,"weekend_minutes":45,"incline_pct":4,
        "full_body_class":"\(full)","cardio_class":"\(cardio)","equipment_profile":"\(profile)","body_weight_lb":null,
        "pace_zones":{"walk":[3.0,3.5],"easy":[4.5,5.5],"moderate":[5.5,6.0],"hard":[6.5,7.0],"sprint":[7.5,8.0]},
        "max_hr":\(maxHr),"rest_weekday":\(rest),"units":"imperial","equipment":[],"powerblock":{"max_lb":70,"steps_lb":[5,10]},
        "favorites":[],"banned":[]}
        """
    }
    private static let new = settings()
    private static let owner = settings(goals: #"["strength","calorie_burn"]"#, goalsSet: true, full: "Alpha Fit", cardio: "Peloton")

    private func clean(_ body: (TestPhone, AppModel) async throws -> Void) async throws {
        try await KeychainLock.shared.run {
            let before = Keychain.token
            Keychain.save("")
            defer { Keychain.save(before ?? "") }
            let phone = try TestPhone()
            try await body(phone, phone.launch())
        }
    }

    private func settle(_ app: AppModel) async { while app.settingUp { try? await Task.sleep(for: .milliseconds(5)) } }

    private func sent(_ phone: TestPhone) async throws -> [[String: Any]] {
        try await phone.server.asked("/settings").filter { !$0.body.isEmpty }
            .map { try JSONSerialization.jsonObject(with: $0.body) as? [String: Any] ?? [:] }
    }

    @Test func goalsAreAskedOnceOfSomeoneNew() async throws {
        try await clean { phone, app in
            await phone.server.answer("/settings", .json(200, Self.new))
            #expect(!app.needsGoals)  // nobody's signed in
            app.enter(token: "b", me: TestPhone.me(9002, "Bo"))
            #expect(app.settingUp)
            await settle(app)
            #expect(app.needsGoals)

            await phone.server.answer("/settings", .json(200, Self.settings(goals: #"["strength","endurance","calorie_burn"]"#, goalsSet: true)))
            let picks: Set<Goal> = [.calorieBurn, .endurance, .strength]
            try await app.updateSettings(.init(goals: picks.payload))
            #expect(!app.needsGoals && app.settings?.goalPicks == picks)
            let body = try #require(try await sent(phone).last)
            #expect(body["goals"] as? [String] == ["strength", "endurance", "calorie_burn"] && body.count == 1)
            #expect(await !phone.server.asked("/recommendation").isEmpty)  // the suggestion follows
            #expect(!phone.launch().needsGoals)
        }
    }

    @Test func theOwnerIsNeverAsked() async throws {
        try await clean { phone, app in
            await phone.server.answer("/settings", .json(200, Self.owner))
            app.enter(token: "a", me: TestPhone.me(9001, "Ana", owner: true))
            await settle(app)
            #expect(app.settings != nil && !app.needsGoals)
        }
    }

    @Test func clearingSendsANull() async throws {
        try await clean { phone, app in
            await phone.server.answer("/settings", .json(200, Self.owner))
            app.enter(token: "a", me: TestPhone.me(9001, "Ana", owner: true))
            await settle(app)
            try await app.updateSettings(.init(weekdayMinutes: ._30), clearing: [.program, .max_hr, .rest_weekday])
            let body = try #require(try await sent(phone).last)
            #expect(Set(body.keys) == ["weekday_minutes", "program", "max_hr", "rest_weekday"])
            #expect(body["program"] is NSNull && body["max_hr"] is NSNull && body["rest_weekday"] is NSNull)
            try await app.updateSettings(.init(maxHr: 170))
            #expect(Set(try #require(try await sent(phone).last).keys) == ["max_hr"])  // the rest stays as it is
        }
    }

    @Test func classNamesAreEachPersonsOwnAlsoOffline() async throws {
        try await clean { phone, app in
            #expect(app.classNames == ClassNames())
            await phone.server.answer("/settings", .json(200, Self.owner))
            app.enter(token: "a", me: TestPhone.me(9001, "Ana", owner: true))
            await settle(app)
            func check(_ names: ClassNames) {
                #expect("Log \(names.title(.alphaFit))" == "Log Alpha Fit" && "Log \(names.title(.peloton))" == "Log Peloton class")
                #expect(names.name(.alphaFit) == "Alpha Fit" && names.name(.peloton) == "Peloton")
                #expect(names.logged(.peloton, minutes: 30) == "Logged a 30-minute Peloton class for today.")
                #expect(names.logged(.alphaFit, minutes: nil) == "Logged Alpha Fit for today.")
            }
            check(app.classNames)
            await phone.server.answer("/settings", .offline)
            check(phone.launch().classNames)

            app.enter(token: "b", me: TestPhone.me(9002, "Bo"))
            await settle(app)
            #expect(app.classNames == ClassNames())
            #expect(app.classNames.title(.peloton) == "Cardio class" && app.classNames.title(.alphaFit) == "Group class")
        }
    }

    @Test func aGymPickedBeforeTheUpdateIsSentOnce() async throws {
        try await clean { phone, app in
            ProfilePick(id: "hotel", lastUsed: Date()).save(phone.defaults, person: 9001)
            await phone.server.answer("/settings", .json(200, Self.owner))
            app.enter(token: "a", me: TestPhone.me(9001, "Ana", owner: true))
            await settle(app)
            try await app.loadSettings()
            let bodies = try await sent(phone)
            #expect(bodies.count == 1 && bodies.first?["equipment_profile"] as? String == "hotel")
        }
    }

    @Test func whereBuildStarts() throws {
        let hotel = try JSONDecoder.api.decode(Schemas.SettingsOut.self, from: Data(Self.settings(profile: "hotel").utf8))
        let home = try JSONDecoder.api.decode(Schemas.SettingsOut.self, from: Data(Self.settings().utf8))
        let (now, all) = (Date(), ["home", "hotel", "office"])
        func start(_ s: Schemas.SettingsOut?, _ pick: ProfilePick?) -> String { AppModel.startProfile(s, pick, available: all, now: now) }
        let old = now - ProfilePick.backHomeAfter - 1
        #expect(start(hotel, nil) == "hotel")  // chosen in Settings: stays
        #expect(start(hotel, .init(id: "hotel", lastUsed: now, sent: true)) == "hotel")
        #expect(start(hotel, .init(id: "hotel", lastUsed: old, sent: true)) == "home")  // as before: back home after a few days
        #expect(start(hotel, .init(id: "office", lastUsed: now, sent: true)) == "hotel")  // changed on another phone
        #expect(start(hotel, .init(id: "home", lastUsed: now, sent: false)) == "home")  // picked offline
        #expect(start(home, .init(id: "hotel", lastUsed: now)) == "hotel")  // from before the update
        #expect(start(nil, nil) == "home")
        #expect(AppModel.startProfile(hotel, nil, available: ["home"], now: now) == "home")  // deleted since
    }

    /// Reads the app's own source: the owner's class names, speeds and program belong in the database.
    @Test func nothingOfTheOwnersIsInTheSource() throws {
        let ios = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let patterns = [
            #"Alpha ?Fit"#, #"\bPeloton\b"#, #"12[- ]weeks?\b"#, #"weeks to March"#, #"2026-12-21"#, #"2027-03-14"#,
            #"\b6(\.0)?, ?7(\.0)?\b"#, #"\b7\.2, ?7\.6\b"#, #"\b8\.3, ?8\.8\b"#, #"\b10(\.0)?, ?11(\.0)?\b"#, #"\b3\.5, ?3\.5\b"#,
            #"\bMike('s)?\b"#, #"Schwimmer"#, #"\(908\)"#,
        ]
        var (read, found) = (0, [String]())
        for folder in ["ForgeLab", "ForgeLabWatch", "ForgeLabWidgets", "Shared", "Config"] {
            let files = FileManager.default.enumerator(at: ios.appendingPathComponent(folder), includingPropertiesForKeys: nil)
            for case let file as URL in try #require(files) where ["swift", "plist", "xcconfig", "strings"].contains(file.pathExtension) && !file.path.contains("/Generated/") {
                read += 1
                for (n, line) in try String(contentsOf: file, encoding: .utf8).components(separatedBy: "\n").enumerated() {
                    for pattern in patterns where line.range(of: pattern, options: .regularExpression) != nil {
                        found.append("\(file.lastPathComponent):\(n + 1) \(line.trimmingCharacters(in: .whitespaces))")
                    }
                }
            }
        }
        #expect(read > 30)
        #expect(found.isEmpty, "\(found.joined(separator: "\n"))")
        #expect("Alpha Fit".range(of: patterns[0], options: .regularExpression) != nil)  // the patterns do find them
    }
}
