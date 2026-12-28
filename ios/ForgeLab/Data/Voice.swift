import AVFoundation
import Observation
import os
import Speech

/// Console on a Mac with the phone attached, filtered on the subsystem com.schwim23.forgelab.
let voiceLog = Logger(subsystem: "com.schwim23.forgelab", category: "voice")

/// The voice coach for a running workout: listens through the AirPods, or the phone's own mic when
/// there are none (on-device SpeechAnalyzer; see VoiceGate for how it keeps out the TV and itself),
/// turns what you say into commands (VoiceGrammar, CommandRunner), and says the cues (Cue) with a
/// short tone first. Runs only while a workout runs; keeps going with the phone locked (background audio).
@MainActor @Observable
final class VoiceCoach {
    static var enabledByDefault: Bool { UserDefaults.standard.flag("voiceEnabled") }

    private(set) var on = false
    private(set) var status = "Voice off"
    /// The last thing heard and the last thing said, for the Workout screen.
    private(set) var heard: String?
    private(set) var said: String?
    private(set) var input: String?
    /// What it's hearing right now, before the line is finished.
    private(set) var partial: String?
    /// The mic's loudness, 0...1, so you can see it hears anything at all.
    private(set) var level: Float = 0
    /// A line heard but not taken as a command, and why, for the screen.
    private(set) var passedOver: String?
    /// True while listening works; false with `status` saying what went wrong.
    var listening: Bool { status == "Listening" }
    /// AirPods (or another headset), or the phone's own mic on its stand.
    private(set) var route: VoiceRoute = .phone
    /// Held down: the mic button on the Workout screen, for "Hold the mic to talk".
    private(set) var holding = false
    var mode: ListenMode { ListenMode.current }

    /// What the Workout screen shows about the mic: which one, and how to talk to it.
    var routeLine: String {
        switch route {
        case .headset(let name): "\(name) mic"
        case .phone: "iPhone mic, \(mode.hint)"
        }
    }

    /// Whether the Workout screen shows the hold-to-talk button.
    var showsHoldButton: Bool { on && route.isPhone && mode == .hold }

    private let listener = VoiceListener()
    private let speaker = Speaker()
    private let runner = CommandRunner()
    private var tracker = CueTracker()
    private weak var controller: WorkoutController?
    private var timer: Timer?
    private var gate = VoiceGate()
    private var lines = Utterances()
    private var speaking = false
    /// After an interruption, the rest of the line ("… set, please") isn't another command.
    private var quietUntil: Date?
    private static let tail: TimeInterval = 1.5
    private var wasOverItself = false
    /// Whether only "coach" and a control word count now. When that ends, what was heard of the coach itself is dropped.
    private var overItself: Bool {
        let over = gate.overItself(speaking: speaking, at: Date()) || quietUntil.map { Date() < $0 } == true
        if wasOverItself, !over { lines.dropEcho() }
        wasOverItself = over
        return over
    }
    private var observers: [NSObjectProtocol] = []

    init() {
        speaker.onSpeaking = { [weak self] speaking in
            guard let self else { return }
            self.speaking = speaking
            AudioTrace.shared.note(speaking ? "coach speaks" : "coach done")
            if !speaking { self.gate.finishedSpeaking(route: self.route, at: Date()) }
            self.updateMute()
        }
    }

    /// The mic button held down or let go, for "Hold the mic to talk".
    func hold(_ down: Bool) {
        guard down != holding else { return }
        holding = down
        if !down { gate.releasedAt = Date() }
        updateMute()
    }

    private func updateMute() {
        listener.muted = gate.muted(speaking: speaking, holding: holding, route: route, mode: mode, at: Date())
    }

    private func readRoute() {
        let ports = AVAudioSession.sharedInstance().currentRoute.inputs.map { (type: $0.portType.rawValue, name: $0.portName) }
        route = VoiceRoute.from(inputPorts: ports)
        input = AudioRoute.input
        voiceLog.notice("route: \(String(describing: self.route), privacy: .public), out: \(AudioRoute.output, privacy: .public)")
        updateMute()
    }

    /// AirPods in or out mid-workout: the mic changes, so listening starts again on the new one.
    private func watchRoute() {
        let center = NotificationCenter.default
        observers = [
            center.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.readRoute() }
            },
            center.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.restartListening() }
            },
        ]
    }

    private var restarting = false

    private func restartListening() {
        // The engine stops itself when the mic changes; a change it rode out needs nothing.
        guard on, !restarting, !listener.running else { return }
        restarting = true
        lines = Utterances()  // a new transcriber starts a new line
        Task {
            await listener.stop()
            await listener.start()
            readRoute()
            restarting = false
        }
    }

    func toggle(_ controller: WorkoutController) async {
        UserDefaults.standard.set(!on, forKey: "voiceEnabled")
        if on { await stop() } else { await start(controller) }
    }

    func start(_ controller: WorkoutController) async {
        guard !on else { return }
        self.controller = controller
        tracker = CueTracker()
        AudioTrace.shared.begin()
        do {
            try AudioRoute.activate()
        } catch {
            status = "Audio: \(error.localizedDescription)"
            voiceLog.error("audio session: \(error.localizedDescription, privacy: .public)")
            return
        }
        on = true
        status = "Starting…"
        listener.onFinal = { [weak self] text in
            guard let self else { return }
            partial = nil
            let over = overItself
            guard let rest = lines.final(text) else { return }
            if over {
                let words = Utterances.words(rest)
                guard let i = words.lastIndex(where: VoiceGate.wakeWords.contains) else { return }
                heard(words[i...].joined(separator: " "))
            } else {
                heard(rest)
            }
        }
        listener.onStatus = { [weak self] text in
            voiceLog.notice("status: \(text, privacy: .public)")
            self?.status = text
        }
        listener.onPartial = { [weak self] text in
            guard let self else { return }
            let over = overItself
            partial = over ? nil : text
            lines.partial(text, at: Date())
            if let word = lines.interruption(anywhere: over) {
                speaker.hush()
                partial = nil
                quietUntil = Date().addingTimeInterval(Self.tail)
                act(on: "coach \(word)", as: word)
            }
        }
        await listener.start()
        AudioTrace.shared.note("listener started: \(listener.running ? "mic open" : "no mic")")
        guard on else { return }  // turned off while it was starting
        gate = VoiceGate()
        readRoute()
        observers.forEach(NotificationCenter.default.removeObserver)
        watchRoute()
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
        tick()
    }

    func stop() async {
        timer?.invalidate()
        timer = nil
        observers.forEach(NotificationCenter.default.removeObserver)
        observers = []
        holding = false
        await listener.stop()
        speaker.stop()
        AudioRoute.deactivate()
        AudioTrace.shared.end()
        (on, status, heard, said, partial, level, passedOver) = (false, "Voice off", nil, nil, nil, 0, nil)
        lines = Utterances()
    }

    private func tick() {
        guard let controller else { return }
        controller.tick()  // the clocks move on with the screen hidden or the phone locked
        level = listener.level
        AudioTrace.shared.check()
        // A line the transcriber hasn't finalized yet, but that has stopped changing: act on it now.
        if !overItself, let line = lines.due(at: Date()) {
            partial = nil
            heard(line)
        }
        let w = controller.workout
        if w.isFinished {
            Task { await stop() }
            return
        }
        for line in tracker.cues(w, at: Date()) { say(line) }
        updateMute()
    }

    private func heard(_ text: String) {
        guard controller != nil else { return }
        voiceLog.notice("heard: \(text, privacy: .public) [\(String(describing: self.route), privacy: .public)]")
        let words: String
        switch gate.judge(text, route: route, mode: mode, at: Date()) {
        case .ignored:  // the TV, someone else, or no "coach" in front
            passedOver = "“\(text)”: not for me, start with “Coach”"
            return
        case .armed:
            heard = text
            speaker.chime()
            return
        case .command(let rest): words = rest
        }
        act(on: text, as: words)
    }

    private func act(on text: String, as words: String) {
        guard let controller else { return }
        passedOver = nil
        heard = text
        let command = VoiceGrammar.parse(words)
        if let reply = runner.run(command, on: controller) { say(reply) }
        tick()
    }

    private func say(_ line: String) {
        said = line
        speaker.say(line)
    }
}

/// The audio session as M0 proved it: play and record, the AirPods mic as input, mixed with your music.
/// It stays active for the whole workout, for the mic, so it must never duck: iOS lets other audio back up only when
/// the session that ducked it is deactivated. The coach's voice has a session of its own for that (Speaker).
enum AudioRoute {
    @MainActor static func activate() throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .default, options: base)
        AudioTrace.shared.note("category set")
        try session.setActive(true)
        AudioTrace.shared.note("session active")
    }

    static func deactivate() {
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    static var output: String {
        AVAudioSession.sharedInstance().currentRoute.outputs.map(\.portName).joined(separator: ", ")
    }

    static var input: String {
        AVAudioSession.sharedInstance().currentRoute.inputs.map(\.portName).joined(separator: ", ")
    }

    private static let base: AVAudioSession.CategoryOptions = [.allowBluetoothHFP, .mixWithOthers, .defaultToSpeaker]
}

/// When other apps' audio stops during a workout, and what the coach's audio was doing just then: iOS doesn't tell an app
/// it interrupted another. The last workout's only, in Caches/audio-trace.txt on the phone; nothing said or heard is in it.
@MainActor
final class AudioTrace {
    static let shared = AudioTrace(file: URL.cachesDirectory.appending(path: "audio-trace.txt"))
    static let longest = 400

    private let file: URL
    private let otherPlaying: () -> Bool
    private var lines: [String] = []
    private var was: Bool?
    private var observers: [NSObjectProtocol] = []

    init(file: URL, otherPlaying: @escaping () -> Bool = { AVAudioSession.sharedInstance().isOtherAudioPlaying }) {
        (self.file, self.otherPlaying) = (file, otherPlaying)
    }

    func begin() {
        end()
        (lines, was) = ([], nil)
        let center = NotificationCenter.default
        observers = [
            center.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: .main) { n in
                let reason = n.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt ?? 0
                MainActor.assumeIsolated { AudioTrace.shared.note("route changed, reason \(reason)") }
            },
            center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { n in
                let type = n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt ?? 0
                MainActor.assumeIsolated { AudioTrace.shared.note(type == 1 ? "we were interrupted" : "our interruption ended") }
            },
        ]
        note("voice starts")
    }

    func end() {
        guard !observers.isEmpty else { return }
        observers.forEach(NotificationCenter.default.removeObserver)
        observers = []
        note("voice off")
        was = nil
    }

    func note(_ step: String) {
        guard lines.count < Self.longest else { return }
        let other = otherPlaying()
        was = other
        let session = AVAudioSession.sharedInstance()
        let route = (session.currentRoute.inputs + session.currentRoute.outputs).map(\.portType.rawValue).joined(separator: "+")
        lines.append("\(Date().formatted(.iso8601.time(includingFractionalSeconds: true))) other audio \(other ? "PLAYING" : "silent") | \(step) | "
                     + "\(session.category.rawValue) options \(session.categoryOptions.rawValue) | \(route)")
        try? Data(lines.joined(separator: "\n").utf8).write(to: file, options: .atomic)
    }

    /// Between steps: a line only when other audio stopped or came back.
    func check() {
        guard let was, otherPlaying() != was else { return }
        note(was ? "other audio stopped" : "other audio came back")
    }
}

/// Says lines with Apple's built-in voice, a short tone before each. The voice speaks in a session the system makes for
/// it, which ducks your music or show while a line is said and lets it back up after, with the mic still listening.
@MainActor
final class Speaker: NSObject, AVSpeechSynthesizerDelegate {
    var onSpeaking: (Bool) -> Void = { _ in }
    let synth = AVSpeechSynthesizer()
    private var tone: AVAudioPlayer?
    private let voice = AVSpeechSynthesisVoice(language: "en-US")

    override init() {
        super.init()
        synth.delegate = self
        synth.usesApplicationAudioSession = false
        tone = try? AVAudioPlayer(data: Self.toneData())
        tone?.volume = 0.5
    }

    func say(_ line: String) {
        if !synth.isSpeaking {
            onSpeaking(true)
            tone?.currentTime = 0
            tone?.play()
        }
        let u = AVSpeechUtterance(string: line)
        u.voice = voice
        u.rate = AVSpeechUtteranceDefaultSpeechRate * 1.05
        u.preUtteranceDelay = synth.isSpeaking ? 0 : 0.18
        synth.speak(u)
    }

    /// Just the tone: "I'm listening", after "Coach" on its own.
    func chime() {
        tone?.currentTime = 0
        tone?.play()
    }

    func stop() {
        synth.stopSpeaking(at: .immediate)
        tone?.stop()
        onSpeaking(false)
    }

    /// Cut short, because you spoke. It's done speaking when the synthesizer says so, or after what's said next.
    func hush() { if synth.isSpeaking { synth.stopSpeaking(at: .immediate) } }

    nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
        Task { @MainActor in self.finished() }
    }

    nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didCancel u: AVSpeechUtterance) {
        Task { @MainActor in self.finished() }
    }

    private func finished() {
        guard !synth.isSpeaking else { return }
        onSpeaking(false)
    }

    /// A 0.12-second 880 Hz tone, as a WAV in memory: the "it's the coach" sound.
    nonisolated static func toneData() -> Data {
        let rate = 44_100, count = Int(Double(rate) * 0.12)
        var samples = Data(capacity: count * 2)
        for i in 0..<count {
            let t = Double(i) / Double(rate)
            let envelope = min(1, Double(i) / 400, Double(count - i) / 800)
            var v = Int16(sin(2 * .pi * 880 * t) * 0.6 * envelope * Double(Int16.max)).littleEndian
            withUnsafeBytes(of: &v) { samples.append(contentsOf: $0) }
        }
        func le<T: FixedWidthInteger>(_ v: T) -> Data { withUnsafeBytes(of: v.littleEndian) { Data($0) } }
        var wav = Data("RIFF".utf8) + le(UInt32(36 + samples.count)) + Data("WAVEfmt ".utf8)
        wav += le(UInt32(16)) + le(UInt16(1)) + le(UInt16(1)) + le(UInt32(rate)) + le(UInt32(rate * 2)) + le(UInt16(2)) + le(UInt16(16))
        wav += Data("data".utf8) + le(UInt32(samples.count)) + samples
        return wav
    }
}

/// On-device SpeechAnalyzer with a SpeechTranscriber, fed from the mic (the AirPods when connected).
/// From the M0 spike (ios/Spikes/Phone/Listener.swift).
@MainActor
final class VoiceListener {
    var onFinal: (String) -> Void = { _ in }
    var onStatus: (String) -> Void = { _ in }
    var onPartial: (String) -> Void = { _ in }
    /// The mic's loudness, written on the audio thread.
    var level: Float { box?.level ?? 0 }
    private var box: MuteBox?
    /// Set while the coach speaks, so it doesn't hear itself. Read on the audio thread.
    nonisolated(unsafe) var muted = false

    private let engine = AVAudioEngine()
    private var analyzer: SpeechAnalyzer?
    private var feed: AsyncStream<AnalyzerInput>.Continuation?
    private var results: Task<Void, Never>?
    private var listening = false
    var running: Bool { engine.isRunning }

    /// Bumped by every start and stop: a start still waiting (permission, the speech model) when a
    /// stop or another start comes along gives up, instead of attaching to the mic afterwards.
    private var generation = 0

    func start() async {
        await stop()  // never two taps on the mic: iOS ends the app if a second one is installed
        generation += 1
        let mine = generation
        var current: Bool { mine == generation }

        onStatus("Asking for the microphone…")
        guard await AVAudioApplication.requestRecordPermission() else {
            return onStatus("No microphone access: allow it in Settings > Forge Lab")
        }
        // Not needed by every iOS version for on-device transcription; asked once so it can't be what's missing.
        if SFSpeechRecognizer.authorizationStatus() == .notDetermined { _ = await Self.askForSpeech() }
        guard current else { return }
        onStatus("Getting the speech model ready…")
        guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: "en-US")) else {
            return onStatus("This iPhone has no on-device English transcriber")
        }
        let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults, .fastResults], attributeOptions: [])
        do {
            if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                onStatus("Downloading the speech model…")
                try await request.downloadAndInstall()
            }
        } catch { return onStatus("Speech model: \(error.localizedDescription)") }
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else {
            return onStatus("No audio format for the transcriber")
        }
        guard current else { return }
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        let (stream, feed) = AsyncStream.makeStream(of: AnalyzerInput.self)
        self.analyzer = analyzer
        self.feed = feed
        results = Task { @MainActor [weak self] in
            do {
                for try await result in transcriber.results {
                    let text = String(result.text.characters).trimmingCharacters(in: .whitespaces)
                    if text.isEmpty { continue }
                    if result.isFinal { self?.onFinal(text) } else { self?.onPartial(text) }
                }
            } catch { self?.onStatus("Listening stopped: \(error.localizedDescription)") }
        }
        do { try await analyzer.start(inputSequence: stream) } catch {
            await stop()
            return onStatus("Analyzer: \(error.localizedDescription)")
        }
        guard current else { return }

        let mic = engine.inputNode.outputFormat(forBus: 0)
        voiceLog.notice("mic format: \(mic.description, privacy: .public) -> \(format.description, privacy: .public)")
        guard mic.sampleRate > 0, mic.channelCount > 0 else {
            await stop()
            return onStatus("The mic isn't available (another app may be using it)")
        }
        let box = MuteBox(listener: self)
        self.box = box
        // No format given: the tap takes the mic's format as it is right now, and the converter follows
        // whatever format the buffers arrive in, so a route change can't leave the two mismatched.
        engine.inputNode.removeTap(onBus: 0)
        engine.inputNode.installTap(onBus: 0, bufferSize: 4096, format: nil, block: Self.tap(box, format, feed))
        do {
            engine.prepare()
            AudioTrace.shared.note("engine ready")
            try engine.start()
            AudioTrace.shared.note("engine started")
        } catch {
            await stop()
            return onStatus("Mic: \(error.localizedDescription)")
        }
        listening = true
        onStatus("Listening")
    }

    /// Takes everything down, whatever state a start got to. Safe to call any time, any number of times.
    func stop() async {
        generation += 1
        engine.inputNode.removeTap(onBus: 0)
        if engine.isRunning { engine.stop() }
        feed?.finish()
        let analyzer = analyzer
        (self.analyzer, feed, listening, box) = (nil, nil, false, nil)
        results?.cancel()
        results = nil
        try? await analyzer?.finalizeAndFinishThroughEndOfInput()
    }

    /// Off the main actor: Speech calls the handler on a queue of its own, and a handler that
    /// inherited the main actor would stop the app there.
    nonisolated private static func askForSpeech() async -> SFSpeechRecognizerAuthorizationStatus {
        await withCheckedContinuation { done in
            SFSpeechRecognizer.requestAuthorization { done.resume(returning: $0) }
        }
    }

    /// Lets the audio thread read `muted` without touching the main actor.
    private final class MuteBox: @unchecked Sendable {
        nonisolated(unsafe) weak var listener: VoiceListener?
        init(listener: VoiceListener) { self.listener = listener }
        nonisolated var muted: Bool { listener?.muted ?? true }
        nonisolated(unsafe) var level: Float = 0
        /// Rebuilt on the audio thread whenever the mic's format changes.
        nonisolated(unsafe) var converter: AVAudioConverter?
    }

    /// Built outside the main actor: the mic calls it on the audio thread.
    nonisolated private static func tap(_ box: MuteBox, _ format: AVAudioFormat,
                                        _ feed: AsyncStream<AnalyzerInput>.Continuation) -> AVAudioNodeTapBlock {
        { buffer, _ in
            box.level = loudness(buffer)
            if box.converter?.inputFormat != buffer.format { box.converter = AVAudioConverter(from: buffer.format, to: format) }
            guard let converter = box.converter, let out = convert(buffer, with: converter, to: format) else { return }
            if box.muted { silence(out) }  // silence, not nothing, so the line in progress still ends
            feed.yield(AnalyzerInput(buffer: out))
        }
    }

    /// Peak of the buffer, on a rough 0...1 scale that moves for a voice across the room.
    nonisolated private static func loudness(_ buffer: AVAudioPCMBuffer) -> Float {
        guard let samples = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return 0 }
        var peak: Float = 0
        for i in stride(from: 0, to: Int(buffer.frameLength), by: 8) { peak = max(peak, abs(samples[i])) }
        return min(1, sqrt(peak) * 1.4)
    }

    nonisolated private static func silence(_ buffer: AVAudioPCMBuffer) {
        let frames = Int(buffer.frameLength)
        for ch in 0..<Int(buffer.format.channelCount) {
            if let f = buffer.floatChannelData?[ch] { f.update(repeating: 0, count: frames) }
            if let i = buffer.int16ChannelData?[ch] { i.update(repeating: 0, count: frames) }
            if let i = buffer.int32ChannelData?[ch] { i.update(repeating: 0, count: frames) }
        }
    }

    nonisolated private static func convert(_ buffer: AVAudioPCMBuffer, with converter: AVAudioConverter, to format: AVAudioFormat) -> AVAudioPCMBuffer? {
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * format.sampleRate / buffer.format.sampleRate) + 1
        guard let out = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: capacity) else { return nil }
        nonisolated(unsafe) var given = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            if given {
                status.pointee = .noDataNow
                return nil
            }
            given = true
            status.pointee = .haveData
            return buffer
        }
        return error == nil && out.frameLength > 0 ? out : nil
    }
}

extension UserDefaults {
    /// A switch that's on unless set off. `bool(forKey:)` also reads a launch argument's "NO" string.
    func flag(_ key: String) -> Bool { object(forKey: key) == nil ? true : bool(forKey: key) }
}
