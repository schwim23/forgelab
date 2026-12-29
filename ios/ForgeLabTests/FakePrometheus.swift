import Foundation
import HTTPTypes
import OpenAPIRuntime
import SwiftData
@testable import ForgeLab

/// Answers the generated client in place of the server, by operation id, and remembers what was asked.
actor FakePrometheus: ClientTransport {
    struct Asked: Sendable { var path: String; var token: String?; var body: Data }
    enum Answer: Sendable { case json(Int, String), jpeg(Data), empty(Int), offline }

    private var answers: [String: Answer] = [:]
    private var held: Set<String> = []
    private var arrived: Set<String> = []
    private(set) var asked: [Asked] = []

    func answer(_ path: String, _ answer: Answer) { answers[path] = answer }
    /// Holds the answer back until `release`, to switch users while a request is in flight.
    func hold(_ path: String) { held.insert(path) }
    func release(_ path: String) { held.remove(path) }
    func waitFor(_ path: String) async { while !arrived.contains(path) { try? await Task.sleep(for: .milliseconds(5)) } }

    func asked(_ path: String) -> [Asked] { asked.filter { $0.path == path } }

    func send(_ request: HTTPRequest, body: HTTPBody?, baseURL: URL, operationID: String) async throws -> (HTTPResponse, HTTPBody?) {
        let path = String((request.path ?? "").prefix { $0 != "?" })
        var data = Data()
        if let body { data = try await Data(collecting: body, upTo: 1 << 20) }
        asked.append(.init(path: path, token: request.headerFields[.authorization]?.replacing("Bearer ", with: ""), body: data))
        let answer = answers[path] ?? .offline
        arrived.insert(path)
        while held.contains(path) { try await Task.sleep(for: .milliseconds(5)) }
        switch answer {
        case .json(let code, let text):
            return (HTTPResponse(status: .init(code: code), headerFields: [.contentType: "application/json"]), HTTPBody(text))
        case .jpeg(let data): return (HTTPResponse(status: .ok, headerFields: [.contentType: "image/jpeg"]), HTTPBody(data))
        case .empty(let code): return (HTTPResponse(status: .init(code: code)), nil)
        case .offline: throw URLError(.cannotConnectToHost)
        }
    }
}

/// An app of its own: in-memory store, its own defaults, a fake server.
@MainActor
final class TestPhone {
    let server = FakePrometheus()
    let container: ModelContainer
    let defaults: UserDefaults
    let photos = URL.temporaryDirectory.appending(path: "photos-\(UUID().uuidString)")
    private static var kept: [ModelContainer] = []

    init() throws {
        setenv("FORGE_SERVER", "http://prometheus.test", 1)  // the fake answers; a build without Server.local.xcconfig has no address
        container = try ModelContainer(for: Outbox.self, Cached.self, configurations: ModelConfiguration(isStoredInMemoryOnly: true))
        Self.kept.append(container)  // a flush may outlive the test that started it
        defaults = UserDefaults(suiteName: "test-\(UUID().uuidString)")!
    }

    /// Opens the app; a second call is a relaunch.
    func launch(health: (any HeartSource)? = nil) -> AppModel {
        AppModel(context: container.mainContext, defaults: defaults, transport: server, photos: ExercisePhotos(folder: photos), health: health)
    }

    static func me(_ id: Int, _ name: String, owner: Bool = false) -> Schemas.MeOut {
        .init(id: id, name: name, isOwner: owner, identities: [])
    }
    static func meJSON(_ id: Int, _ name: String, owner: Bool = false) -> String {
        #"{"id":\#(id),"name":"\#(name)","is_owner":\#(owner),"identities":[]}"#
    }
}

/// Tests that sign in share the simulator's one Keychain, so they take turns, across suites too.
@MainActor
final class KeychainLock {
    static let shared = KeychainLock()
    private var busy = false

    func run(_ body: () async throws -> Void) async throws {
        while busy { try await Task.sleep(for: .milliseconds(5)) }
        busy = true
        defer { busy = false }
        try await body()
    }
}
