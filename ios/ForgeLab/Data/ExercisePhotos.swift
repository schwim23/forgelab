import Foundation
import Observation
import OpenAPIRuntime
import UIKit

/// The two photos of a move, kept on this phone so the Workout screen never waits for them. They come from
/// Prometheus for signed-in people only, so signing out deletes them. Most of the library has a pair; some have
/// AI-made images instead, which the screen says; the rest have none, and show nothing.
@MainActor @Observable
final class ExercisePhotos {
    /// Moves with both photos on the phone.
    private(set) var ready: Set<String> = []
    /// Those whose pair is AI-made. It's in the file's name, so a pair is never shown without saying so.
    private(set) var made: Set<String> = []
    private let folder: URL
    /// Photos are kept under the server's version of its list: a new version replaces them all.
    private var version: String?
    @ObservationIgnored private var wanted: Set<String> = []
    @ObservationIgnored private var fetching = false
    /// Goes up when the photos are deleted, so a download from before that isn't kept.
    @ObservationIgnored private var visit = 0
    @ObservationIgnored private var shown: (exercise: String, pair: [UIImage])?

    init(folder: URL = .applicationSupportDirectory.appending(path: "ExercisePhotos")) {
        self.folder = folder
        version = Self.names(folder).first
        if let version {
            let files = Set(Self.names(folder.appending(path: version)))
            let pairs = files.filter { $0.hasSuffix("-0.jpg") }.map { String($0.dropLast(6)) }.filter { files.contains("\($0)-1.jpg") }
            made = Set(pairs.filter { $0.hasSuffix(Self.ai) }.map { String($0.dropLast(Self.ai.count)) })
            ready = Set(pairs.filter { !$0.hasSuffix(Self.ai) }).union(made)
        }
    }

    /// Both photos, or nil for a move without them.
    func pair(_ exercise: String?) -> [UIImage]? {
        guard let exercise, let version, ready.contains(exercise) else { return nil }
        if let shown, shown.exercise == exercise { return shown.pair }
        let pair = (0...1).compactMap { UIImage(contentsOfFile: file(version, exercise, $0, made: made.contains(exercise)).path) }
        guard pair.count == 2 else { return nil }
        shown = (exercise, pair)
        return pair
    }

    /// Downloads what's missing for these moves. Nothing is said if it can't: the workout doesn't need them,
    /// and the next plan, workout or launch asks again.
    func get(_ exercises: Set<String>, from client: Client) async {
        wanted.formUnion(exercises)
        guard !fetching, !wanted.isEmpty else { return }
        fetching = true
        let visit = visit
        defer { if visit == self.visit { fetching = false } }
        guard case .ok(let ok)? = try? await client.listPhotosExercisePhotosGet(), let list = try? ok.body.json, visit == self.visit else { return }
        if list.version != version { replace(with: list.version) }
        let (real, ai) = (Set(list.exercises), Set(list.ai ?? []))
        while let exercise = wanted.popFirst() {
            guard real.contains(exercise) || ai.contains(exercise), !ready.contains(exercise) else { continue }
            let isMade = !real.contains(exercise)
            for pose in 0...1 {
                guard let data = await photo(exercise, pose, client), visit == self.visit,
                      (try? data.write(to: file(list.version, exercise, pose, made: isMade), options: .atomic)) != nil else { return }
            }
            if isMade { made.insert(exercise) }
            ready.insert(exercise)
        }
    }

    /// Signed out: they're for the household only.
    func clear() {
        visit += 1
        (fetching, wanted, version) = (false, [], nil)
        (ready, made, shown) = ([], [], nil)
        try? FileManager.default.removeItem(at: folder)
    }

    private func photo(_ exercise: String, _ pose: Int, _ client: Client) async -> Data? {
        guard case .ok(let ok)? = try? await client.getPhotoExercisePhotosExerciseIdPoseGet(path: .init(exerciseId: exercise, pose: pose)),
              let body = try? ok.body.jpeg, let data = try? await Data(collecting: body, upTo: 4 << 20), UIImage(data: data) != nil
        else { return nil }
        return data
    }

    private func replace(with new: String) {
        (ready, made, shown, version) = ([], [], nil, new)
        try? FileManager.default.removeItem(at: folder)
        try? FileManager.default.createDirectory(at: folder.appending(path: new), withIntermediateDirectories: true)
        var (kept, values) = (folder, URLResourceValues())
        values.isExcludedFromBackup = true  // Prometheus has them
        try? kept.setResourceValues(values)
    }

    private static let ai = "-ai"

    private func file(_ version: String, _ exercise: String, _ pose: Int, made: Bool) -> URL {
        folder.appending(path: version).appending(path: "\(exercise)\(made ? Self.ai : "")-\(pose).jpg")
    }

    private static func names(_ folder: URL) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []).filter { !$0.hasPrefix(".") }.sorted()
    }
}
