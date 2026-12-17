import Foundation
import Testing
@testable import ForgeLab

@Suite("History")
struct HistoryTests {
    let move = Schemas.MoveHistory(
        exerciseId: "goblet_squat", name: "Goblet squat", lastDate: "2026-12-16", bestWeightLb: 55,
        days: [
            .init(date: "2026-12-16", sets: [.init(reps: 10, weightLb: 55, rir: 2), .init(reps: 9, weightLb: 50, rir: nil)]),
            .init(date: "2026-12-12", sets: [.init(reps: 12, weightLb: nil, rir: nil)]),
            .init(date: "2026-12-09", sets: [.init(reps: 12, weightLb: 50, rir: 1)]),
        ])

    @Test func chartPointsAreTheHeaviestEachDayOldestFirst() {
        let points = MoveDetail.points(move)
        #expect(points.map(\.weight) == [50, 55])  // the bodyweight day is left out
        #expect(points.first!.date < points.last!.date)
    }

    @Test func setLines() {
        #expect(MoveDetail.line(.init(reps: 10, weightLb: 55, rir: 2)) == "10 @ 55 lb, 2 left")
        #expect(MoveDetail.line(.init(reps: 12, weightLb: nil, rir: nil)) == "12 reps")
    }
}
