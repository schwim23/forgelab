import Foundation
import HTTPTypes
import OpenAPIRuntime
import OpenAPIURLSession

typealias Schemas = Components.Schemas

/// Where the server is (from Config/Server.local.xcconfig, through Info.plist) and how to talk to it.
enum Server {
    static var url: URL? {
        #if DEBUG
        // UI tests point a debug build at a server on this Mac.
        if let text = ProcessInfo.processInfo.environment["FORGE_SERVER"] { return URL(string: text) }
        #endif
        guard let text = Bundle.main.object(forInfoDictionaryKey: "ForgeServer") as? String, !text.isEmpty else { return nil }
        return URL(string: text)
    }

    /// `timeout` is longer for calls that wait on the coach (the server gives it up to 25 seconds).
    /// `refused` hears of a token the server no longer takes.
    static func client(token: String?, url: URL? = Server.url, timeout: TimeInterval = 15,
                       transport: (any ClientTransport)? = nil, nulls: [Clearable] = [],
                       refused: @escaping @Sendable (String) async -> Void = { _ in }) -> Client? {
        guard let url else { return nil }
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = timeout
        return Client(
            serverURL: url,
            configuration: .init(dateTranscoder: ServerDates()),
            transport: transport ?? URLSessionTransport(configuration: .init(session: URLSession(configuration: config))),
            middlewares: [Nulls(fields: nulls), Bearer(token: token, refused: refused)]
        )
    }
}

/// The session token, on every request that has one. A 401 means it was revoked or ran out; only the
/// server can say so, never a failed connection. (Signing in has 401s of its own, about the new proof.)
struct Bearer: ClientMiddleware {
    let token: String?
    var refused: @Sendable (String) async -> Void = { _ in }

    func intercept(
        _ request: HTTPRequest, body: HTTPBody?, baseURL: URL, operationID: String,
        next: @Sendable (HTTPRequest, HTTPBody?, URL) async throws -> (HTTPResponse, HTTPBody?)
    ) async throws -> (HTTPResponse, HTTPBody?) {
        var request = request
        if let token, !token.isEmpty { request.headerFields[.authorization] = "Bearer \(token)" }
        let answer = try await next(request, body, baseURL)
        if let token, answer.0.status.code == 401, !(request.path ?? "").hasPrefix("/auth/") { await refused(token) }
        return answer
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
    /// The server turned the request down and said why (FastAPI's `detail`).
    case refused(Int, String)

    /// An answer the generated client has no case for, with the server's reason if it gave one.
    static func from(_ code: Int, _ payload: UndocumentedPayload) async -> APIError {
        guard let body = payload.body, let data = try? await Data(collecting: body, upTo: 64 * 1024),
              let detail = detail(data) else { return .status(code) }
        return .refused(code, detail)
    }

    static func detail(_ data: Data) -> String? {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        return (object["detail"] as? String)?.nilIfEmpty
    }

    var errorDescription: String? {
        switch self {
        case .noServer: "This build has no server address. Set FORGE_SERVER in ios/Config/Server.local.xcconfig."
        case .noToken: "You're signed out. Sign in again."
        case .status(401): "You're signed out. Sign in again."
        case .status(422): "Prometheus couldn't use that. Check what you typed."
        case .status(let code): "Prometheus answered \(code)."
        case .refused(401, "Not signed in"): APIError.status(401).errorDescription
        case .refused(_, let detail): detail
        }
    }

    var code: Int? {
        switch self {
        case .status(let code), .refused(let code, _): code
        default: nil
        }
    }

    /// A request the server turned down for good (not a sign-in, busy or timeout problem): retrying won't help.
    var isPermanent: Bool {
        switch self {
        case .status(let code), .refused(let code, _): (400..<500).contains(code) && ![401, 408, 429].contains(code)
        default: false
        }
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
