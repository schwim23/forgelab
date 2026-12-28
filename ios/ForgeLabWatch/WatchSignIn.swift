import Foundation
import Observation
import WatchConnectivity

/// Who's signed in on the iPhone. The token is kept in the Watch's Keychain and forgotten when the phone
/// signs out. The workout itself doesn't need it: that goes through the mirrored session.
@MainActor @Observable
final class WatchSignIn: NSObject {
    static let shared = WatchSignIn()
    private(set) var name = Keychain.token == nil ? nil : UserDefaults.standard.string(forKey: "accountName")

    func listen() {
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
    }

    private func heard(_ news: WatchAccount.News) {
        switch news {
        case .signedIn(let account):
            Keychain.save(account.token)
            name = account.name
        case .signedOut:
            Keychain.save("")
            name = nil
        case .nothing:
            return
        }
        UserDefaults.standard.set(name, forKey: "accountName")
    }
}

extension WatchSignIn: WCSessionDelegate {
    nonisolated func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {
        let news = WatchAccount.read(session.receivedApplicationContext)  // what came while the app was closed
        let over = WorkoutOver.read(session.receivedApplicationContext)
        Task { @MainActor in
            self.heard(news)
            if let over { WatchWorkout.shared.phoneFinished(over) }
        }
    }

    nonisolated func session(_ session: WCSession, didReceiveApplicationContext context: [String: Any]) {
        let (news, over) = (WatchAccount.read(context), WorkoutOver.read(context))
        Task { @MainActor in
            self.heard(news)
            if let over { WatchWorkout.shared.phoneFinished(over) }
        }
    }
}
