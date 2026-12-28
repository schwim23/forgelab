import Foundation
import WatchConnectivity

/// Keeps the Watch told who's signed in. With no Watch, or no Forge Lab on it, nothing happens.
@MainActor
final class WatchAccountLink: NSObject {
    private var account: [String: Any]?
    private var over: WorkoutOver?
    /// Everything the Watch is told, as each time replaces the last.
    var latest: [String: Any]? { account.map { WorkoutOver.add(over, to: $0) } }

    /// The workout's over, or (nil) a new one started.
    func send(over: WorkoutOver?) {
        self.over = over
        if WCSession.isSupported() { push() }
    }

    func send(token: String?, me: Schemas.MeOut?) {
        account = WatchAccount.context(token.map { .init(token: $0, userId: me?.id, name: me?.name) })
        guard WCSession.isSupported(), UserDefaults.standard.flag("watchEnabled") else { return }
        if WCSession.default.delegate == nil {
            WCSession.default.delegate = self
            WCSession.default.activate()  // sends once it's up
        } else {
            push()
        }
    }

    private func push() {
        let session = WCSession.default
        guard let latest, session.activationState == .activated, session.isPaired, session.isWatchAppInstalled else { return }
        try? session.updateApplicationContext(latest)
    }
}

extension WatchAccountLink: WCSessionDelegate {
    nonisolated func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
        Task { @MainActor in self.push() }
    }

    /// The Watch app was just installed, say.
    nonisolated func sessionWatchStateDidChange(_ session: WCSession) {
        Task { @MainActor in self.push() }
    }

    nonisolated func sessionDidBecomeInactive(_ session: WCSession) {}

    /// Another Watch was put on.
    nonisolated func sessionDidDeactivate(_ session: WCSession) { session.activate() }
}
