import Foundation
import WatchConnectivity

/// Keeps the Watch told who's signed in. With no Watch, or no Forge Lab on it, nothing happens.
@MainActor
final class WatchAccountLink: NSObject {
    private(set) var latest: [String: Any]?

    func send(token: String?, me: Schemas.MeOut?) {
        latest = WatchAccount.context(token.map { .init(token: $0, userId: me?.id, name: me?.name) })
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
