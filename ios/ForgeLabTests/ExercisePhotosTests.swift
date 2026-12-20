import Foundation
import Testing
import UIKit
@testable import ForgeLab

/// Photos are downloaded ahead, kept on the phone, and gone when the person is.
@MainActor @Suite(.serialized) struct ExercisePhotosTests {
    private let server = FakePrometheus()
    private let folder = URL.temporaryDirectory.appending(path: "photos-\(UUID().uuidString)")
    private var client: Client { Server.client(token: "a", url: URL(string: "http://fake")!, transport: server)! }

    private static func jpeg() -> Data {
        UIGraphicsImageRenderer(size: .init(width: 3, height: 2)).jpegData(withCompressionQuality: 1) { $0.fill(.init(x: 0, y: 0, width: 3, height: 2)) }
    }

    private func serve(_ version: String, _ moves: [String], on server: FakePrometheus) async {
        let list = moves.map { "\"\($0)\"" }.joined(separator: ",")
        await server.answer("/exercise-photos", .json(200, #"{"version":"\#(version)","exercises":[\#(list)]}"#))
        for move in moves { for pose in 0...1 { await server.answer("/exercise-photos/\(move)/\(pose)", .jpeg(Self.jpeg())) } }
    }

    private func photoRequests(_ server: FakePrometheus) async -> [String] {
        await server.asked.map(\.path).filter { $0.hasPrefix("/exercise-photos/") }
    }

    @Test func aPairIsDownloadedOnceAndThereWithNoConnection() async {
        await serve("v1", ["plank", "squat"], on: server)
        let photos = ExercisePhotos(folder: folder)
        await photos.get(["plank", "overhead_carry"], from: client)
        #expect(photos.ready == ["plank"] && photos.pair("plank")?.count == 2)
        #expect(await photoRequests(server) == ["/exercise-photos/plank/0", "/exercise-photos/plank/1"])
        #expect(await server.asked.allSatisfy { $0.token == "a" })
        #expect(try! folder.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true)

        await server.answer("/exercise-photos", .offline)
        let relaunched = ExercisePhotos(folder: folder)
        #expect(relaunched.pair("plank")?.count == 2)
        await relaunched.get(["plank", "squat"], from: client)
        #expect(relaunched.ready == ["plank"])
        await serve("v1", ["plank", "squat"], on: server)
        await relaunched.get(["plank", "squat"], from: client)
        #expect(relaunched.ready == ["plank", "squat"])
        #expect(await photoRequests(server).count == 4)
    }

    @Test func aMoveWithoutAPairShowsNothing() async {
        await serve("v1", ["plank"], on: server)
        await server.answer("/exercise-photos/plank/1", .offline)
        let photos = ExercisePhotos(folder: folder)
        await photos.get(["plank", "overhead_carry"], from: client)
        #expect(photos.pair("plank") == nil && photos.pair("overhead_carry") == nil && photos.pair(nil) == nil)
        #expect(ExercisePhotos(folder: folder).ready.isEmpty)  // half a pair isn't one after a relaunch either

        await server.answer("/exercise-photos/plank/1", .jpeg(Data("<html>".utf8)))
        await photos.get(["plank"], from: client)
        #expect(photos.pair("plank") == nil)
        await server.answer("/exercise-photos", .empty(404))  // a server from before photos
        await photos.get(["plank"], from: client)
        #expect(photos.ready.isEmpty)
    }

    @Test func anAIImageIsMarkedAsOneAfterARelaunchToo() async {
        await serve("v1", ["burpee", "plank"], on: server)
        await server.answer("/exercise-photos", .json(200, #"{"version":"v1","exercises":["plank"],"ai":["burpee"]}"#))
        let photos = ExercisePhotos(folder: folder)
        await photos.get(["burpee", "plank"], from: client)
        #expect(photos.ready == ["burpee", "plank"] && photos.made == ["burpee"])
        let relaunched = ExercisePhotos(folder: folder)
        #expect(relaunched.ready == ["burpee", "plank"] && relaunched.made == ["burpee"] && relaunched.pair("burpee")?.count == 2)
    }

    @Test func aNewVersionReplacesThemAll() async throws {
        await serve("v1", ["plank", "squat"], on: server)
        let photos = ExercisePhotos(folder: folder)
        await photos.get(["plank", "squat"], from: client)
        await serve("v2", ["squat"], on: server)
        await photos.get(["squat"], from: client)
        #expect(photos.ready == ["squat"])
        #expect(try FileManager.default.contentsOfDirectory(atPath: folder.path) == ["v2"])
    }

    @Test func aPhotoOnItsWayWhenTheyAreDeletedIsNotKept() async {
        await serve("v1", ["plank"], on: server)
        await server.hold("/exercise-photos/plank/0")
        let photos = ExercisePhotos(folder: folder), client = client
        let first = Task { await photos.get(["plank"], from: client) }
        await server.waitFor("/exercise-photos/plank/0")
        photos.clear()
        await server.release("/exercise-photos/plank/0")
        await first.value
        #expect(photos.ready.isEmpty && !FileManager.default.fileExists(atPath: folder.path))
        await photos.get(["plank"], from: client)  // and the next person's are fetched
        #expect(photos.ready == ["plank"])
    }

    @Test func signingOutOrBeingSignedOutDeletesThem() async throws {
        try await KeychainLock.shared.run {
            let before = Keychain.token
            Keychain.save("")
            defer { Keychain.save(before ?? "") }
            for revoked in [false, true] {
                let phone = try TestPhone(), app = phone.launch()
                await serve("v1", ["plank"], on: phone.server)
                app.enter(token: "b", me: TestPhone.me(9003, "Bo"))
                await app.photos.get(["plank"], from: try app.authed())
                #expect(app.photos.ready == ["plank"])
                if revoked { app.refused("b") } else { await app.signOut() }
                #expect(app.photos.ready.isEmpty && !FileManager.default.fileExists(atPath: phone.photos.path))
            }
        }
    }
}
