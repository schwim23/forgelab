import AVFoundation
import Speech

/// On-device SpeechAnalyzer + SpeechTranscriber, with the AirPods mic as input. Shared by tests 2 and 3.
@Observable
final class Listener {
    var partial = ""
    var finals: [(at: Date, text: String)] = []
    var status = "Not listening"
    var input = "–"
    var listening = false
    /// Called with each final phrase.
    var onFinal: ((String, Date) -> Void)?

    private let engine = AVAudioEngine()
    private var analyzer: SpeechAnalyzer?
    private var feed: AsyncStream<AnalyzerInput>.Continuation?
    private var results: Task<Void, Never>?
    private var log: Log?
    /// Set while the coach speaks, so it doesn't hear itself. Read on the audio thread.
    nonisolated(unsafe) var muted = false

    func start(log: Log) async {
        guard !listening else { return }
        self.log = log
        guard await AVAudioApplication.requestRecordPermission() else { return fail("No microphone access: allow it in Settings") }
        let session = AVAudioSession.sharedInstance()
        do {
            try session.setCategory(.playAndRecord, mode: .default, options: [.allowBluetoothHFP, .duckOthers])
            try session.setActive(true)
        } catch { return fail("Audio session: \(error.localizedDescription)") }
        input = session.currentRoute.inputs.map { "\($0.portName) (\($0.portType.rawValue))" }.joined(separator: ", ")
        log.write("INPUT \(input)")

        guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: "en-US")) else {
            return fail("This iPhone has no on-device English transcriber")
        }
        let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults], attributeOptions: [])
        do {
            if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                status = "Downloading the speech model…"
                try await request.downloadAndInstall()
            }
        } catch { return fail("Speech model: \(error.localizedDescription)") }
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else {
            return fail("No audio format for the transcriber")
        }

        let analyzer = SpeechAnalyzer(modules: [transcriber])
        let (stream, feed) = AsyncStream.makeStream(of: AnalyzerInput.self)
        self.analyzer = analyzer
        self.feed = feed
        results = Task { @MainActor [weak self] in
            do {
                for try await result in transcriber.results {
                    guard let self else { return }
                    let text = String(result.text.characters).trimmingCharacters(in: .whitespaces)
                    if result.isFinal {
                        self.partial = ""
                        guard !text.isEmpty else { continue }
                        let now = Date()
                        self.finals.insert((now, text), at: 0)
                        self.log?.write("HEARD \"\(text)\"", at: now)
                        self.onFinal?(text, now)
                    } else {
                        self.partial = text
                    }
                }
            } catch { self?.fail("Transcriber stopped: \(error.localizedDescription)") }
        }
        do { try await analyzer.start(inputSequence: stream) } catch { return fail("Analyzer: \(error.localizedDescription)") }

        let mic = engine.inputNode.outputFormat(forBus: 0)
        guard let converter = AVAudioConverter(from: mic, to: format) else { return fail("Can't convert \(mic) to \(format)") }
        engine.inputNode.installTap(onBus: 0, bufferSize: 4096, format: mic) { [weak self] buffer, _ in
            guard let self, !self.muted, let out = Self.convert(buffer, with: converter, to: format) else { return }
            feed.yield(AnalyzerInput(buffer: out))
        }
        do {
            engine.prepare()
            try engine.start()
        } catch { return fail("Mic: \(error.localizedDescription)") }
        listening = true
        status = "Listening"
        log.write("LISTENING")
    }

    func stop() async {
        guard listening else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        feed?.finish()
        try? await analyzer?.finalizeAndFinishThroughEndOfInput()
        results?.cancel()
        (analyzer, feed, results, listening, partial) = (nil, nil, nil, false, "")
        status = "Not listening"
        log?.write("STOPPED")
    }

    private func fail(_ message: String) {
        status = message
        log?.write("ERROR \(message)")
    }

    private static func convert(_ buffer: AVAudioPCMBuffer, with converter: AVAudioConverter, to format: AVAudioFormat) -> AVAudioPCMBuffer? {
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * format.sampleRate / buffer.format.sampleRate) + 1
        guard let out = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: capacity) else { return nil }
        var given = false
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
