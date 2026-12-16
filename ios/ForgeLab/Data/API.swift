import Foundation
import HTTPTypes
import OpenAPIRuntime
import OpenAPIURLSession

typealias Schemas = Components.Schemas

/// Where the server is (from Config/Server.xcconfig, through Info.plist) and how to talk to it.
enum Server {
    static var url: URL? {
        #if DEBUG
        // UI tests point a debug build at a server on this Mac.
        if let text = ProcessInfo.processInfo.environment["FORGE_SERVER"] { return URL(string: text) }
        #endif
        guard let text = Bundle.main.object(forInfoDictionaryKey: "ForgeServer") as? String, !text.isEmpty else { return nil }
        return URL(string: text)
    }

    static func client(token: String?, url: URL? = Server.url) -> Client? {
        guard let url else { return nil }
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 15
        return Client(
            serverURL: url,
            configuration: .init(dateTranscoder: ServerDates()),
            transport: URLSessionTransport(configuration: .init(session: URLSession(configuration: config))),
            middlewares: [Bearer(token: token)]
        )
    }
}

/// The device token, on every request but /health.
struct Bearer: ClientMiddleware {
    let token: String?

    func intercept(
        _ request: HTTPRequest, body: HTTPBody?, baseURL: URL, operationID: String,
        next: @Sendable (HTTPRequest, HTTPBody?, URL) async throws -> (HTTPResponse, HTTPBody?)
    ) async throws -> (HTTPResponse, HTTPBody?) {
        var request = request
        if let token, !token.isEmpty { request.headerFields[.authorization] = "Bearer \(token)" }
        return try await next(request, body, baseURL)
    }
}

/// Postgres sends microseconds, which Foundation's ISO 8601 parser doesn't take.
struct ServerDates: DateTranscoder {
    func encode(_ date: Date) throws -> String { try ISO8601DateTranscoder.iso8601WithFractionalSeconds.encode(date) }
    func decode(_ text: String) throws -> Date {
        try ISO8601DateTranscoder.iso8601.decode(text.replacing(/\.\d+/, with: ""))
    }
}

enum APIError: LocalizedError, Equatable {
    case noServer
    case noToken
    case status(Int)

    var errorDescription: String? {
        switch self {
        case .noServer: "This build has no server address. Set FORGE_SERVER in ios/Config/Server.xcconfig."
        case .noToken: "Add your device token in Settings."
        case .status(401): "Prometheus didn't accept the device token. Check it in Settings."
        case .status(let code): "Prometheus answered \(code)."
        }
    }

    /// A request the server turned down for good (not a sign-in, busy or timeout problem): retrying won't help.
    var isPermanent: Bool {
        if case .status(let code) = self { return (400..<500).contains(code) && ![401, 408, 429].contains(code) }
        return false
    }
}

/// Plain words for an error, for the screen.
func describe(_ error: Error) -> String {
    if let api = error as? APIError { return api.errorDescription ?? "Something went wrong." }
    if let client = error as? ClientError, let url = client.underlyingError as? URLError { return describe(url) }
    if let url = error as? URLError { return describe(url) }
    return error.localizedDescription
}

private func describe(_ error: URLError) -> String {
    switch error.code {
    case .notConnectedToInternet, .cannotFindHost, .cannotConnectToHost, .timedOut, .networkConnectionLost, .dnsLookupFailed:
        "Can't reach Prometheus. Is Tailscale on?"
    default: error.localizedDescription
    }
}

extension Date {
    /// "2026-12-16", in this phone's time zone (the ISO 8601 style would use UTC: tomorrow, after 7 pm in New York).
    var day: String { Self.dayFormat.string(from: self) }

    /// Midnight, here, on a "2026-12-16" day.
    init?(day: String) {
        guard let date = Self.dayFormat.date(from: day) else { return nil }
        self = date
    }

    private static let dayFormat: DateFormatter = {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = .current
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()
}
