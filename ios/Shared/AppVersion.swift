import Foundation

/// Which Forge Lab this is: "0.1 (78) · abc1234". The build is the number of commits behind it, and both it and the
/// commit are put in by Tools/stamp-version.sh when Xcode builds. The server reports the same two.
struct AppVersion: Equatable {
    var version: String
    var build: Int?
    /// The short git commit, with a + if it was built with changes that weren't committed.
    var commit: String?

    static let current = AppVersion(info: Bundle.main.infoDictionary ?? [:])

    init(version: String, build: Int?, commit: String?) {
        (self.version, self.build) = (version, build)
        self.commit = commit?.isEmpty == false ? commit : nil
    }

    init(info: [String: Any]) {
        self.init(version: info["CFBundleShortVersionString"] as? String ?? "?",
                  build: (info["CFBundleVersion"] as? String).flatMap(Int.init), commit: info["ForgeCommit"] as? String)
    }

    var text: String {
        version + (build.map { " (\($0))" } ?? "") + (commit.map { " · \($0)" } ?? "")
    }

    /// What to say when this app and the server aren't from the same commit; nil when they are.
    func mismatch(with server: AppVersion) -> String? {
        guard let theirs = server.commit else {
            return "The server doesn't say which commit it runs, so it may be older than this app."
        }
        guard let ours = commit else { return "This app doesn't know which commit it was built from, so it can't be compared with the server." }
        if ours.prefix(7) == theirs.prefix(7) { return nil }
        if let build, let other = server.build, build != other {
            return build < other ? "This app is older than the server. Install the new one from Xcode."
                : "The server is older than this app. Some things may not work until it's updated."
        }
        return "This app and the server are from different commits."
    }
}
