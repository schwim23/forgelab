import Foundation
import SwiftUI
import Testing
@testable import ForgeLab

@Suite("TV")
@MainActor
struct TVTests {
    let now = Date(timeIntervalSince1970: 2_000_000)

    func state(clockEnd: Date? = nil, clockSeconds: Double? = nil, paused: Bool = false) -> TVState {
        TVState(part: "Strength, set 2 of 3", move: "Goblet squat", detail: "8–10 reps · 50 lb", clockEnd: clockEnd,
                clockSeconds: clockSeconds, paused: paused, next: "Rest", heartRate: 132, zone: "3",
                sessionEnd: paused ? nil : now.addingTimeInterval(1200), sessionSecondsLeft: 1200)
    }

    func decode(_ json: String) throws -> [String: Any] {
        try #require(JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any])
    }

    @Test func runningClockGoesAsSecondsLeft() throws {
        let o = try decode(TVMessage.json(state(clockEnd: now.addingTimeInterval(45)), focus: "lower", at: now))
        #expect(o["type"] as? String == "state")
        #expect(o["move"] as? String == "Goblet squat")
        #expect(o["clockLeft"] as? Double == 45)
        #expect(o["clockRunning"] as? Bool == true)
        #expect(o["sessionLeft"] as? Double == 1200)
        #expect(o["sessionRunning"] as? Bool == true)
        #expect(o["heartRate"] as? Int == 132)
        #expect(o["focus"] as? String == "lower")
    }

    @Test func pausedClockStandsStill() throws {
        let o = try decode(TVMessage.json(state(clockSeconds: 30, paused: true), focus: nil, at: now))
        #expect(o["clockLeft"] as? Double == 30)
        #expect(o["clockRunning"] as? Bool == false)
        #expect(o["sessionRunning"] as? Bool == false)
        #expect(o["paused"] as? Bool == true)
        #expect(o["focus"] == nil)
    }

    @Test func noClockForALift() throws {
        let o = try decode(TVMessage.json(state(), focus: nil, at: now))
        #expect(o["clockLeft"] == nil)
    }

    @Test func overWhenNoState() throws {
        let o = try decode(TVMessage.json(nil, focus: nil, at: now))
        #expect(o["done"] as? Bool == true)
        #expect(o["move"] == nil)
    }

    @Test func castOffWithoutAnAppID() {
        // The test build has no Cast app ID: no Cast button, nothing sent.
        #expect(CastLink.appID.isEmpty)
        let link = CastLink()
        link.setUp()
        #expect(!link.available)
        link.update(state(), focus: nil)
        #expect(!link.connected)
    }

    @Test func boardDraws() throws {
        let renderer = ImageRenderer(content: TVBoard(state: state(clockEnd: now.addingTimeInterval(45)), at: now).frame(width: 1920, height: 1080))
        let image = try #require(renderer.uiImage)
        #expect(image.size.width == 1920)
    }
}
