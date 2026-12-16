import Foundation

/// One plain-text log per test in the app's Documents folder, for the share sheet or the Files app.
struct Log {
    let url: URL

    init(_ name: String) {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        url = docs.appendingPathComponent("\(name).txt")
    }

    static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm:ss.SSS"
        return f
    }()

    func write(_ line: String, at date: Date = Date()) {
        let text = "\(Log.stamp.string(from: date))  \(line)\n"
        if let handle = try? FileHandle(forWritingTo: url) {
            handle.seekToEndOfFile()
            handle.write(Data(text.utf8))
            try? handle.close()
        } else {
            try? Data(text.utf8).write(to: url)
        }
    }

    func clear() { try? FileManager.default.removeItem(at: url) }
    var exists: Bool { FileManager.default.fileExists(atPath: url.path) }
}
