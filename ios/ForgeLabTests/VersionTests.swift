import Foundation
import Testing
@testable import ForgeLab

struct VersionTests {
    private func app(_ build: Int?, _ commit: String?) -> AppVersion { .init(version: "0.1", build: build, commit: commit) }

    @Test func itReadsWhatTheBuildPutIn() {
        let v = AppVersion(info: ["CFBundleShortVersionString": "0.1", "CFBundleVersion": "78", "ForgeCommit": "abc1234"])
        #expect(v.text == "0.1 (78) · abc1234")
        #expect(AppVersion(info: ["CFBundleShortVersionString": "0.1", "CFBundleVersion": "1", "ForgeCommit": ""]).text == "0.1 (1)")
    }

    /// This very build was stamped.
    @Test func theBuildPhaseRan() {
        #expect((AppVersion.current.build ?? 0) > 1)
        #expect((AppVersion.current.commit ?? "").count >= 7)
    }

    @Test func itSaysWhenThePhoneAndTheServerDiffer() {
        #expect(app(78, "abc1234").mismatch(with: app(78, "abc1234")) == nil)
        #expect(app(78, "abc1234+").mismatch(with: app(78, "abc1234")) == nil)
        #expect(app(77, "abc1234").mismatch(with: app(78, "def5678"))?.contains("This app is older") == true)
        #expect(app(79, "abc1234").mismatch(with: app(78, "def5678"))?.contains("The server is older") == true)
        #expect(app(78, "abc1234").mismatch(with: app(78, "def5678"))?.contains("different commits") == true)
        #expect(app(78, "abc1234").mismatch(with: app(nil, nil))?.contains("doesn't say") == true)
        #expect(app(1, nil).mismatch(with: app(78, "def5678"))?.contains("can't be compared") == true)
    }
}
