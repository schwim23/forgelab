import Foundation
import Testing
@testable import ForgeLab

private final class Marker {}

/// Fixtures/phrases.csv: what you say, and the command it must become.
private func phrases() throws -> [(phrase: String, command: String, line: Int)] {
    let url = try #require(Bundle(for: Marker.self).url(forResource: "phrases", withExtension: "csv"))
    let lines = try String(contentsOf: url, encoding: .utf8).components(separatedBy: .newlines)
    var rows: [(String, String, Int)] = []
    for (n, line) in lines.enumerated() where !line.hasPrefix("#") && !line.isEmpty && line != "phrase,command" {
        if line.hasPrefix("\"") {
            let body = line.dropFirst()
            guard let close = body.range(of: "\",") else { continue }
            rows.append((String(body[..<close.lowerBound]), String(body[close.upperBound...]), n + 1))
        } else if let comma = line.lastIndex(of: ",") {
            rows.append((String(line[..<comma]), String(line[line.index(after: comma)...]), n + 1))
        }
    }
    return rows
}

@Suite struct Grammar {
    @Test func everyPhraseInTheTable() throws {
        let rows = try phrases()
        #expect(rows.count >= 150)
        var misses: [String] = []
        for row in rows {
            let got = VoiceGrammar.parse(row.phrase).key
            if got != row.command { misses.append("line \(row.line): \"\(row.phrase)\" → \(got), want \(row.command)") }
        }
        #expect(misses.isEmpty, "\(misses.count) of \(rows.count) phrases wrong:\n\(misses.joined(separator: "\n"))")
    }

    @Test func numbersInTheirSpokenForms() {
        let cases: [(String, VoiceGrammar.NumberMode, Double)] = [
            ("fifty", .weight, 50), ("fifty five", .weight, 55), ("5 0", .weight, 50), ("55", .weight, 55),
            ("one twenty five", .weight, 125), ("a hundred", .weight, 100), ("one hundred and five", .weight, 105),
            ("fifty two and a half", .weight, 52.5), ("52.5", .weight, 52.5), ("seven point eight", .speed, 7.8),
            ("seven eight", .speed, 7.8), ("7 8", .speed, 7.8), ("7.8", .speed, 7.8), ("ten point five", .speed, 10.5),
            ("eight", .speed, 8), ("twelve", .count, 12), ("twenty", .count, 20),
        ]
        for (text, mode, want) in cases {
            let got = VoiceGrammar.number(VoiceGrammar.tokens(text), mode: mode)?.0
            #expect(got == want, "\(text) → \(String(describing: got))")
        }
        #expect(VoiceGrammar.number(["banana"], mode: .count) == nil)
    }

    @Test func theCoachSaysNumbersAsWords() {
        #expect(VoiceNumbers.spoken(55) == "fifty-five")
        #expect(VoiceNumbers.spoken(52.5) == "fifty-two and a half")
        #expect(VoiceNumbers.speed(7.5) == "seven point five")
        #expect(VoiceNumbers.speed(8) == "eight")
        #expect(VoiceNumbers.text(7.8) == "7.8")
    }
}
