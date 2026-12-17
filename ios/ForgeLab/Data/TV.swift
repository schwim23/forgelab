@preconcurrency import GoogleCast  // its delegates are called on the main thread
import Observation
import SwiftUI
import UIKit

// The workout on a TV, laid out for across the room: the move, its set and target, the countdown,
// what's next and heart rate. Two ways there:
// - AirPlay to an Apple TV: Screen Mirroring from Control Center. iOS hands the app the TV as a
//   second screen, and TVSceneDelegate puts TVBoard on it; the phone stays the controller.
// - Google Cast to a Chromecast or Google TV: CastLink sends the same state as JSON to Forge Lab's
//   receiver page (cast/receiver/index.html), which draws it on the TV.
// Both read the Live Activity's state, so all three always agree.

typealias TVState = WorkoutActivityAttributes.ContentState

/// What the Cast receiver gets. Times go as seconds left, not dates, so the TV's clock needn't agree with the phone's.
enum TVMessage {
    static let namespace = "urn:x-cast:com.schwim23.forgelab"

    static func json(_ s: TVState?, focus: String?, at now: Date) -> String {
        var o: [String: Any] = ["type": "state"]
        if let s {
            o["part"] = s.part
            o["move"] = s.move
            o["detail"] = s.detail
            o["next"] = s.next
            o["paused"] = s.paused
            o["heartRate"] = s.heartRate
            o["zone"] = s.zone
            o["clockLeft"] = s.clockEnd.map { max(0, $0.timeIntervalSince(now)) } ?? s.clockSeconds
            o["clockRunning"] = s.clockEnd != nil
            o["sessionLeft"] = s.sessionEnd.map { max(0, $0.timeIntervalSince(now)) } ?? s.sessionSecondsLeft
            o["sessionRunning"] = s.sessionEnd != nil
            o["focus"] = focus
        } else {
            o["done"] = true
        }
        let data = (try? JSONSerialization.data(withJSONObject: o.compactMapValues { $0 }, options: [.sortedKeys])) ?? Data()
        return String(decoding: data, as: UTF8.self)
    }
}

/// The Google Cast side: finds Chromecasts on the Wi-Fi (the Cast button), and while one is connected
/// sends it the workout as it changes. Off when the build has no Cast app ID.
@MainActor @Observable
final class CastLink: NSObject {
    static var appID: String {
        (Bundle.main.object(forInfoDictionaryKey: "CastAppID") as? String)?.trimmingCharacters(in: .whitespaces) ?? ""
    }

    /// A Cast app ID is set, so the Cast button shows.
    private(set) var available = false
    /// A TV is showing the workout.
    private(set) var connected = false
    private(set) var deviceName: String?

    private var channel: GCKGenericChannel?
    private var last: (state: TVState?, sent: Date)?
    private var latest: TVState?
    private var focus: String?

    func setUp() {
        let id = Self.appID
        guard !id.isEmpty, !GCKCastContext.isSharedInstanceInitialized() else { return }
        let options = GCKCastOptions(discoveryCriteria: GCKDiscoveryCriteria(applicationID: id))
        options.physicalVolumeButtonsWillControlDeviceVolume = false  // the volume buttons stay the phone's
        GCKCastContext.setSharedInstanceWith(options)
        GCKCastContext.sharedInstance().sessionManager.add(self)
        available = true
    }

    /// The workout as it is now (nil: it's over). Sent when something on screen changes, and every
    /// 10 seconds anyway so a TV that missed one catches up.
    func update(_ state: TVState?, focus: String?, at now: Date = Date()) {
        latest = state
        self.focus = focus
        guard connected else { return }
        if let last, !(state?.differs(from: last.state) ?? (last.state != nil)), now.timeIntervalSince(last.sent) < 10 { return }
        send(at: now)
    }

    private func send(at now: Date = Date()) {
        guard let channel else { return }
        var error: GCKError?
        if channel.sendTextMessage(TVMessage.json(latest, focus: focus, at: now), error: &error) { last = (latest, now) }
    }

    private func attach(_ session: GCKCastSession) {
        let channel = GCKGenericChannel(namespace: TVMessage.namespace)
        session.add(channel)
        self.channel = channel
        connected = true
        deviceName = session.device.friendlyName
        last = nil
        send()
    }

    private func detach() {
        (channel, connected, deviceName, last) = (nil, false, nil, nil)
    }
}

extension CastLink: GCKSessionManagerListener {
    nonisolated func sessionManager(_ m: GCKSessionManager, didStart session: GCKCastSession) {
        nonisolated(unsafe) let session = session  // the Cast SDK calls in on the main thread
        MainActor.assumeIsolated { attach(session) }
    }

    nonisolated func sessionManager(_ m: GCKSessionManager, didResumeCastSession session: GCKCastSession) {
        nonisolated(unsafe) let session = session  // the Cast SDK calls in on the main thread
        MainActor.assumeIsolated { attach(session) }
    }

    nonisolated func sessionManager(_ m: GCKSessionManager, didEnd session: GCKCastSession, withError error: Error?) {
        MainActor.assumeIsolated { detach() }
    }

    nonisolated func sessionManager(_ m: GCKSessionManager, didFailToStart session: GCKCastSession, withError error: Error) {
        MainActor.assumeIsolated { detach() }
    }
}

/// The Cast button (Google's own: it finds the TVs and shows the picker).
struct CastButton: UIViewRepresentable {
    func makeUIView(context: Context) -> GCKUICastButton {
        let b = GCKUICastButton(frame: CGRect(x: 0, y: 0, width: 28, height: 28))
        b.tintColor = .white
        return b
    }

    func updateUIView(_ view: GCKUICastButton, context: Context) {}
}

// MARK: AirPlay: the TV as a second screen

/// iOS asks which scene to make for a new screen; an AirPlay TV gets TVSceneDelegate.
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: nil, sessionRole: session.role)
        if session.role == .windowExternalDisplayNonInteractive { config.delegateClass = TVSceneDelegate.self }
        return config
    }
}

final class TVSceneDelegate: UIResponder, UIWindowSceneDelegate {
    /// Set at launch, so the TV window can read the running workout.
    @MainActor static weak var app: AppModel?
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene, let app = Self.app else { return }
        let window = UIWindow(windowScene: scene)
        window.rootViewController = UIHostingController(rootView: TVScreen(app: app))
        window.isHidden = false
        self.window = window
        app.airPlayConnected = true
    }

    func sceneDidDisconnect(_ scene: UIScene) {
        Self.app?.airPlayConnected = false
        window = nil
    }
}

/// The AirPlay TV's screen: the workout ticking once a second, or the logo between workouts.
struct TVScreen: View {
    let app: AppModel

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            if let c = app.workout, !c.workout.isFinished {
                TVBoard(state: c.workout.activityState(at: context.date, heartRate: c.heartRate, heartZone: c.heartZone.map(String.init)),
                        at: context.date)
            } else {
                VStack(spacing: 24) {
                    Image(systemName: "flame.fill").font(.system(size: 120)).foregroundStyle(Color.ember)
                    Text("Forge Lab").font(.system(size: 72, weight: .heavy))
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color.coal)
            }
        }
        .preferredColorScheme(.dark)
    }
}

/// The workout for across the room. The Cast receiver page draws the same layout.
struct TVBoard: View {
    let state: TVState
    let at: Date

    var body: some View {
        GeometryReader { g in
            let u = g.size.height / 100  // sizes in hundredths of the screen's height
            VStack(spacing: 0) {
                HStack {
                    Text(state.part).foregroundStyle(Color.ember)
                    Spacer()
                    if let hr = state.heartRate {
                        Label("\(hr)", systemImage: "heart.fill").foregroundStyle(Color.heartZone(state.zone.flatMap(Int.init)))
                    }
                    Text(clock(sessionLeft) + " left").monospacedDigit().foregroundStyle(Color.ash)
                }
                .font(.system(size: 5 * u, weight: .bold))
                Spacer(minLength: 0)
                Text(state.move)
                    .font(.system(size: 14 * u, weight: .heavy))
                    .multilineTextAlignment(.center).lineLimit(2).minimumScaleFactor(0.5)
                if let detail = state.detail {
                    Text(detail).font(.system(size: 6 * u, weight: .semibold)).foregroundStyle(Color.ash)
                        .multilineTextAlignment(.center).padding(.top, 2 * u)
                }
                if let left = clockLeft {
                    Text(clock(left))
                        .font(.system(size: 24 * u, weight: .heavy)).monospacedDigit()
                        .foregroundStyle(state.paused ? Color.ash : .white)
                        .padding(.top, 2 * u)
                }
                if state.paused { Text("Paused").font(.system(size: 6 * u, weight: .bold)).foregroundStyle(Color.ember) }
                Spacer(minLength: 0)
                if let next = state.next {
                    Text("Next: \(next)").font(.system(size: 5 * u, weight: .bold)).foregroundStyle(Color.ash)
                }
            }
            .padding(.horizontal, 6 * u)
            .padding(.vertical, 4 * u)
            .frame(width: g.size.width, height: g.size.height)
        }
        .background(Color.coal)
        .foregroundStyle(.white)
    }

    private var clockLeft: Double? { state.clockEnd.map { max(0, $0.timeIntervalSince(at)) } ?? state.clockSeconds }
    private var sessionLeft: Double { state.sessionEnd.map { max(0, $0.timeIntervalSince(at)) } ?? state.sessionSecondsLeft }

    private func clock(_ seconds: Double) -> String {
        let s = Int(seconds.rounded(.up))
        return String(format: "%d:%02d", s / 60, s % 60)
    }
}
