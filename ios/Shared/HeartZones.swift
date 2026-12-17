import Foundation

/// Five heart-rate zones as shares of max heart rate (50–60, 60–70, 70–80, 80–90, 90+ %), and the
/// seconds spent in each over a workout. Below 50 % counts in no zone. Compiled into both apps.
struct HeartZones: Codable, Equatable, Sendable {
    var maxHR: Double

    /// 1 to 5, or nil below zone 1.
    func zone(_ bpm: Double) -> Int? {
        guard maxHR > 0 else { return nil }
        let share = bpm / maxHR
        switch share {
        case ..<0.5: return nil
        case ..<0.6: return 1
        case ..<0.7: return 2
        case ..<0.8: return 3
        case ..<0.9: return 4
        default: return 5
        }
    }
}

/// Adds up a workout's heart rate as readings arrive: average, max, and seconds per zone. Each reading
/// counts until the next one, up to 30 s, so a gap in the readings doesn't count as time in a zone.
struct HeartLog: Codable, Equatable, Sendable {
    var zones: HeartZones?
    private(set) var zoneSeconds = [0.0, 0, 0, 0, 0]
    private(set) var weightedSum = 0.0
    private(set) var weightedTime = 0.0
    private(set) var max: Double?
    private(set) var last: (bpm: Double, at: Date)?
    private(set) var kcal: Double?

    static let longestGap: TimeInterval = 30

    init(zones: HeartZones?) { self.zones = zones }

    mutating func add(bpm: Double?, kcal: Double?, at time: Date) {
        if let kcal { self.kcal = kcal }
        guard let bpm, bpm > 20 else { return }
        close(at: time)
        last = (bpm, time)
        max = Swift.max(max ?? 0, bpm)
    }

    /// Counts the last reading up to `time` (the end of the workout, or the next reading).
    mutating func close(at time: Date) {
        guard let last else { return }
        let span = Swift.min(Swift.max(0, time.timeIntervalSince(last.at)), Self.longestGap)
        weightedSum += last.bpm * span
        weightedTime += span
        if let z = zones?.zone(last.bpm) { zoneSeconds[z - 1] += span }
        self.last = (last.bpm, time)
    }

    var average: Double? { weightedTime > 0 ? weightedSum / weightedTime : last?.bpm }
    var current: Double? { last?.bpm }
    var currentZone: Int? { last.flatMap { zones?.zone($0.bpm) } }

    enum CodingKeys: String, CodingKey { case zones, zoneSeconds, weightedSum, weightedTime, max, kcal, lastBPM, lastAt }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        zones = try c.decodeIfPresent(HeartZones.self, forKey: .zones)
        zoneSeconds = try c.decode([Double].self, forKey: .zoneSeconds)
        weightedSum = try c.decode(Double.self, forKey: .weightedSum)
        weightedTime = try c.decode(Double.self, forKey: .weightedTime)
        max = try c.decodeIfPresent(Double.self, forKey: .max)
        kcal = try c.decodeIfPresent(Double.self, forKey: .kcal)
        if let bpm = try c.decodeIfPresent(Double.self, forKey: .lastBPM), let at = try c.decodeIfPresent(Date.self, forKey: .lastAt) { last = (bpm, at) }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(zones, forKey: .zones)
        try c.encode(zoneSeconds, forKey: .zoneSeconds)
        try c.encode(weightedSum, forKey: .weightedSum)
        try c.encode(weightedTime, forKey: .weightedTime)
        try c.encodeIfPresent(max, forKey: .max)
        try c.encodeIfPresent(kcal, forKey: .kcal)
        try c.encodeIfPresent(last?.bpm, forKey: .lastBPM)
        try c.encodeIfPresent(last?.at, forKey: .lastAt)
    }

    static func == (a: HeartLog, b: HeartLog) -> Bool {
        a.zones == b.zones && a.zoneSeconds == b.zoneSeconds && a.weightedSum == b.weightedSum && a.weightedTime == b.weightedTime
            && a.max == b.max && a.kcal == b.kcal && a.last?.bpm == b.last?.bpm && a.last?.at == b.last?.at
    }

    /// The server's heart-rate summary at finish; nil with no readings at all.
    var summary: (avg: Int?, max: Int?, kcal: Double?, zoneSeconds: [Int]?)? {
        guard max != nil || kcal != nil else { return nil }
        return (average.map { Int($0.rounded()) }, max.map { Int($0.rounded()) }, kcal,
                zones == nil ? nil : zoneSeconds.map { Int($0.rounded()) })
    }
}
